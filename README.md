# agent-sandbox

A lightweight sandboxed agent runtime in Python. Define exactly what tools an agent is allowed to use, spin up an isolated session, and Claude executes a multi-step task safely inside those boundaries — no access to anything outside the sandbox.

## How it works

The core pattern is an **agent loop**: you give Claude a task and a list of allowed tools, and it runs autonomously — calling tools, receiving results, and deciding next steps — until the task is complete. Each session gets its own isolated temp directory. Every tool call is logged to a JSON file.

```
Task → Claude decides which tool to call
     → Your Python code executes it
     → Result fed back to Claude
     → Repeat until done
```

Claude never executes code directly. It only *requests* actions. Your Python functions are the executors — which means you control the boundary.

## Project structure

```
agent-sandbox/
├── config.py     # Toolset definitions — which tools a session can use
├── tools.py      # Tool implementations + schemas (write_file, read_file, search_web)
├── session.py    # Session lifecycle — temp dir creation, teardown, JSON logger
├── agent.py      # The agent loop
└── run.py        # Entry point — runs the demo task
```

## Setup

**1. Clone the repo**
```bash
git clone https://github.com/jack-nolan-dev/agent-sandbox.git
cd agent-sandbox
```

**2. Install dependencies**
```bash
pip install anthropic
```

**3. Set your API key**
```bash
export ANTHROPIC_API_KEY="your-key-here"
```
Get a key at [console.anthropic.com](https://console.anthropic.com).

**4. Run the demo**
```bash
python3 run.py
```

## Demo

The demo task: *"Research the Python yfinance library and write a one-paragraph summary to output/summary.txt."*

The agent is given two tools: `search_web` and `write_file`. It completes the task in 3 iterations — no human in the loop.

**Sample output:**
```
[session] started  id=de8cad26
[session] toolset  research_writer: ['search_web', 'write_file']

[agent] --- iteration 1 ---
[agent] tool call: search_web({'query': 'Python yfinance library features and use cases'})
[agent] tool result: yfinance is an open-source Python library...

[agent] --- iteration 2 ---
[agent] tool call: write_file({'path': 'output/summary.txt', 'content': '...'})
[agent] tool result: Success: wrote 1160 characters to 'output/summary.txt'.

[agent] --- iteration 3 ---
[agent] done.
```

**output/summary.txt:**
> yfinance is an open-source Python library created and maintained by Ran Aroussi that serves as a convenient wrapper around Yahoo Finance's unofficial API, allowing developers to easily access a wide range of financial market data with minimal code...

## Defining your own toolset

```python
from config import ToolsetConfig

MY_CONFIG = ToolsetConfig(
    name="my_agent",
    allowed_tools=["search_web", "write_file"],
    description="Can search and write. Nothing else."
)
```

Add tools to `tools.py` and register them in `TOOL_REGISTRY`. The agent loop and session system require no changes.

## Session log

Every run produces a `session_log.json` inside the sandbox directory with a full record of every tool call, result, and final answer.

```json
[
  { "event": "tool_call", "tool": "search_web", "inputs": { "query": "..." } },
  { "event": "tool_result", "tool": "search_web", "result": "..." },
  { "event": "final_answer", "answer": "..." }
]
```
