"""
Stop secrets and personal data from reaching GitHub.

Two modes:
- `python scripts/check_secrets.py`: scan every file git tracks (the test suite runs this, so CI does too);
- `python scripts/check_secrets.py --pre-push`: run by the git pre-push hook (.githooks/pre-push). It checks only
  the commits about to be uploaded (their added lines, file names, author emails and messages), then runs gitleaks
  on them if it is installed. Any finding blocks the push.

Findings show where, never the secret itself.
"""

import re
import shutil
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZERO = "0" * 40

# Text that must never be committed. Each match is reported by name only.
PATTERNS = {
    "Anthropic API key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "ntfy topic (works like a password)": re.compile(r"ntfy\.sh/gapa-[0-9a-f]{8,}"),
    "GitHub token": re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "Tailscale auth key": re.compile(r"tskey-[a-z]+-[A-Za-z0-9\-]{10,}"),
    "AWS / R2-style access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "hard-coded secret value": re.compile(
        r"(?i)(api[_-]?key|token|secret|passw(or)?d)\w*\s*[:=]\s*[\"'][A-Za-z0-9_\-+/=]{24,}[\"']"
    ),
    "personal email address": re.compile(
        r"[A-Za-z0-9._%+\-]+@(gmail|googlemail|yahoo|hotmail|outlook|live|icloud|me|proton|protonmail|pm)\.[a-z.]{2,}",
        re.I,
    ),
}

# Files that must never be committed, whatever they contain.
FORBIDDEN = [
    "data/*",
    "demo-data/*",
    "*.db",
    "*.db-*",
    "*.sqlite",
    "*.sqlite3",
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "id_rsa*",
    "id_ed25519*",
    "*github_deploy*",
    "*/settings.json",
    "settings.json",
    "gapa.env",
    "*/gapa.env",
    "anthropic_api_key",
    "usage_push_token",
    "ntfy_url",
    "ntfy_token",
]
ALLOWED = [".env.example", "*/gapa.env.example", "*.example"]

# Commits must use the GitHub "noreply" address, so the personal email stays private.
EMAIL_OK = re.compile(r"(@users\.noreply\.github\.com|^noreply@github\.com)$")


def forbidden_path(path: str) -> bool:
    """
    Whether a file must never be committed (personal data, databases, keys, secret files).

    :param path: Repo-relative path
    :return: True if forbidden
    """
    name = path.rsplit("/", 1)[-1]
    if any(fnmatch(path, p) or fnmatch(name, p) for p in ALLOWED):
        return False
    return any(fnmatch(path, p) or fnmatch(name, p) for p in FORBIDDEN)


def scan_text(text: str) -> list[str]:
    """
    Names of the secret patterns found in some text.

    :param text: Text to scan
    :return: Pattern names (empty if clean)
    """
    return [name for name, rx in PATTERNS.items() if rx.search(text)]


def git(*args: str) -> str:
    """
    Run git in the repo and return its output.

    :param args: git arguments
    :return: stdout
    """
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def check_tree() -> list[str]:
    """
    Scan every tracked file as it is now.

    :return: Findings, e.g. 'src/x.py:12: Anthropic API key'
    """
    findings = []
    for path in git("ls-files", "-z").split("\0"):
        if not path:
            continue
        if forbidden_path(path):
            findings.append(f"{path}: this file must never be committed")
            continue
        try:
            lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue  # binary (images, fonts) or deleted but not yet staged
        for n, line in enumerate(lines, 1):
            findings += [f"{path}:{n}: {name}" for name in scan_text(line)]
    return findings


def check_commit(sha: str) -> list[str]:
    """
    Scan one commit: author/committer emails, message, file names and every added line.

    :param sha: Commit id
    :return: Findings
    """
    short = sha[:7]
    findings = []
    author, committer = git("show", "-s", "--format=%ae%n%ce", sha).split()
    for who, email in (("author", author), ("committer", committer)):
        if not EMAIL_OK.search(email):
            findings.append(f"{short}: {who} email is not your GitHub noreply address")
    findings += [f"{short}: commit message: {name}" for name in scan_text(git("show", "-s", "--format=%B", sha))]
    for path in git("show", "--format=", "--name-only", "--diff-filter=AMR", sha).splitlines():
        if path and forbidden_path(path):
            findings.append(f"{short}: {path}: this file must never be committed")
    path = "?"
    for line in git("show", "--format=", "--unified=0", "--no-color", "--no-ext-diff", sha).splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else line[4:]
        elif line.startswith("+"):
            findings += [f"{short}: {path}: {name}" for name in scan_text(line[1:])]
    return findings


def commits_to_push(lines: list[str]) -> list[str]:
    """
    Commits a push would upload, from the lines git gives the pre-push hook.

    :param lines: '<local ref> <local sha> <remote ref> <remote sha>' lines
    :return: Commit ids that the remote does not have yet
    """
    shas = []
    for line in lines:
        parts = line.split()
        if len(parts) != 4 or parts[1] == ZERO:  # deleting a remote branch uploads nothing
            continue
        local, remote = parts[1], parts[3]
        rng = [local, "--not", "--remotes"] if remote == ZERO else [f"{remote}..{local}"]
        shas += [s for s in git("rev-list", *rng).split() if s not in shas]
    return shas


def gitleaks(shas: list[str]) -> list[str]:
    """
    Run gitleaks on the commits, if it is installed (CI runs it on every push anyway).

    :param shas: Commit ids
    :return: Findings ('gitleaks found ...' or nothing)
    """
    exe = shutil.which("gitleaks")
    if not exe or not shas:
        return []
    found = []
    for sha in shas:
        r = subprocess.run(
            [exe, "git", "--no-banner", "--redact", "--log-opts", f"-1 {sha}", "."], cwd=ROOT, capture_output=True, text=True
        )
        if r.returncode != 0:
            found.append(f"{sha[:7]}: gitleaks found a possible secret (run: gitleaks git --log-opts='-1 {sha}' -v)")
    return found


def main() -> int:
    """
    Run the chosen check and print the findings.

    :return: Exit code: 0 clean, 1 findings
    """
    if "--pre-push" in sys.argv:
        shas = commits_to_push(sys.stdin.read().splitlines())
        findings = [f for sha in shas for f in check_commit(sha)] + gitleaks(shas)
        scope = f"{len(shas)} commit(s) to push"
    else:
        findings = check_tree()
        scope = "tracked files"
    if findings:
        print(f"Secret check FAILED for {scope}:", file=sys.stderr)
        for f in findings:
            print(f"  - {f}", file=sys.stderr)
        print("Nothing was pushed. Remove the secret from the commit (ask Claude for help), then push again.", file=sys.stderr)
        return 1
    print(f"Secret check passed ({scope}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
