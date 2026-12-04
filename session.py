# session.py
# Manages the lifecycle of a single agent session:
#   - Creates an isolated temp directory for the session
#   - Provides a logger that records every tool call and result
#   - Cleans up the sandbox directory on exit (unless keep=True)

import json
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "session_log.json"


@dataclass
class SessionLogger:
    """
    Records every event in a session to a JSON log file.
    The log lives next to the sandbox workspace, not inside it.
    """
    log_path: Path
    _entries: list = field(default_factory=list)

    def log_tool_call(self, tool_name: str, inputs: dict):
        self._entries.append({
            "event": "tool_call",
            "timestamp": _now(),
            "tool": tool_name,
            "inputs": inputs,
        })
        self._flush()

    def log_tool_result(self, tool_name: str, result: str):
        self._entries.append({
            "event": "tool_result",
            "timestamp": _now(),
            "tool": tool_name,
            "result": result,
        })
        self._flush()

    def log_final_answer(self, answer: str):
        self._entries.append({
            "event": "final_answer",
            "timestamp": _now(),
            "answer": answer,
        })
        self._flush()

    def log_usage(self, iteration: int, usage: dict):
        self._entries.append({
            "event": "usage",
            "timestamp": _now(),
            "iteration": iteration,
            **usage,
        })
        self._flush()

    def log_approval(self, tool_name: str, approved: bool):
        self._entries.append({
            "event": "approval",
            "timestamp": _now(),
            "tool": tool_name,
            "approved": approved,
        })
        self._flush()

    def log_summary(self, summary: dict):
        self._entries.append({
            "event": "summary",
            "timestamp": _now(),
            **summary,
        })
        self._flush()

    def log_error(self, message: str):
        self._entries.append({
            "event": "error",
            "timestamp": _now(),
            "message": message,
        })
        self._flush()

    def _flush(self):
        """Write the full log to disk after every event."""
        with open(self.log_path, "w") as f:
            json.dump(self._entries, f, indent=2, default=str)


class Session:
    """
    One isolated agent session.

    Usage:
        with Session(config) as session:
            # session.sandbox_dir  → temp directory path (str)
            # session.logger       → SessionLogger instance
            # session.session_id   → unique ID for this run
    """

    def __init__(self, config, keep_sandbox: bool = False):
        """
        config       - a ToolsetConfig from config.py
        keep_sandbox - if True, don't delete the temp dir on exit (useful for debugging)
        """
        self.config = config
        self.keep_sandbox = keep_sandbox
        self.session_id = str(uuid.uuid4())[:8]  # short 8-char ID for readability
        self.session_root: str = ""
        self.sandbox_dir: str = ""
        self.logger: SessionLogger | None = None

    def __enter__(self):
        # Create a temp directory for this session
        # Layout: <session_root>/workspace is the sandbox the tools can touch.
        # The log sits next to it, so write_file/read_file cannot reach it.
        self.session_root = tempfile.mkdtemp(prefix=f"sandbox_{self.session_id}_")
        self.sandbox_dir = os.path.join(self.session_root, "workspace")
        os.mkdir(self.sandbox_dir)

        log_path = Path(self.session_root) / LOG_NAME
        self.logger = SessionLogger(log_path=log_path)

        print(f"[session] started  id={self.session_id}")
        print(f"[session] sandbox  {self.sandbox_dir}")
        print(f"[session] toolset  {self.config.name}: {self.config.allowed_tools}")
        print()

        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.keep_sandbox:
            print(f"\n[session] kept at {self.session_root}")
        else:
            shutil.rmtree(self.session_root, ignore_errors=True)
            print(f"\n[session] sandbox cleaned up")

        print(f"[session] ended    id={self.session_id}")

        # Don't suppress exceptions
        return False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
