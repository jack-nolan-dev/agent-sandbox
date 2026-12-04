# run.py
# Entry point for the agent sandbox.
# Can be run with a custom task + toolset via CLI args, or defaults to the demo task.
#
# Usage:
#   python3 run.py
#   python3 run.py --task "Summarize the requests library" --toolset research_writer
#   python3 run.py -t "Calculate 10 fibonacci numbers" -s full_sandbox --keep

import argparse
import os

from agent import run_agent
from config import RESEARCH_WRITER, READ_ONLY, FULL_SANDBOX
from session import Session

# Maps CLI toolset name → config object
TOOLSETS = {
    "research_writer": RESEARCH_WRITER,
    "read_only": READ_ONLY,
    "full_sandbox": FULL_SANDBOX,
}

DEMO_TASK = (
    "Research the Python yfinance library and write a one-paragraph summary "
    "to a file called output/summary.txt. The summary should cover what the "
    "library does, its key features, and what it's commonly used for."
)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run an agent task inside the sandbox."
    )
    parser.add_argument(
        "-t", "--task",
        type=str,
        default=None,
        help="Task to give the agent. Defaults to the yfinance demo task.",
    )
    parser.add_argument(
        "-s", "--toolset",
        type=str,
        default="research_writer",
        choices=TOOLSETS.keys(),
        help="Toolset config to use (default: research_writer).",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep the sandbox directory after the run (useful for debugging).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    task = args.task or DEMO_TASK
    config = TOOLSETS[args.toolset]

    with Session(config=config, keep_sandbox=args.keep) as session:
        run_agent(task=task, config=config, session=session)

        if args.keep:
            print(f"\nFull log: {session.sandbox_dir}/session_log.json")
            print(f"Sandbox:  {session.sandbox_dir}")
