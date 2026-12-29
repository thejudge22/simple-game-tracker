from __future__ import annotations

from app.config import load_dotenv_if_present, parse_dotenv


def test_dotenv_loader_parsing_precedence_and_skip_flag(tmp_path, monkeypatch):
    raw = """
    # Comment line
    export IGDB_CLIENT_ID="abc#123=xyz" # trailing comment
    IGDB_CLIENT_SECRET='secret with spaces'
    PORT=9001 # inline comment
    EMPTY_VAL=
    """
    assert parse_dotenv(raw) == {
        "IGDB_CLIENT_ID": "abc#123=xyz",
        "IGDB_CLIENT_SECRET": "secret with spaces",
        "PORT": "9001",
        "EMPTY_VAL": "",
    }

    env_file = tmp_path / ".env"
    env_file.write_text(raw, encoding="utf-8")

    monkeypatch.setenv("PORT", "7777")
    monkeypatch.delenv("IGDB_CLIENT_ID", raising=False)
    monkeypatch.delenv("GAME_TRACKER_SKIP_DOTENV", raising=False)

    loaded = load_dotenv_if_present(env_file)
    assert loaded["IGDB_CLIENT_ID"] == "abc#123=xyz"
    assert loaded["PORT"] == "7777"

    monkeypatch.setenv("GAME_TRACKER_SKIP_DOTENV", "1")
    assert load_dotenv_if_present() == {}
