import builtins

import run


def test_approve_flag_parsed():
    assert run.parse_args(["--approve"]).approve is True
    assert run.parse_args([]).approve is False


def test_ask_approval_yes(monkeypatch, capsys):
    monkeypatch.setattr(builtins, "input", lambda prompt: "y")
    assert run.ask_approval("run_python", {"code": "print(1)"}) is True
    assert "print(1)" in capsys.readouterr().out


def test_ask_approval_defaults_to_no(monkeypatch):
    for answer in ["", "n", "no", "maybe"]:
        monkeypatch.setattr(builtins, "input", lambda prompt, a=answer: a)
        assert run.ask_approval("run_python", {"code": "x"}) is False


def test_ask_approval_eof_is_no(monkeypatch):
    def eof(prompt):
        raise EOFError
    monkeypatch.setattr(builtins, "input", eof)
    assert run.ask_approval("run_python", {"code": "x"}) is False
