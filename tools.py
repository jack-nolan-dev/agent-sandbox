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
import subprocess
import tempfile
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
# Executes a Python code string in a subprocess inside the sandbox directory.
# Uses a separate process (not eval/exec) for real isolation.
# Output is captured and returned. Hard timeout: 10 seconds.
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


def run_python(code: str, sandbox_dir: str) -> str:
    """
    Write the code to a temp file inside the sandbox and run it in a subprocess.
    Captures stdout + stderr. Enforces a 10-second timeout.
    """
    # Write code to a temp file inside the sandbox
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", dir=sandbox_dir, delete=False
    )
    tmp.write(code)
    tmp.close()

    try:
        result = subprocess.run(
            ["python3", tmp.name],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=sandbox_dir,
        )
        output = result.stdout
        if result.stderr:
            output += f"\nSTDERR:\n{result.stderr}"
        return output if output.strip() else "(code ran with no output)"
    except subprocess.TimeoutExpired:
        return "ERROR: Code execution timed out (10s limit)."
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"
    finally:
        os.unlink(tmp.name)


# ---------------------------------------------------------------------------
# TOOL_REGISTRY: tool name -> {schema, fn}
# ---------------------------------------------------------------------------

TOOL_REGISTRY: dict[str, dict] = {
    "write_file":     {"schema": WRITE_FILE_SCHEMA,     "fn": write_file},
    "read_file":      {"schema": READ_FILE_SCHEMA,      "fn": read_file},
    "search_web":     {"schema": SEARCH_WEB_SCHEMA,     "fn": search_web},
    "run_python":     {"schema": RUN_PYTHON_SCHEMA,     "fn": run_python},
}
