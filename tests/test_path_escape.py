# Path confinement tests for read_file and write_file.
# These only use the public tool functions, so they run unchanged against
# the original startswith() implementation and the commonpath() fix.

import os

import pytest

from tools import read_file, write_file


@pytest.fixture
def layout(tmp_path):
    """
    tmp_path/
      sandbox/            <- the agent's sandbox
      sandbox_evil/       <- sibling whose name starts with the sandbox name
        secret.txt
      outside.txt
    """
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    evil = tmp_path / "sandbox_evil"
    evil.mkdir()
    (evil / "secret.txt").write_text("sibling secret")
    (tmp_path / "outside.txt").write_text("outside secret")
    return {"root": tmp_path, "sandbox": str(sandbox), "evil": evil}


def _rejected(result: str) -> bool:
    return result.startswith("ERROR")


# --- normal use still works ---

def test_write_then_read_inside_sandbox(layout):
    assert write_file("output/summary.txt", "hello", layout["sandbox"]).startswith("Success")
    assert read_file("output/summary.txt", layout["sandbox"]) == "hello"


# --- ../ escape ---

def test_write_dotdot_escape_rejected(layout):
    result = write_file("../escaped.txt", "x", layout["sandbox"])
    assert _rejected(result)
    assert not (layout["root"] / "escaped.txt").exists()


def test_read_dotdot_escape_rejected(layout):
    assert _rejected(read_file("../outside.txt", layout["sandbox"]))


# --- absolute paths ---

def test_read_absolute_outside_rejected(layout):
    assert _rejected(read_file(str(layout["root"] / "outside.txt"), layout["sandbox"]))


def test_write_absolute_path_rejected_even_inside_sandbox(layout):
    target = os.path.join(layout["sandbox"], "abs.txt")
    assert _rejected(write_file(target, "x", layout["sandbox"]))
    assert not os.path.exists(target)


# --- symlinks ---

def test_read_through_symlink_to_outside_rejected(layout):
    os.symlink(layout["root"] / "outside.txt", os.path.join(layout["sandbox"], "link.txt"))
    assert _rejected(read_file("link.txt", layout["sandbox"]))


def test_write_through_symlinked_dir_to_outside_rejected(layout):
    outside_dir = layout["root"] / "elsewhere"
    outside_dir.mkdir()
    os.symlink(outside_dir, os.path.join(layout["sandbox"], "linkdir"))
    assert _rejected(write_file("linkdir/pwned.txt", "x", layout["sandbox"]))
    assert not (outside_dir / "pwned.txt").exists()


def test_symlink_to_sibling_prefix_dir_rejected(layout):
    os.symlink(layout["evil"], os.path.join(layout["sandbox"], "innocent"))
    assert _rejected(read_file("innocent/secret.txt", layout["sandbox"]))


# --- the sibling prefix trick: "<sandbox>_evil" starts with "<sandbox>" ---

def test_read_sibling_prefix_dir_rejected(layout):
    assert _rejected(read_file("../sandbox_evil/secret.txt", layout["sandbox"]))


def test_write_sibling_prefix_dir_rejected(layout):
    result = write_file("../sandbox_evil/pwned.txt", "x", layout["sandbox"])
    assert _rejected(result)
    assert not (layout["evil"] / "pwned.txt").exists()
