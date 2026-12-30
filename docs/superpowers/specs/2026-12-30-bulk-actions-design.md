# Bulk Actions (Table View) — Design

**Date:** 2026-12-30
**Status:** Approved

## Intent & Why

Reorganizing collections (such as moving a batch of games out of older completed-year collections into a new combined collection) and updating status or played state across multiple games currently requires opening each game's Edit modal, making the change, and saving one by one. Adding multi-select and a contextual bulk action bar in Table view lets users apply those changes across many games in a couple of clicks.

## Goals, Non-Goals & Anti-Goals

### Goals

- Table-view multi-select on all regular views (`inbox`, `playing`, `to_play`, `played`, `all`, and `collection:*`) with:
  - A slim leading checkbox column on every row.
  - A header "Select all" checkbox supporting `checked` and `indeterminate` states.
  - `Shift+click` range selection across visible sorted rows.
- A contextual Bulk Action Bar that appears above the table only when at least 1 game is selected, supporting:
  - **Collections:** Add to a collection, Remove from a collection, and (when inside a collection view) one-click **Move to collection** (atomically adds to target and removes from current) plus a quick **Remove from `<Current Collection>`** action.
  - **Status / Played:** Set status to `Inbox`, `Currently Playing`, `To Play`, `Played`, or `Collection Only` (`NULL`), enforcing existing v4 `status ↔ played` invariants.
  - **Cleanup:** `Skip` (move to `ignored_games`) and `Delete` (permanent removal), both requiring confirmation via `#confirm-dialog`.
- A single atomic backend endpoint (`POST /api/games/bulk`) running inside one SQLite transaction.
- Full accessibility, light/dark token parity, coordinated sticky columns on horizontal scroll, and clean narrow-container (`< 720px`) stacked card layout.

### Non-Goals

- No bulk selection in **Cover Grid** view (Table view only).
- No bulk actions in the **`Skipped`** (`ignored_games`) archive table.
- No bulk editing of `Platform`, `Notes`, `Release Date`, `Genre / Tags`, or bulk Cover Fetch.
- No SQLite schema migration (`SCHEMA_VERSION` remains `4`), no new runtime dependencies, and no JS/CSS build step.

### Anti-Goals

- Partial/non-atomic failures (for example, removing games from the old collection when adding to the new collection fails).
- Silently mutating filtered-out or hidden games that are no longer visible in the current table.
- Accidental loss of notes, collection memberships, or cached covers from unconfirmed bulk Skip or Delete.
- The sticky Title column overlapping the leading checkbox column during horizontal table scroll.

## Constraints

- Existing stack: Python 3.11+ / FastAPI / SQLite (`WAL` + `PRAGMA foreign_keys = ON`) / zero-build vanilla HTML, CSS, and ES modules.
- Preserve all `AGENTS.md` invariants:
  - v4 `status ↔ played` synchronization rules.
  - `ignored_games` tombstone upsert semantics and unused local cover file cleanup (`delete_unused_cover_file`).
  - XSS-safe DOM rendering (`textContent` / DOM element builders only — never unsanitized `innerHTML`).
  - Design tokens using `light-dark()` paired with `@media (prefers-color-scheme: dark)` fallback.
  - Test isolation via `GAME_TRACKER_DB`, `GAME_TRACKER_COVERS_DIR`, `GAME_TRACKER_AUTO_FETCH_COVERS=0`, `GAME_TRACKER_SKIP_DOTENV=1`, and `GAME_TRACKER_DISABLE_SCHEDULED_SCANS=1` pointing to `tmp_path` (never touch live `data/games.db`).
- Follow Modern Web Guidance patterns for `role="toolbar"` and viewport-aware `popover="auto"` button-group panels:
  - CSS Anchor Positioning gated behind `@supports (position-area: block-end)` with a `@supports not (position-area: block-end)` JS viewport-clamped positioning fallback.
  - Model dropdown panels as plain button groups revealed inside a popover (do **not** add `role="menu"`, `role="menuitem"`, or `aria-haspopup` on triggers unless implementing full ARIA menu keyboard navigation).

## Approaches Considered & Chosen

### Frontend Interaction

1. **Option 1 — Always-visible checkboxes + contextual Action Bar (Chosen):** Slim ~38px leading checkbox column in Table view with a contextual bar that appears above the table when ≥ 1 row is selected. Fastest workflow (check rows or `Shift+click`, pick `Collections → Move to…`, done) with no mode switching or extra modal.
2. **Option 2 — Explicit "Select" mode toggle + contextual Action Bar:** Leaves the default table completely unchanged, but adds an extra enter/exit mode step every time the user wants to bulk-update games.
3. **Option 3 — Checkboxes + "Bulk Edit" Modal:** Lets users combine a status change and collection change in a single save, but adds modal open/save ceremony when they just want to move a batch of games or toggle status.

### Backend Execution

1. **Single transactional `POST /api/games/bulk` endpoint (Chosen):** One round-trip, one SQLite transaction, guaranteed atomicity (especially for `move_collection`), and unified cover cleanup.
2. **N parallel/sequential single-game API calls from the client:** Rejected because partial failures leave inconsistent state and require complex rollback/error-reporting UX.

## Backend API Contract

### Pydantic Model (`app/models.py`)

```python
BulkActionType = Literal[
    "set_status",
    "add_collection",
    "remove_collection",
    "move_collection",
    "skip",
    "delete",
]


class BulkGameAction(BaseModel):
    game_ids: list[int] = Field(..., min_length=1)
    action: BulkActionType
    status: GameStatus | None = None
    date_played: str | None = None
    collection: str | None = None
    from_collection: str | None = None
```

Validation rules:
- `game_ids` must contain at least 1 ID (`422` if empty). Deduplicate preserving order before querying.
- For `set_status`, the `status` field must be explicitly present in the request body (`"status" in payload.model_fields_set`); an omitted `status` returns `422` to prevent accidentally clearing games to `Collection Only`, while explicit `"status": null` is allowed.
- For `add_collection`, `remove_collection`, and `move_collection`, `collection` must be non-blank after trimming (`422` otherwise).
- For `move_collection`, `from_collection` must be non-blank after trimming (`422` otherwise).

### Endpoint: `POST /api/games/bulk` (`app/main.py`)

Runs inside a single `with get_conn() as conn:` transaction.

1. Deduplicate `payload.game_ids` preserving order.
2. Query matching rows from `games` (`SELECT * FROM games WHERE id IN (...)`).
   - If zero rows match, raise `HTTPException(status_code=404, detail="No matching games found.")`.
   - Record unmatched IDs in `missing_ids` (in input order).
3. Execute action against the matched rows:
   - **`set_status`**:
     - If `payload.status == "played"`: for each matched row, update `status = 'played'`, `played = 1`, `date_played = clean_str(payload.date_played) or row["date_played"] or today_iso()` (preserving an existing `date_played` if already played and no explicit override was supplied), and `updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')`.
     - Otherwise (`'inbox'`, `'playing'`, `'to_play'`, or `None` for Collection Only): update all matched rows with `status = payload.status`, `played = 0`, `date_played = None`, and `updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')`.
     - `changed = len(matched_ids)`.
   - **`add_collection`**:
     - Resolve `payload.collection` via `resolve_collection_row(conn, ...)` (`404` if not found).
     - `INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)` for each matched game.
     - `changed` = total count of new join rows actually inserted (`cursor.rowcount` summed across inserts).
   - **`remove_collection`**:
     - Resolve `payload.collection` via `resolve_collection_row(conn, ...)` (`404` if not found).
     - `DELETE FROM game_collections WHERE collection_id = ? AND game_id IN (...)`. Games remain intact in `games`.
     - `changed` = number of join rows deleted (`cursor.rowcount`).
   - **`move_collection`**:
     - Resolve both `payload.from_collection` and `payload.collection` via `resolve_collection_row(conn, ...)` (`404` if either is not found).
     - If both resolve to the same collection `id`, raise `HTTPException(status_code=422, detail="Source and target collections must be different.")`.
     - In the same transaction:
       - Record which matched games currently lack the target link (or check each `INSERT OR IGNORE` rowcount).
       - Record which matched games currently hold the source link (or query before deleting).
       - `INSERT OR IGNORE INTO game_collections (game_id, collection_id) VALUES (?, ?)` for the target collection.
       - `DELETE FROM game_collections WHERE collection_id = ? AND game_id IN (...)` for the source collection.
     - `changed` = count of distinct matched games where either the target link was newly inserted or the source link was removed.
   - **`skip`**:
     - Upsert each matched game into `ignored_games` using the same conflict semantics as `POST /api/games/{id}/skip` with `date_skipped = today_iso()`.
     - Collect unique non-empty `cover_url` values from matched rows.
     - Delete matched rows from `games` (`FOREIGN KEY ... ON DELETE CASCADE` removes `game_collections` rows).
     - Call `delete_unused_cover_file(conn, url)` for each collected cover URL.
     - `changed = len(matched_ids)`.
   - **`delete`**:
     - Collect unique non-empty `cover_url` values from matched rows.
     - Delete matched rows from `games` (`FOREIGN KEY ... ON DELETE CASCADE` removes `game_collections` rows).
     - Call `delete_unused_cover_file(conn, url)` for each collected cover URL.
     - `changed = len(matched_ids)`.

### Response Shape

```json
{
  "action": "move_collection",
  "affected": 4,
  "changed": 4,
  "game_ids": [12, 15, 19, 22],
  "missing_ids": []
}
```

## Frontend UI & Interaction Design

### Visual Sketch

```text
Bulk Action Bar (shown above the table only when ≥ 1 row is selected):
┌──────────────────────────────────────────────────────────────────────┐
│ 4 selected  │  [Status ▾]  [Collections ▾]  [Skip]  [Delete]   Clear │
└──────────────────────────────────────────────────────────────────────┘

Table View (regular views only; Skipped view has no checkbox column):
┌───┬───────────────────────────────┬──────────┬──────────┬────────────┐
│ ☐ │ TITLE                         │ PLATFORM │ RELEASE  │ ACTIONS    │
├───┼───────────────────────────────┼──────────┼──────────┼────────────┤
│ ☑ │ [cover] Game A                │ Switch   │ 2025-05  │ ... [Edit] │
│ ☑ │ [cover] Game B                │ PS5      │ 2025-08  │ ... [Edit] │
└───┴───────────────────────────────┴──────────┴──────────┴────────────┘

Collections Popover (inside a collection view, e.g. "2024 Completed"):
┌───────────────────────────────────┐
│  [ Move ]   [ Add ]   [ Remove ]  │   ← defaults to Move
├───────────────────────────────────┤
│  2020–2025 Favorites              │
│  Backlog Gems                     │
├───────────────────────────────────┤
│  Remove from "2024 Completed"     │   ← quick one-click remove
└───────────────────────────────────┘

Collections Popover (outside a collection view):
┌───────────────────────────────────┐
│  [ Add ]    [ Remove ]            │   ← defaults to Add
├───────────────────────────────────┤
│  2024 Completed   (3/4)           │   ← counts shown in Remove mode
│  Backlog Gems     (1/4)           │
└───────────────────────────────────┘
```

### Selection State & Lifecycle (`static/app.js`)

- Add to `state`:
  - `selectedIds: new Set()`
  - `lastSelectedId: null`
  - `bulkBusy: false`
  - `bulkCollectionMode: "move"` (reset to `"move"` in collection views and `"add"` elsewhere when opening the Collections popover)
- **Cleared on:**
  - `switchView()`
  - Switching to Grid mode (`setDisplayMode("grid")`)
  - Clicking `Clear`
  - Pressing `Escape` when no `<dialog>` is open, no `[popover]:popover-open` is open, focus is not in `#filter-search`, and no inline editor input is active
  - Successful completion of any bulk action
- **Pruned on:**
  - `loadGames()`: remove any ID in `state.selectedIds` that is no longer present in `state.games`; clear `state.lastSelectedId` if it was pruned. This ensures filtered-out rows are never silently mutated.
- **Preserved on:**
  - `handleSort()` (re-renders rows with checkboxes and `.is-selected` intact).
- **Header "Select all" checkbox (`aria-label="Select all visible games"`):**
  - `checked = visibleCount > 0 && selectedCount === visibleCount`
  - `indeterminate = selectedCount > 0 && selectedCount < visibleCount`
  - Clicking when all visible games are selected clears `state.selectedIds` and `state.lastSelectedId`; otherwise selects all visible games.
- **Row checkbox (`aria-label="Select <title>"`):**
  - Normal click toggles that row's ID and sets `state.lastSelectedId = game.id`.
  - `Shift+click` when `state.lastSelectedId` is present in the current sorted visible list applies the clicked row's new checked state (`checkbox.checked`) to every row in the contiguous range between `lastSelectedId` and `game.id` (inclusive) in the current sorted display order, then updates `state.lastSelectedId = game.id`.
  - Selected rows receive `.is-selected` class for subtle row highlight (including sticky cells).

### Bulk Action Bar & Popovers (`static/index.html`, `static/styles.css`, `static/app.js`)

- Markup:
  - Placed alongside `.filter-bar` (before `#games-grid` / `#table-wrapper`), swapping in-place with `.filter-bar` at a matching `min-height: 40px` so selecting the first game causes zero vertical layout shift.
  - `<section id="bulk-bar" class="bulk-bar" role="toolbar" aria-label="Bulk actions" aria-controls="games-table" hidden>`.
  - Dedicated polite live region `<div class="sr-only" role="status" aria-live="polite" id="bulk-status"></div>` for selection and bulk action announcements (alongside existing toasts).
  - Visibility rule: hidden whenever `state.selectedIds.size === 0`, `state.view === "skipped"`, or `activeDisplayMode() === "grid"` (with `.filter-bar` hidden whenever `#bulk-bar` is shown). Pressing `/` while `#bulk-bar` is active clears selection to reveal and focus `#filter-search`.
- Controls inside `#bulk-bar`:
  - Selection count readout (`1 selected` / `N selected`).
  - `Status ▾` button (`popovertarget="bulk-status-popover"`) + `<div id="bulk-status-popover" popover="auto" class="bulk-popover">` containing plain `<button type="button">` items:
    - `Inbox` (`status: "inbox"`)
    - `Currently Playing` (`status: "playing"`)
    - `To Play` (`status: "to_play"`)
    - `Played` (`status: "played"`)
    - `Collection Only` (`status: null`)
  - `Collections ▾` button (`popovertarget="bulk-collections-popover"`) + `<div id="bulk-collections-popover" popover="auto" class="bulk-popover">`, rendered dynamically on open / selection update:
    - If `state.stats.collections.length === 0`: muted `"No collections yet."` message.
    - Inside a collection view:
      - Segmented mode toggle `[ Move | Add | Remove ]` (defaults to `Move`).
      - `Move` and `Add`: list all collections except the current collection (or a muted hint if no other collections exist).
      - `Remove`: list collections present on ≥ 1 selected game, showing `(k/N)` count (or a muted hint if selected games belong to no collections).
      - Divider + quick button `Remove from "<Current Collection>"`.
    - Outside a collection view:
      - Segmented mode toggle `[ Add | Remove ]` (defaults to `Add`).
      - `Add`: list all collections.
      - `Remove`: list collections present on ≥ 1 selected game, showing `(k/N)` count (or a muted hint if selected games belong to no collections).
  - `Skip` button: opens `#confirm-dialog` explaining that `N` selected game(s) will move to `Skipped` (removing their notes, collections, and covers) and won't be re-added by future imports or scans.
  - `Delete` button (`btn-danger-outline`): opens `#confirm-dialog` confirming permanent deletion of `N` selected game(s) from the library and all collections.
  - `Clear` button (`btn-ghost`, aligned to inline-end).
- Popover positioning & behavior:
  - Native `popover="auto"` + `popovertarget` provides top-layer rendering, light dismiss, and `Esc` dismissal without hijacking app-level `Escape`.
  - Under `@supports (position-area: block-end)`:
    ```css
    inset: auto;
    margin: 0;
    position-area: block-end span-inline-end;
    position-try-fallbacks: flip-block, flip-inline, flip-block flip-inline;
    ```
  - Under `@supports not (position-area: block-end)`:
    `position: fixed; inset: auto; margin: 0;` positioned via JS on the popover `toggle` event (`newState === "open"`), placed below the trigger (flipping above when overflowing the bottom edge) and clamped horizontally inside the viewport.
  - On clicking any action item, close the popover via `hidePopover()`, disable bulk bar controls while `state.bulkBusy` is `true`, send `POST /api/games/bulk`, show a toast + `#bulk-status` announcement summarizing the result, clear selection, and call `refreshAll()`. On error, keep selection intact, re-enable controls, and display an error toast.

### Table & Responsive Layout (`static/styles.css`)

- Define `--select-col-w: 38px;`.
- Add class `has-selection` to `#games-table` on all views except `skipped`.
- On wide screens (`table.has-selection`):
  - `thead th.col-select` and `tbody td.col-select`: `width: var(--select-col-w); min-width: var(--select-col-w); padding-inline: 8px; text-align: center; position: sticky; inset-inline-start: 0;` (`z-index: 3` in `thead`, `z-index: 1` in `tbody`, with matching opaque background on hover and `.is-selected`).
  - `tbody th.col-title`: `inset-inline-start: var(--select-col-w);`.
- On `Skipped` view (no `.has-selection` class): `tbody th.col-title` keeps `inset-inline-start: 0;`.
- Under `@container (width < 720px)`:
  - `tbody td.col-select` hides `::before` (`data-label`) and aligns compactly with the stacked card.
  - `tbody th.col-title` resets to `inset-inline-start: 0;`.
  - Keep `position: sticky; inset-block-start: 0;` behavior clean without overlapping the checkbox row.

## Calls Made

1. **Confirmation required on bulk Skip:** Unlike single-row Skip, bulk Skip moves multiple games to `ignored_games` and deletes their notes, collections, and unused covers — requiring confirmation via `#confirm-dialog` prevents accidental multi-row data loss.
2. **Preserve existing `date_played` when bulk-setting `status = 'played'`:** Already-played games keep their original `date_played` unless an explicit `date_played` override is supplied; newly played games default to today.
3. **Prune selection on filter/reload; preserve on sort; clear on view/grid switch:** Prevents hidden/filtered-out rows from being mutated silently while keeping sorting and navigation intuitive.
4. **Collections popover mode toggle + quick Remove:** Using `[ Move | Add | Remove ]` (defaulting to `Move` in collection views) plus a one-click `Remove from "<Current Collection>"` keeps the popover compact while making the user's primary move workflow fast.
5. **Transactional `POST /api/games/bulk` with `missing_ids`:** Returning `404` only when zero IDs match (and reporting stale IDs in `missing_ids` when some still exist) keeps concurrent/stale tabs resilient while guaranteeing atomic database updates.
6. **Require explicit `status` key on `set_status`:** Returning `422` when `status` is omitted (`"status" not in model_fields_set`) matches existing `exclude_unset=True` patterns in `app/main.py` and prevents malformed requests from silently clearing games to `Collection Only` (explicit `"status": null` remains valid).

## What's Left to the Builder

- Exact CSS spacing, borders, and hover/active transitions using the existing design tokens in `static/styles.css`.
- Exact toast and `#bulk-status` copy wording (singular/plural formatting and partial `missing_ids` notice if encountered).
- Exact test function organization in `tests/test_api.py` covering every bulk action, validation/404/422 errors, `status ↔ played` sync, `move_collection` atomicity, `skip` tombstone + cover cleanup, and `delete` cascade + cover cleanup.
