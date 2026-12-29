"""Minimal stdlib .env parser and environment loader."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _strip_inline_comment(value: str) -> str:
    """Strip an unquoted inline comment preceded by whitespace."""
    for idx, ch in enumerate(value):
        if ch == "#" and idx > 0 and value[idx - 1].isspace():
            return value[:idx].rstrip()
    return value.rstrip()


def parse_dotenv(text: str) -> dict[str, str]:
    """Parse KEY=VALUE pairs from a .env file body using only the stdlib."""
    parsed: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and "=" in line:
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue

        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue

        val = raw_val.lstrip()
        if not val:
            parsed[key] = ""
            continue

        quote = val[0]
        if quote in {'"', "'"}:
            end_idx = -1
            i = 1
            while i < len(val):
                if quote == '"' and val[i] == "\\" and i + 1 < len(val):
                    i += 2
                    continue
                if val[i] == quote:
                    end_idx = i
                    break
                i += 1
            if end_idx != -1:
                inner = val[1:end_idx]
                if quote == '"':
                    inner = inner.replace('\\"', '"').replace("\\\\", "\\")
                parsed[key] = inner
                continue

        parsed[key] = _strip_inline_comment(val)
    return parsed


def load_dotenv_if_present(
    dotenv_path: Path | str | None = None,
    *,
    override: bool = False,
) -> dict[str, str]:
    """Load variables from .env into os.environ (existing env vars win unless override=True)."""
    if dotenv_path is None and os.environ.get("GAME_TRACKER_SKIP_DOTENV") == "1":
        return {}

    target = Path(dotenv_path) if dotenv_path is not None else PROJECT_ROOT / ".env"
    if not target.is_file():
        return {}

    values = parse_dotenv(target.read_text(encoding="utf-8"))
    for key, val in values.items():
        if override:
            os.environ[key] = val
        else:
            os.environ.setdefault(key, val)
    return {key: os.environ.get(key, val) for key, val in values.items()}
