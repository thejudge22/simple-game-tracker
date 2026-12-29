"""Automated verification tests for the Nintendo Game Tracker API and seeder."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db import get_conn
from app.main import app
from app.seed import seed_database


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_games.db"
    covers_dir = tmp_path / "covers"
    monkeypatch.setenv("GAME_TRACKER_DB", str(db_file))
    monkeypatch.setenv("GAME_TRACKER_COVERS_DIR", str(covers_dir))
    monkeypatch.setenv("GAME_TRACKER_AUTO_FETCH_COVERS", "0")
    monkeypatch.delenv("IGDB_CLIENT_ID", raising=False)
    monkeypatch.delenv("IGDB_CLIENT_SECRET", raising=False)
    seed_database(db_path=db_file)
    with TestClient(app) as c:
        yield c


def test_static_assets_and_root(client: TestClient):
    root = client.get("/")
    assert root.status_code == 200
    assert "/static/favicon.png" in root.text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/favicon.ico").status_code == 200
    assert client.get("/static/favicon.png").status_code == 200
    assert client.get("/static/apple-touch-icon.png").status_code == 200


def test_seed_counts_merge_and_idempotency(tmp_path):
    db_file = tmp_path / "seed_check.db"
    first = seed_database(db_path=db_file)
    assert first["total_games"] == 215
    assert first["inbox"] == 0
    assert first["to_play"] == 48
    assert first["skipped"] == 50
    assert first["unassigned"] == 117
    assert first["collections"] == 1
    assert first["mario_games"] == 118
    assert first["game_collections"] == 118

    with get_conn(db_file) as conn:
        lm3 = conn.execute(
            "SELECT * FROM games WHERE normalized_title = ?", ("luigi's mansion 3",)
        ).fetchone()
        assert lm3 is not None
        assert lm3["status"] == "to_play"
        assert lm3["release_date"] == "2019-10-31"
        assert lm3["source_batch"] == "GameFly Queue – Dec 2026"
        assert lm3["link"] == "https://en.wikipedia.org/wiki/Luigi%27s_Mansion_3"
        assert "GameFly availability: Very Low | Trapped in Last Resort hotel; rescued" == lm3["notes"]
        notes_once = lm3["notes"]

    # Second run must be completely idempotent (no duplicate rows or repeated notes)
    second = seed_database(db_path=db_file)
    assert second["inserted_this_run"] == 0
    assert second["merged_this_run"] == 0
    assert second["total_games"] == 215
    assert second["mario_games"] == 118
    with get_conn(db_file) as conn:
        lm3_again = conn.execute(
            "SELECT notes FROM games WHERE normalized_title = ?", ("luigi's mansion 3",)
        ).fetchone()
        assert lm3_again["notes"] == notes_once


def test_stats_and_filters(client: TestClient):
    stats = client.get("/api/stats").json()
    assert stats["total_games"] == 215
    assert stats["inbox"] == 0
    assert stats["to_play"] == {"total": 48, "played": 0, "remaining": 48}
    assert stats["skipped"] == 50
    assert stats["unassigned"] == 117
    assert stats["collections"][0]["slug"] == "mario-games"
    assert stats["collections"][0]["total"] == 118

    # Filter by status=unassigned
    unassigned = client.get("/api/games?status=unassigned").json()
    assert len(unassigned) == 117

    # Filter by collection + search
    search = client.get("/api/games?collection=mario-games&q=luigi's mansion 3").json()
    assert len(search) == 1
    assert search[0]["status"] == "to_play"
    assert search[0]["collections"] == [{"slug": "mario-games", "name": "Mario Games"}]

    # Filter by platform
    snes = client.get("/api/games?platform=SNES").json()
    assert len(snes) > 0
    assert all(g["platform"] == "SNES" for g in snes)


def test_import_json_object_and_bare_array_dedupe(client: TestClient):
    payload = {
        "source_batch": "Weekly Scan – 2026-12-28",
        "target_status": "inbox",
        "games": [
            {
                "title": "Brand New Quest",
                "platform": "Switch 2",
                "release_date": "2027-06-15",
                "genre_tags": "RPG",
                "notes": "Spotted on Nintendo Life",
            },
            # Duplicate of skipped game ("Armatus") with different case/whitespace
            {"title": "  armatus  ", "platform": "Switch 2"},
            # Duplicate of to_play game
            {"title": "TERRANIGMA", "platform": "Switch / Switch 2"},
            # Duplicate of collection-only Mario game
            {"title": "super mario land 2: 6 golden coins", "platform": "GB/GBC"},
            # Invalid row missing title
            {"platform": "Switch"},
        ],
    }
    res = client.post("/api/import", json=payload)
    assert res.status_code == 200
    body = res.json()
    assert body["inserted"] == 1
    assert body["skipped_duplicates"] == 3
    assert body["errors"] == 1
    assert body["inserted_titles"] == ["Brand New Quest"]
    assert len(body["duplicate_titles"]) == 3

    # Verify Brand New Quest landed in inbox with inherited source_batch
    inbox = client.get("/api/games?status=inbox").json()
    assert len(inbox) == 1
    assert inbox[0]["title"] == "Brand New Quest"
    assert inbox[0]["source_batch"] == "Weekly Scan – 2026-12-28"

    # Bare JSON array + tag_existing_with_collection
    res2 = client.post(
        "/api/import?target_collection=mario-games&tag_existing_with_collection=true",
        json=[
            {"title": "brand new quest", "platform": "Switch 2"},
            {"title": "Second Array Game", "platform": "Switch"},
        ],
    )
    assert res2.status_code == 200
    b2 = res2.json()
    assert b2["inserted"] == 1
    assert b2["skipped_duplicates"] == 1

    # Brand New Quest should now be tagged with mario-games without duplicating
    bnq = client.get("/api/games?q=Brand New Quest").json()
    assert len(bnq) == 1
    assert any(c["slug"] == "mario-games" for c in bnq[0]["collections"])


def test_import_csv_with_aliases_and_dedupe(client: TestClient):
    csv_data = (
        "Game Title,Platform,Release Date,Genre / Tags,Source Batch,Notes,Link\n"
        "CSV Exclusive,Switch 2,2027-03-01,Platformer,CSV Batch,From spreadsheet,https://example.com\n"
        "Armatus,Switch 2,,,CSV Batch,Should skip,\n"
        "Metroid Ravenous,Switch 2,,,CSV Batch,Should skip,\n"
    )
    res = client.post(
        "/api/import/csv",
        files={"file": ("batch.csv", csv_data.encode("utf-8"), "text/csv")},
        data={"target_status": "inbox"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["inserted"] == 1
    assert body["skipped_duplicates"] == 2
    assert body["errors"] == 0
    assert body["inserted_titles"] == ["CSV Exclusive"]


def test_game_crud_triage_and_played_dates(client: TestClient):
    # Create
    created = client.post(
        "/api/games",
        json={
            "title": "Test Adventure",
            "platform": "Switch 2",
            "status": "inbox",
            "release_date": "TBD",
        },
    )
    assert created.status_code == 201
    gid = created.json()["id"]

    # Duplicate create returns 409
    dup = client.post("/api/games", json={"title": "test adventure", "platform": "Switch 2"})
    assert dup.status_code == 409

    # Distinct edition_key is allowed
    ed = client.post(
        "/api/games",
        json={"title": "Test Adventure", "edition_key": "hd-remaster", "platform": "Switch 2"},
    )
    assert ed.status_code == 201

    # Skip sets date_skipped
    today = date.today().isoformat()
    skipped = client.patch(f"/api/games/{gid}", json={"status": "skipped"}).json()
    assert skipped["status"] == "skipped"
    assert skipped["date_skipped"] == today

    # Moving to to_play clears date_skipped
    tp = client.patch(f"/api/games/{gid}", json={"status": "to_play"}).json()
    assert tp["status"] == "to_play"
    assert tp["date_skipped"] is None

    # Marking played sets status='played' and defaults date_played to today
    played = client.patch(f"/api/games/{gid}", json={"played": True}).json()
    assert played["played"] is True
    assert played["status"] == "played"
    assert played["date_played"] == today

    # Updating notes preserves status='played' and date_played
    noted = client.patch(f"/api/games/{gid}", json={"notes": "Great boss fights"}).json()
    assert noted["notes"] == "Great boss fights"
    assert noted["status"] == "played"
    assert noted["date_played"] == today

    # Unchecking played on a non-collection game returns it to to_play and clears date_played
    unplayed = client.patch(f"/api/games/{gid}", json={"played": False}).json()
    assert unplayed["played"] is False
    assert unplayed["status"] == "to_play"
    assert unplayed["date_played"] is None

    # Moving to played directly via status sets played=True and date_played
    direct_played = client.patch(f"/api/games/{gid}", json={"status": "played"}).json()
    assert direct_played["status"] == "played"
    assert direct_played["played"] is True
    assert direct_played["date_played"] == today

    # Moving from played to inbox clears played and date_played
    back_to_inbox = client.patch(f"/api/games/{gid}", json={"status": "inbox"}).json()
    assert back_to_inbox["status"] == "inbox"
    assert back_to_inbox["played"] is False
    assert back_to_inbox["date_played"] is None

    # Delete removes the game
    deleted = client.delete(f"/api/games/{gid}")
    assert deleted.status_code == 200
    assert client.patch(f"/api/games/{gid}", json={"notes": "x"}).status_code == 404


def test_played_archive_collections_and_import_dedupe(client: TestClient):
    # Mark a Mario Games collection game as played
    lm3 = client.get("/api/games?q=luigi's mansion 3").json()[0]
    res = client.patch(f"/api/games/{lm3['id']}", json={"played": True})
    assert res.status_code == 200
    assert res.json()["status"] == "played"
    assert res.json()["played"] is True

    # Appears in Archive -> Played and still appears in Mario Games collection
    played_list = client.get("/api/games?status=played").json()
    assert len(played_list) == 1
    assert played_list[0]["title"] == "Luigi's Mansion 3"

    # No longer appears in To Play
    assert all(g["id"] != lm3["id"] for g in client.get("/api/games?status=to_play").json())

    # Still appears in Mario Games with played=True
    mario_lm3 = client.get("/api/games?collection=mario-games&q=luigi's mansion 3").json()
    assert len(mario_lm3) == 1
    assert mario_lm3[0]["status"] == "played"
    assert mario_lm3[0]["played"] is True

    # Stats reflect played count and Mario Games played/remaining
    stats = client.get("/api/stats").json()
    assert stats["played"] == 1
    assert stats["to_play"]["total"] == 47
    mario_stats = next(c for c in stats["collections"] if c["slug"] == "mario-games")
    assert mario_stats["total"] == 118
    assert mario_stats["played"] == 1
    assert mario_stats["remaining"] == 117

    # Unchecking played on a collection game sets status=None (stays in collection + All Games)
    uncheck_col = client.patch(f"/api/games/{lm3['id']}", json={"played": False}).json()
    assert uncheck_col["played"] is False
    assert uncheck_col["status"] is None
    assert uncheck_col["date_played"] is None
    assert len(client.get("/api/games?collection=mario-games&q=luigi's mansion 3").json()) == 1

    # Import directly into target_status='played' and verify future dedupe skips played games
    imp1 = client.post(
        "/api/import",
        json={
            "target_status": "played",
            "games": [{"title": "Already Beaten Classic", "platform": "SNES"}],
        },
    ).json()
    assert imp1["inserted"] == 1
    beaten = client.get("/api/games?status=played").json()
    assert len(beaten) == 1
    assert beaten[0]["played"] is True
    assert beaten[0]["date_played"] == date.today().isoformat()

    imp2 = client.post(
        "/api/import",
        json={"games": [{"title": "already beaten classic", "platform": "SNES"}]},
    ).json()
    assert imp2["inserted"] == 0
    assert imp2["skipped_duplicates"] == 1

    # Import directly into target_status='played' with explicit per-row date_played
    imp3 = client.post(
        "/api/import",
        json={
            "target_status": "played",
            "games": [
                {"title": "Dated Classic", "platform": "NES", "date_played": "2025-02-03"},
                {"title": "Undated Classic", "platform": "NES"},
            ],
        },
    ).json()
    assert imp3["inserted"] == 2
    dated = client.get("/api/games?q=Dated Classic").json()[0]
    assert dated["status"] == "played"
    assert dated["played"] is True
    assert dated["date_played"] == "2025-02-03"
    undated = client.get("/api/games?q=Undated Classic").json()[0]
    assert undated["status"] == "played"
    assert undated["played"] is True
    assert undated["date_played"] == date.today().isoformat()

    # Collection returns games across to_play, played, skipped, and unassigned
    col = client.post("/api/collections", json={"name": "Mixed Statuses"}).json()
    slug = col["slug"]
    g_tp = client.post("/api/games", json={"title": "Mix TP", "status": "to_play", "collections": [slug]}).json()
    g_pl = client.post("/api/games", json={"title": "Mix PL", "status": "played", "collections": [slug]}).json()
    g_sk = client.post("/api/games", json={"title": "Mix SK", "status": "skipped", "collections": [slug]}).json()
    g_un = client.post("/api/games", json={"title": "Mix UN", "status": None, "collections": [slug]}).json()
    mixed_ids = {g["id"] for g in client.get(f"/api/games?collection={slug}").json()}
    assert mixed_ids == {g_tp["id"], g_pl["id"], g_sk["id"], g_un["id"]}


def test_v1_to_v2_migration_preserves_data_and_links(tmp_path):
    import json
    import sqlite3
    from app.db import init_db

    db_file = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(
        """
        CREATE TABLE games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            normalized_title TEXT NOT NULL,
            edition_key TEXT NOT NULL DEFAULT '',
            platform TEXT,
            release_date TEXT,
            genre_tags TEXT,
            source_batch TEXT,
            status TEXT CHECK (status IN ('inbox', 'to_play', 'skipped') OR status IS NULL),
            played INTEGER NOT NULL DEFAULT 0 CHECK (played IN (0, 1)),
            date_played TEXT,
            date_skipped TEXT,
            notes TEXT,
            link TEXT,
            play_status TEXT DEFAULT NULL CHECK (play_status IN ('unplayed', 'playing', 'completed', 'dropped', 'on_hold') OR play_status IS NULL),
            cover_url TEXT,
            external_source TEXT,
            external_id TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            UNIQUE (normalized_title, edition_key)
        );
        CREATE TABLE collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            display_mode TEXT NOT NULL DEFAULT 'table' CHECK (display_mode IN ('table', 'grid')),
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE TABLE game_collections (
            game_id INTEGER NOT NULL,
            collection_id INTEGER NOT NULL,
            position INTEGER,
            added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY (game_id, collection_id),
            FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
            FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
        );
        PRAGMA user_version = 1;
        """
    )
    conn.commit()
    conn.close()

    # Populate v1 DB with seed rows (using existing seed_database? No, seed_database calls init_db first,
    # so insert representative v1 rows directly including one with played=1).
    conn = sqlite3.connect(str(db_file))
    conn.execute("INSERT INTO collections (slug, name) VALUES ('mario-games', 'Mario Games')")
    conn.execute(
        "INSERT INTO games (title, normalized_title, status, played, date_played) VALUES ('Legacy Played', 'legacy played', 'to_play', 1, '2026-12-20')"
    )
    conn.execute(
        "INSERT INTO games (title, normalized_title, status, played) VALUES ('Legacy Backlog', 'legacy backlog', 'to_play', 0)"
    )
    conn.execute("INSERT INTO game_collections (game_id, collection_id) VALUES (1, 1)")
    conn.execute("INSERT INTO game_collections (game_id, collection_id) VALUES (2, 1)")
    conn.commit()
    conn.close()

    # Run v3 migration via init_db
    init_db(db_file)

    with get_conn(db_file) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 3
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM game_collections").fetchone()[0] == 2
        p_row = c.execute("SELECT status, played, date_played FROM games WHERE id = 1").fetchone()
        assert p_row["status"] == "played"
        assert p_row["played"] == 1
        assert p_row["date_played"] == "2026-12-20"
        # Updating rows to status='played' and status='playing' must succeed under new CHECK constraint
        c.execute("UPDATE games SET status = 'played', played = 1 WHERE id = 2")
        assert c.execute("SELECT status FROM games WHERE id = 2").fetchone()[0] == "played"
        c.execute("UPDATE games SET status = 'playing', played = 0, date_played = NULL WHERE id = 2")
        assert c.execute("SELECT status FROM games WHERE id = 2").fetchone()[0] == "playing"
    assert json.dumps({"ok": True})


def test_v2_to_v3_migration_preserves_data_and_links(tmp_path):
    import sqlite3
    from app.db import init_db

    db_file = tmp_path / "legacy_v2.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(
        """
        CREATE TABLE games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            normalized_title TEXT NOT NULL,
            edition_key TEXT NOT NULL DEFAULT '',
            platform TEXT,
            release_date TEXT,
            genre_tags TEXT,
            source_batch TEXT,
            status TEXT CHECK (status IN ('inbox', 'to_play', 'played', 'skipped') OR status IS NULL),
            played INTEGER NOT NULL DEFAULT 0 CHECK (played IN (0, 1)),
            date_played TEXT,
            date_skipped TEXT,
            notes TEXT,
            link TEXT,
            play_status TEXT DEFAULT NULL CHECK (play_status IN ('unplayed', 'playing', 'completed', 'dropped', 'on_hold') OR play_status IS NULL),
            cover_url TEXT,
            external_source TEXT,
            external_id TEXT,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            UNIQUE (normalized_title, edition_key)
        );
        CREATE TABLE collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            display_mode TEXT NOT NULL DEFAULT 'table' CHECK (display_mode IN ('table', 'grid')),
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE TABLE game_collections (
            game_id INTEGER NOT NULL,
            collection_id INTEGER NOT NULL,
            position INTEGER,
            added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            PRIMARY KEY (game_id, collection_id),
            FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
            FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
        );
        PRAGMA user_version = 2;
        """
    )
    conn.execute("INSERT INTO collections (slug, name) VALUES ('mario-games', 'Mario Games')")
    conn.execute(
        "INSERT INTO games (title, normalized_title, status, played, date_played) VALUES ('V2 Played', 'v2 played', 'played', 1, '2026-12-20')"
    )
    conn.execute(
        "INSERT INTO games (title, normalized_title, status, played) VALUES ('V2 To Play', 'v2 to play', 'to_play', 0)"
    )
    conn.execute(
        "INSERT INTO games (title, normalized_title, status, played, date_skipped) VALUES ('V2 Skipped', 'v2 skipped', 'skipped', 0, '2026-12-21')"
    )
    conn.execute(
        "INSERT INTO games (title, normalized_title, status, played) VALUES ('V2 Unassigned', 'v2 unassigned', NULL, 0)"
    )
    conn.executemany(
        "INSERT INTO game_collections (game_id, collection_id) VALUES (?, ?)",
        [(1, 1), (2, 1), (3, 1), (4, 1)],
    )
    conn.commit()
    conn.close()

    # Run migration twice to confirm idempotency
    init_db(db_file)
    init_db(db_file)

    with get_conn(db_file) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 3
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 4
        assert c.execute("SELECT COUNT(*) FROM game_collections").fetchone()[0] == 4
        statuses = dict(c.execute("SELECT id, status FROM games").fetchall())
        assert statuses == {1: "played", 2: "to_play", 3: "skipped", 4: None}
        # Setting status='playing' must now succeed under the rebuilt CHECK constraint
        c.execute("UPDATE games SET status = 'playing' WHERE id = 2")
        assert c.execute("SELECT status FROM games WHERE id = 2").fetchone()[0] == "playing"


def test_currently_playing_status_lifecycle_stats_import_and_export(client: TestClient):
    today = date.today().isoformat()

    # Create directly in playing status
    created = client.post(
        "/api/games",
        json={"title": "Active Odyssey", "platform": "Switch", "status": "playing"},
    )
    assert created.status_code == 201
    game = created.json()
    gid = game["id"]
    assert game["status"] == "playing"
    assert game["played"] is False
    assert game["date_played"] is None
    assert game["date_skipped"] is None

    # Appears in ?status=playing and not in ?status=to_play
    playing_list = client.get("/api/games?status=playing").json()
    assert [g["id"] for g in playing_list] == [gid]
    assert all(g["id"] != gid for g in client.get("/api/games?status=to_play").json())

    # Reflected in stats and export counts
    assert client.get("/api/stats").json()["playing"] == 1
    assert client.get("/api/export").json()["counts"]["playing"] == 1

    # Moving skipped -> playing clears date_skipped
    sk = client.post("/api/games", json={"title": "Skipped No More", "status": "skipped"}).json()
    assert sk["date_skipped"] == today
    sk_to_playing = client.patch(f"/api/games/{sk['id']}", json={"status": "playing"}).json()
    assert sk_to_playing["status"] == "playing"
    assert sk_to_playing["date_skipped"] is None
    assert sk_to_playing["played"] is False

    # Marking a playing game as played archives it with date_played=today
    now_played = client.patch(f"/api/games/{gid}", json={"played": True}).json()
    assert now_played["status"] == "played"
    assert now_played["played"] is True
    assert now_played["date_played"] == today

    # Moving played -> playing clears played and date_played
    back_playing = client.patch(f"/api/games/{gid}", json={"status": "playing"}).json()
    assert back_playing["status"] == "playing"
    assert back_playing["played"] is False
    assert back_playing["date_played"] is None

    # Moving a Mario Games collection game to playing keeps it in the collection without duplicating
    lm3 = client.get("/api/games?q=luigi's mansion 3").json()[0]
    lm3_playing = client.patch(f"/api/games/{lm3['id']}", json={"status": "playing"}).json()
    assert lm3_playing["status"] == "playing"
    mario_lm3 = client.get("/api/games?collection=mario-games&q=luigi's mansion 3").json()
    assert len(mario_lm3) == 1
    assert mario_lm3[0]["status"] == "playing"
    assert len(client.get("/api/games?q=luigi's mansion 3").json()) == 1

    # Import directly into target_status='playing' and verify case-insensitive dedupe
    imp1 = client.post(
        "/api/import",
        json={
            "target_status": "playing",
            "games": [{"title": "Imported Active Gem", "platform": "Switch 2"}],
        },
    ).json()
    assert imp1["inserted"] == 1
    gem = client.get("/api/games?q=Imported Active Gem").json()[0]
    assert gem["status"] == "playing"
    assert gem["played"] is False

    imp2 = client.post(
        "/api/import",
        json={"games": [{"title": "  imported active gem  ", "platform": "Switch 2"}]},
    ).json()
    assert imp2["inserted"] == 0
    assert imp2["skipped_duplicates"] == 1

    # UI markup includes Currently Playing nav item and option
    html = client.get("/").text
    assert 'data-view="playing"' in html
    assert 'id="nav-count-playing"' in html
    assert '<option value="playing">Currently Playing</option>' in html


def test_collections_lifecycle_preserves_games(client: TestClient):
    col = client.post(
        "/api/collections",
        json={"name": "2026 Played", "description": "Games finished in 2026"},
    )
    assert col.status_code == 201
    slug = col.json()["slug"]
    assert slug == "2026-played"

    # Pick a collection-only Mario game
    sml2 = client.get("/api/games?q=Super Mario Land 2").json()[0]
    assert sml2["status"] is None

    # Add to 2026-played and also set status=to_play (no duplication)
    linked = client.post(f"/api/collections/{slug}/games/{sml2['id']}")
    assert linked.status_code == 200
    assert {c["slug"] for c in linked.json()["collections"]} == {"mario-games", slug}

    updated = client.patch(f"/api/games/{sml2['id']}", json={"status": "to_play"}).json()
    assert updated["status"] == "to_play"
    assert len(client.get("/api/games?q=Super Mario Land 2").json()) == 1

    # Update collection metadata
    renamed = client.patch(f"/api/collections/{slug}", json={"name": "Played in 2026"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Played in 2026"

    # Deleting collection keeps the game intact
    del_col = client.delete(f"/api/collections/{slug}")
    assert del_col.status_code == 200
    still_there = client.get("/api/games?q=Super Mario Land 2").json()
    assert len(still_there) == 1
    assert still_there[0]["status"] == "to_play"
    assert [c["slug"] for c in still_there[0]["collections"]] == ["mario-games"]


def test_export_backup(client: TestClient):
    resp = client.get("/api/export")
    assert resp.status_code == 200
    assert "attachment;" in resp.headers.get("content-disposition", "")
    data = resp.json()
    assert data["counts"]["total_games"] == 215
    assert len(data["games"]) == 215
    assert len(data["collections"]) == 1


# --- Cover Art Tests ---

_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)

_TINY_JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def test_cover_upload_serve_cleanup_and_path_traversal(client: TestClient, tmp_path):
    from app.covers import MAX_COVER_BYTES, get_covers_dir

    g1 = client.post("/api/games", json={"title": "Cover Test A", "platform": "Switch"}).json()
    g2 = client.post("/api/games", json={"title": "Cover Test B", "platform": "Switch"}).json()

    # Upload valid PNG to g1
    up1 = client.post(
        f"/api/games/{g1['id']}/cover/upload",
        files={"file": ("art.png", _TINY_PNG, "image/png")},
    )
    assert up1.status_code == 200
    body1 = up1.json()
    cover_url = body1["cover_url"]
    assert cover_url.startswith("/covers/") and cover_url.endswith(".png")
    assert body1["external_source"] == "upload"

    # Serve uploaded cover with immutable cache header
    served = client.get(cover_url)
    assert served.status_code == 200
    assert served.content == _TINY_PNG
    assert "immutable" in served.headers.get("cache-control", "")

    # Path traversal and invalid filenames return 404
    assert client.get("/covers/../../etc/passwd").status_code in (404, 400)
    assert client.get("/covers/not-a-hash.png").status_code == 404
    assert client.get("/covers/0123456789abcdef.svg").status_code == 404

    # Reject SVG upload (even if MIME claims png)
    bad_svg = client.post(
        f"/api/games/{g1['id']}/cover/upload",
        files={"file": ("evil.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "image/svg+xml")},
    )
    assert bad_svg.status_code == 400

    bad_disguised = client.post(
        f"/api/games/{g1['id']}/cover/upload",
        files={"file": ("evil.png", b"<svg></svg>123456789", "image/png")},
    )
    assert bad_disguised.status_code == 400

    # Reject oversized upload (> 5 MB)
    oversized = client.post(
        f"/api/games/{g1['id']}/cover/upload",
        files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * MAX_COVER_BYTES, "image/png")},
    )
    assert oversized.status_code == 413

    # Upload identical bytes to g2 -> deduplicated onto same local file
    up2 = client.post(
        f"/api/games/{g2['id']}/cover/upload",
        files={"file": ("copy.png", _TINY_PNG, "image/png")},
    )
    assert up2.status_code == 200
    assert up2.json()["cover_url"] == cover_url

    filename = cover_url.removeprefix("/covers/")
    cover_file = get_covers_dir() / filename
    assert cover_file.exists()

    # Clearing g1's cover keeps the shared file alive because g2 still uses it
    clr1 = client.delete(f"/api/games/{g1['id']}/cover")
    assert clr1.status_code == 200
    assert clr1.json()["cover_url"] is None
    assert cover_file.exists()

    # Deleting g2 removes the now-unreferenced file from disk
    del2 = client.delete(f"/api/games/{g2['id']}")
    assert del2.status_code == 200
    assert not cover_file.exists()


def test_cover_fetch_igdb_wikipedia_and_opengraph_fallback(client: TestClient, monkeypatch):
    import json
    from app import covers

    # 1) IGDB primary match + platform preference ranking + local caching
    monkeypatch.setenv("IGDB_CLIENT_ID", "test-id")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "test-secret")
    covers.igdb_client._token = None
    covers.igdb_client._token_expires_at = 0.0

    def fake_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "id.twitch.tv/oauth2/token" in url:
            return 200, "application/json", json.dumps({"access_token": "tok-123", "expires_in": 3600}).encode()
        if "api.igdb.com/v4/games" in url:
            rows = [
                {
                    "id": 100,
                    "name": "Galaxy Quest",
                    "first_release_date": 1600000000,
                    "platforms": [{"id": 6, "name": "PC"}],
                    "cover": {"image_id": "pc_cover"},
                    "category": 0,
                },
                {
                    "id": 200,
                    "name": "Galaxy Quest",
                    "first_release_date": 1600000000,
                    "platforms": [{"id": 130, "name": "Nintendo Switch"}],
                    "cover": {"image_id": "switch_cover"},
                    "category": 0,
                },
            ]
            return 200, "application/json", json.dumps(rows).encode()
        if "images.igdb.com" in url and "switch_cover" in url:
            return 200, "image/jpeg", _TINY_JPG
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(covers, "http_request", fake_http)

    g_igdb = client.post("/api/games", json={"title": "Galaxy Quest", "platform": "Switch"}).json()
    res = client.post(f"/api/games/{g_igdb['id']}/cover/fetch", json={})
    assert res.status_code == 200
    body = res.json()
    assert body["matched"] is True
    assert body["source"] == "igdb"
    assert body["game"]["external_source"] == "igdb"
    assert body["game"]["external_id"] == "200"
    assert body["game"]["cover_url"].startswith("/covers/")

    # Explicit candidate apply
    explicit = client.post(
        f"/api/games/{g_igdb['id']}/cover/fetch",
        json={
            "image_url": "https://images.igdb.com/igdb/image/upload/t_cover_big_2x/switch_cover.jpg",
            "external_source": "igdb",
            "external_id": "200",
        },
    )
    assert explicit.status_code == 200
    assert explicit.json()["matched"] is True

    # Invalid explicit URL returns 400
    bad_url = client.post(f"/api/games/{g_igdb['id']}/cover/fetch", json={"image_url": "file:///etc/passwd"})
    assert bad_url.status_code == 400

    # 2) Keyless Wikipedia fallback when IGDB unconfigured
    monkeypatch.delenv("IGDB_CLIENT_ID", raising=False)
    monkeypatch.delenv("IGDB_CLIENT_SECRET", raising=False)

    def fake_wiki_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "en.wikipedia.org/api/rest_v1/page/summary/Wiki_Game" in url:
            return (
                200,
                "application/json",
                json.dumps(
                    {
                        "title": "Wiki Game",
                        "type": "standard",
                        "originalimage": {"source": "https://upload.wikimedia.org/wiki_game.png"},
                        "thumbnail": {"source": "https://upload.wikimedia.org/wiki_game_thumb.png"},
                    }
                ).encode(),
            )
        if "upload.wikimedia.org/wiki_game.png" in url:
            return 200, "image/png", _TINY_PNG
        return 404, "text/plain", b"not found"

    monkeypatch.setattr(covers, "http_request", fake_wiki_http)

    g_wiki = client.post(
        "/api/games",
        json={"title": "Wiki Game", "platform": "SNES", "link": "https://en.wikipedia.org/wiki/Wiki_Game"},
    ).json()
    res_wiki = client.post(f"/api/games/{g_wiki['id']}/cover/fetch", json={}).json()
    assert res_wiki["matched"] is True
    assert res_wiki["source"] == "wikipedia"
    assert res_wiki["game"]["cover_url"].startswith("/covers/")

    # 3) Open Graph og:image fallback from game.link
    def fake_og_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "example.com/my-game" in url:
            html = b'<html><head><meta property="og:image" content="/assets/boxart.jpg"></head></html>'
            return 200, "text/html; charset=utf-8", html
        if "example.com/assets/boxart.jpg" in url:
            return 200, "image/jpeg", _TINY_JPG
        if "en.wikipedia.org" in url:
            return 200, "application/json", b'["q", [], [], []]'
        return 404, "text/plain", b""

    monkeypatch.setattr(covers, "http_request", fake_og_http)

    g_og = client.post(
        "/api/games",
        json={"title": "Indie OG Game", "platform": "Switch 2", "link": "https://example.com/my-game"},
    ).json()
    res_og = client.post(f"/api/games/{g_og['id']}/cover/fetch", json={}).json()
    assert res_og["matched"] is True
    assert res_og["source"] == "opengraph"
    assert res_og["game"]["cover_url"].startswith("/covers/")


def test_cover_search_endpoint_and_graceful_unconfigured(client: TestClient, monkeypatch):
    import json
    from app import covers

    def fake_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "en.wikipedia.org/w/api.php" in url:
            return 200, "application/json", json.dumps(["q", ["Sample Game"], [""], ["https://en.wikipedia.org/wiki/Sample_Game"]]).encode()
        if "en.wikipedia.org/api/rest_v1/page/summary/Sample_Game" in url:
            return (
                200,
                "application/json",
                json.dumps(
                    {
                        "title": "Sample Game",
                        "type": "standard",
                        "originalimage": {"source": "https://upload.wikimedia.org/sample.jpg"},
                    }
                ).encode(),
            )
        return 404, "text/plain", b""

    monkeypatch.setattr(covers, "http_request", fake_http)

    resp = client.get("/api/covers/search?q=Sample+Game&platform=Switch")
    assert resp.status_code == 200
    data = resp.json()
    assert data["igdb_configured"] is False
    assert len(data["candidates"]) == 1
    assert data["candidates"][0]["external_source"] == "wikipedia"


def test_cover_backfill_lifecycle_dedupe_and_cancel(client: TestClient, monkeypatch):
    import time
    from app import covers

    games = [
        client.post("/api/games", json={"title": f"Backfill Title {i}", "platform": "Switch"}).json()
        for i in range(4)
    ]
    ids = [g["id"] for g in games]

    def fake_fetch(db_path, game_id, **kwargs):
        time.sleep(0.03)
        if game_id == ids[0]:
            return {"matched": True, "source": "igdb", "game": {"id": game_id}}
        if game_id == ids[1]:
            return {"matched": True, "source": "wikipedia", "game": {"id": game_id}}
        return {"matched": False, "source": None, "game": {"id": game_id}}

    monkeypatch.setattr(covers, "fetch_and_apply_cover_for_game", fake_fetch)

    start1 = client.post("/api/covers/backfill", json={"game_ids": ids})
    assert start1.status_code == 200
    assert start1.json()["total"] == 4

    # Concurrent start returns existing run without resetting
    start2 = client.post("/api/covers/backfill", json={"game_ids": [ids[0]]})
    assert start2.status_code == 200
    assert start2.json()["total"] == 4

    # Wait for worker to finish
    for _ in range(80):
        st = client.get("/api/covers/backfill/status").json()
        if not st["running"]:
            break
        time.sleep(0.05)

    assert st["running"] is False
    assert st["processed"] == 4
    assert st["igdb"] == 1
    assert st["fallback"] == 1
    assert st["missing"] == 2
    assert st["errors"] == 0

    # Test cancellation path
    def slow_fetch(db_path, game_id, **kwargs):
        time.sleep(0.12)
        return {"matched": False, "source": None, "game": {"id": game_id}}

    monkeypatch.setattr(covers, "fetch_and_apply_cover_for_game", slow_fetch)
    c_start = client.post("/api/covers/backfill", json={"game_ids": ids}).json()
    assert c_start["running"] is True
    client.post("/api/covers/backfill/cancel")
    for _ in range(60):
        st2 = client.get("/api/covers/backfill/status").json()
        if not st2["running"]:
            break
        time.sleep(0.05)
    assert st2["running"] is False
    assert st2["cancelled"] is True


def test_stats_includes_missing_covers_and_collection_display_mode(client: TestClient):
    stats_before = client.get("/api/stats").json()
    assert stats_before["missing_covers"] == 215

    lm3 = client.get("/api/games?q=luigi's mansion 3").json()[0]
    up = client.post(
        f"/api/games/{lm3['id']}/cover/upload",
        files={"file": ("lm3.png", _TINY_PNG, "image/png")},
    )
    assert up.status_code == 200

    stats_after = client.get("/api/stats").json()
    assert stats_after["missing_covers"] == 214

    patched = client.patch("/api/collections/mario-games", json={"display_mode": "grid"})
    assert patched.status_code == 200
    assert patched.json()["display_mode"] == "grid"

    stats_mode = client.get("/api/stats").json()
    mario = next(c for c in stats_mode["collections"] if c["slug"] == "mario-games")
    assert mario["display_mode"] == "grid"


def test_metadata_search_igdb_maps_fields_platforms_dates_and_coverless(client: TestClient, monkeypatch):
    import json
    from app import covers

    monkeypatch.setenv("IGDB_CLIENT_ID", "cid-meta")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "csec-meta")
    covers.igdb_client._token = None
    covers.igdb_client._token_expires_at = 0.0

    # Add a skipped game and a collection-only game to verify existing_game flags
    skipped_game = client.post(
        "/api/games",
        json={"title": "Echoes of Starlight", "platform": "Switch", "status": "skipped"},
    ).json()
    client.post(
        "/api/games",
        json={
            "title": "Untitled Switch 2 Project",
            "platform": "Switch 2",
            "status": None,
            "collections": ["mario-games"],
        },
    )

    long_summary = (
        "Echoes of Starlight is a sweeping action adventure set across shattered celestial islands. "
        "Players wield a resonant blade to restore fallen constellations and unlock ancient shrines across the realm. "
        "A third sentence pushes the overall description well past two hundred sixty characters so trimming must drop it cleanly "
        "without cutting a word awkwardly in half."
    )
    assert len(long_summary) > 260

    def fake_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "id.twitch.tv/oauth2/token" in url:
            return 200, "application/json", json.dumps({"access_token": "tok-meta", "expires_in": 3600}).encode()
        if "api.igdb.com/v4/games" in url:
            rows = [
                {
                    "id": 9001,
                    "name": "Echoes of Starlight",
                    "first_release_date": 1672531200,  # 2023-01-01 (PC earlier date)
                    "release_dates": [
                        {"platform": 6, "date": 1672531200, "human": "Jan 01, 2023"},
                        {"platform": 130, "date": 1700006400, "human": "Nov 15, 2023"},  # 2023-11-15
                        {"platform": 508, "date": 1749081600, "human": "Jun 05, 2025"},  # 2025-06-05
                    ],
                    "platforms": [
                        {"id": 6, "name": "PC"},
                        {"id": 130, "name": "Nintendo Switch"},
                        {"id": 508, "name": "Nintendo Switch 2"},
                    ],
                    "genres": [
                        {"name": "Action-Adventure"},
                        {"name": "Role-playing (RPG)"},
                        {"name": "action-adventure"},  # duplicate casing
                        {"name": "Platform"},
                        {"name": "Puzzle"},
                    ],
                    "summary": long_summary,
                    "url": "https://www.igdb.com/games/echoes-of-starlight",
                    "websites": [
                        {"url": "javascript:alert(1)"},
                        {"url": "https://twitter.com/starlightgame"},
                        {"url": "https://en.wikipedia.org/wiki/Echoes_of_Starlight"},
                        {"url": "https://www.nintendo.com/us/store/products/echoes-of-starlight/"},
                    ],
                    "cover": {"image_id": "co_starlight"},
                    "category": 0,
                },
                {
                    "id": 9002,
                    "name": "Untitled Switch 2 Project",
                    "release_dates": [{"platform": 508, "human": "TBD"}],
                    "platforms": [{"id": 508, "name": "Nintendo Switch 2"}],
                    "genres": [{"name": "Platform"}],
                    "summary": "A newly announced platformer.",
                    "url": "https://www.igdb.com/games/untitled-switch-2-project",
                    "websites": [
                        {"url": "https://www.nintendo.com/us/games/untitled-switch-2-project/"},
                    ],
                    "cover": None,
                    "category": 0,
                },
                {
                    "id": 9003,
                    "name": "Retro Hybrid Classic",
                    "first_release_date": 800000000,
                    "release_dates": [
                        {"platform": 19, "date": 790000000, "human": "1995"},  # 1995-01-13
                        {"platform": 130, "date": 1600000000, "human": "2020"},
                    ],
                    "platforms": [
                        {"id": 19, "name": "Super Nintendo Entertainment System"},
                        {"id": 130, "name": "Nintendo Switch"},
                    ],
                    "genres": [{"name": "RPG"}],
                    "summary": "Classic adventure.",
                    "websites": [{"url": "https://studio.example.com/retro"}],
                    "category": 0,
                },
            ]
            return 200, "application/json", json.dumps(rows).encode()
        if "en.wikipedia.org" in url:
            return 200, "application/json", b'["q", [], [], []]'
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(covers, "http_request", fake_http)

    resp = client.get("/api/metadata/search?q=Echoes+of+Starlight")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["igdb_configured"] is True
    by_id = {c["external_id"]: c for c in payload["candidates"]}

    starlight = by_id["9001"]
    assert starlight["platform"] == "Switch / Switch 2"
    assert starlight["release_date"] == "2023-11-15"  # earliest Nintendo date, ignoring PC
    assert starlight["year"] == "2023"
    assert starlight["genre_tags"] == "Action-Adventure / Role-playing (RPG) / Platform"
    assert len(starlight["notes"]) <= 260
    assert starlight["notes"].startswith("Echoes of Starlight is a sweeping")
    assert "third sentence" not in starlight["notes"]
    assert starlight["link"] == "https://en.wikipedia.org/wiki/Echoes_of_Starlight"
    assert starlight["cover_preview_url"] == "https://images.igdb.com/igdb/image/upload/t_cover_big/co_starlight.jpg"
    assert starlight["cover_image_url"] == "https://images.igdb.com/igdb/image/upload/t_cover_big_2x/co_starlight.jpg"
    assert starlight["existing_game"] == {
        "id": skipped_game["id"],
        "title": "Echoes of Starlight",
        "status": "skipped",
    }

    # Coverless TBD game is still returned
    coverless = by_id["9002"]
    assert coverless["cover_image_url"] is None
    assert coverless["cover_preview_url"] is None
    assert coverless["release_date"] == "TBD"
    assert coverless["link"] == "https://www.nintendo.com/us/games/untitled-switch-2-project/"
    assert coverless["existing_game"] is not None
    assert coverless["existing_game"]["status"] is None

    # New game has existing_game=None
    retro = by_id["9003"]
    assert retro["existing_game"] is None
    assert retro["link"] == "https://studio.example.com/retro"

    # Passing platform=SNES prefers SNES over Switch
    resp_snes = client.get("/api/metadata/search?q=Retro+Hybrid+Classic&platform=SNES")
    assert resp_snes.status_code == 200
    retro_snes = next(c for c in resp_snes.json()["candidates"] if c["external_id"] == "9003")
    assert retro_snes["platform"] == "SNES"
    assert retro_snes["release_date"] == "1995-01-13"


def test_metadata_search_wikipedia_fallback_and_igdb_error_resilience(client: TestClient, monkeypatch):
    import json
    from app import covers

    # Case A: IGDB unconfigured -> Wikipedia results including image-less entry
    monkeypatch.delenv("IGDB_CLIENT_ID", raising=False)
    monkeypatch.delenv("IGDB_CLIENT_SECRET", raising=False)

    def fake_wiki_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "en.wikipedia.org/w/api.php" in url:
            return (
                200,
                "application/json",
                json.dumps(
                    [
                        "q",
                        ["Skyward Trial", "Skyward Trial 2"],
                        ["", ""],
                        [
                            "https://en.wikipedia.org/wiki/Skyward_Trial",
                            "https://en.wikipedia.org/wiki/Skyward_Trial_2",
                        ],
                    ]
                ).encode(),
            )
        if "page/summary/Skyward_Trial_2" in url:
            return (
                200,
                "application/json",
                json.dumps(
                    {
                        "title": "Skyward Trial 2",
                        "type": "standard",
                        "description": "2026 action-adventure video game",
                        "extract": "Skyward Trial 2 continues the journey in the clouds.",
                        "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Skyward_Trial_2"}},
                    }
                ).encode(),
            )
        if "page/summary/Skyward_Trial" in url:
            return (
                200,
                "application/json",
                json.dumps(
                    {
                        "title": "Skyward Trial",
                        "type": "standard",
                        "description": "2021 action video game",
                        "extract": "Skyward Trial is an action game.",
                        "originalimage": {"source": "https://upload.wikimedia.org/skyward.jpg"},
                        "thumbnail": {"source": "https://upload.wikimedia.org/skyward_thumb.jpg"},
                        "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Skyward_Trial"}},
                    }
                ).encode(),
            )
        return 404, "text/plain", b""

    monkeypatch.setattr(covers, "http_request", fake_wiki_http)

    resp_unconf = client.get("/api/metadata/search?q=Skyward+Trial")
    assert resp_unconf.status_code == 200
    d_unconf = resp_unconf.json()
    assert d_unconf["igdb_configured"] is False
    assert len(d_unconf["candidates"]) == 2
    first = d_unconf["candidates"][0]
    assert first["title"] == "Skyward Trial"
    assert first["release_date"] == "2021"
    assert first["year"] == "2021"
    assert first["notes"] == "Skyward Trial is an action game."
    assert first["link"] == "https://en.wikipedia.org/wiki/Skyward_Trial"
    assert first["cover_image_url"] == "https://upload.wikimedia.org/skyward.jpg"
    second = d_unconf["candidates"][1]
    assert second["title"] == "Skyward Trial 2"
    assert second["cover_image_url"] is None
    assert second["release_date"] == "2026"

    # Case B: IGDB configured but errors (HTTP 500) -> graceful fallback to Wikipedia
    monkeypatch.setenv("IGDB_CLIENT_ID", "cid-err")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "csec-err")
    covers.igdb_client._token = None
    covers.igdb_client._token_expires_at = 0.0

    def fake_err_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "id.twitch.tv/oauth2/token" in url:
            return 200, "application/json", json.dumps({"access_token": "tok-err", "expires_in": 3600}).encode()
        if "api.igdb.com/v4/games" in url:
            return 500, "application/json", b'{"error":"boom"}'
        return fake_wiki_http(url, method=method, headers=headers, data=data, timeout=timeout, max_bytes=max_bytes)

    monkeypatch.setattr(covers, "http_request", fake_err_http)

    resp_err = client.get("/api/metadata/search?q=Skyward+Trial")
    assert resp_err.status_code == 200
    d_err = resp_err.json()
    assert d_err["igdb_configured"] is True
    assert len(d_err["candidates"]) == 2
    assert all(c["external_source"] == "wikipedia" for c in d_err["candidates"])

    # Case C: IGDB returns 1 hit + Wikipedia returns same title -> duplicate filtered out
    def fake_dedupe_http(url, *, method="GET", headers=None, data=None, timeout=12.0, max_bytes=5242881):
        if "id.twitch.tv/oauth2/token" in url:
            return 200, "application/json", json.dumps({"access_token": "tok-ok", "expires_in": 3600}).encode()
        if "api.igdb.com/v4/games" in url:
            return (
                200,
                "application/json",
                json.dumps(
                    [
                        {
                            "id": 42,
                            "name": "Skyward Trial",
                            "platforms": [{"id": 130, "name": "Nintendo Switch"}],
                            "genres": [{"name": "Action"}],
                            "category": 0,
                        }
                    ]
                ).encode(),
            )
        return fake_wiki_http(url, method=method, headers=headers, data=data, timeout=timeout, max_bytes=max_bytes)

    monkeypatch.setattr(covers, "http_request", fake_dedupe_http)

    resp_dedupe = client.get("/api/metadata/search?q=Skyward+Trial")
    assert resp_dedupe.status_code == 200
    cands = resp_dedupe.json()["candidates"]
    titles_sources = [(c["title"], c["external_source"]) for c in cands]
    assert ("Skyward Trial", "igdb") in titles_sources
    assert ("Skyward Trial", "wikipedia") not in titles_sources
    assert ("Skyward Trial 2", "wikipedia") in titles_sources


def test_static_html_includes_metadata_lookup_elements(client: TestClient):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    for elem_id in (
        "metadata-search-input",
        "btn-metadata-search-run",
        "metadata-candidates",
        "btn-metadata-toggle",
    ):
        assert elem_id in html
