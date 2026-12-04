# config.py
# Defines what tools a session is allowed to use.
# The agent loop reads this at startup — if a tool isn't listed here,
# Claude never sees it and cannot call it.

from dataclasses import dataclass, field


@dataclass
class ToolsetConfig:
    """
    Configuration for a single agent session.

    name        - human-readable label for this session
    allowed_tools - list of tool names the agent can use
                    must match keys in the TOOL_REGISTRY in tools.py
    description - optional note on what this session is for
    """
    name: str
    allowed_tools: list[str]
    description: str = ""


# --- Preset configs ---
# Define reusable configs here. Pass one into the agent at startup.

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
    description="All tools enabled — search, file I/O, and Python execution.",
)
