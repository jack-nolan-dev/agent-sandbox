# run.py
# CLI entry point for the agent sandbox.
#
# Usage:
#   python3 run.py
#   python3 run.py --task "Summarize the requests library" --toolset research_writer
#   python3 run.py -t "Compute the first 10 Fibonacci numbers" -s full_sandbox --approve --keep
#   python3 run.py -t "Write a snapshot of AAPL to output/aapl.md" -s finance_analyst

import argparse

from agent import run_agent
from config import (
    FINANCE_ANALYST,
    FULL_SANDBOX,
    READ_ONLY,
    RESEARCH_WRITER,
    SessionLimits,
)
from session import LOG_NAME, Session

TOOLSETS = {
    "research_writer": RESEARCH_WRITER,
    "read_only": READ_ONLY,
    "full_sandbox": FULL_SANDBOX,
    "finance_analyst": FINANCE_ANALYST,
}

DEMO_TASK = (
    "Research the Python yfinance library and write a one-paragraph summary "
    "to a file called output/summary.txt. The summary should cover what the "
    "library does, its key features, and what it's commonly used for."
)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run an agent task inside the sandbox.")
    parser.add_argument("-t", "--task", default=None,
                        help="Task to give the agent. Defaults to the yfinance demo task.")
    parser.add_argument("-s", "--toolset", default="research_writer", choices=TOOLSETS.keys(),
                        help="Toolset to use (default: research_writer).")
    parser.add_argument("--keep", action="store_true",
                        help="Keep the session directory after the run.")
    parser.add_argument("--approve", action="store_true",
                        help="Ask y/n before every run_python call.")
    parser.add_argument("--max-iterations", type=int, default=SessionLimits.max_iterations)
    parser.add_argument("--max-tool-calls", type=int, default=SessionLimits.max_tool_calls)
    return parser.parse_args(argv)


def ask_approval(tool_name: str, tool_inputs: dict) -> bool:
    """Print the code the model wants to run and require an explicit y."""
    print(f"\n[approve] {tool_name} wants to run:")
    print("-" * 60)
    print(tool_inputs.get("code", tool_inputs))
    print("-" * 60)
    try:
        answer = input("[approve] run this? [y/N] ").strip().lower()
    except EOFError:
        answer = ""
    return answer in ("y", "yes")


def main(argv=None):
    args = parse_args(argv)
    config = TOOLSETS[args.toolset]
    limits = SessionLimits(max_iterations=args.max_iterations, max_tool_calls=args.max_tool_calls)

    with Session(config=config, keep_sandbox=args.keep) as session:
        run_agent(
            task=args.task or DEMO_TASK,
            config=config,
            session=session,
            limits=limits,
            approver=ask_approval if args.approve else None,
        )
        if args.keep:
            print(f"\nLog:       {session.session_root}/{LOG_NAME}")
            print(f"Workspace: {session.sandbox_dir}")


if __name__ == "__main__":
    main()
