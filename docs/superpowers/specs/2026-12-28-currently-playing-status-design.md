# Currently Playing Status Design

**Date:** 2026-12-28
**Status:** Approved

## Intent & Why

Add a first-class **Currently Playing** (`playing`) status separate from **To Play** and **Inbox**, so games actively being played stand out and are easy to track without cluttering the backlog.

## Goals

- Add `'playing'` as a valid `games.status` value.
- Provide a dedicated **Currently Playing** view under **Library** in the sidebar (above **To Play**).
- Offer one-click transition buttons into and out of **Currently Playing** across all views.
- Display a distinct **Currently Playing** pill/badge in **Collections**, **All Games**, metadata lookup, and Cover Grid cards.
- Support `'playing'` across status filters, the Add/Edit Game modal, Import modal, `/api/stats`, and `/api/export`.
- Migrate existing SQLite databases safely from v1/v2 → v3 without losing games or collection links.

## Non-Goals & Anti-Goals

- Do not add a `Date Started` column or any other extra table columns.
- Do not add a pinned **Currently Playing** callout strip inside **To Play**.
- Keep **To Play** as the default landing view.
- Leave the unused Phase 2 `games.play_status` column untouched.
- Never duplicate rows when moving a collection game to **Currently Playing**.
- Keep case-insensitive import deduplication active across all statuses including `'playing'`.

## Constraints

- Existing stack: Python 3.11+ / FastAPI / SQLite (`WAL` + `foreign_keys = ON`) / zero-build vanilla HTML, CSS, ES modules.
- Preserve `data/nintendo_games.db` during all tests (isolate via `GAME_TRACKER_DB`).
- Keep XSS-safe DOM rendering (`textContent` / DOM element builders only).
- `status` ↔ `played` synchronization: setting `status = 'playing'` forces `played = 0` and clears `date_played` and `date_skipped` (unless explicitly supplied).
- Pair `light-dark()` CSS tokens with `@media (prefers-color-scheme: dark)` fallback.

## Approaches Considered

1. **Add `'playing'` to `games.status` + dedicated Library view (chosen):** Follows the exact v1 → v2 pattern used for `'played'` (`SCHEMA_VERSION = 3` table rebuild). Cleanly separates **Currently Playing** from **To Play** and **Inbox** while remaining orthogonal to **Collections**.
2. **Dedicated Library view + pinned callout on To Play:** Same schema, but surfaces active games inside **To Play** as well — skipped to keep **To Play** strictly as a backlog.
3. **Reuse unused `games.play_status`:** Overlaps with `status = 'to_play'` instead of separating the two and complicates `status`/`played` synchronization — rejected.

## UI Sketch

```text
Sidebar — Library
  [Inbox]              (count)
  [Currently Playing]  (count)   ← new dedicated view
  [To Play]            (count)   ← remains default view on load

Row actions:
  Inbox:              [To Play] [Playing] [Played] [Skip] [Edit]
  Currently Playing:  [Played? ☐]  ...  [→ To Play] [Skip] [Edit]
  To Play:            [Played? ☐]  ...  [Playing] [→ Inbox] [Skip] [Edit]
  Played / Skipped:   [→ Inbox] [→ To Play] [→ Playing] [Edit]
  Collections:        [+ Playing] [+ To Play] [Remove] [Edit]
```

## View & Feature Details

- **Currently Playing view:** Same minimal columns as **To Play** (`Title`, `Platform`, `Release Date`, `Genre / Tags`, `Played?`, `Notes`, `Link`, `Actions`), Grid view supported, default sort by `Title` ascending. Checking `Played?` moves the game to **Played** and defaults `date_played` to today.
- **Dropdowns, Stats & Export:** Include **Currently Playing** (`playing`) in `#filter-status`, `#game-status` (auto-selected when adding from the Currently Playing view), `#import-target-status`, `/api/stats` (`playing` count + summary pills), and `/api/export` (`counts.playing`).

## Builder Decisions

- Sidebar icon: gamepad SVG (`rect` + D-pad + action buttons).
- Color token: purple/indigo semantic palette (`--purple-light: #6f42c1`, `--purple-dark: #a371f7`, `--purple-soft-light: #f3ecff`, `--purple-soft-dark: #2a1f42`), distinct from Inbox amber, To Play blue, and Played green.
- Migration guard: inspect the `status` column's `CHECK` constraint specifically via regex rather than a bare `"'playing'" in sql` check, because `play_status` already includes `'playing'`.
- Tests: cover both v1 → v3 and v2 → v3 idempotent migrations as well as full API lifecycle, stats, import dedupe, and export.
