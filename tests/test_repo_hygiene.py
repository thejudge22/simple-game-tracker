from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PATTERNS = [
    re.compile(r"/" + r"Users/[A-Za-z0-9._-]+"),
    re.compile(r"OP_SERVICE_ACCOUNT" + r"_TOKEN"),
    re.compile(r"\bop:" + r"//[^\s\"']+"),
    re.compile(r"find-generic-" + r"password"),
    re.compile(r"docs\.google\.com/" + r"(?:spreadsheets|document)/d/"),
    re.compile(r"drive\.google\.com/" + r"file/d/"),
]

SKIP_DIRS = {".git", ".venv", "data", "__pycache__", ".pytest_cache", ".superpowers"}
SKIP_FILES = {".env", "start.local.sh", ".DS_Store"}


def test_repo_hygiene_gitignore_and_no_personal_leaks():
    gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    for required_rule in ("data/*", "!data/.gitkeep", ".env", "!.env.example", "start.local.sh"):
        assert required_rule in gitignore, f"Missing .gitignore rule: {required_rule}"

    assert (PROJECT_ROOT / "data" / ".gitkeep").is_file()
    assert not (PROJECT_ROOT / "seed_data.json").exists()
    assert not (PROJECT_ROOT / "HANDOFF.md").exists()

    offenders: list[str] = []
    for path in PROJECT_ROOT.rglob("*"):
        rel = path.relative_to(PROJECT_ROOT)
        if any(part in SKIP_DIRS for part in rel.parts) or rel.name in SKIP_FILES:
            continue
        if not path.is_file() or rel == Path("tests/test_repo_hygiene.py"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pat in FORBIDDEN_PATTERNS:
            if pat.search(text):
                offenders.append(f"{rel}: matched {pat.pattern}")

    assert offenders == [], "Personal/secret identifiers found in public files:\n" + "\n".join(offenders)
