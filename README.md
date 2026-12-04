# agent-sandbox

[![tests](https://github.com/jack-nolan-dev/agent-sandbox/actions/workflows/tests.yml/badge.svg)](https://github.com/jack-nolan-dev/agent-sandbox/actions/workflows/tests.yml)

A small Python runtime for Claude tool use agents where you decide exactly which tools an agent gets. Each session has an allowlist of tools, its own working folder, hard budgets, and a JSON log of every call.

This is a learning and portfolio project. It is not a security product. The file tools are confined to the session folder and that is tested. Code execution runs in a separate process with limits, but process isolation is not a security boundary. See [Security model](#security-model).

## What it is

- **Toolsets.** A `ToolsetConfig` lists the tools a session may use. The model is only shown schemas for those tools, and the loop rejects any call to a tool outside the list.
- **Sessions.** Each run gets a fresh temp folder. Tools work in `<session>/workspace/`. The log is written next to it, at `<session>/session_log.json`, so the file tools cannot reach it.
- **Budgets.** `SessionLimits` caps model calls, tool calls, and the size of each tool result. Token usage from every response is logged, with a one line summary at the end.
- **Approval.** With `--approve`, every `run_python` call is printed and needs an explicit `y`. A denial is logged and sent back to the model as an error result.

### Tools

| Tool | What it does | Notes |
|---|---|---|
| `read_file` | Read a file in the workspace | Relative paths only, checked by `resolve_in_sandbox` |
| `write_file` | Write a file in the workspace | Same check |
| `search_web` | Web search via Tavily | Needs `TAVILY_API_KEY` |
| `run_python` | Run a Python snippet | Separate process with limits, see below |
| `get_stock_data` | Market snapshot for one ticker via yfinance | Read only, strict ticker regex, timeouts, errors returned as strings |

### Toolsets

| Toolset | Tools |
|---|---|
| `research_writer` | `search_web`, `write_file` |
| `read_only` | `read_file` |
| `full_sandbox` | `search_web`, `write_file`, `read_file`, `run_python` |
| `finance_analyst` | `get_stock_data`, `write_file` |

## Architecture

```mermaid
flowchart LR
    T[Task] --> C[Claude]
    C -->|tool request| A{Allowlist check}
    A -->|not allowed| R[Error result]
    A -->|allowed| P{run_python and --approve?}
    P -->|denied| R
    P -->|approved or not needed| E[Executor<br/>tools.py]
    E --> R2[Result, truncated to max_output_chars]
    R --> L[(session_log.json)]
    R2 --> L
    R --> C
    R2 --> C
    C -->|end_turn or budget hit| F[Final answer and usage summary]
    F --> L
```

Claude never runs anything itself. It returns a `tool_use` request, and `agent.py` decides whether to execute it. Every tool returns a string, and failures come back as `ERROR: ...` results with `is_error` set, so a bad call does not crash the loop.

```
agent-sandbox/
├── agent.py      # agent loop: allowlist, approval, budgets, usage tracking
├── config.py     # ToolsetConfig, SessionLimits, preset toolsets
├── tools.py      # tool schemas and implementations, resolve_in_sandbox
├── session.py    # temp folder lifecycle and JSON logger
├── run.py        # CLI
└── tests/        # pytest suite, no network and no API keys
```

## Security model

| What is enforced | What is not |
|---|---|
| The model only sees schemas for tools in its toolset. A call to any other tool is rejected and never executed. | Anything about the model's behavior. The model can still try anything; the loop only decides what runs. |
| `read_file` and `write_file` resolve paths with `realpath` and check them with `os.path.commonpath`. Absolute paths, `~`, `..` escapes, symlinks that point outside, and sibling folders like `<sandbox>_evil` are rejected. | Race conditions. A path is checked and then opened, so a symlink swapped in between could slip through. Nothing in this project creates symlinks, but nothing prevents it either. |
| `run_python` runs `python -I` with only `PATH`, `HOME`, `TMPDIR`, `LANG`, and `PYTHONIOENCODING` in its environment. API keys from your shell are not passed in. | `run_python` is **not** confined to the workspace. It runs as your user, starts in the workspace, and can read or write any file your account can, including the session log. |
| `run_python` limits: 10s wall clock (kills the process group), 5s CPU, 10 MB per file written, 64 open files, output truncated to 8,000 characters. | **No network isolation.** Code can make network requests. |
| | **No memory limit on macOS.** `RLIMIT_AS` is applied on Linux only. macOS rejects the setting, which was verified on the machine this was built on. |
| | No limit on the number of processes. `RLIMIT_NPROC` is per user on macOS, so setting it would affect your whole account. |
| Budgets: max model calls, max tool calls, max tool result size per run. | Dollar cost. Token usage is logged, not capped. |
| `--approve` requires a typed `y` before each `run_python` call. | Approval for other tools. File writes and searches run without asking. |
| `get_stock_data` rejects anything that is not a plain ticker before making a network call, and never raises. | Data accuracy. Values come from Yahoo Finance via yfinance and can be delayed or wrong. |

If you need to run untrusted code, use a container or VM. Docker isolation is on the roadmap.

## Tests

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

The suite uses a fake Anthropic client and a mocked yfinance, so it needs no network and no keys. It covers path escapes, allowlist enforcement, unknown tools, the approval gate, budgets, token accounting, `run_python` limits and environment scrubbing, and ticker validation. CI runs it on Python 3.11 and 3.14.

```
69 passed, 1 skipped in 3.96s
```

The skipped test is the memory limit test, which only runs on Linux.

### The path check bug

The first version checked paths like this:

```python
if not full_path.startswith(sandbox_root):
    reject()
```

That is a string prefix check, so `/tmp/sandbox_evil/secret.txt` counts as inside `/tmp/sandbox`. Running the current path tests against the original `tools.py` (commit `ac932a3`):

```
FAILED tests/test_path_escape.py::test_write_absolute_path_rejected_even_inside_sandbox
FAILED tests/test_path_escape.py::test_symlink_to_sibling_prefix_dir_rejected
FAILED tests/test_path_escape.py::test_read_sibling_prefix_dir_rejected
FAILED tests/test_path_escape.py::test_write_sibling_prefix_dir_rejected
4 failed, 6 passed in 0.06s
```

The plain `../` and symlink escapes were already caught. The sibling prefix cases were not. The fix is one shared helper used by both file tools:

```python
root = os.path.realpath(sandbox_dir)
full = os.path.realpath(os.path.join(root, path))
if os.path.commonpath([root, full]) != root:
    raise SandboxPathError(...)
```

After the fix:

```
tests/test_path_escape.py::test_write_then_read_inside_sandbox PASSED
tests/test_path_escape.py::test_write_dotdot_escape_rejected PASSED
tests/test_path_escape.py::test_read_dotdot_escape_rejected PASSED
tests/test_path_escape.py::test_read_absolute_outside_rejected PASSED
tests/test_path_escape.py::test_write_absolute_path_rejected_even_inside_sandbox PASSED
tests/test_path_escape.py::test_read_through_symlink_to_outside_rejected PASSED
tests/test_path_escape.py::test_write_through_symlinked_dir_to_outside_rejected PASSED
tests/test_path_escape.py::test_symlink_to_sibling_prefix_dir_rejected PASSED
tests/test_path_escape.py::test_read_sibling_prefix_dir_rejected PASSED
tests/test_path_escape.py::test_write_sibling_prefix_dir_rejected PASSED
10 passed in 0.05s
```

To reproduce the failing run yourself:

```bash
mkdir -p /tmp/old/tests
git show ac932a3:tools.py > /tmp/old/tools.py
cp tests/conftest.py tests/test_path_escape.py /tmp/old/tests/
(cd /tmp/old && python -m pytest tests -q -p no:cacheprovider)
```

The same review turned up a second bug. The original loop only checked that a requested tool existed, not that the session allowed it, so a `read_only` session would have run `run_python` if the model asked for it. The loop now checks the allowlist before every call, and `test_disallowed_tool_rejected_if_called_anyway` covers it.

## Setup

```bash
git clone https://github.com/jack-nolan-dev/agent-sandbox.git
cd agent-sandbox
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Credentials, for live runs only:

```bash
ant auth login                 # or: export ANTHROPIC_API_KEY=...
export TAVILY_API_KEY=...      # only for search_web
```

The model defaults to `claude-sonnet-5-5`. Override it with `AGENT_MODEL`:

```bash
AGENT_MODEL=claude-opus-5-5 .venv/bin/python run.py
```

## Usage

```bash
.venv/bin/python run.py                                   # yfinance research demo, research_writer
.venv/bin/python run.py -t "..." -s full_sandbox --approve --keep
.venv/bin/python run.py -t "..." -s finance_analyst
```

| Flag | Meaning |
|---|---|
| `-t, --task` | Task text |
| `-s, --toolset` | `research_writer`, `read_only`, `full_sandbox`, `finance_analyst` |
| `--approve` | Ask before each `run_python` call |
| `--keep` | Keep the session folder and log after the run |
| `--max-iterations`, `--max-tool-calls` | Override the default budgets (10 and 20) |

## Demo

> **Live agent demo output is coming.** It will be captured from a real run against the API, not written by hand.

<!-- DEMO PLACEHOLDER: paste the real terminal output of
     .venv/bin/python run.py --keep
     and the contents of session_log.json here. -->

```
[live agent run output goes here]
```

## Finance analyst toolset

`finance_analyst` gives an agent two tools: `get_stock_data` and `write_file`. It cannot run code or search the web. That is the point: an agent that reads market data and writes a report does not need either.

It is a building block for a financial research agent, not the agent itself.

`get_stock_data` needs no API key. A real call, made on December 4, 2026 during market hours:

```python
>>> from tools import get_stock_data
>>> print(get_stock_data("AAPL", "/unused"))
{"ticker": "AAPL", "price": 345.8, "market_cap": 5025228358205.2, "pe_ratio": 38.51, "week52_low": 243.42, "week52_high": 360.83, "last_5_closes": [{"date": "2026-11-30", "close": 354.0}, {"date": "2026-12-01", "close": 351.19}, {"date": "2026-12-02", "close": 350.95}, {"date": "2026-12-03", "close": 346.85}, {"date": "2026-12-04", "close": 345.8}]}

>>> print(get_stock_data("ZZZZZ", "/unused"))
ERROR: no market data found for ZZZZZ.

>>> print(get_stock_data("AAPL; rm -rf /", "/unused"))
ERROR: invalid ticker 'AAPL; rm -rf /'. Expected 1 to 5 letters, optional .X or -X suffix.
```

During market hours the last entry in `last_5_closes` is the latest price, not a final close.

Its schema, as the model sees it:

```json
{
  "name": "get_stock_data",
  "description": "Get a snapshot of market data for one stock ticker: last price, market cap, trailing P/E, 52 week range, and the last 5 daily closes. Data comes from Yahoo Finance via yfinance and may be delayed.",
  "input_schema": {
    "type": "object",
    "properties": {
      "ticker": {"type": "string", "description": "Ticker symbol, e.g. 'AAPL' or 'BRK.B'."}
    },
    "required": ["ticker"]
  }
}
```

## Defining your own toolset

```python
from config import ToolsetConfig, SessionLimits

MY_CONFIG = ToolsetConfig(
    name="my_agent",
    allowed_tools=["search_web", "write_file"],
    description="Can search and write. Nothing else.",
)
TIGHT = SessionLimits(max_iterations=5, max_tool_calls=8, max_output_chars=4_000)
```

To add a tool, write a function that takes its arguments plus `sandbox_dir` and returns a string, then register it with its schema in `TOOL_REGISTRY` in `tools.py`.

## Session log

Each run writes `session_log.json` next to the workspace. Each entry has an `event` and a `timestamp`.

| Event | Fields |
|---|---|
| `usage` | `iteration`, `input_tokens`, `output_tokens` |
| `tool_call` | `tool`, `inputs` |
| `approval` | `tool`, `approved` |
| `tool_result` | `tool`, `result` (after truncation) |
| `error` | `message` |
| `final_answer` | `answer` |
| `summary` | `model`, `iterations`, `tool_calls`, `input_tokens`, `output_tokens`, `stopped_early` |

## Roadmap

- **Docker isolation** for `run_python`: no network, read only root filesystem, memory limits that work on every OS.
- **Permission levels per path**, for example read only inputs and a writable output folder.
- **Session replay** from `session_log.json`, to rerun or inspect a past session step by step.
- **A financial research agent** built on the `finance_analyst` toolset.

## License

MIT
