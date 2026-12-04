import os

import pytest

from tools import SandboxPathError, resolve_in_sandbox


def test_returns_real_path_inside(tmp_path):
    assert resolve_in_sandbox("a/b.txt", str(tmp_path)) == os.path.join(os.path.realpath(tmp_path), "a", "b.txt")


@pytest.mark.parametrize("bad", ["", "   ", "/etc/passwd", "~/.zshrc", "a\x00b", "..", "../x", "a/../../x"])
def test_rejects(tmp_path, bad):
    with pytest.raises(SandboxPathError):
        resolve_in_sandbox(bad, str(tmp_path))


def test_non_string_rejected(tmp_path):
    with pytest.raises(SandboxPathError):
        resolve_in_sandbox(None, str(tmp_path))


def test_symlink_inside_sandbox_allowed(tmp_path):
    (tmp_path / "real.txt").write_text("ok")
    os.symlink(tmp_path / "real.txt", tmp_path / "alias.txt")
    assert resolve_in_sandbox("alias.txt", str(tmp_path)).endswith("real.txt")
