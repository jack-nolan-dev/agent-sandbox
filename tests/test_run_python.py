import sys

import pytest

import tools
from tools import run_python


@pytest.fixture
def sandbox(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir()
    return str(d)


def test_basic_output(sandbox):
    assert run_python("print(6 * 7)", sandbox).strip() == "42"


def test_timeout(sandbox, monkeypatch):
    monkeypatch.setattr(tools, "RUN_PYTHON_TIMEOUT_S", 1)
    result = run_python("import time\ntime.sleep(30)", sandbox)
    assert "timed out" in result


def test_env_vars_not_visible(sandbox, monkeypatch):
    monkeypatch.setenv("FAKE_SECRET", "not-a-real-secret-123")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic-key-for-test")
    monkeypatch.setenv("TAVILY_API_KEY", "fake-tavily-key-for-test")
    out = run_python("import os\nprint(sorted(os.environ))\nprint(list(os.environ.values()))", sandbox)
    assert "FAKE_SECRET" not in out and "not-a-real-secret-123" not in out
    assert "ANTHROPIC_API_KEY" not in out and "fake-anthropic-key-for-test" not in out
    assert "TAVILY_API_KEY" not in out


def test_cwd_is_sandbox(sandbox):
    import os
    out = run_python("import os\nprint(os.getcwd())", sandbox).strip()
    assert os.path.realpath(out) == os.path.realpath(sandbox)


def test_isolated_mode(sandbox):
    out = run_python("import sys\nprint(sys.flags.isolated)", sandbox).strip()
    assert out == "1"


def test_output_truncated(sandbox, monkeypatch):
    monkeypatch.setattr(tools, "RUN_PYTHON_MAX_OUTPUT_CHARS", 50)
    out = run_python("print('a' * 1000)", sandbox)
    assert out.startswith("a" * 50) and "truncated" in out


def test_cpu_limit_kills_busy_loop(sandbox, monkeypatch):
    monkeypatch.setattr(tools, "RUN_PYTHON_CPU_S", 1)
    monkeypatch.setattr(tools, "RUN_PYTHON_TIMEOUT_S", 20)
    out = run_python("while True:\n    pass", sandbox)
    assert "killed by signal" in out
    assert "timed out" not in out


def test_file_size_limit(sandbox, monkeypatch):
    monkeypatch.setattr(tools, "RUN_PYTHON_MAX_FILE_BYTES", 1024 * 1024)
    code = (
        "import signal\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "try:\n"
        "    open('big.bin', 'wb').write(b'0' * (5 * 1024 * 1024))\n"
        "    print('WROTE')\n"
        "except OSError as e:\n"
        "    print('BLOCKED', e.errno)\n"
    )
    out = run_python(code, sandbox)
    assert "BLOCKED" in out and "WROTE" not in out


def test_open_files_limit(sandbox, monkeypatch):
    monkeypatch.setattr(tools, "RUN_PYTHON_MAX_OPEN_FILES", 32)
    code = (
        "fs = []\n"
        "try:\n"
        "    for i in range(200):\n"
        "        fs.append(open(f'f{i}.txt', 'w'))\n"
        "    print('OPENED', len(fs))\n"
        "except OSError:\n"
        "    print('BLOCKED at', len(fs))\n"
    )
    out = run_python(code, sandbox)
    assert "BLOCKED" in out


@pytest.mark.skipif(sys.platform == "darwin", reason="RLIMIT_AS is not enforced on macOS")
def test_memory_limit_linux(sandbox):
    code = (
        "try:\n"
        "    x = bytearray(2 * 1024 * 1024 * 1024)\n"
        "    print('ALLOCATED')\n"
        "except MemoryError:\n"
        "    print('BLOCKED')\n"
    )
    assert "BLOCKED" in run_python(code, sandbox)
