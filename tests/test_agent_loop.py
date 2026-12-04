import pytest

import agent
import tools
from agent import run_agent
from config import FINANCE_ANALYST, READ_ONLY, RESEARCH_WRITER, SessionLimits, ToolsetConfig
from fakes import FakeClient, FakeSession, response, text, tool_use


@pytest.fixture
def session(tmp_path):
    return FakeSession(tmp_path)


@pytest.fixture
def spy_run_python(monkeypatch):
    """Replace run_python in the registry so we can tell whether it ever ran."""
    calls = []

    def fake(code, sandbox_dir):
        calls.append(code)
        return "ran"

    monkeypatch.setitem(tools.TOOL_REGISTRY["run_python"], "fn", fake)
    return calls


def _tool_results(client, call_index):
    """tool_result blocks sent to the model in request number call_index."""
    return client.calls[call_index]["messages"][-1]["content"]


def test_end_turn_returns_final_answer(session):
    client = FakeClient([response("end_turn", text("all done"))])
    assert run_agent("hi", READ_ONLY, session, client=client) == "all done"
    assert len(client.calls) == 1


def test_tool_use_then_end_turn(session):
    client = FakeClient([
        response("tool_use", tool_use("write_file", {"path": "out.txt", "content": "abc"})),
        response("end_turn", text("wrote it")),
    ])
    answer = run_agent("write", RESEARCH_WRITER, session, client=client)
    assert answer == "wrote it"
    result = _tool_results(client, 1)[0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1"
    assert result["content"].startswith("Success")
    assert "is_error" not in result
    with open(f"{session.sandbox_dir}/out.txt") as f:
        assert f.read() == "abc"


def test_iteration_limit_hit(session):
    loop_forever = [
        response("tool_use", tool_use("read_file", {"path": "nope.txt"}, id=f"t{i}"))
        for i in range(3)
    ]
    client = FakeClient(loop_forever)
    answer = run_agent("loop", READ_ONLY, session, limits=SessionLimits(max_iterations=3), client=client)
    assert "iteration limit (3)" in answer
    assert len(client.calls) == 3
    assert session.events("summary")[0]["stopped_early"] is True


def test_disallowed_tool_never_shown_to_model(session):
    client = FakeClient([response("end_turn", text("ok"))])
    run_agent("hi", READ_ONLY, session, client=client)
    shown = [t["name"] for t in client.calls[0]["tools"]]
    assert shown == ["read_file"]
    assert "run_python" not in shown


def test_finance_toolset_exposes_only_its_tools(session):
    client = FakeClient([response("end_turn", text("ok"))])
    run_agent("hi", FINANCE_ANALYST, session, client=client)
    shown = {t["name"] for t in client.calls[0]["tools"]}
    assert shown == {"get_stock_data", "write_file"}


def test_disallowed_tool_rejected_if_called_anyway(session, spy_run_python):
    client = FakeClient([
        response("tool_use", tool_use("run_python", {"code": "print(1)"})),
        response("end_turn", text("ok")),
    ])
    run_agent("hi", READ_ONLY, session, client=client)
    result = _tool_results(client, 1)[0]
    assert result["is_error"] is True
    assert "not allowed" in result["content"]
    assert spy_run_python == []


def test_unknown_tool_name_rejected(session):
    client = FakeClient([
        response("tool_use", tool_use("rm_rf", {"path": "/"})),
        response("end_turn", text("ok")),
    ])
    run_agent("hi", READ_ONLY, session, client=client)
    result = _tool_results(client, 1)[0]
    assert result["is_error"] is True
    assert "not allowed" in result["content"]


def test_unknown_tool_in_toolset_config_is_ignored_and_not_dispatched(session):
    cfg = ToolsetConfig(name="typo", allowed_tools=["read_file", "does_not_exist"])
    client = FakeClient([
        response("tool_use", tool_use("does_not_exist", {})),
        response("end_turn", text("ok")),
    ])
    run_agent("hi", cfg, session, client=client)
    assert [t["name"] for t in client.calls[0]["tools"]] == ["read_file"]
    assert "Unknown tool" in _tool_results(client, 1)[0]["content"]


def test_bad_tool_arguments_return_error_not_crash(session):
    client = FakeClient([
        response("tool_use", tool_use("read_file", {"wrong_arg": "x"})),
        response("end_turn", text("ok")),
    ])
    run_agent("hi", READ_ONLY, session, client=client)
    assert _tool_results(client, 1)[0]["is_error"] is True


def test_tool_call_budget(session):
    client = FakeClient([
        response("tool_use", tool_use("read_file", {"path": "a"}, id="a"), tool_use("read_file", {"path": "b"}, id="b")),
    ])
    answer = run_agent("hi", READ_ONLY, session, limits=SessionLimits(max_tool_calls=1), client=client)
    assert "budget" in answer
    # Both tool_use blocks still got a result logged; the second one is the budget error.
    logged = session.events("tool_result")
    assert len(logged) == 2 and "budget" in logged[1]["result"]


def test_tool_output_truncated_to_limit(session):
    with open(f"{session.sandbox_dir}/big.txt", "w") as f:
        f.write("x" * 5000)
    client = FakeClient([
        response("tool_use", tool_use("read_file", {"path": "big.txt"})),
        response("end_turn", text("ok")),
    ])
    run_agent("hi", READ_ONLY, session, limits=SessionLimits(max_output_chars=100), client=client)
    content = _tool_results(client, 1)[0]["content"]
    assert content.startswith("x" * 100) and "truncated 4900 chars" in content


def test_unexpected_stop_reason_stops_loop(session):
    client = FakeClient([response("refusal")])
    answer = run_agent("hi", READ_ONLY, session, client=client)
    assert "refusal" in answer


def test_usage_tracked_and_summarized(session):
    client = FakeClient([
        response("tool_use", tool_use("read_file", {"path": "x"}), input_tokens=100, output_tokens=20),
        response("end_turn", text("ok"), input_tokens=150, output_tokens=30),
    ])
    run_agent("hi", READ_ONLY, session, client=client)
    summary = session.events("summary")[0]
    assert summary["input_tokens"] == 250
    assert summary["output_tokens"] == 50
    assert summary["iterations"] == 2 and summary["tool_calls"] == 1
    assert len(session.events("usage")) == 2


# --- approval gate ---

FULL = ToolsetConfig(name="t", allowed_tools=["run_python"])


def test_denied_run_python_is_not_executed(session, spy_run_python):
    client = FakeClient([
        response("tool_use", tool_use("run_python", {"code": "import os"})),
        response("end_turn", text("ok")),
    ])
    asked = []
    run_agent("hi", FULL, session, client=client, approver=lambda n, i: asked.append(i) or False)
    assert asked == [{"code": "import os"}]
    assert spy_run_python == []
    result = _tool_results(client, 1)[0]
    assert result["content"].startswith("DENIED") and result["is_error"] is True
    assert session.events("approval")[0]["approved"] is False


def test_approved_run_python_is_executed(session, spy_run_python):
    client = FakeClient([
        response("tool_use", tool_use("run_python", {"code": "print(2)"})),
        response("end_turn", text("ok")),
    ])
    run_agent("hi", FULL, session, client=client, approver=lambda n, i: True)
    assert spy_run_python == ["print(2)"]


def test_approver_not_asked_for_file_tools(session):
    client = FakeClient([
        response("tool_use", tool_use("read_file", {"path": "x"})),
        response("end_turn", text("ok")),
    ])
    asked = []
    run_agent("hi", READ_ONLY, session, client=client, approver=lambda n, i: asked.append(n) or False)
    assert asked == []


# --- model selection ---

def test_default_model(monkeypatch):
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    assert agent.get_model() == "claude-sonnet-5-5"


def test_model_env_override(monkeypatch, session):
    monkeypatch.setenv("AGENT_MODEL", "claude-opus-5-5")
    client = FakeClient([response("end_turn", text("ok"))])
    run_agent("hi", READ_ONLY, session, client=client)
    assert client.calls[0]["model"] == "claude-opus-5-5"
