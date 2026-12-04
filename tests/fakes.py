# Minimal stand-ins for the Anthropic client and a Session, so the agent loop
# can be tested without network access or API keys.

from pathlib import Path
from types import SimpleNamespace

from session import SessionLogger


def text(t):
    return SimpleNamespace(type="text", text=t)


def tool_use(name, inputs, id="toolu_1"):
    return SimpleNamespace(type="tool_use", name=name, input=inputs, id=id)


def response(stop_reason, *blocks, input_tokens=10, output_tokens=5):
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=list(blocks),
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
    )


class FakeClient:
    """Returns scripted responses in order and records every request."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        # Snapshot the message list, since the loop keeps appending to it.
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        if not self._responses:
            raise AssertionError("FakeClient ran out of scripted responses")
        return self._responses.pop(0)


class FakeSession:
    def __init__(self, root: Path):
        self.sandbox_dir = str(root / "workspace")
        Path(self.sandbox_dir).mkdir()
        self.log_path = root / "session_log.json"
        self.logger = SessionLogger(log_path=self.log_path)

    def events(self, kind=None):
        import json
        entries = json.loads(self.log_path.read_text())
        return [e for e in entries if kind is None or e["event"] == kind]
