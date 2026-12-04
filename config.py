# config.py
# Defines what a session is allowed to do.
#
# ToolsetConfig: which tools exist for the model. A tool that is not listed is
# never shown to the model, and a call to it is rejected by the agent loop.
#
# SessionLimits: hard budgets the agent loop enforces on every run.

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolsetConfig:
    """
    name          - human readable label for this session
    allowed_tools - tool names the agent can use (keys of TOOL_REGISTRY in tools.py)
    description   - optional note on what this session is for
    """
    name: str
    allowed_tools: list[str]
    description: str = ""


@dataclass(frozen=True)
class SessionLimits:
    """
    max_iterations   - model calls per run
    max_tool_calls   - tool executions per run, across all iterations
    max_output_chars - longest tool result passed back to the model (longer results are truncated)
    """
    max_iterations: int = 10
    max_tool_calls: int = 20
    max_output_chars: int = 10_000


DEFAULT_LIMITS = SessionLimits()


# --- Preset toolsets ---

RESEARCH_WRITER = ToolsetConfig(
    name="research_writer",
    allowed_tools=["search_web", "write_file"],
    description="Can search the web and write files. Cannot read or execute anything.",
)

READ_ONLY = ToolsetConfig(
    name="read_only",
    allowed_tools=["read_file"],
    description="Can only read files inside the sandbox. No writes, no web.",
)

FULL_SANDBOX = ToolsetConfig(
    name="full_sandbox",
    allowed_tools=["search_web", "write_file", "read_file", "run_python"],
    description="All general tools: search, file I/O, and Python execution.",
)

FINANCE_ANALYST = ToolsetConfig(
    name="finance_analyst",
    allowed_tools=["get_stock_data", "write_file"],
    description="Read only market data plus writing a report. No code execution, no web search.",
)
