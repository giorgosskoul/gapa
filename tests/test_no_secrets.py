"""The secret scanner itself, and the whole repo passing it (so CI checks every push too)."""

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_secrets", ROOT / "scripts" / "check_secrets.py")
check_secrets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_secrets)

# Fakes are glued together at runtime so this file never contains anything that looks like a real secret.
FAKES = {
    "Anthropic API key": "key = " + "sk-" + "ant-api03-" + "A" * 40,
    "private key": "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
    "ntfy topic (works like a password)": "https://ntfy" + ".sh/gapa-" + "0f" * 16,
    "GitHub token": "ghp" + "_" + "a" * 36,
    "Tailscale auth key": "tskey" + "-auth-" + "k" * 20,
    "hard-coded secret value": 'PUSH_TOKEN = "' + "Ab1" * 10 + '"',
    "personal email address": "someone" + "@" + "gmail.com",
}


@pytest.mark.parametrize("name", FAKES)
def test_each_kind_of_secret_is_caught(name):
    assert name in check_secrets.scan_text(FAKES[name])


def test_ordinary_code_is_not_flagged():
    for line in (
        'if not key.startswith("sk-ant-"):',
        "TOKEN = 't' * 64",
        'echo "https://ntfy.sh/gapa-$(openssl rand -hex 16)"',
        "Co-Authored-By: Claude <noreply@anthropic.com>",
        "git clone git@github.com:owner/gapa.git",
    ):
        assert check_secrets.scan_text(line) == [], line


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        ("data/gapa.db", True),
        ("data/settings.json", True),
        ("demo-data/gapa.db", True),
        ("backup.sqlite3", True),
        (".env", True),
        ("deploy/gapa.env", True),
        ("deploy/gapa.env.example", False),
        ("anthropic_api_key", True),
        ("keys/id_ed25519", True),
        ("src/gapa/settings.py", False),
        ("README.md", False),
    ],
)
def test_forbidden_files(path, bad):
    assert check_secrets.forbidden_path(path) is bad


def test_the_repo_has_no_secrets():
    assert check_secrets.check_tree() == []


def test_pre_push_hook_runs_the_scanner():
    hook = ROOT / ".githooks" / "pre-push"
    assert os.access(hook, os.X_OK)
    assert "check_secrets.py --pre-push" in hook.read_text()


def test_pre_push_blocks_a_bad_commit(tmp_path, monkeypatch):
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("config", "user.email", "1+me@users.noreply.github.com")
    git("config", "user.name", "me")
    (repo / "ok.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-qm", "clean")
    clean = git("rev-parse", "HEAD")
    (repo / "bad.py").write_text(FAKES["Anthropic API key"] + "\n")
    git("add", ".")
    git("-c", "user.email=" + "me" + "@" + "gmail.com", "commit", "-qm", "oops")
    bad = git("rev-parse", "HEAD")

    monkeypatch.setattr(check_secrets, "ROOT", repo)
    shas = check_secrets.commits_to_push([f"refs/heads/x {bad} refs/heads/x {clean}"])
    assert shas == [bad]
    findings = check_secrets.check_commit(bad)
    assert any("Anthropic API key" in f for f in findings)
    assert any("not your GitHub noreply" in f for f in findings)
    assert check_secrets.check_commit(clean) == []
    assert not any("sk-" in f for f in findings)  # findings never echo the secret
