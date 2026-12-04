# tools.py
# Tool implementations + schemas for the agent sandbox.
#
# Each tool has two parts:
#   1. A JSON schema — describes the tool to Claude (name, what it does, what args it takes)
#   2. A Python function — the actual implementation that runs when Claude calls the tool
#
# The TOOL_REGISTRY maps tool names to both parts.
# The agent loop uses this registry to (a) tell Claude what tools exist,
# and (b) dispatch tool calls to the right function.

import json
import os
import subprocess
import tempfile
import urllib.request


# ---------------------------------------------------------------------------
# Tool: write_file
# Writes content to a file inside the sandbox directory.
# Rejects any path that tries to escape the sandbox (e.g. ../../etc/passwd).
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
    # Resolve the full path and confirm it stays inside the sandbox
    full_path = os.path.realpath(os.path.join(sandbox_dir, path))
    sandbox_root = os.path.realpath(sandbox_dir)

    if not full_path.startswith(sandbox_root):
        return f"ERROR: Path '{path}' attempts to escape the sandbox. Write rejected."

    # Create any needed subdirectories (e.g. output/ in output/summary.txt)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)

    with open(full_path, "w") as f:
        f.write(content)

    return f"Success: wrote {len(content)} characters to '{path}'."


# ---------------------------------------------------------------------------
# Tool: read_file
# Reads a file from inside the sandbox directory.
# Same path-escape check as write_file.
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
    full_path = os.path.realpath(os.path.join(sandbox_dir, path))
    sandbox_root = os.path.realpath(sandbox_dir)

    if not full_path.startswith(sandbox_root):
        return f"ERROR: Path '{path}' attempts to escape the sandbox. Read rejected."

    if not os.path.exists(full_path):
        return f"ERROR: File '{path}' does not exist in the sandbox."

    with open(full_path, "r") as f:
        return f.read()


# ---------------------------------------------------------------------------
# Tool: search_web
# Real web search via Tavily API. Falls back to a note if the key is missing.
# Requires TAVILY_API_KEY environment variable.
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
    """
    Live web search via Tavily API.
    sandbox_dir is accepted for interface consistency but not used here.
    """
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
        return f"ERROR: Tavily request failed — {e}"

    results = data.get("results", [])
    if not results:
        return f"No results found for query: '{query}'"

    # Format results as a readable block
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
# TOOL_REGISTRY
# Maps tool name → { "schema": ..., "fn": ... }
# The agent loop uses this to build Claude's tool list and dispatch calls.
# ---------------------------------------------------------------------------

TOOL_REGISTRY: dict[str, dict] = {
    "write_file": {"schema": WRITE_FILE_SCHEMA, "fn": write_file},
    "read_file":  {"schema": READ_FILE_SCHEMA,  "fn": read_file},
    "search_web": {"schema": SEARCH_WEB_SCHEMA, "fn": search_web},
    "run_python": {"schema": RUN_PYTHON_SCHEMA,  "fn": run_python},
}
