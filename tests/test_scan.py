"""Tests for configurable IGDB release scans, scheduler, backup round-trip, and CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import covers
from app.db import get_conn
from app.main import app
from app.models import ScanFilters, ScanWindow
from app.seed import seed_database

SEED_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "seed_fixture.json"


@pytest.fixture()
def scan_client(tmp_path, monkeypatch):
    db_file = tmp_path / "scan_test.db"
    covers_dir = tmp_path / "covers"
    monkeypatch.setenv("GAME_TRACKER_DB", str(db_file))
    monkeypatch.setenv("GAME_TRACKER_COVERS_DIR", str(covers_dir))
    monkeypatch.setenv("GAME_TRACKER_AUTO_FETCH_COVERS", "0")
    monkeypatch.setenv("GAME_TRACKER_SKIP_DOTENV", "1")
    monkeypatch.setenv("GAME_TRACKER_DISABLE_SCHEDULED_SCANS", "1")
    monkeypatch.delenv("IGDB_CLIENT_ID", raising=False)
    monkeypatch.delenv("IGDB_CLIENT_SECRET", raising=False)
    seed_database(db_path=db_file, seed_path=SEED_FIXTURE_PATH)
    with TestClient(app) as c:
        yield c, db_file


def _ts(year: int, month: int, day: int) -> int:
    return int(datetime(year, month, day, 12, 0, 0, tzinfo=timezone.utc).timestamp())


class FakeIGDB:
    def __init__(self, endpoint_map=None):
        self.endpoint_map = endpoint_map or {}
        self.calls: list[tuple[str, str]] = []

    def is_configured(self) -> bool:
        return True

    def query_endpoint(self, endpoint: str, body_str: str):
        self.calls.append((endpoint, body_str))
        handler = self.endpoint_map.get(endpoint)
        if callable(handler):
            return handler(body_str)
        return list(handler or [])


def test_matches_enforces_single_release_date_platform_window_region_and_all_filters():
    from app.scan import matches

    today = date(2026, 12, 29)
    # Multi-valued release_dates false-positive trap:
    # PC release outside window, PS5 release inside window -> Switch/PC scans MUST exclude it!
    game = {
        "id": 100,
        "name": "Cross-Platform Trap",
        "game_type": 0,
        "hypes": 12,
        "genres": [{"id": 12, "name": "RPG"}],
        "themes": [{"id": 1, "name": "Action"}],
        "game_modes": [1, 2],
        "platforms": [{"id": 6, "name": "PC"}, {"id": 167, "name": "PS5"}],
        "release_dates": [
            {"platform": 6, "date": _ts(2024, 1, 1), "date_format": 0, "release_region": 8},
            {"platform": 167, "date": _ts(2027, 2, 10), "date_format": 0, "release_region": 2},
        ],
    }

    assert matches(game, ScanFilters(platform_ids=[130], window=ScanWindow(past_days=0, future_days=90)), today).matched is False
    assert matches(game, ScanFilters(platform_ids=[6], window=ScanWindow(past_days=0, future_days=90)), today).matched is False

    ps5_match = matches(game, ScanFilters(platform_ids=[167], window=ScanWindow(past_days=0, future_days=90)), today)
    assert ps5_match.matched is True
    assert ps5_match.qualifying_release["platform"] == 167

    # Region filtering
    assert matches(game, ScanFilters(platform_ids=[167], release_region_ids=[1]), today).matched is False
    assert matches(game, ScanFilters(platform_ids=[167], release_region_ids=[2]), today).matched is True

    # Newly added dateless game
    dateless = {
        "id": 101,
        "name": "Fresh Announcement",
        "created_at": _ts(2026, 12, 26),
        "platforms": [{"id": 130, "name": "Nintendo Switch"}],
        "release_dates": [],
    }
    assert matches(dateless, ScanFilters(platform_ids=[130], newly_added_days=None), today).matched is False
    na_res = matches(dateless, ScanFilters(platform_ids=[130], newly_added_days=7), today)
    assert na_res.matched is True
    assert na_res.qualifying_release is None

    # Genres / Themes / Modes / Hypes / Title exclude
    assert matches(game, ScanFilters(platform_ids=[167], genre_ids_any=[12]), today).matched is True
    assert matches(game, ScanFilters(platform_ids=[167], genre_ids_any=[99]), today).matched is False
    assert matches(game, ScanFilters(platform_ids=[167], genre_ids_none=[12]), today).matched is False
    assert matches(game, ScanFilters(platform_ids=[167], theme_ids_any=[1]), today).matched is True
    assert matches(game, ScanFilters(platform_ids=[167], theme_ids_none=[1]), today).matched is False
    assert matches(game, ScanFilters(platform_ids=[167], game_mode_ids_any=[2]), today).matched is True
    assert matches(game, ScanFilters(platform_ids=[167], game_mode_ids_any=[99]), today).matched is False
    assert matches(game, ScanFilters(platform_ids=[167], min_hypes=15), today).matched is False
    assert matches(game, ScanFilters(platform_ids=[167], min_hypes=10), today).matched is True
    assert matches(game, ScanFilters(platform_ids=[167], title_exclude=["trap"]), today).matched is False


def test_mapping_date_formats_switch_collapse_and_unknown_platform():
    from app.scan import MatchResult, map_igdb_game_to_import_row

    today = date(2026, 12, 29)
    base_game = {
        "id": 500,
        "name": " Date Test ",
        "summary": "A concise adventure game.",
        "genres": [{"name": "Adventure"}],
        "platforms": [{"id": 130, "name": "Switch"}, {"id": 508, "name": "Switch 2"}],
        "websites": [{"url": "https://en.wikipedia.org/wiki/Date_Test"}],
    }

    # Exact day
    r_exact = map_igdb_game_to_import_row(
        base_game,
        MatchResult(True, {"platform": 130, "date": _ts(2027, 2, 14), "date_format": 0, "human": "Feb 14, 2027"}, {130, 508}),
        scan_name="Upcoming",
        today=today,
    )
    assert r_exact["title"] == "Date Test"
    assert r_exact["platform"] == "Switch / Switch 2"
    assert r_exact["release_date"] == "2027-02-14"
    assert r_exact["external_source"] == "igdb"
    assert r_exact["external_id"] == "500"

    # Month only
    r_month = map_igdb_game_to_import_row(
        base_game,
        MatchResult(True, {"platform": 130, "date": _ts(2027, 2, 1), "date_format": 1, "human": "Feb 2027"}, {130}),
        scan_name="Upcoming",
        today=today,
    )
    assert r_month["release_date"] == "2027"
    assert "release window: Feb 2027" in r_month["notes"]

    # Year only
    r_year = map_igdb_game_to_import_row(
        base_game,
        MatchResult(True, {"platform": 130, "date": _ts(2027, 1, 1), "date_format": 2, "human": "2027"}, {130}),
        scan_name="Upcoming",
        today=today,
    )
    assert r_year["release_date"] == "2027"

    # Quarter
    r_quarter = map_igdb_game_to_import_row(
        base_game,
        MatchResult(True, {"platform": 130, "date": _ts(2027, 4, 1), "date_format": 3, "human": "Q2 2027"}, {130}),
        scan_name="Upcoming",
        today=today,
    )
    assert r_quarter["release_date"] == "2027"
    assert "release window: Q2 2027" in r_quarter["notes"]

    # TBD
    r_tbd = map_igdb_game_to_import_row(
        base_game,
        MatchResult(True, {"platform": 130, "date_format": 7, "human": "TBD"}, {130}),
        scan_name="Upcoming",
        today=today,
    )
    assert r_tbd["release_date"] == "TBD"

    # Newly added dateless + unknown platform verbatim name
    playdate_game = {**base_game, "id": 501, "platforms": [{"id": 999, "name": "Playdate"}]}
    r_na = map_igdb_game_to_import_row(
        playdate_game,
        MatchResult(True, None, {999}),
        scan_name="Upcoming",
        today=today,
    )
    assert r_na["release_date"] is None
    assert r_na["platform"] == "Playdate"


def test_scan_crud_preview_run_dedupe_against_ignored_and_collection_deletion(scan_client, monkeypatch):
    client, db_file = scan_client

    # Unconfigured IGDB -> scans_enabled False and 409 on scan endpoints
    assert client.get("/api/stats").json()["scans_enabled"] is False
    assert client.get("/api/scan-options").status_code == 409
    assert client.post("/api/scans/preview", json={"filters": {"platform_ids": [167]}}).status_code == 409

    # Configure fake IGDB
    monkeypatch.setenv("IGDB_CLIENT_ID", "cid-scan")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "sec-scan")
    from app import scan as scan_mod
    scan_mod._clear_options_cache()

    sample_rows = [
        {
            "id": 7001,
            "name": "Brand New Sci-Fi",
            "game_type": 0,
            "platforms": [{"id": 167, "name": "PS5"}],
            "release_dates": [{"platform": 167, "date": _ts(2027, 1, 20), "date_format": 0}],
            "genres": [{"id": 12, "name": "RPG"}],
            "summary": "A bold sci-fi RPG.",
        },
        {
            "id": 7002,
            "name": "Forspoken",  # already in ignored_games
            "game_type": 0,
            "platforms": [{"id": 167, "name": "PS5"}],
            "release_dates": [{"platform": 167, "date": _ts(2027, 1, 21), "date_format": 0}],
        },
        {
            "id": 7003,
            "name": "Astro Bot",  # already in games (to_play)
            "game_type": 0,
            "platforms": [{"id": 167, "name": "PS5"}],
            "release_dates": [{"platform": 167, "date": _ts(2027, 1, 22), "date_format": 0}],
        },
    ]
    fake = FakeIGDB({
        "games": sample_rows,
        "platforms": [{"id": 167, "name": "PlayStation 5", "abbreviation": "PS5"}],
        "game_types": [{"id": 0, "type": "Main Game"}],
        "genres": [{"id": 12, "name": "Role-playing (RPG)"}],
        "themes": [{"id": 1, "name": "Action"}],
        "game_modes": [{"id": 1, "name": "Single player"}],
        "release_date_regions": [{"id": 2, "region": "north_america"}],
    })
    monkeypatch.setattr(covers, "igdb_client", fake)

    assert client.get("/api/stats").json()["scans_enabled"] is True
    opts = client.get("/api/scan-options").json()
    assert opts["platforms"][0]["known"] is True
    assert opts["game_types"] == [{"id": 0, "name": "Main Game"}]

    # Create target collection & scan
    col = client.post("/api/collections", json={"name": "PS5 Radar"}).json()
    created_scan = client.post(
        "/api/scans",
        json={
            "name": "PS5 Upcoming",
            "filters": {"platform_ids": [167], "window": {"past_days": 0, "future_days": 90}},
            "target_status": "inbox",
            "target_collection": col["slug"],
            "schedule_days": 7,
        },
    )
    assert created_scan.status_code == 201
    scan_id = created_scan.json()["id"]

    # Duplicate scan name -> 409
    assert client.post("/api/scans", json={"name": "ps5 upcoming", "filters": {"platform_ids": [167]}}).status_code == 409

    # Preview writes nothing
    before_games = client.get("/api/stats").json()["total_games"]
    prev = client.post(f"/api/scans/{scan_id}/preview").json()
    assert len(prev["new"]) == 1
    assert len(prev["duplicates"]) == 2
    statuses = {d["title"]: d["existing_status"] for d in prev["duplicates"]}
    assert statuses["Forspoken"] == "skipped"
    assert statuses["Astro Bot"] == "to_play"
    assert client.get("/api/stats").json()["total_games"] == before_games
    assert client.get(f"/api/scans/{scan_id}/runs").json() == []

    # Run inserts new row and skips ignored + existing
    run1 = client.post(f"/api/scans/{scan_id}/run").json()
    assert run1["status"] == "ok"
    assert run1["inserted"] == 1
    assert run1["skipped_duplicates"] == 2
    assert run1["inserted_titles"] == ["Brand New Sci-Fi"]
    assert client.get("/api/stats").json()["total_games"] == before_games + 1

    # Re-run inserts 0 (and catches renamed external_id)
    sample_rows[0]["name"] = "Brand New Sci-Fi: Director's Cut"
    run2 = client.post(f"/api/scans/{scan_id}/run").json()
    assert run2["inserted"] == 0
    assert run2["skipped_duplicates"] == 3

    # Delete target collection -> target_collection_id becomes NULL and scan still runs
    assert client.delete(f"/api/collections/{col['slug']}").status_code == 200
    scan_after_del = next(s for s in client.get("/api/scans").json() if s["id"] == scan_id)
    assert scan_after_del["target_collection"] is None
    assert client.post(f"/api/scans/{scan_id}/run").status_code == 200


def test_scan_mid_pagination_error_imports_nothing_and_concurrent_due_claim_runs_once(scan_client, monkeypatch):
    client, db_file = scan_client
    from app import scan as scan_mod

    monkeypatch.setenv("IGDB_CLIENT_ID", "cid")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "sec")

    call_count = {"games": 0}

    def failing_games(body_str: str):
        call_count["games"] += 1
        if "offset 0;" in body_str:
            return [
                {
                    "id": i,
                    "name": f"Paged Game {i}",
                    "platforms": [{"id": 167, "name": "PS5"}],
                    "release_dates": [{"platform": 167, "date": _ts(2027, 1, 15), "date_format": 0}],
                }
                for i in range(1, 501)
            ]
        raise RuntimeError("IGDB HTTP 500")

    fake_fail = FakeIGDB({"games": failing_games})
    monkeypatch.setattr(covers, "igdb_client", fake_fail)

    scan = client.post(
        "/api/scans",
        json={"name": "Fail Mid Page", "filters": {"platform_ids": [167]}, "schedule_days": 1},
    ).json()
    before_games = client.get("/api/stats").json()["total_games"]

    run_err = client.post(f"/api/scans/{scan['id']}/run").json()
    assert run_err["status"] == "error"
    assert "IGDB HTTP 500" in run_err["error_message"]
    assert client.get("/api/stats").json()["total_games"] == before_games
    with get_conn(db_file) as conn:
        assert conn.execute("SELECT last_run_at FROM scans WHERE id = ?", (scan["id"],)).fetchone()["last_run_at"] is None

    # Concurrent / repeated due runs against the same timestamp claim and execute only once
    ok_calls = {"n": 0}

    def ok_games(_body_str: str):
        ok_calls["n"] += 1
        return []

    fake_ok = FakeIGDB({"games": ok_games})
    monkeypatch.setattr(covers, "igdb_client", fake_ok)
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
    res1 = scan_mod.run_due_scans(db_file, now=now, client=fake_ok)
    res2 = scan_mod.run_due_scans(db_file, now=now, client=fake_ok)
    assert len(res1) == 1
    assert len(res2) == 0
    assert ok_calls["n"] == 1


def test_scan_cli_and_export_roundtrip(scan_client, tmp_path, monkeypatch):
    client, db_file = scan_client
    monkeypatch.setenv("IGDB_CLIENT_ID", "cid")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "sec")

    col = client.post("/api/collections", json={"name": "Radar Col"}).json()
    scan = client.post(
        "/api/scans",
        json={
            "name": "Switch Radar",
            "filters": {"platform_ids": [130], "window": {"past_days": 0, "future_days": 60}},
            "target_status": "inbox",
            "target_collection": col["slug"],
            "schedule_days": 7,
        },
    ).json()

    # CLI --list exits 0 and shows saved scan
    proc = subprocess.run(
        [sys.executable, "-m", "app.scan", "--list", "--db", str(db_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "Switch Radar" in proc.stdout

    # Export endpoint matches weekly-scan contract
    fake = FakeIGDB({
        "games": [
            {
                "id": 888,
                "name": "CLI Export Game",
                "platforms": [{"id": 130, "name": "Nintendo Switch"}],
                "release_dates": [{"platform": 130, "date": _ts(2027, 1, 10), "date_format": 0}],
            }
        ]
    })
    monkeypatch.setattr(covers, "igdb_client", fake)
    exported = client.get(f"/api/scans/{scan['id']}/export").json()
    assert exported["schema_version"] == "1.0"
    assert exported["target_collection"] == col["slug"]
    assert exported["games"][0]["title"] == "CLI Export Game"
    assert client.post("/api/import", json=exported).json()["inserted"] == 1

    # Full v4 backup export -> import restores saved scans onto a fresh DB
    backup = client.get("/api/export").json()
    assert len(backup["scans"]) == 1
    assert backup["scans"][0]["name"] == "Switch Radar"
    assert backup["scans"][0]["target_collection"] == col["slug"]

    fresh_db = tmp_path / "fresh_with_scans.db"
    monkeypatch.setenv("GAME_TRACKER_DB", str(fresh_db))
    monkeypatch.delenv("GAME_TRACKER_SEED_ON_EMPTY", raising=False)
    with TestClient(app) as fresh:
        imp = fresh.post("/api/import", json=backup).json()
        assert imp["scans_inserted"] == 1
        restored_scans = fresh.get("/api/scans").json()
        assert len(restored_scans) == 1
        assert restored_scans[0]["name"] == "Switch Radar"
        assert restored_scans[0]["target_collection"]["slug"] == col["slug"]


def test_scans_dialog_html_structure_and_accessibility_attributes(scan_client):
    client, _db_file = scan_client
    html = client.get("/").text
    assert 'id="btn-open-scans"' in html
    assert 'id="scans-dialog"' in html
    assert 'closedby="any"' in html
    assert 'aria-labelledby="scans-dialog-title"' in html
    assert 'id="scan-editor-form"' in html
    assert 'id="btn-preview-scan"' in html
    assert 'id="scan-preview-results"' in html
