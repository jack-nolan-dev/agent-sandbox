# tools.py
# Tool implementations + schemas for the agent sandbox.
#
# Each tool has two parts:
#   1. A JSON schema that describes the tool to Claude (name, purpose, arguments)
#   2. A Python function that runs when Claude calls the tool
#
# TOOL_REGISTRY maps tool names to both parts. The agent loop only exposes
# the subset of tools named in the session's ToolsetConfig.
#
# Every tool function returns a string and never raises for expected failures:
# errors come back to the model as "ERROR: ..." strings.

import json
import os
import re
import signal
import subprocess
import sys
import urllib.request

# ---------------------------------------------------------------------------
# Path confinement
# ---------------------------------------------------------------------------


class SandboxPathError(ValueError):
    """Raised when a requested path would resolve outside the sandbox."""


def resolve_in_sandbox(path: str, sandbox_dir: str) -> str:
    """
    Resolve a model-supplied relative path to an absolute path inside sandbox_dir.

    Rejects:
      - empty paths and paths containing NUL bytes
      - absolute paths and home-relative paths (~)
      - anything that resolves outside the sandbox after following symlinks
        and normalizing '..' (checked with os.path.commonpath, not a string
        prefix, so '<sandbox>_evil' is not treated as inside '<sandbox>')
    """
    if not isinstance(path, str) or not path.strip():
        raise SandboxPathError("Path must be a non-empty string.")
    if "\x00" in path:
        raise SandboxPathError("Path contains a NUL byte.")
    if os.path.isabs(path) or path.startswith("~"):
        raise SandboxPathError(f"Absolute paths are not allowed: '{path}'.")

    root = os.path.realpath(sandbox_dir)
    full = os.path.realpath(os.path.join(root, path))

    if os.path.commonpath([root, full]) != root:
        raise SandboxPathError(f"Path '{path}' resolves outside the sandbox.")
    return full


# ---------------------------------------------------------------------------
# Tool: write_file
# ---------------------------------------------------------------------------

WRITE_FILE_SCHEMA = {
    "name": "write_file",
    "description": (
        "Write text content to a file. The file will be created inside the "
        "sandbox working directory. Use a relative path like 'output/summary.txt'."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Relative file path inside the sandbox, e.g. 'output/summary.txt'",
            },
            "content": {
                "type": "string",
                "description": "The text content to write to the file.",
            },
        },
        "required": ["path", "content"],
    },
}


def write_file(path: str, content: str, sandbox_dir: str) -> str:
    """Write content to a sandboxed file path. Returns a status message."""
    try:
        full_path = resolve_in_sandbox(path, sandbox_dir)
    except SandboxPathError as e:
        return f"ERROR: {e} Write rejected."

    if os.path.isdir(full_path):
        return f"ERROR: '{path}' is a directory."

    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "w") as f:
        f.write(content)

    return f"Success: wrote {len(content)} characters to '{path}'."


# ---------------------------------------------------------------------------
# Tool: read_file
# ---------------------------------------------------------------------------

READ_FILE_SCHEMA = {
    "name": "read_file",
    "description": (
        "Read the contents of a file inside the sandbox working directory. "
        "Use a relative path like 'output/summary.txt'."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Relative file path inside the sandbox to read.",
            },
        },
        "required": ["path"],
    },
}


def read_file(path: str, sandbox_dir: str) -> str:
    """Read a file from a sandboxed path. Returns file contents or an error."""
    try:
        full_path = resolve_in_sandbox(path, sandbox_dir)
    except SandboxPathError as e:
        return f"ERROR: {e} Read rejected."

    if not os.path.isfile(full_path):
        return f"ERROR: File '{path}' does not exist in the sandbox."

    with open(full_path, "r", errors="replace") as f:
        return f.read()


# ---------------------------------------------------------------------------
# Tool: search_web (Tavily). Requires TAVILY_API_KEY.
# ---------------------------------------------------------------------------

SEARCH_WEB_SCHEMA = {
    "name": "search_web",
    "description": (
        "Search the web for information on a topic. Returns a summary of "
        "relevant results. Use this to research a subject before writing."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The search query string.",
            },
        },
        "required": ["query"],
    },
}


def search_web(query: str, sandbox_dir: str) -> str:
    """Live web search via the Tavily API. sandbox_dir is unused."""
    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        return "ERROR: TAVILY_API_KEY environment variable not set."

    payload = json.dumps({
        "api_key": api_key,
        "query": query,
        "search_depth": "basic",
        "max_results": 5,
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return f"ERROR: Tavily request failed: {type(e).__name__}"

    results = data.get("results", [])
    if not results:
        return f"No results found for query: '{query}'"

    lines = []
    for r in results:
        lines.append(f"### {r.get('title', 'Untitled')}")
        lines.append(r.get("content", "").strip())
        lines.append("")
    return "\n".join(lines).strip()


# ---------------------------------------------------------------------------
# Tool: run_python
#
# Runs model-written code in a separate `python -I` process with:
#   - a scrubbed environment (no API keys, minimal PATH)
#   - cwd set to the sandbox directory
#   - resource limits set in the child before exec (CPU, file size, open files)
#   - a wall-clock timeout that kills the whole process group
#   - truncated output
#
# This is process isolation, NOT a security boundary. The child runs as your
# user: it can read any file you can read and it can use the network.
# ---------------------------------------------------------------------------

RUN_PYTHON_SCHEMA = {
    "name": "run_python",
    "description": (
        "Execute a Python code snippet and return its stdout output. "
        "Use for calculations, data transformations, or logic that is easier "
        "to express in code than in prose. Output must use print()."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "Valid Python 3 code to execute. Use print() for output.",
            },
        },
        "required": ["code"],
    },
}

RUN_PYTHON_TIMEOUT_S = 10          # wall clock
RUN_PYTHON_CPU_S = 5               # RLIMIT_CPU
RUN_PYTHON_MAX_FILE_BYTES = 10 * 1024 * 1024   # RLIMIT_FSIZE, 10 MB
RUN_PYTHON_MAX_OPEN_FILES = 64     # RLIMIT_NOFILE
RUN_PYTHON_MAX_MEMORY_BYTES = 512 * 1024 * 1024  # RLIMIT_AS, best effort (not enforced on macOS)
RUN_PYTHON_MAX_OUTPUT_CHARS = 8_000
SAFE_PATH = "/usr/bin:/bin"


def _scrubbed_env(sandbox_dir: str) -> dict:
    """The only environment the child process sees."""
    return {
        "PATH": SAFE_PATH,
        "HOME": sandbox_dir,
        "TMPDIR": sandbox_dir,
        "LANG": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
    }


def _apply_limits():
    """Runs in the child between fork and exec. Each limit is best effort."""
    import resource

    limits = [
        (resource.RLIMIT_CPU, RUN_PYTHON_CPU_S),
        (resource.RLIMIT_FSIZE, RUN_PYTHON_MAX_FILE_BYTES),
        (resource.RLIMIT_NOFILE, RUN_PYTHON_MAX_OPEN_FILES),
        (resource.RLIMIT_CORE, 0),
    ]
    if sys.platform != "darwin":
        limits.append((resource.RLIMIT_AS, RUN_PYTHON_MAX_MEMORY_BYTES))

    for which, value in limits:
        try:
            resource.setrlimit(which, (value, value))
        except (ValueError, OSError):
            pass


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"


def run_python(code: str, sandbox_dir: str) -> str:
    """Run code via stdin in an isolated-mode interpreter. Returns output or an error."""
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=sandbox_dir,
            env=_scrubbed_env(sandbox_dir),
            preexec_fn=_apply_limits,
            start_new_session=True,  # own process group, so timeout kills children too
        )
    except Exception as e:
        return f"ERROR: could not start Python: {type(e).__name__}: {e}"

    try:
        stdout, stderr = proc.communicate(code, timeout=RUN_PYTHON_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        return f"ERROR: Code execution timed out ({RUN_PYTHON_TIMEOUT_S}s limit)."

    output = stdout
    if stderr:
        output += f"\nSTDERR:\n{stderr}"
    if proc.returncode and proc.returncode < 0:
        output += f"\n[process killed by signal {-proc.returncode}]"
    if not output.strip():
        output = "(code ran with no output)"
    return _truncate(output, RUN_PYTHON_MAX_OUTPUT_CHARS)


# ---------------------------------------------------------------------------
# Tool: get_stock_data (yfinance). Read only market data.
# ---------------------------------------------------------------------------

GET_STOCK_DATA_SCHEMA = {
    "name": "get_stock_data",
    "description": (
        "Get a snapshot of market data for one stock ticker: last price, market "
        "cap, trailing P/E, 52 week range, and the last 5 daily closes. "
        "Data comes from Yahoo Finance via yfinance and may be delayed."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "ticker": {
                "type": "string",
                "description": "Ticker symbol, e.g. 'AAPL' or 'BRK.B'.",
            },
        },
        "required": ["ticker"],
    },
}

# 1 to 5 letters, optional class suffix like .B or -A
TICKER_RE = re.compile(r"^[A-Z]{1,5}(?:[.-][A-Z]{1,2})?$")
STOCK_DATA_TIMEOUT_S = 15


def _load_yfinance():
    """Import hook kept separate so tests can replace it."""
    import logging
    import yfinance
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # errors come back as strings instead
    return yfinance


def _fetch_stock_snapshot(ticker: str) -> dict:
    yf = _load_yfinance()
    t = yf.Ticker(ticker)

    hist = t.history(period="5d", interval="1d", timeout=10)
    closes = [
        {"date": str(idx.date()) if hasattr(idx, "date") else str(idx), "close": round(float(v), 2)}
        for idx, v in hist["Close"].tail(5).items()
    ] if hist is not None and len(hist) else []

    fast = t.fast_info
    def _fi(key):
        try:
            v = fast[key]
            return round(float(v), 2) if v is not None else None
        except Exception:
            return None

    pe = None
    try:
        raw_pe = (t.info or {}).get("trailingPE")
        pe = round(float(raw_pe), 2) if raw_pe is not None else None
    except Exception:
        pass

    return {
        "ticker": ticker,
        "price": _fi("last_price"),
        "market_cap": _fi("market_cap"),
        "pe_ratio": pe,
        "week52_low": _fi("year_low"),
        "week52_high": _fi("year_high"),
        "last_5_closes": closes,
    }


def get_stock_data(ticker: str, sandbox_dir: str) -> str:
    """Return a JSON snapshot for a ticker, or an ERROR string. Never raises."""
    if not isinstance(ticker, str):
        return "ERROR: ticker must be a string."
    symbol = ticker.upper()
    if not TICKER_RE.fullmatch(symbol):
        return f"ERROR: invalid ticker '{ticker[:20]}'. Expected 1 to 5 letters, optional .X or -X suffix."

    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        data = pool.submit(_fetch_stock_snapshot, symbol).result(timeout=STOCK_DATA_TIMEOUT_S)
    except FutureTimeout:
        return f"ERROR: stock data request for {symbol} timed out ({STOCK_DATA_TIMEOUT_S}s)."
    except ImportError:
        return "ERROR: yfinance is not installed."
    except Exception as e:
        return f"ERROR: could not fetch data for {symbol}: {type(e).__name__}"
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    if data["price"] is None and not data["last_5_closes"]:
        return f"ERROR: no market data found for {symbol}."
    return json.dumps(data, default=str)


# ---------------------------------------------------------------------------
# TOOL_REGISTRY: tool name -> {schema, fn}
# ---------------------------------------------------------------------------

TOOL_REGISTRY: dict[str, dict] = {
    "write_file":     {"schema": WRITE_FILE_SCHEMA,     "fn": write_file},
    "read_file":      {"schema": READ_FILE_SCHEMA,      "fn": read_file},
    "search_web":     {"schema": SEARCH_WEB_SCHEMA,     "fn": search_web},
    "run_python":     {"schema": RUN_PYTHON_SCHEMA,     "fn": run_python},
    "get_stock_data": {"schema": GET_STOCK_DATA_SCHEMA, "fn": get_stock_data},
}
