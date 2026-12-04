# session.py
# Manages the lifecycle of a single agent session:
#   - Creates an isolated temp directory for the session
#   - Provides a logger that records every tool call and result
#   - Cleans up the sandbox directory on exit (unless keep=True)

import json
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class SessionLogger:
    """
    Records every event in a session to a JSON log file.
    The log lives inside the sandbox directory itself.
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
            json.dump(self._entries, f, indent=2)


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
        self.sandbox_dir: str = ""
        self.logger: SessionLogger | None = None

    def __enter__(self):
        # Create a temp directory for this session
        tmp = tempfile.mkdtemp(prefix=f"sandbox_{self.session_id}_")
        self.sandbox_dir = tmp

        # Set up the logger — log file lives inside the sandbox
        log_path = Path(tmp) / "session_log.json"
        self.logger = SessionLogger(log_path=log_path)

        print(f"[session] started  id={self.session_id}")
        print(f"[session] sandbox  {self.sandbox_dir}")
        print(f"[session] toolset  {self.config.name}: {self.config.allowed_tools}")
        print()

        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.keep_sandbox:
            print(f"\n[session] sandbox kept at {self.sandbox_dir}")
        else:
            shutil.rmtree(self.sandbox_dir, ignore_errors=True)
            print(f"\n[session] sandbox cleaned up")

        print(f"[session] ended    id={self.session_id}")

        # Don't suppress exceptions
        return False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
