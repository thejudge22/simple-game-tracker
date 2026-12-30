// Simple Game Tracker — Vanilla ES Module Client

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

const state = {
  view: "to_play", // 'inbox' | 'playing' | 'to_play' | 'played' | 'skipped' | 'all' | 'collection:<slug>'
  stats: null,
  games: [],
  filters: {
    q: "",
    platform: "",
    status: "",
    played: "",
  },
  sortByView: {
    inbox: { key: "release_date", dir: "ascending" },
    playing: { key: "title", dir: "ascending" },
    to_play: { key: "release_date", dir: "ascending" },
    played: { key: "date_played", dir: "descending" },
    all: { key: "title", dir: "ascending" },
    skipped: { key: "date_skipped", dir: "descending" },
  },
  editingGameId: null,
  editingCollectionSlug: null,
  importMode: "file",
  displayModesByView: loadDisplayModesFromStorage(),
  pendingCoverAction: null, // { type: 'url', image_url, external_source, external_id } | { type: 'file', file } | null
  pendingPreviewObjectUrl: null,
  pendingExternalMeta: null, // { external_source, external_id } | null
  backfillPollTimer: null,
  lastBackfillProcessed: 0,
  selectedIds: new Set(),
  lastSelectedId: null,
  lastRenderedIds: [],
  bulkBusy: false,
  bulkCollectionMode: "add",
};

function loadDisplayModesFromStorage() {
  try {
    const raw = localStorage.getItem("display-modes-by-view");
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (_) {
    return {};
  }
}

function saveDisplayModesToStorage() {
  try {
    localStorage.setItem("display-modes-by-view", JSON.stringify(state.displayModesByView));
  } catch (_) {}
}

const els = {
  sidebar: document.getElementById("sidebar"),
  sidebarBackdrop: document.getElementById("sidebar-backdrop"),
  btnCloseSidebar: document.getElementById("btn-close-sidebar"),
  btnMobileMenu: document.getElementById("btn-mobile-menu"),
  navCollections: document.getElementById("nav-collections"),
  navCountInbox: document.getElementById("nav-count-inbox"),
  navCountPlaying: document.getElementById("nav-count-playing"),
  navCountToPlay: document.getElementById("nav-count-to-play"),
  navCountPlayed: document.getElementById("nav-count-played"),
  navCountAll: document.getElementById("nav-count-all"),
  navCountSkipped: document.getElementById("nav-count-skipped"),
  viewTitle: document.getElementById("view-title"),
  viewSubtitle: document.getElementById("view-subtitle"),
  statsPills: document.getElementById("stats-pills"),
  collectionActions: document.getElementById("collection-actions"),
  btnEditCollection: document.getElementById("btn-edit-collection"),
  btnFetchCovers: document.getElementById("btn-fetch-covers"),
  backfillBanner: document.getElementById("backfill-banner"),
  backfillStatusText: document.getElementById("backfill-status-text"),
  backfillProgress: document.getElementById("backfill-progress"),
  btnStopBackfill: document.getElementById("btn-stop-backfill"),
  gamesGrid: document.getElementById("games-grid"),
  tableWrapper: document.getElementById("table-wrapper"),
  filterBar: document.getElementById("filter-bar"),
  filterSearch: document.getElementById("filter-search"),
  filterPlatform: document.getElementById("filter-platform"),
  filterStatus: document.getElementById("filter-status"),
  filterPlayed: document.getElementById("filter-played"),
  btnClearFilters: document.getElementById("btn-clear-filters"),
  filterResultCount: document.getElementById("filter-result-count"),
  table: document.getElementById("games-table"),
  tableCaption: document.getElementById("table-caption"),
  thead: document.getElementById("games-thead"),
  tbody: document.getElementById("games-tbody"),
  emptyState: document.getElementById("empty-state"),
  sortStatus: document.getElementById("sort-status"),
  bulkStatus: document.getElementById("bulk-status"),
  toastRegion: document.getElementById("toast-region"),
  // Bulk actions
  bulkBar: document.getElementById("bulk-bar"),
  bulkCount: document.getElementById("bulk-count"),
  btnBulkStatus: document.getElementById("btn-bulk-status"),
  bulkStatusPopover: document.getElementById("bulk-status-popover"),
  btnBulkCollections: document.getElementById("btn-bulk-collections"),
  bulkCollectionsPopover: document.getElementById("bulk-collections-popover"),
  bulkCollectionsBody: document.getElementById("bulk-collections-body"),
  btnBulkSkip: document.getElementById("btn-bulk-skip"),
  btnBulkDelete: document.getElementById("btn-bulk-delete"),
  btnBulkClear: document.getElementById("btn-bulk-clear"),
  themeToggle: document.getElementById("btn-theme-toggle"),
  themeToggleLabel: document.getElementById("theme-toggle-label"),
  // Game dialog
  gameDialog: document.getElementById("game-dialog"),
  gameDialogTitle: document.getElementById("game-dialog-title"),
  gameForm: document.getElementById("game-form"),
  gameFormError: document.getElementById("game-form-error"),
  metadataLookup: document.getElementById("metadata-lookup"),
  metadataLookupLabel: document.getElementById("metadata-lookup-label"),
  btnMetadataToggle: document.getElementById("btn-metadata-toggle"),
  metadataLookupBody: document.getElementById("metadata-lookup-body"),
  metadataSearchInput: document.getElementById("metadata-search-input"),
  btnMetadataSearchRun: document.getElementById("btn-metadata-search-run"),
  metadataSearchStatus: document.getElementById("metadata-search-status"),
  metadataCandidates: document.getElementById("metadata-candidates"),
  gameTitle: document.getElementById("game-title"),
  gamePlatform: document.getElementById("game-platform"),
  gameReleaseDate: document.getElementById("game-release-date"),
  gameStatus: document.getElementById("game-status"),
  gameGenreTags: document.getElementById("game-genre-tags"),
  gameSourceBatch: document.getElementById("game-source-batch"),
  batchDatalist: document.getElementById("batch-datalist"),
  gamePlayed: document.getElementById("game-played"),
  gameDatePlayed: document.getElementById("game-date-played"),
  gameNotes: document.getElementById("game-notes"),
  gameLink: document.getElementById("game-link"),
  gameCollectionsBoxes: document.getElementById("game-collections-boxes"),
  gameEditionKey: document.getElementById("game-edition-key"),
  gameCoverUrl: document.getElementById("game-cover-url"),
  gameCoverPreview: document.getElementById("game-cover-preview"),
  gameCoverSourceHint: document.getElementById("game-cover-source-hint"),
  gameCoverFile: document.getElementById("game-cover-file"),
  btnCoverAutofetch: document.getElementById("btn-cover-autofetch"),
  btnCoverSearchToggle: document.getElementById("btn-cover-search-toggle"),
  btnCoverUpload: document.getElementById("btn-cover-upload"),
  btnCoverRemove: document.getElementById("btn-cover-remove"),
  coverSearchPanel: document.getElementById("cover-search-panel"),
  coverSearchInput: document.getElementById("cover-search-input"),
  btnCoverSearchRun: document.getElementById("btn-cover-search-run"),
  coverSearchStatus: document.getElementById("cover-search-status"),
  coverCandidates: document.getElementById("cover-candidates"),
  btnDeleteGame: document.getElementById("btn-delete-game"),
  btnSaveGame: document.getElementById("btn-save-game"),
  // Import dialog
  importDialog: document.getElementById("import-dialog"),
  importForm: document.getElementById("import-form"),
  importModeFile: document.getElementById("import-mode-file"),
  importModePaste: document.getElementById("import-mode-paste"),
  importFileInput: document.getElementById("import-file-input"),
  importFileName: document.getElementById("import-file-name"),
  importJsonText: document.getElementById("import-json-text"),
  importTargetStatus: document.getElementById("import-target-status"),
  importTargetCollection: document.getElementById("import-target-collection"),
  importSourceBatch: document.getElementById("import-source-batch"),
  importTagExisting: document.getElementById("import-tag-existing"),
  importError: document.getElementById("import-error"),
  importReport: document.getElementById("import-report"),
  btnRunImport: document.getElementById("btn-run-import"),
  // Collection dialog
  collectionDialog: document.getElementById("collection-dialog"),
  collectionDialogTitle: document.getElementById("collection-dialog-title"),
  collectionForm: document.getElementById("collection-form"),
  collectionFormError: document.getElementById("collection-form-error"),
  collectionName: document.getElementById("collection-name"),
  collectionDescription: document.getElementById("collection-description"),
  btnDeleteCollection: document.getElementById("btn-delete-collection"),
  btnSaveCollection: document.getElementById("btn-save-collection"),
  // Confirm dialog
  confirmDialog: document.getElementById("confirm-dialog"),
  confirmDialogTitle: document.getElementById("confirm-dialog-title"),
  confirmDialogMessage: document.getElementById("confirm-dialog-message"),
  confirmDialogOk: document.getElementById("confirm-dialog-ok"),
  // Scans dialog
  btnOpenScans: document.getElementById("btn-open-scans"),
  scansDialog: document.getElementById("scans-dialog"),
  scansSetupBanner: document.getElementById("scans-setup-banner"),
  scansError: document.getElementById("scans-error"),
  scansListView: document.getElementById("scans-list-view"),
  scansListContainer: document.getElementById("scans-list-container"),
  btnNewScan: document.getElementById("btn-new-scan"),
  scanEditorForm: document.getElementById("scan-editor-form"),
  scanEditorHeading: document.getElementById("scan-editor-heading"),
  btnScanBack: document.getElementById("btn-scan-back"),
  scanName: document.getElementById("scan-name"),
  scanEnabled: document.getElementById("scan-enabled"),
  scanPlatformSearch: document.getElementById("scan-platform-search"),
  scanPlatformsKnown: document.getElementById("scan-platforms-known"),
  scanPlatformsOther: document.getElementById("scan-platforms-other"),
  scanPastDays: document.getElementById("scan-past-days"),
  scanFutureDays: document.getElementById("scan-future-days"),
  scanNewlyAddedEnabled: document.getElementById("scan-newly-added-enabled"),
  scanNewlyAddedDays: document.getElementById("scan-newly-added-days"),
  scanRegions: document.getElementById("scan-regions"),
  scanGameTypes: document.getElementById("scan-game-types"),
  scanGameModes: document.getElementById("scan-game-modes"),
  scanGenresChips: document.getElementById("scan-genres-chips"),
  scanThemesChips: document.getElementById("scan-themes-chips"),
  scanMinHypes: document.getElementById("scan-min-hypes"),
  scanScheduleMode: document.getElementById("scan-schedule-mode"),
  scanScheduleCustomWrap: document.getElementById("scan-schedule-custom-wrap"),
  scanScheduleDays: document.getElementById("scan-schedule-days"),
  scanTitleExclude: document.getElementById("scan-title-exclude"),
  scanTargetStatus: document.getElementById("scan-target-status"),
  scanTargetCollection: document.getElementById("scan-target-collection"),
  scanTagExisting: document.getElementById("scan-tag-existing"),
  scanFetchCovers: document.getElementById("scan-fetch-covers"),
  btnPreviewScan: document.getElementById("btn-preview-scan"),
  btnSaveAndRunScan: document.getElementById("btn-save-and-run-scan"),
  btnSaveScan: document.getElementById("btn-save-scan"),
  scanPreviewResults: document.getElementById("scan-preview-results"),
};

// --- Utilities ---

function todayISO() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function safeExternalUrl(raw) {
  if (!raw || typeof raw !== "string") return null;
  const trimmed = raw.trim();
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch (_) {}
  return null;
}

const LOCAL_COVER_PATH_RE = /^\/covers\/[a-f0-9]{16}\.(jpg|png|webp|gif)$/;

function safeCoverUrl(raw) {
  if (!raw || typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (LOCAL_COVER_PATH_RE.test(trimmed)) return trimmed;
  return safeExternalUrl(trimmed);
}

function activeDisplayMode() {
  if (isCollectionView()) {
    const col = activeCollectionMeta();
    return col && col.display_mode === "grid" ? "grid" : "table";
  }
  return state.displayModesByView[state.view] === "grid" ? "grid" : "table";
}

function updateDisplayModeButtons() {
  const mode = activeDisplayMode();
  for (const btn of document.querySelectorAll(".display-mode-toggle .mode-btn")) {
    const active = btn.dataset.displayMode === mode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  }
}

async function setDisplayMode(nextMode) {
  const mode = nextMode === "grid" ? "grid" : "table";
  if (mode === "grid") {
    state.selectedIds.clear();
    state.lastSelectedId = null;
    closeBulkPopovers();
  }
  if (isCollectionView()) {
    const slug = activeCollectionSlug();
    const meta = activeCollectionMeta();
    if (meta) meta.display_mode = mode;
    updateDisplayModeButtons();
    renderCurrentViewContent();
    try {
      await apiFetch(`/api/collections/${encodeURIComponent(slug)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ display_mode: mode }),
      });
    } catch (err) {
      showToast(err.message, true);
    }
  } else {
    state.displayModesByView[state.view] = mode;
    saveDisplayModesToStorage();
    updateDisplayModeButtons();
    renderCurrentViewContent();
  }
}

function isCollectionView() {
  return state.view.startsWith("collection:");
}

function activeCollectionSlug() {
  return isCollectionView() ? state.view.slice("collection:".length) : null;
}

function activeCollectionMeta() {
  const slug = activeCollectionSlug();
  if (!slug || !state.stats) return null;
  return state.stats.collections.find((c) => c.slug === slug) || null;
}

function sortKeyForView(view) {
  if (state.sortByView[view]) return state.sortByView[view];
  return { key: "release_date", dir: "ascending" };
}

function showToast(message, isError = false) {
  const toast = document.createElement("div");
  toast.className = isError ? "toast toast-error" : "toast";
  toast.textContent = message;
  els.toastRegion.appendChild(toast);
  window.setTimeout(() => {
    toast.remove();
  }, 4200);
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, options);
  let data = null;
  const contentType = resp.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await resp.json();
  }
  if (!resp.ok) {
    const detail = data && data.detail ? data.detail : `Request failed (${resp.status})`;
    throw new Error(detail);
  }
  return data;
}

function statusLabel(status) {
  if (status === "inbox") return "Inbox";
  if (status === "playing") return "Currently Playing";
  if (status === "to_play") return "To Play";
  if (status === "played") return "Played";
  if (status === "skipped") return "Skipped";
  return "Unassigned";
}

// --- Theme Toggle (follows modern-web-guidance dark-mode-toggle) ---

const colorSchemeMeta = document.querySelector('meta[name="color-scheme"]');
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

function getStoredScheme() {
  try {
    const v = localStorage.getItem("color-scheme");
    return v === "light" || v === "dark" ? v : null;
  } catch (_) {
    return null;
  }
}

function getRenderedScheme() {
  const stored = getStoredScheme();
  if (stored) return stored;
  return darkQuery.matches ? "dark" : "light";
}

function updateThemeButtonLabel() {
  const next = getRenderedScheme() === "dark" ? "light" : "dark";
  els.themeToggleLabel.textContent = `Switch to ${next} theme`;
  els.themeToggle.title = `Switch to ${next} theme`;
}

function toggleTheme() {
  const rendered = getRenderedScheme();
  const target = rendered === "dark" ? "light" : "dark";
  const system = darkQuery.matches ? "dark" : "light";
  try {
    if (target === system) {
      localStorage.removeItem("color-scheme");
      colorSchemeMeta.content = "light dark";
    } else {
      localStorage.setItem("color-scheme", target);
      colorSchemeMeta.content = target;
    }
  } catch (_) {
    colorSchemeMeta.content = target;
  }
  updateThemeButtonLabel();
}

darkQuery.addEventListener("change", updateThemeButtonLabel);
window.addEventListener("storage", (e) => {
  if (e.key === "color-scheme") {
    colorSchemeMeta.content = getStoredScheme() ?? "light dark";
    updateThemeButtonLabel();
  }
});

// --- Dialog light-dismiss fallback for browsers without closedBy ---

if (!("closedBy" in HTMLDialogElement.prototype)) {
  const isOutside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => {
      pressedOutside = isOutside(e, dialog);
    });
    dialog.addEventListener("pointerup", (e) => {
      if (pressedOutside && isOutside(e, dialog)) dialog.close();
    });
  }
}

function confirmAction({ title = "Confirm Delete", message, okLabel = "Delete" }) {
  return new Promise((resolve) => {
    els.confirmDialogTitle.textContent = title;
    els.confirmDialogMessage.textContent = message;
    els.confirmDialogOk.textContent = okLabel;
    els.confirmDialog.returnValue = "";

    const onClose = () => {
      const accepted = els.confirmDialog.returnValue === "confirm";
      els.confirmDialog.returnValue = "";
      els.confirmDialog.removeEventListener("close", onClose);
      resolve(accepted);
    };
    els.confirmDialog.addEventListener("close", onClose);
    els.confirmDialog.showModal();
  });
}

// --- Data Loading ---

async function loadStats() {
  state.stats = await apiFetch("/api/stats");
  renderSidebarAndSelects();
}

async function loadGames() {
  if (state.view === "skipped") {
    const params = new URLSearchParams();
    if (state.filters.q.trim()) params.set("q", state.filters.q.trim());
    const query = params.toString();
    state.games = await apiFetch(query ? `/api/ignored?${query}` : "/api/ignored");
    pruneSelectionToVisible();
    renderViewHeader();
    renderCurrentViewContent();
    return;
  }

  const params = new URLSearchParams();
  if (isCollectionView()) {
    params.set("collection", activeCollectionSlug());
    if (state.filters.status) params.set("status", state.filters.status);
  } else if (state.view === "all") {
    if (state.filters.status) params.set("status", state.filters.status);
  } else {
    params.set("status", state.view);
  }

  if (state.filters.platform) params.set("platform", state.filters.platform);
  if (state.filters.played && (state.view === "all" || isCollectionView())) {
    params.set("played", state.filters.played);
  }
  if (state.filters.q.trim()) params.set("q", state.filters.q.trim());

  const query = params.toString();
  state.games = await apiFetch(query ? `/api/games?${query}` : "/api/games");
  pruneSelectionToVisible();
  renderViewHeader();
  renderCurrentViewContent();
}

async function refreshAll() {
  await loadStats();
  await loadGames();
}

// --- Sidebar & Select Population ---

function renderSidebarAndSelects() {
  const s = state.stats;
  if (!s) return;

  els.navCountInbox.textContent = String(s.inbox);
  els.navCountPlaying.textContent = String(s.playing);
  els.navCountToPlay.textContent = String(s.to_play.total);
  els.navCountPlayed.textContent = String(s.played);
  els.navCountAll.textContent = String(s.total_games);
  els.navCountSkipped.textContent = String(s.skipped);

  const missingCovers = typeof s.missing_covers === "number" ? s.missing_covers : 0;
  if (missingCovers > 0) {
    els.btnFetchCovers.textContent = `Fetch Covers (${missingCovers})`;
    els.btnFetchCovers.title = `Fetch missing cover art for ${missingCovers} game(s)`;
  } else {
    els.btnFetchCovers.textContent = "Fetch Covers";
    els.btnFetchCovers.title = "All games have cover art";
  }

  // Dynamic collections nav
  els.navCollections.replaceChildren();
  for (const col of s.collections) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "nav-item";
    btn.dataset.view = `collection:${col.slug}`;
    if (state.view === btn.dataset.view) btn.classList.add("active");

    const icon = document.createElement("span");
    icon.className = "nav-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.innerHTML =
      '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>';

    const label = document.createElement("span");
    label.className = "nav-label";
    label.textContent = col.name;

    const badge = document.createElement("span");
    badge.className = "nav-badge";
    badge.textContent = String(col.total);

    btn.append(icon, label, badge);
    els.navCollections.appendChild(btn);
  }

  // Highlight static nav buttons
  for (const btn of document.querySelectorAll(".sidebar .nav-item")) {
    btn.classList.toggle("active", btn.dataset.view === state.view);
  }

  // Platforms dropdowns
  populateSelectKeepValue(els.filterPlatform, "All Platforms", s.platforms.map((p) => [p, p]));
  populateSelectKeepValue(els.gamePlatform, "Unspecified", s.platforms.map((p) => [p, p]));

  // Source batch datalist
  els.batchDatalist.replaceChildren();
  for (const b of s.batches) {
    const opt = document.createElement("option");
    opt.value = b;
    els.batchDatalist.appendChild(opt);
  }

  // Import target collection select
  populateSelectKeepValue(
    els.importTargetCollection,
    "None",
    s.collections.map((c) => [c.slug, c.name])
  );
}

function populateSelectKeepValue(selectEl, defaultLabel, items) {
  const prev = selectEl.value;
  selectEl.replaceChildren();
  const def = document.createElement("option");
  def.value = "";
  def.textContent = defaultLabel;
  selectEl.appendChild(def);
  for (const [val, label] of items) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = label;
    selectEl.appendChild(opt);
  }
  if (prev && items.some(([v]) => v === prev)) {
    selectEl.value = prev;
  } else {
    selectEl.value = "";
  }
}

// --- View Header & Stats Pills ---

function makeStatPill(label, value, modifier = "") {
  const card = document.createElement("div");
  card.className = modifier ? `stat-card ${modifier}` : "stat-card";
  const v = document.createElement("span");
  v.className = "stat-value";
  v.textContent = String(value);
  const l = document.createElement("span");
  l.className = "stat-label";
  l.textContent = label;
  card.append(v, l);
  return card;
}

function renderViewHeader() {
  const s = state.stats;
  if (!s) return;

  els.statsPills.replaceChildren();
  els.collectionActions.hidden = true;
  els.viewSubtitle.hidden = true;

  // Toggle contextual filters
  const isSkippedView = state.view === "skipped";
  const showStatusFilter = state.view === "all" || isCollectionView();
  const showPlayedFilter = state.view === "all" || isCollectionView();
  els.filterPlatform.hidden = isSkippedView;
  els.filterStatus.hidden = !showStatusFilter;
  els.filterPlayed.hidden = !showPlayedFilter;
  const displayToggle = document.querySelector(".display-mode-toggle");
  if (displayToggle) displayToggle.hidden = isSkippedView;

  if (state.view === "inbox") {
    els.viewTitle.textContent = "Inbox";
    els.tableCaption.textContent = "Inbox triage queue";
  } else if (state.view === "playing") {
    els.viewTitle.textContent = "Currently Playing";
    els.viewSubtitle.textContent = "Games you are actively playing right now.";
    els.viewSubtitle.hidden = false;
    els.tableCaption.textContent = "Currently Playing games";
  } else if (state.view === "to_play") {
    els.viewTitle.textContent = "To Play";
    els.tableCaption.textContent = "To Play active list";
  } else if (state.view === "played") {
    els.viewTitle.textContent = "Played";
    els.viewSubtitle.textContent =
      "Completed games. Hidden from Inbox and To Play, still shown in their Collections and deduplicated on imports.";
    els.viewSubtitle.hidden = false;
    els.tableCaption.textContent = "Played games archive";
    els.statsPills.append(makeStatPill("Total Played", s.played, "stat-green"));
  } else if (state.view === "all") {
    els.viewTitle.textContent = "All Games";
    els.tableCaption.textContent = "All games across library";
    els.statsPills.append(
      makeStatPill("Total", s.total_games),
      makeStatPill("Playing", s.playing, "stat-purple"),
      makeStatPill("To Play", s.to_play.total, "stat-blue"),
      makeStatPill("Played", s.played, "stat-green"),
      makeStatPill("Inbox", s.inbox, "stat-accent"),
      makeStatPill("Skipped", s.skipped)
    );
  } else if (state.view === "skipped") {
    els.viewTitle.textContent = "Skipped";
    els.viewSubtitle.textContent = "Hidden from daily views. Games here are still deduplicated on future JSON/CSV imports.";
    els.viewSubtitle.hidden = false;
    els.tableCaption.textContent = "Skipped games archive";
    els.statsPills.append(makeStatPill("Total Skipped", s.skipped));
  } else if (isCollectionView()) {
    const col = activeCollectionMeta();
    els.viewTitle.textContent = col ? col.name : "Collection";
    els.tableCaption.textContent = col ? `${col.name} collection` : "Collection games";
    if (col && col.description) {
      els.viewSubtitle.textContent = col.description;
      els.viewSubtitle.hidden = false;
    }
    if (col) {
      els.collectionActions.hidden = false;
    }
  }

  const hasFilters = Boolean(
    state.filters.q.trim() ||
      state.filters.platform ||
      (showStatusFilter && state.filters.status) ||
      (showPlayedFilter && state.filters.played)
  );
  els.btnClearFilters.hidden = !hasFilters;
  els.filterResultCount.textContent =
    state.games.length === 1 ? "1 game shown" : `${state.games.length} games shown`;
  updateDisplayModeButtons();
}

// --- Sorting ---

function releaseDateRank(val, ascending) {
  if (!val || String(val).trim() === "") return { group: ascending ? 2 : -1, key: "" };
  const s = String(val).trim();
  if (s.toUpperCase() === "TBD") return { group: ascending ? 1 : 0, key: "9999-99-99" };
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return { group: 0, key: s };
  if (/^\d{4}$/.test(s)) return { group: 0, key: `${s}-00-00` };
  return { group: ascending ? 1 : 0, key: s };
}

function sortGames(games, sortCfg) {
  const { key, dir } = sortCfg;
  const asc = dir === "ascending";
  const factor = asc ? 1 : -1;

  return [...games].sort((a, b) => {
    if (key === "release_date") {
      const ra = releaseDateRank(a.release_date, asc);
      const rb = releaseDateRank(b.release_date, asc);
      if (ra.group !== rb.group) return ra.group - rb.group;
      const cmp = ra.key.localeCompare(rb.key);
      if (cmp !== 0) return factor * cmp;
      return collator.compare(a.title || "", b.title || "");
    }
    if (key === "played") {
      const diff = (a.played ? 1 : 0) - (b.played ? 1 : 0);
      if (diff !== 0) return factor * diff;
      return collator.compare(a.title || "", b.title || "");
    }
    if (key === "date_played" || key === "date_skipped") {
      const va = a[key] || "";
      const vb = b[key] || "";
      if (!va && vb) return 1;
      if (va && !vb) return -1;
      const cmp = va.localeCompare(vb);
      if (cmp !== 0) return factor * cmp;
      return collator.compare(a.title || "", b.title || "");
    }
    const va = a[key] || "";
    const vb = b[key] || "";
    if (!va && vb) return 1;
    if (va && !vb) return -1;
    const cmp = collator.compare(String(va), String(vb));
    if (cmp !== 0) return factor * cmp;
    return collator.compare(a.title || "", b.title || "");
  });
}

// --- Column Definitions per View ---

function columnsForView() {
  if (state.view === "inbox") {
    return [
      { key: "title", label: "Title", sortable: true },
      { key: "platform", label: "Platform", sortable: true },
      { key: "release_date", label: "Release Date", sortable: true },
      { key: "genre_tags", label: "Genre / Tags", sortable: true },
      { key: "notes", label: "Notes", sortable: false },
      { key: "link", label: "Link", sortable: false },
      { key: "actions", label: "Triage", sortable: false },
    ];
  }
  if (state.view === "played") {
    return [
      { key: "title", label: "Title", sortable: true },
      { key: "platform", label: "Platform", sortable: true },
      { key: "date_played", label: "Date Played", sortable: true },
      { key: "genre_tags", label: "Genre / Tags", sortable: true },
      { key: "notes", label: "Notes", sortable: false },
      { key: "link", label: "Link", sortable: false },
      { key: "actions", label: "Actions", sortable: false },
    ];
  }
  if (state.view === "skipped") {
    return [
      { key: "title", label: "Title", sortable: true },
      { key: "date_skipped", label: "Date Skipped", sortable: true },
      { key: "actions", label: "Actions", sortable: false },
    ];
  }
  if (state.view === "to_play" || state.view === "playing") {
    return [
      { key: "title", label: "Title", sortable: true },
      { key: "platform", label: "Platform", sortable: true },
      { key: "release_date", label: "Release Date", sortable: true },
      { key: "genre_tags", label: "Genre / Tags", sortable: true },
      { key: "played", label: "Played?", sortable: true },
      { key: "notes", label: "Notes", sortable: false },
      { key: "link", label: "Link", sortable: false },
      { key: "actions", label: "Actions", sortable: false },
    ];
  }
  if (state.view === "all") {
    return [
      { key: "title", label: "Title", sortable: true },
      { key: "status", label: "Status", sortable: true },
      { key: "platform", label: "Platform", sortable: true },
      { key: "release_date", label: "Release Date", sortable: true },
      { key: "played", label: "Played?", sortable: true },
      { key: "date_played", label: "Date Played", sortable: true },
      { key: "notes", label: "Notes", sortable: false },
      { key: "link", label: "Link", sortable: false },
      { key: "actions", label: "Actions", sortable: false },
    ];
  }
  // collections
  return [
    { key: "title", label: "Title", sortable: true },
    { key: "platform", label: "Platform", sortable: true },
    { key: "release_date", label: "Release Date", sortable: true },
    { key: "genre_tags", label: "Genre / Tags", sortable: true },
    { key: "played", label: "Played?", sortable: true },
    { key: "date_played", label: "Date Played", sortable: true },
    { key: "notes", label: "Notes", sortable: false },
    { key: "link", label: "Link", sortable: false },
    { key: "actions", label: "Actions", sortable: false },
  ];
}

// --- View Content Rendering (Table & Grid) ---

function renderCurrentViewContent() {
  if (state.view === "skipped") {
    els.gamesGrid.hidden = true;
    els.tableWrapper.hidden = false;
    renderTable();
    return;
  }
  const mode = activeDisplayMode();
  if (mode === "grid") {
    renderGrid();
  } else {
    els.gamesGrid.hidden = true;
    els.tableWrapper.hidden = false;
    renderTable();
  }
}

function makeTableThumbPlaceholder() {
  const ph = document.createElement("div");
  ph.className = "table-thumb-placeholder";
  ph.setAttribute("aria-hidden", "true");
  ph.textContent = "—";
  return ph;
}

function makeGridFallback(game) {
  const fb = document.createElement("div");
  fb.className = "cover-card-fallback";
  const t = document.createElement("span");
  t.className = "cover-card-fallback-title";
  t.textContent = game.title;
  fb.appendChild(t);
  if (game.platform) {
    const p = document.createElement("span");
    p.className = "pill pill-platform";
    p.textContent = game.platform;
    fb.appendChild(p);
  }
  return fb;
}

function buildCoverCard(game, idx) {
  const article = document.createElement("article");
  article.className = "cover-card";
  article.dataset.gameId = String(game.id);

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "cover-card-btn";
  const ariaParts = [game.title];
  if (game.platform) ariaParts.push(game.platform);
  if (game.played && (isCollectionView() || state.view === "all")) ariaParts.push("played");
  else if (game.status === "playing" && (isCollectionView() || state.view === "all")) {
    ariaParts.push("currently playing");
  }
  btn.setAttribute("aria-label", `Edit ${ariaParts.join(", ")}`);
  btn.title = game.platform ? `${game.title} (${game.platform})` : game.title;
  btn.addEventListener("click", () => openGameDialog(game));

  const coverUrl = safeCoverUrl(game.cover_url);
  if (coverUrl) {
    const img = document.createElement("img");
    img.className = "cover-card-img";
    img.src = coverUrl;
    img.alt = "";
    img.width = 264;
    img.height = 374;
    if (idx >= 18) img.loading = "lazy";
    img.addEventListener("error", () => {
      img.replaceWith(makeGridFallback(game));
    });
    btn.appendChild(img);

    const overlay = document.createElement("div");
    overlay.className = "cover-card-overlay";
    const oTitle = document.createElement("span");
    oTitle.className = "cover-card-overlay-title";
    oTitle.textContent = game.title;
    overlay.appendChild(oTitle);
    if (game.platform) {
      const oMeta = document.createElement("span");
      oMeta.className = "cover-card-overlay-meta";
      oMeta.textContent = game.platform;
      overlay.appendChild(oMeta);
    }
    btn.appendChild(overlay);
  } else {
    btn.appendChild(makeGridFallback(game));
  }

  if (game.played && (isCollectionView() || state.view === "all")) {
    const badge = document.createElement("span");
    badge.className = "cover-card-played-badge";
    badge.setAttribute("aria-hidden", "true");
    badge.innerHTML =
      '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
    btn.appendChild(badge);
  } else if (game.status === "playing" && (isCollectionView() || state.view === "all")) {
    const badge = document.createElement("span");
    badge.className = "cover-card-playing-badge";
    badge.setAttribute("aria-hidden", "true");
    badge.innerHTML =
      '<svg viewBox="0 0 24 24" width="11" height="11" fill="currentColor" stroke="none"><polygon points="6 4 20 12 6 20 6 4"/></svg>';
    btn.appendChild(badge);
  }

  article.appendChild(btn);
  return article;
}

// --- Bulk Selection & Actions ---

function supportsBulkSelection() {
  return state.view !== "skipped" && activeDisplayMode() === "table";
}

function isPopoverOpen(el) {
  if (!el) return false;
  try {
    return el.matches(":popover-open");
  } catch (_) {
    return false;
  }
}

function anyPopoverOpen() {
  try {
    return document.querySelector("[popover]:popover-open") !== null;
  } catch (_) {
    return false;
  }
}

function closeBulkPopovers() {
  for (const pop of [els.bulkStatusPopover, els.bulkCollectionsPopover]) {
    if (pop && isPopoverOpen(pop) && typeof pop.hidePopover === "function") {
      try {
        pop.hidePopover();
      } catch (_) {}
    }
  }
}

function pruneSelectionToVisible() {
  if (!supportsBulkSelection()) {
    state.selectedIds.clear();
    state.lastSelectedId = null;
    closeBulkPopovers();
    return;
  }
  const visibleIds = new Set(state.games.map((g) => g.id));
  for (const id of [...state.selectedIds]) {
    if (!visibleIds.has(id)) state.selectedIds.delete(id);
  }
  if (state.lastSelectedId !== null && !visibleIds.has(state.lastSelectedId)) {
    state.lastSelectedId = null;
  }
  if (state.selectedIds.size === 0) {
    closeBulkPopovers();
  }
}

function syncSelectionUI() {
  const selectable = supportsBulkSelection();
  const visibleIds = selectable ? state.lastRenderedIds : [];
  const selectedCount = selectable ? state.selectedIds.size : 0;

  if (els.bulkBar) {
    const showBar = selectable && selectedCount > 0;
    els.bulkBar.hidden = !showBar;
    if (els.filterBar) els.filterBar.hidden = showBar;
    if (!showBar) closeBulkPopovers();
  }
  if (els.bulkCount) {
    els.bulkCount.textContent = `${selectedCount} selected`;
  }

  for (const btn of [
    els.btnBulkStatus,
    els.btnBulkCollections,
    els.btnBulkSkip,
    els.btnBulkDelete,
    els.btnBulkClear,
  ]) {
    if (btn) btn.disabled = state.bulkBusy;
  }
  if (els.bulkStatusPopover) {
    for (const item of els.bulkStatusPopover.querySelectorAll("button")) {
      item.disabled = state.bulkBusy;
    }
  }

  const selectAll = document.getElementById("select-all-checkbox");
  if (selectAll) {
    selectAll.disabled = visibleIds.length === 0 || state.bulkBusy;
    const selectedVisible = visibleIds.filter((id) => state.selectedIds.has(id)).length;
    selectAll.checked = visibleIds.length > 0 && selectedVisible === visibleIds.length;
    selectAll.indeterminate = selectedVisible > 0 && selectedVisible < visibleIds.length;
  }

  if (els.tbody) {
    for (const tr of els.tbody.querySelectorAll("tr[data-game-id]")) {
      const id = Number(tr.dataset.gameId);
      const checked = selectable && state.selectedIds.has(id);
      tr.classList.toggle("is-selected", checked);
      const cb = tr.querySelector("td.col-select input[type='checkbox']");
      if (cb) {
        cb.checked = checked;
        cb.disabled = state.bulkBusy;
      }
    }
  }

  if (isPopoverOpen(els.bulkCollectionsPopover)) {
    renderBulkCollectionsPopover();
  }
}

function clearSelection({ announce = false } = {}) {
  state.selectedIds.clear();
  state.lastSelectedId = null;
  closeBulkPopovers();
  syncSelectionUI();
  if (announce && els.bulkStatus) {
    els.bulkStatus.textContent = "Selection cleared";
  }
}

function handleRowCheckboxClick(game, checkbox, event) {
  const nextChecked = checkbox.checked;
  if (event.shiftKey && state.lastSelectedId !== null) {
    const startIdx = state.lastRenderedIds.indexOf(state.lastSelectedId);
    const endIdx = state.lastRenderedIds.indexOf(game.id);
    if (startIdx !== -1 && endIdx !== -1) {
      const [lo, hi] = startIdx <= endIdx ? [startIdx, endIdx] : [endIdx, startIdx];
      for (let i = lo; i <= hi; i += 1) {
        const id = state.lastRenderedIds[i];
        if (nextChecked) state.selectedIds.add(id);
        else state.selectedIds.delete(id);
      }
      const sel = window.getSelection && window.getSelection();
      if (sel && typeof sel.removeAllRanges === "function") sel.removeAllRanges();
    } else if (nextChecked) {
      state.selectedIds.add(game.id);
    } else {
      state.selectedIds.delete(game.id);
    }
  } else if (nextChecked) {
    state.selectedIds.add(game.id);
  } else {
    state.selectedIds.delete(game.id);
  }
  state.lastSelectedId = game.id;
  syncSelectionUI();
}

function positionPopoverFallback(popover, trigger) {
  if (!popover || !trigger || CSS.supports("position-area", "block-end")) return;
  const t = trigger.getBoundingClientRect();
  const m = popover.getBoundingClientRect();
  const below = t.bottom + 4 + m.height <= window.innerHeight;
  const top = below ? t.bottom + 4 : Math.max(8, t.top - m.height - 4);
  const left = Math.max(8, Math.min(t.left, window.innerWidth - m.width - 8));
  popover.style.top = `${top}px`;
  popover.style.left = `${left}px`;
}

function selectedGamesList() {
  return state.games.filter((g) => state.selectedIds.has(g.id));
}

function renderBulkCollectionsPopover() {
  if (!els.bulkCollectionsBody) return;
  els.bulkCollectionsBody.replaceChildren();

  const allCollections = (state.stats && state.stats.collections) || [];
  if (allCollections.length === 0) {
    const empty = document.createElement("div");
    empty.className = "bulk-popover-empty";
    empty.textContent = "No collections yet.";
    els.bulkCollectionsBody.appendChild(empty);
    return;
  }

  const inCollection = isCollectionView();
  const currentSlug = inCollection ? activeCollectionSlug() : null;
  const currentMeta = inCollection ? activeCollectionMeta() : null;
  const modes = inCollection ? ["move", "add", "remove"] : ["add", "remove"];
  if (!modes.includes(state.bulkCollectionMode)) {
    state.bulkCollectionMode = modes[0];
  }

  // Segmented mode toggle
  const tabs = document.createElement("div");
  tabs.className = "bulk-mode-tabs";
  tabs.setAttribute("role", "group");
  tabs.setAttribute("aria-label", "Collection action mode");
  for (const mode of modes) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = state.bulkCollectionMode === mode ? "bulk-mode-btn active" : "bulk-mode-btn";
    btn.setAttribute("aria-pressed", String(state.bulkCollectionMode === mode));
    btn.textContent = mode === "move" ? "Move" : mode === "add" ? "Add" : "Remove";
    btn.addEventListener("click", () => {
      state.bulkCollectionMode = mode;
      renderBulkCollectionsPopover();
    });
    tabs.appendChild(btn);
  }
  els.bulkCollectionsBody.appendChild(tabs);

  const list = document.createElement("div");
  list.className = "bulk-popover-list";
  const selectedGames = selectedGamesList();
  const totalSelected = selectedGames.length;

  if (state.bulkCollectionMode === "remove") {
    const counts = new Map();
    for (const g of selectedGames) {
      for (const c of g.collections || []) {
        counts.set(c.slug, (counts.get(c.slug) || 0) + 1);
      }
    }
    const matchingCols = allCollections.filter((c) => counts.has(c.slug));
    if (matchingCols.length === 0) {
      const empty = document.createElement("div");
      empty.className = "bulk-popover-empty";
      empty.textContent = "Selected games are not in any collections.";
      list.appendChild(empty);
    } else {
      for (const col of matchingCols) {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "bulk-popover-item";
        item.disabled = state.bulkBusy;
        const nameSpan = document.createElement("span");
        nameSpan.className = "bulk-popover-item-name";
        nameSpan.textContent = col.name;
        const countSpan = document.createElement("span");
        countSpan.className = "bulk-popover-count";
        countSpan.textContent = `(${counts.get(col.slug)}/${totalSelected})`;
        item.append(nameSpan, countSpan);
        item.addEventListener("click", () =>
          runBulkAction(
            { action: "remove_collection", collection: col.slug },
            (res) =>
              res.changed === 1
                ? `Removed 1 game from "${col.name}"`
                : `Removed ${res.changed} games from "${col.name}"`
          )
        );
        list.appendChild(item);
      }
    }
  } else {
    const candidates = inCollection
      ? allCollections.filter((c) => c.slug !== currentSlug)
      : allCollections;
    if (candidates.length === 0) {
      const empty = document.createElement("div");
      empty.className = "bulk-popover-empty";
      empty.textContent = "No other collections yet.";
      list.appendChild(empty);
    } else {
      for (const col of candidates) {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "bulk-popover-item";
        item.disabled = state.bulkBusy;
        const nameSpan = document.createElement("span");
        nameSpan.className = "bulk-popover-item-name";
        nameSpan.textContent = col.name;
        item.appendChild(nameSpan);
        item.addEventListener("click", () => {
          if (state.bulkCollectionMode === "move" && inCollection) {
            const fromName = currentMeta ? currentMeta.name : currentSlug;
            runBulkAction(
              {
                action: "move_collection",
                from_collection: currentSlug,
                collection: col.slug,
              },
              (res) =>
                res.changed === 1
                  ? `Moved 1 game from "${fromName}" to "${col.name}"`
                  : `Moved ${res.changed} games from "${fromName}" to "${col.name}"`
            );
          } else {
            runBulkAction(
              { action: "add_collection", collection: col.slug },
              (res) =>
                res.changed === 1
                  ? `Added 1 game to "${col.name}"`
                  : `Added ${res.changed} games to "${col.name}"`
            );
          }
        });
        list.appendChild(item);
      }
    }
  }

  els.bulkCollectionsBody.appendChild(list);

  if (inCollection && currentMeta) {
    const divider = document.createElement("hr");
    divider.className = "bulk-popover-divider";
    const quickRemove = document.createElement("button");
    quickRemove.type = "button";
    quickRemove.className = "bulk-popover-item bulk-popover-item-danger";
    quickRemove.disabled = state.bulkBusy;
    const labelSpan = document.createElement("span");
    labelSpan.className = "bulk-popover-item-name";
    labelSpan.textContent = `Remove from "${currentMeta.name}"`;
    quickRemove.appendChild(labelSpan);
    quickRemove.addEventListener("click", () =>
      runBulkAction(
        { action: "remove_collection", collection: currentSlug },
        (res) =>
          res.changed === 1
            ? `Removed 1 game from "${currentMeta.name}"`
            : `Removed ${res.changed} games from "${currentMeta.name}"`
      )
    );
    els.bulkCollectionsBody.append(divider, quickRemove);
  }
}

async function runBulkAction(payload, formatSuccessMessage) {
  const ids = [...state.selectedIds];
  if (state.bulkBusy || ids.length === 0) return;
  closeBulkPopovers();
  state.bulkBusy = true;
  syncSelectionUI();

  try {
    const res = await apiFetch("/api/games/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ game_ids: ids, ...payload }),
    });
    let msg = formatSuccessMessage(res);
    if (Array.isArray(res.missing_ids) && res.missing_ids.length > 0) {
      msg += ` (${res.missing_ids.length} already removed)`;
    }
    showToast(msg);
    if (els.bulkStatus) els.bulkStatus.textContent = msg;
    state.selectedIds.clear();
    state.lastSelectedId = null;
    await refreshAll();
  } catch (err) {
    const errMsg = err.message || "Bulk action failed";
    showToast(errMsg, true);
    if (els.bulkStatus) els.bulkStatus.textContent = errMsg;
  } finally {
    state.bulkBusy = false;
    syncSelectionUI();
  }
}

function renderGrid() {
  const sortCfg = sortKeyForView(state.view);
  const sorted = sortGames(state.games, sortCfg);
  state.lastRenderedIds = [];
  els.gamesGrid.replaceChildren();

  if (sorted.length === 0) {
    els.gamesGrid.hidden = true;
    els.tableWrapper.hidden = false;
    els.table.hidden = true;
    els.emptyState.hidden = false;
    renderEmptyState();
    syncSelectionUI();
    return;
  }

  els.tableWrapper.hidden = true;
  els.emptyState.hidden = true;
  els.gamesGrid.hidden = false;

  const frag = document.createDocumentFragment();
  sorted.forEach((game, idx) => {
    frag.appendChild(buildCoverCard(game, idx));
  });
  els.gamesGrid.appendChild(frag);
  syncSelectionUI();
}

// --- Table Rendering ---

function renderTable() {
  const cols = columnsForView();
  const sortCfg = sortKeyForView(state.view);
  const selectable = supportsBulkSelection();

  els.table.classList.toggle("has-selection", selectable);

  // Header
  const headTr = document.createElement("tr");
  if (selectable) {
    const selTh = document.createElement("th");
    selTh.scope = "col";
    selTh.className = "col-select";
    const selectAll = document.createElement("input");
    selectAll.type = "checkbox";
    selectAll.id = "select-all-checkbox";
    selectAll.setAttribute("aria-label", "Select all visible games");
    selectAll.addEventListener("click", () => {
      if (state.lastRenderedIds.length === 0) return;
      const allSelected = state.lastRenderedIds.every((id) => state.selectedIds.has(id));
      if (allSelected) {
        state.selectedIds.clear();
        state.lastSelectedId = null;
      } else {
        for (const id of state.lastRenderedIds) state.selectedIds.add(id);
      }
      syncSelectionUI();
      if (els.bulkStatus) {
        els.bulkStatus.textContent = allSelected
          ? "Selection cleared"
          : `${state.selectedIds.size} selected`;
      }
    });
    selTh.appendChild(selectAll);
    headTr.appendChild(selTh);
  }
  for (const col of cols) {
    const th = document.createElement("th");
    th.scope = "col";
    if (col.key === "title" && selectable) {
      th.className = "col-title-head";
    }
    if (col.sortable) {
      if (sortCfg.key === col.key) {
        th.setAttribute("aria-sort", sortCfg.dir);
      }
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = col.label;
      btn.setAttribute("aria-description", "Sortable");
      btn.dataset.sortKey = col.key;
      btn.addEventListener("click", () => handleSort(col.key, col.label));
      th.appendChild(btn);
    } else {
      th.textContent = col.label;
    }
    headTr.appendChild(th);
  }
  els.thead.replaceChildren(headTr);

  // Rows
  const sorted = sortGames(state.games, sortCfg);
  state.lastRenderedIds = selectable ? sorted.map((g) => g.id) : [];
  els.tbody.replaceChildren();

  if (sorted.length === 0) {
    els.table.hidden = true;
    els.emptyState.hidden = false;
    renderEmptyState();
    syncSelectionUI();
    return;
  }

  els.table.hidden = false;
  els.emptyState.hidden = true;

  const frag = document.createDocumentFragment();
  sorted.forEach((game, idx) => {
    frag.appendChild(buildRow(game, cols, idx, selectable));
  });
  els.tbody.appendChild(frag);
  syncSelectionUI();
}

function handleSort(key, label) {
  const current = sortKeyForView(state.view);
  const nextDir =
    current.key === key && current.dir === "ascending" ? "descending" : "ascending";
  state.sortByView[state.view] = { key, dir: nextDir };
  renderCurrentViewContent();
  els.sortStatus.textContent = `Sorted by ${label}, ${nextDir}, ${state.games.length} rows`;
}

function renderEmptyState() {
  els.emptyState.replaceChildren();
  const h = document.createElement("h2");
  const p = document.createElement("p");
  const hasFilters = Boolean(
    state.filters.q.trim() ||
      state.filters.platform ||
      state.filters.status ||
      state.filters.played
  );
  if (hasFilters) {
    h.textContent = "No matching games";
    p.textContent = "Try adjusting or clearing your search and filters.";
  } else if (state.view === "inbox") {
    h.textContent = "Inbox is empty";
    p.textContent = "Click Import JSON / CSV to drop in a weekly Monday batch, or + Add Game.";
  } else if (state.view === "playing") {
    h.textContent = "Not playing anything right now";
    p.textContent = "Click Playing on any game in To Play, Inbox, or a Collection to track it here.";
  } else if (state.view === "played") {
    h.textContent = "No played games yet";
    p.textContent = "Check Played? on any game in Currently Playing, To Play, or a Collection to archive it here.";
  } else if (isCollectionView()) {
    h.textContent = "No games in this collection yet";
    p.textContent = "Edit any game or import a batch targeting this collection to add games.";
  } else {
    h.textContent = "No games here yet";
    p.textContent = "Add a game or move items here from another view.";
  }
  els.emptyState.append(h, p);
}

function buildRow(game, cols, rowIndex = 0, selectable = false) {
  const tr = document.createElement("tr");
  tr.dataset.gameId = String(game.id);
  if (game.played && state.view !== "inbox" && state.view !== "skipped" && state.view !== "played") {
    tr.classList.add("is-played");
  }
  if (selectable && state.selectedIds.has(game.id)) {
    tr.classList.add("is-selected");
  }

  if (selectable) {
    const selTd = document.createElement("td");
    selTd.className = "col-select";
    const label = document.createElement("label");
    label.className = "select-cell-label";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = state.selectedIds.has(game.id);
    cb.disabled = state.bulkBusy;
    cb.setAttribute("aria-label", `Select ${game.title}`);
    cb.addEventListener("click", (e) => handleRowCheckboxClick(game, cb, e));
    const cardLabel = document.createElement("span");
    cardLabel.className = "select-card-label";
    cardLabel.textContent = "Select";
    label.append(cb, cardLabel);
    selTd.appendChild(label);
    tr.appendChild(selTd);
  }

  for (const col of cols) {
    if (col.key === "title") {
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "col-title";

      const wrap = document.createElement("div");
      wrap.className = "title-cell-wrap";

      if (state.view !== "skipped") {
        const coverUrl = safeCoverUrl(game.cover_url);
        if (coverUrl) {
          const thumb = document.createElement("img");
          thumb.className = "table-thumb";
          thumb.src = coverUrl;
          thumb.alt = "";
          thumb.width = 30;
          thumb.height = 40;
          if (rowIndex >= 12) thumb.loading = "lazy";
          thumb.addEventListener("error", () => {
            thumb.replaceWith(makeTableThumbPlaceholder());
          });
          wrap.appendChild(thumb);
        } else {
          wrap.appendChild(makeTableThumbPlaceholder());
        }
      }

      const inner = document.createElement("div");
      inner.className = "title-cell-inner";

      const titleRow = document.createElement("div");
      titleRow.className = "title-text-row";
      const span = document.createElement("span");
      span.className = "title-text";
      span.textContent = game.title;
      titleRow.appendChild(span);

      if (game.edition_key) {
        const ed = document.createElement("span");
        ed.className = "edition-tag";
        ed.textContent = game.edition_key;
        titleRow.appendChild(ed);
      }
      inner.appendChild(titleRow);

      // Status / collection badges
      const badges = [];
      if (
        isCollectionView() &&
        (game.status === "playing" ||
          game.status === "to_play" ||
          game.status === "skipped" ||
          game.status === "inbox")
      ) {
        const p = document.createElement("span");
        p.className = `pill pill-status-${game.status}`;
        p.textContent = statusLabel(game.status);
        badges.push(p);
      }
      if (game.collections && game.collections.length > 0 && !isCollectionView()) {
        for (const c of game.collections) {
          const p = document.createElement("span");
          p.className = "pill pill-collection";
          p.textContent = c.name;
          badges.push(p);
        }
      }
      if (badges.length > 0) {
        const br = document.createElement("div");
        br.className = "badge-row";
        for (const b of badges) br.appendChild(b);
        inner.appendChild(br);
      }

      wrap.appendChild(inner);
      th.appendChild(wrap);
      tr.appendChild(th);
      continue;
    }

    const td = document.createElement("td");
    td.dataset.label = col.label;

    if (col.key === "status") {
      const p = document.createElement("span");
      p.className = `pill pill-status-${game.status || "unassigned"}`;
      p.textContent = statusLabel(game.status);
      td.appendChild(p);
    } else if (col.key === "platform") {
      if (game.platform) {
        const p = document.createElement("span");
        p.className = "pill pill-platform";
        p.textContent = game.platform;
        td.appendChild(p);
      } else {
        td.textContent = "—";
      }
    } else if (col.key === "release_date") {
      td.className = "col-release";
      td.appendChild(makeInlineEditable(game, "release_date", "Set date"));
    } else if (col.key === "genre_tags") {
      td.className = "col-genre";
      td.textContent = game.genre_tags || "—";
    } else if (col.key === "played") {
      td.className = "col-played";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = Boolean(game.played);
      cb.setAttribute("aria-label", `Mark ${game.title} as played`);
      cb.addEventListener("change", () => {
        if (cb.checked) {
          patchGame(game.id, { played: true }, `Moved "${game.title}" to Played`);
        } else {
          const hasCols = game.collections && game.collections.length > 0;
          const msg = hasCols
            ? `Unmarked "${game.title}" as played`
            : `Moved "${game.title}" back to To Play`;
          patchGame(game.id, { played: false }, msg);
        }
      });
      td.appendChild(cb);
    } else if (col.key === "date_played") {
      td.className = "col-date-played";
      const inp = document.createElement("input");
      inp.type = "date";
      inp.value = game.date_played || "";
      inp.setAttribute("aria-label", `Date played for ${game.title}`);
      inp.addEventListener("change", () => {
        const val = inp.value || null;
        const body = val ? { played: true, date_played: val } : { date_played: null };
        patchGame(game.id, body, "Updated date played");
      });
      td.appendChild(inp);
    } else if (col.key === "date_skipped") {
      td.className = "col-date-skipped";
      td.textContent = game.date_skipped || "—";
    } else if (col.key === "notes") {
      td.className = "col-notes";
      td.appendChild(makeInlineEditable(game, "notes", "Add note"));
    } else if (col.key === "link") {
      td.className = "col-link";
      const href = safeExternalUrl(game.link);
      if (href) {
        const a = document.createElement("a");
        a.className = "link-btn";
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = "Open ↗";
        td.appendChild(a);
      } else {
        td.textContent = "—";
      }
    } else if (col.key === "actions") {
      td.className = "col-actions";
      td.appendChild(buildRowActions(game));
    }

    tr.appendChild(td);
  }

  return tr;
}

function buildRowActions(game) {
  const wrap = document.createElement("div");
  wrap.className = "row-actions";

  if (state.view === "inbox") {
    const toPlayBtn = makeActionBtn("To Play", "btn btn-sm btn-success", () =>
      patchGame(game.id, { status: "to_play" }, `Moved "${game.title}" to To Play`)
    );
    const playingBtn = makeActionBtn("Playing", "btn btn-sm btn-playing", () =>
      patchGame(game.id, { status: "playing" }, `Moved "${game.title}" to Currently Playing`)
    );
    const playedBtn = makeActionBtn("Played", "btn btn-sm", () =>
      patchGame(game.id, { status: "played" }, `Moved "${game.title}" to Played`)
    );
    const skipBtn = makeActionBtn("Skip", "btn btn-sm", () =>
      skipGame(game.id, game.title)
    );
    wrap.append(toPlayBtn, playingBtn, playedBtn, skipBtn);
  } else if (state.view === "playing") {
    const toPlayBtn = makeActionBtn("→ To Play", "btn btn-sm btn-success", () =>
      patchGame(game.id, { status: "to_play" }, `Moved "${game.title}" to To Play`)
    );
    const skipBtn = makeActionBtn("Skip", "btn btn-sm btn-ghost", () =>
      skipGame(game.id, game.title)
    );
    wrap.append(toPlayBtn, skipBtn);
  } else if (state.view === "to_play") {
    const playingBtn = makeActionBtn("Playing", "btn btn-sm btn-playing", () =>
      patchGame(game.id, { status: "playing" }, `Moved "${game.title}" to Currently Playing`)
    );
    const skipBtn = makeActionBtn("Skip", "btn btn-sm btn-ghost", () =>
      skipGame(game.id, game.title)
    );
    const inboxBtn = makeActionBtn("→ Inbox", "btn btn-sm btn-ghost", () =>
      patchGame(game.id, { status: "inbox" }, `Moved "${game.title}" to Inbox`)
    );
    wrap.append(playingBtn, inboxBtn, skipBtn);
  } else if (state.view === "played") {
    const toInboxBtn = makeActionBtn("→ Inbox", "btn btn-sm", () =>
      patchGame(game.id, { status: "inbox" }, `Moved "${game.title}" to Inbox`)
    );
    const toPlayBtn = makeActionBtn("→ To Play", "btn btn-sm btn-success", () =>
      patchGame(game.id, { status: "to_play" }, `Moved "${game.title}" to To Play`)
    );
    const toPlayingBtn = makeActionBtn("→ Playing", "btn btn-sm btn-playing", () =>
      patchGame(game.id, { status: "playing" }, `Moved "${game.title}" to Currently Playing`)
    );
    wrap.append(toInboxBtn, toPlayBtn, toPlayingBtn);
  } else if (state.view === "skipped") {
    const toInboxBtn = makeActionBtn("→ Inbox", "btn btn-sm", () =>
      restoreIgnored(game.id, "inbox", `Restored "${game.title}" to Inbox`)
    );
    const toPlayBtn = makeActionBtn("→ To Play", "btn btn-sm btn-success", () =>
      restoreIgnored(game.id, "to_play", `Restored "${game.title}" to To Play`)
    );
    const forgetBtn = makeActionBtn("Forget", "btn btn-sm btn-ghost", () =>
      forgetIgnored(game.id, game.title)
    );
    wrap.append(toInboxBtn, toPlayBtn, forgetBtn);
  } else if (isCollectionView()) {
    const slug = activeCollectionSlug();
    if (game.status !== "playing") {
      const addPlayingBtn = makeActionBtn("+ Playing", "btn btn-sm btn-playing", () =>
        patchGame(game.id, { status: "playing" }, `Moved "${game.title}" to Currently Playing`)
      );
      wrap.appendChild(addPlayingBtn);
    }
    if (game.status !== "to_play") {
      const addTpBtn = makeActionBtn("+ To Play", "btn btn-sm btn-success", () =>
        patchGame(game.id, { status: "to_play" }, `Added "${game.title}" to To Play`)
      );
      wrap.appendChild(addTpBtn);
    }
    const removeBtn = makeActionBtn("Remove", "btn btn-sm btn-ghost", async () => {
      try {
        await apiFetch(`/api/collections/${encodeURIComponent(slug)}/games/${game.id}`, {
          method: "DELETE",
        });
        showToast(`Removed "${game.title}" from collection`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
    removeBtn.title = "Remove from this collection (keeps game in library)";
    wrap.appendChild(removeBtn);
  }

  if (state.view !== "skipped") {
    const editBtn = makeActionBtn("Edit", "btn btn-sm", () => openGameDialog(game));
    wrap.appendChild(editBtn);
  }
  return wrap;
}

function makeActionBtn(label, className, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.textContent = label;
  btn.addEventListener("click", onClick);
  return btn;
}

// --- Inline Editing ---

function makeInlineEditable(game, field, placeholder) {
  const span = document.createElement("span");
  span.className = "editable-cell";
  span.tabIndex = 0;
  span.role = "button";
  span.title = `Click to edit ${field.replace("_", " ")}`;

  const current = game[field] || "";
  if (current) {
    span.textContent = current;
  } else {
    const ph = document.createElement("span");
    ph.className = "editable-placeholder";
    ph.textContent = placeholder;
    span.appendChild(ph);
  }

  const startEdit = () => {
    const input = document.createElement("input");
    input.type = "text";
    input.className = "inline-editor";
    input.value = current;
    input.placeholder = field === "release_date" ? "YYYY-MM-DD / YYYY / TBD" : "Add note…";
    let finished = false;

    const finish = async (save) => {
      if (finished) return;
      finished = true;
      const nextVal = input.value.trim() || null;
      if (save && nextVal !== (current || null)) {
        await patchGame(game.id, { [field]: nextVal }, "Saved");
      } else {
        renderCurrentViewContent();
      }
    };

    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        finish(true);
      } else if (e.key === "Escape") {
        e.preventDefault();
        finish(false);
      }
    });
    input.addEventListener("blur", () => finish(true));

    span.replaceWith(input);
    input.focus();
    input.select();
  };

  span.addEventListener("click", startEdit);
  span.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      startEdit();
    }
  });
  return span;
}

async function patchGame(gameId, body, toastMsg) {
  try {
    await apiFetch(`/api/games/${gameId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (toastMsg) showToast(toastMsg);
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
    await loadGames();
  }
}

async function skipGame(gameId, title) {
  try {
    await apiFetch(`/api/games/${gameId}/skip`, { method: "POST" });
    showToast(`Skipped "${title}"`);
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
    await loadGames();
  }
}

async function restoreIgnored(ignoredId, targetStatus, toastMsg) {
  try {
    await apiFetch(`/api/ignored/${ignoredId}/restore`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: targetStatus }),
    });
    if (toastMsg) showToast(toastMsg);
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
    await loadGames();
  }
}

async function forgetIgnored(ignoredId, title) {
  const ok = await confirmAction({
    title: "Forget Skipped Game",
    message: `Remove "${title}" from Skipped? Future imports and scans may suggest it again.`,
    okLabel: "Forget",
  });
  if (!ok) return;
  try {
    await apiFetch(`/api/ignored/${ignoredId}`, { method: "DELETE" });
    showToast(`Forgot "${title}"`);
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
  }
}

// --- Add / Edit Game Modal ---

function renderCollectionCheckboxes(selectedSlugs = []) {
  els.gameCollectionsBoxes.replaceChildren();
  const cols = state.stats ? state.stats.collections : [];
  if (cols.length === 0) {
    const empty = document.createElement("span");
    empty.className = "muted";
    empty.textContent = "No collections yet.";
    els.gameCollectionsBoxes.appendChild(empty);
    return;
  }
  const selectedSet = new Set(selectedSlugs);
  for (const col of cols) {
    const label = document.createElement("label");
    label.className = "chip-check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = col.slug;
    cb.checked = selectedSet.has(col.slug);
    const txt = document.createElement("span");
    txt.textContent = col.name;
    label.append(cb, txt);
    els.gameCollectionsBoxes.appendChild(label);
  }
}

function revokePendingPreviewUrl() {
  if (state.pendingPreviewObjectUrl) {
    URL.revokeObjectURL(state.pendingPreviewObjectUrl);
    state.pendingPreviewObjectUrl = null;
  }
}

function renderCoverPreview(url, sourceLabel = null) {
  els.gameCoverPreview.replaceChildren();
  const safe = url && (url.startsWith("blob:") ? url : safeCoverUrl(url));
  if (safe) {
    const img = document.createElement("img");
    img.src = safe;
    img.alt = "Cover preview";
    img.addEventListener("error", () => {
      els.gameCoverPreview.textContent = "Preview failed";
    });
    els.gameCoverPreview.appendChild(img);
    els.btnCoverRemove.hidden = false;
  } else {
    els.gameCoverPreview.textContent = "No cover";
    els.btnCoverRemove.hidden = true;
  }

  if (sourceLabel) {
    els.gameCoverSourceHint.textContent = `Source: ${sourceLabel}`;
    els.gameCoverSourceHint.hidden = false;
  } else {
    els.gameCoverSourceHint.hidden = true;
  }
}

function resetCoverSearchPanel() {
  els.coverSearchPanel.hidden = true;
  els.coverSearchStatus.hidden = true;
  els.coverSearchStatus.textContent = "";
  els.coverCandidates.replaceChildren();
}

function resetMetadataLookup() {
  els.metadataSearchInput.value = "";
  els.metadataSearchStatus.hidden = true;
  els.metadataSearchStatus.textContent = "";
  els.metadataCandidates.replaceChildren();
  els.metadataCandidates.hidden = true;
}

function formatLibraryStatusLabel(status) {
  switch (status) {
    case "inbox":
      return "Inbox";
    case "playing":
      return "Currently Playing";
    case "to_play":
      return "To Play";
    case "played":
      return "Played";
    case "skipped":
      return "Skipped";
    default:
      return "Collection";
  }
}

function setPlatformIfValid(platform) {
  if (!platform) {
    els.gamePlatform.value = "";
    return false;
  }
  const hasOption = [...els.gamePlatform.options].some((opt) => opt.value === platform);
  if (hasOption) {
    els.gamePlatform.value = platform;
    return true;
  }
  els.gamePlatform.value = "";
  return false;
}

function openGameDialog(game = null) {
  els.gameFormError.hidden = true;
  els.gameFormError.textContent = "";
  revokePendingPreviewUrl();
  state.pendingCoverAction = null;
  state.pendingExternalMeta = null;
  resetCoverSearchPanel();
  resetMetadataLookup();
  els.gameCoverFile.value = "";

  if (game) {
    state.editingGameId = game.id;
    els.gameDialogTitle.textContent = "Edit Game";
    els.btnSaveGame.textContent = "Save Changes";
    els.btnDeleteGame.hidden = false;
    els.btnCoverAutofetch.hidden = false;
    els.metadataLookupLabel.textContent = "Fill Missing Details";
    els.btnMetadataToggle.hidden = false;
    els.btnMetadataToggle.setAttribute("aria-expanded", "false");
    els.metadataLookupBody.hidden = true;
    els.metadataSearchInput.value = game.title || "";
    els.gameTitle.value = game.title || "";
    els.gamePlatform.value = game.platform || "";
    els.gameReleaseDate.value = game.release_date || "";
    els.gameStatus.value = game.status || "";
    els.gameGenreTags.value = game.genre_tags || "";
    els.gameSourceBatch.value = game.source_batch || "";
    els.gamePlayed.checked = Boolean(game.played);
    els.gameDatePlayed.value = game.date_played || "";
    els.gameNotes.value = game.notes || "";
    els.gameLink.value = game.link || "";
    els.gameEditionKey.value = game.edition_key || "";
    els.gameCoverUrl.value = game.cover_url || "";
    renderCoverPreview(game.cover_url, game.external_source || null);
    renderCollectionCheckboxes((game.collections || []).map((c) => c.slug));
  } else {
    state.editingGameId = null;
    els.gameDialogTitle.textContent = "Add Game";
    els.btnSaveGame.textContent = "Add Game";
    els.btnDeleteGame.hidden = true;
    els.btnCoverAutofetch.hidden = true;
    els.metadataLookupLabel.textContent = "Lookup Game Details";
    els.btnMetadataToggle.hidden = true;
    els.metadataLookupBody.hidden = false;
    els.gameForm.reset();
    renderCoverPreview(null, null);
    // Smart defaults based on active view
    if (state.view === "to_play") {
      els.gameStatus.value = "to_play";
    } else if (state.view === "playing") {
      els.gameStatus.value = "playing";
    } else if (state.view === "played") {
      els.gameStatus.value = "played";
      els.gamePlayed.checked = true;
      els.gameDatePlayed.value = todayISO();
    } else if (isCollectionView()) {
      els.gameStatus.value = "";
    } else {
      els.gameStatus.value = "inbox";
    }
    const defaultCols = isCollectionView() ? [activeCollectionSlug()] : [];
    renderCollectionCheckboxes(defaultCols);
  }

  els.gameDialog.showModal();
  if (game) {
    els.gameTitle.focus();
  } else {
    els.metadataSearchInput.focus();
  }
}

async function runMetadataSearch() {
  const q = els.metadataSearchInput.value.trim() || els.gameTitle.value.trim();
  if (!q) {
    els.metadataSearchStatus.textContent = "Enter a game title to search.";
    els.metadataSearchStatus.hidden = false;
    els.metadataCandidates.hidden = true;
    els.metadataCandidates.replaceChildren();
    return;
  }
  els.metadataSearchInput.value = q;
  els.btnMetadataSearchRun.disabled = true;
  els.metadataSearchStatus.textContent = "Searching…";
  els.metadataSearchStatus.hidden = false;
  els.metadataCandidates.replaceChildren();
  els.metadataCandidates.hidden = true;

  try {
    const params = new URLSearchParams({ q });
    if (els.gamePlatform.value) params.set("platform", els.gamePlatform.value);
    const data = await apiFetch(`/api/metadata/search?${params.toString()}`);
    const list = data.candidates || [];

    if (list.length === 0) {
      els.metadataSearchStatus.textContent = data.igdb_configured
        ? "No matching games found. Try a shorter title."
        : "No Wikipedia matches found (IGDB credentials not loaded).";
      return;
    }

    const modeNote = data.igdb_configured
      ? `${list.length} match(es) — click one to ${state.editingGameId !== null ? "fill blank fields" : "auto-fill"}`
      : `${list.length} Wikipedia match(es) (IGDB not configured) — click one to ${state.editingGameId !== null ? "fill blank fields" : "auto-fill"}`;
    els.metadataSearchStatus.textContent = modeNote;
    els.metadataCandidates.hidden = false;

    for (const cand of list) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "metadata-candidate";
      btn.setAttribute("role", "listitem");

      const safePreview = safeCoverUrl(cand.cover_preview_url || cand.cover_image_url);
      if (safePreview) {
        const img = document.createElement("img");
        img.className = "metadata-candidate-thumb";
        img.src = safePreview;
        img.alt = "";
        img.loading = "lazy";
        btn.appendChild(img);
      } else {
        const emptyThumb = document.createElement("span");
        emptyThumb.className = "metadata-candidate-thumb-empty";
        emptyThumb.textContent = "No art";
        emptyThumb.setAttribute("aria-hidden", "true");
        btn.appendChild(emptyThumb);
      }

      const info = document.createElement("div");
      info.className = "metadata-candidate-info";

      const top = document.createElement("div");
      top.className = "metadata-candidate-top";

      const titleSpan = document.createElement("span");
      titleSpan.className = "metadata-candidate-title";
      titleSpan.textContent = cand.title || "";
      top.appendChild(titleSpan);

      const badges = document.createElement("span");
      badges.className = "metadata-candidate-badges";
      if (cand.existing_game) {
        const libBadge = document.createElement("span");
        libBadge.className = "pill-in-library";
        libBadge.textContent = `In library · ${formatLibraryStatusLabel(cand.existing_game.status)}`;
        badges.appendChild(libBadge);
      }
      if (cand.external_source) {
        const srcBadge = document.createElement("span");
        srcBadge.className = "pill-source";
        srcBadge.textContent = cand.external_source;
        badges.appendChild(srcBadge);
      }
      top.appendChild(badges);
      info.appendChild(top);

      const metaParts = [];
      if (cand.platform) metaParts.push(cand.platform);
      if (cand.release_date) metaParts.push(cand.release_date);
      else if (cand.year) metaParts.push(cand.year);
      if (cand.genre_tags) metaParts.push(cand.genre_tags);
      if (metaParts.length > 0) {
        const metaLine = document.createElement("div");
        metaLine.className = "metadata-candidate-meta";
        metaLine.textContent = metaParts.join(" · ");
        info.appendChild(metaLine);
      }

      if (cand.notes) {
        const summaryLine = document.createElement("div");
        summaryLine.className = "metadata-candidate-summary";
        summaryLine.textContent = cand.notes;
        info.appendChild(summaryLine);
      }

      btn.appendChild(info);
      btn.addEventListener("click", () => applyMetadataCandidate(cand, btn));
      els.metadataCandidates.appendChild(btn);
    }
  } catch (err) {
    els.metadataSearchStatus.textContent = `Search failed: ${err.message}`;
  } finally {
    els.btnMetadataSearchRun.disabled = false;
  }
}

function applyMetadataCandidate(cand, btnEl) {
  for (const el of els.metadataCandidates.querySelectorAll(".metadata-candidate")) {
    el.classList.remove("selected");
  }
  btnEl.classList.add("selected");

  const isEdit = state.editingGameId !== null;
  if (!isEdit) {
    els.gameTitle.value = cand.title || "";
    setPlatformIfValid(cand.platform || "");
    els.gameReleaseDate.value = cand.release_date || "";
    els.gameGenreTags.value = cand.genre_tags || "";
    els.gameNotes.value = cand.notes || "";
    els.gameLink.value = cand.link || "";

    state.pendingExternalMeta = {
      external_source: cand.external_source || null,
      external_id: cand.external_id || null,
    };

    revokePendingPreviewUrl();
    els.gameCoverFile.value = "";
    if (cand.cover_image_url) {
      state.pendingCoverAction = {
        type: "url",
        image_url: cand.cover_image_url,
        external_source: cand.external_source || "url",
        external_id: cand.external_id || null,
      };
      els.gameCoverUrl.value = cand.cover_image_url;
      renderCoverPreview(
        cand.cover_preview_url || cand.cover_image_url,
        `${cand.external_source || "lookup"} (saves on Add)`
      );
    } else {
      state.pendingCoverAction = null;
      els.gameCoverUrl.value = "";
      renderCoverPreview(null, null);
    }

    const existsNote = cand.existing_game
      ? ` — note: already in library (${formatLibraryStatusLabel(cand.existing_game.status)})`
      : "";
    els.metadataSearchStatus.textContent = `Filled details for "${cand.title}"${existsNote}. Review and click Add Game.`;
    els.metadataSearchStatus.hidden = false;
    return;
  }

  // Edit mode: fill only blank fields
  const filled = [];
  if (!els.gameTitle.value.trim() && cand.title) {
    els.gameTitle.value = cand.title;
    filled.push("Title");
  }
  if (!els.gamePlatform.value && cand.platform && setPlatformIfValid(cand.platform)) {
    filled.push("Platform");
  }
  if (!els.gameReleaseDate.value.trim() && cand.release_date) {
    els.gameReleaseDate.value = cand.release_date;
    filled.push("Release Date");
  }
  if (!els.gameGenreTags.value.trim() && cand.genre_tags) {
    els.gameGenreTags.value = cand.genre_tags;
    filled.push("Genre");
  }
  if (!els.gameNotes.value.trim() && cand.notes) {
    els.gameNotes.value = cand.notes;
    filled.push("Notes");
  }
  if (!els.gameLink.value.trim() && cand.link) {
    els.gameLink.value = cand.link;
    filled.push("Link");
  }
  if (!els.gameCoverUrl.value.trim() && cand.cover_image_url) {
    revokePendingPreviewUrl();
    state.pendingCoverAction = {
      type: "url",
      image_url: cand.cover_image_url,
      external_source: cand.external_source || "url",
      external_id: cand.external_id || null,
    };
    els.gameCoverUrl.value = cand.cover_image_url;
    renderCoverPreview(
      cand.cover_preview_url || cand.cover_image_url,
      `${cand.external_source || "lookup"} (saves on Save)`
    );
    filled.push("Cover");
  }

  if (filled.length > 0 && cand.external_source) {
    state.pendingExternalMeta = {
      external_source: cand.external_source,
      external_id: cand.external_id || null,
    };
  }

  els.metadataSearchStatus.textContent =
    filled.length > 0
      ? `Filled blank fields: ${filled.join(", ")}. Click Save Changes to apply.`
      : "All fields already filled — nothing overwritten.";
  els.metadataSearchStatus.hidden = false;
}

async function handleCoverAutofetch() {
  if (state.editingGameId === null) return;
  els.btnCoverAutofetch.disabled = true;
  els.gameFormError.hidden = true;
  try {
    const res = await apiFetch(`/api/games/${state.editingGameId}/cover/fetch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (res.matched && res.game) {
      els.gameCoverUrl.value = res.game.cover_url || "";
      renderCoverPreview(res.game.cover_url, res.source || res.game.external_source || null);
      showToast(`Found cover via ${res.source || "lookup"}`);
      await refreshAll();
    } else {
      showToast("No cover found automatically — try Search Covers or Upload", true);
    }
  } catch (err) {
    els.gameFormError.textContent = err.message;
    els.gameFormError.hidden = false;
  } finally {
    els.btnCoverAutofetch.disabled = false;
  }
}

async function runCoverSearch() {
  const q = els.coverSearchInput.value.trim() || els.gameTitle.value.trim();
  if (!q) {
    els.coverSearchStatus.textContent = "Enter a game title to search.";
    els.coverSearchStatus.hidden = false;
    return;
  }
  els.coverSearchInput.value = q;
  els.btnCoverSearchRun.disabled = true;
  els.coverSearchStatus.textContent = "Searching…";
  els.coverSearchStatus.hidden = false;
  els.coverCandidates.replaceChildren();

  try {
    const params = new URLSearchParams({ q });
    if (els.gamePlatform.value) params.set("platform", els.gamePlatform.value);
    const linkVal = els.gameLink.value.trim();
    if (linkVal) params.set("link", linkVal);
    const data = await apiFetch(`/api/covers/search?${params.toString()}`);
    const list = data.candidates || [];

    if (list.length === 0) {
      els.coverSearchStatus.textContent = data.igdb_configured
        ? "No matching covers found. Try a shorter title."
        : "No Wikipedia matches found (IGDB credentials not loaded).";
      return;
    }

    const sourceNote = data.igdb_configured
      ? `${list.length} cover(s) — click one to apply`
      : `${list.length} Wikipedia cover(s) (IGDB not configured) — click one to apply`;
    els.coverSearchStatus.textContent = sourceNote;

    for (const cand of list) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cover-candidate";
      btn.title = `${cand.title}${cand.year ? ` (${cand.year})` : ""} · ${cand.external_source}`;

      const safePreview = safeCoverUrl(cand.preview_url || cand.image_url);
      if (safePreview) {
        const img = document.createElement("img");
        img.src = safePreview;
        img.alt = "";
        img.loading = "lazy";
        btn.appendChild(img);
      }

      const t = document.createElement("span");
      t.className = "cover-candidate-title";
      t.textContent = cand.title;
      btn.appendChild(t);

      const meta = document.createElement("span");
      meta.className = "cover-candidate-meta";
      const metaParts = [];
      if (cand.year) metaParts.push(cand.year);
      if (cand.external_source) metaParts.push(cand.external_source.toUpperCase());
      meta.textContent = metaParts.join(" · ");
      btn.appendChild(meta);

      btn.addEventListener("click", () => selectCoverCandidate(cand, btn));
      els.coverCandidates.appendChild(btn);
    }
  } catch (err) {
    els.coverSearchStatus.textContent = `Search failed: ${err.message}`;
  } finally {
    els.btnCoverSearchRun.disabled = false;
  }
}

async function selectCoverCandidate(cand, btnEl) {
  for (const el of els.coverCandidates.querySelectorAll(".cover-candidate")) {
    el.classList.remove("selected");
  }
  btnEl.classList.add("selected");

  if (state.editingGameId === null) {
    revokePendingPreviewUrl();
    state.pendingCoverAction = {
      type: "url",
      image_url: cand.image_url,
      external_source: cand.external_source || "url",
      external_id: cand.external_id || null,
    };
    els.gameCoverUrl.value = cand.image_url;
    renderCoverPreview(cand.preview_url || cand.image_url, `${cand.external_source} (saves on Add)`);
    return;
  }

  btnEl.disabled = true;
  els.gameFormError.hidden = true;
  try {
    const res = await apiFetch(`/api/games/${state.editingGameId}/cover/fetch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        image_url: cand.image_url,
        external_source: cand.external_source || "url",
        external_id: cand.external_id || null,
      }),
    });
    if (res.game) {
      els.gameCoverUrl.value = res.game.cover_url || "";
      renderCoverPreview(res.game.cover_url, res.source || cand.external_source || null);
      showToast("Cover updated");
      await refreshAll();
    }
  } catch (err) {
    els.gameFormError.textContent = err.message;
    els.gameFormError.hidden = false;
  } finally {
    btnEl.disabled = false;
  }
}

async function handleCoverUploadChange() {
  const file = els.gameCoverFile.files && els.gameCoverFile.files[0];
  if (!file) return;
  els.gameFormError.hidden = true;

  if (state.editingGameId === null) {
    revokePendingPreviewUrl();
    state.pendingPreviewObjectUrl = URL.createObjectURL(file);
    state.pendingCoverAction = { type: "file", file };
    els.gameCoverUrl.value = "";
    renderCoverPreview(state.pendingPreviewObjectUrl, "upload (saves on Add)");
    return;
  }

  const fd = new FormData();
  fd.append("file", file);
  try {
    const updated = await apiFetch(`/api/games/${state.editingGameId}/cover/upload`, {
      method: "POST",
      body: fd,
    });
    els.gameCoverUrl.value = updated.cover_url || "";
    renderCoverPreview(updated.cover_url, updated.external_source || "upload");
    showToast("Cover uploaded");
    await refreshAll();
  } catch (err) {
    els.gameFormError.textContent = err.message;
    els.gameFormError.hidden = false;
  } finally {
    els.gameCoverFile.value = "";
  }
}

async function handleCoverRemove() {
  revokePendingPreviewUrl();
  state.pendingCoverAction = null;
  els.gameCoverFile.value = "";

  if (state.editingGameId === null) {
    els.gameCoverUrl.value = "";
    renderCoverPreview(null, null);
    return;
  }

  try {
    await apiFetch(`/api/games/${state.editingGameId}/cover`, { method: "DELETE" });
    els.gameCoverUrl.value = "";
    renderCoverPreview(null, null);
    showToast("Cover removed");
    await refreshAll();
  } catch (err) {
    els.gameFormError.textContent = err.message;
    els.gameFormError.hidden = false;
  }
}

async function handleGameSubmit(e) {
  e.preventDefault();
  els.gameFormError.hidden = true;
  const title = els.gameTitle.value.trim();
  if (!title) {
    els.gameFormError.textContent = "Title is required.";
    els.gameFormError.hidden = false;
    els.gameTitle.focus();
    return;
  }

  const selectedCols = [...els.gameCollectionsBoxes.querySelectorAll("input[type='checkbox']:checked")].map(
    (cb) => cb.value
  );

  const selectedStatus = els.gameStatus.value || null;
  const payload = {
    title,
    platform: els.gamePlatform.value || null,
    release_date: els.gameReleaseDate.value.trim() || null,
    status: selectedStatus,
    genre_tags: els.gameGenreTags.value.trim() || null,
    source_batch: els.gameSourceBatch.value.trim() || null,
    played: selectedStatus === "played",
    date_played: selectedStatus === "played" ? els.gameDatePlayed.value || todayISO() : null,
    notes: els.gameNotes.value.trim() || null,
    link: els.gameLink.value.trim() || null,
    edition_key: els.gameEditionKey.value.trim() || "",
    cover_url: els.gameCoverUrl.value.trim() || null,
    collections: selectedCols,
  };
  if (state.pendingExternalMeta) {
    payload.external_source = state.pendingExternalMeta.external_source;
    payload.external_id = state.pendingExternalMeta.external_id;
  }

  try {
    if (state.editingGameId !== null) {
      const pending = state.pendingCoverAction;
      await apiFetch(`/api/games/${state.editingGameId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (pending && pending.type === "url") {
        try {
          await apiFetch(`/api/games/${state.editingGameId}/cover/fetch`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              image_url: pending.image_url,
              external_source: pending.external_source,
              external_id: pending.external_id,
            }),
          });
        } catch (coverErr) {
          showToast(`Game updated, but cover failed: ${coverErr.message}`, true);
        }
      }
      revokePendingPreviewUrl();
      state.pendingCoverAction = null;
      state.pendingExternalMeta = null;
      showToast(`Updated "${title}"`);
    } else {
      const pending = state.pendingCoverAction;
      if (pending && pending.type === "file") {
        payload.cover_url = null;
      }
      const created = await apiFetch("/api/games", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (pending && created && created.id) {
        try {
          if (pending.type === "file") {
            const fd = new FormData();
            fd.append("file", pending.file);
            await apiFetch(`/api/games/${created.id}/cover/upload`, { method: "POST", body: fd });
          } else if (pending.type === "url") {
            await apiFetch(`/api/games/${created.id}/cover/fetch`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                image_url: pending.image_url,
                external_source: pending.external_source,
                external_id: pending.external_id,
              }),
            });
          }
        } catch (coverErr) {
          showToast(`Game added, but cover failed: ${coverErr.message}`, true);
        }
      }
      revokePendingPreviewUrl();
      state.pendingCoverAction = null;
      state.pendingExternalMeta = null;
      showToast(`Added "${title}"`);
    }
    els.gameDialog.close();
    await refreshAll();
  } catch (err) {
    els.gameFormError.textContent = err.message;
    els.gameFormError.hidden = false;
  }
}

async function handleDeleteCurrentGame() {
  if (state.editingGameId === null) return;
  const title = els.gameTitle.value.trim() || "this game";
  const ok = await confirmAction({
    title: "Delete Game?",
    message: `Permanently delete "${title}" from your library and all collections?`,
    okLabel: "Delete Game",
  });
  if (!ok) return;
  try {
    await apiFetch(`/api/games/${state.editingGameId}`, { method: "DELETE" });
    els.gameDialog.close();
    showToast(`Deleted "${title}"`);
    await refreshAll();
  } catch (err) {
    els.gameFormError.textContent = err.message;
    els.gameFormError.hidden = false;
  }
}

// --- Import Modal ---

function setImportMode(mode) {
  state.importMode = mode;
  els.importModeFile.hidden = mode !== "file";
  els.importModePaste.hidden = mode !== "paste";
  for (const btn of els.importDialog.querySelectorAll("[data-import-mode]")) {
    const active = btn.dataset.importMode === mode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  }
}

function openImportDialog() {
  els.importError.hidden = true;
  els.importReport.hidden = true;
  els.importFileInput.value = "";
  els.importFileName.textContent = "Matches the weekly Monday JSON contract or spreadsheet CSV aliases";
  els.importTargetStatus.value = "inbox";
  els.importTargetCollection.value = isCollectionView() ? activeCollectionSlug() : "";
  els.importSourceBatch.value = "";
  els.importTagExisting.checked = false;
  setImportMode("file");
  els.importDialog.showModal();
}

function renderImportReport(res) {
  els.importReport.replaceChildren();
  els.importReport.hidden = false;

  const summary = document.createElement("div");
  summary.className = "import-report-summary";
  const parts = [
    `Inserted: ${res.inserted}`,
    `Skipped (duplicates): ${res.skipped_duplicates}`,
    `Errors: ${res.errors}`,
  ];
  if (res.ignored_inserted) parts.push(`Skipped list restored: ${res.ignored_inserted}`);
  if (res.scans_inserted) parts.push(`Scans restored: ${res.scans_inserted}`);
  summary.textContent = parts.join(" | ");
  els.importReport.appendChild(summary);

  const addList = (heading, items) => {
    if (!items || items.length === 0) return;
    const label = document.createElement("div");
    label.textContent = heading;
    const ul = document.createElement("ul");
    for (const item of items) {
      const li = document.createElement("li");
      li.textContent = item;
      ul.appendChild(li);
    }
    els.importReport.append(label, ul);
  };

  addList("Inserted titles:", res.inserted_titles);
  addList("Skipped duplicates:", res.duplicate_titles);
  addList("Errors:", res.error_details);
}

async function handleImportSubmit(e) {
  e.preventDefault();
  els.importError.hidden = true;
  els.importReport.hidden = true;
  els.btnRunImport.disabled = true;

  const rawStatus = els.importTargetStatus.value;
  const targetStatus = rawStatus === "unassigned" ? "" : rawStatus;
  const targetCollection = els.importTargetCollection.value || null;
  const defaultBatch = els.importSourceBatch.value.trim() || null;
  const tagExisting = els.importTagExisting.checked;

  try {
    let result;
    if (state.importMode === "file") {
      const file = els.importFileInput.files && els.importFileInput.files[0];
      if (!file) throw new Error("Please select a .json or .csv file first.");
      const isCsv = file.name.toLowerCase().endsWith(".csv") || file.type === "text/csv";
      if (isCsv) {
        const fd = new FormData();
        fd.append("file", file);
        fd.append("target_status", targetStatus || "unassigned");
        if (targetCollection) fd.append("target_collection", targetCollection);
        if (defaultBatch) fd.append("source_batch", defaultBatch);
        fd.append("tag_existing_with_collection", String(tagExisting));
        result = await apiFetch("/api/import/csv", { method: "POST", body: fd });
      } else {
        const text = await file.text();
        let parsed;
        try {
          parsed = JSON.parse(text);
        } catch (err) {
          throw new Error(`Invalid JSON file: ${err.message}`);
        }
        result = await sendJsonImport(parsed, { targetStatus, targetCollection, defaultBatch, tagExisting });
      }
    } else {
      const text = els.importJsonText.value.trim();
      if (!text) throw new Error("Paste JSON content before running import.");
      let parsed;
      try {
        parsed = JSON.parse(text);
      } catch (err) {
        throw new Error(`Invalid JSON: ${err.message}`);
      }
      result = await sendJsonImport(parsed, { targetStatus, targetCollection, defaultBatch, tagExisting });
    }

    renderImportReport(result);
    showToast(`Imported: ${result.inserted} new, ${result.skipped_duplicates} duplicate(s) skipped`);
    await refreshAll();
  } catch (err) {
    els.importError.textContent = err.message;
    els.importError.hidden = false;
  } finally {
    els.btnRunImport.disabled = false;
  }
}

async function sendJsonImport(parsed, { targetStatus, targetCollection, defaultBatch, tagExisting }) {
  const params = new URLSearchParams();
  const isBackup =
    parsed &&
    typeof parsed === "object" &&
    !Array.isArray(parsed) &&
    Object.prototype.hasOwnProperty.call(parsed, "exported_at") &&
    !Object.prototype.hasOwnProperty.call(parsed, "target_status");
  if (!isBackup) {
    params.set("target_status", targetStatus);
  }
  if (targetCollection) params.set("target_collection", targetCollection);
  if (defaultBatch) params.set("source_batch", defaultBatch);
  if (tagExisting) params.set("tag_existing_with_collection", "true");

  const qs = params.toString();
  return apiFetch(qs ? `/api/import?${qs}` : "/api/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(parsed),
  });
}

// --- Collection Modal ---

function openCollectionDialog(collection = null) {
  els.collectionFormError.hidden = true;
  els.collectionFormError.textContent = "";
  if (collection) {
    state.editingCollectionSlug = collection.slug;
    els.collectionDialogTitle.textContent = "Edit Collection";
    els.btnSaveCollection.textContent = "Save Changes";
    els.btnDeleteCollection.hidden = false;
    els.collectionName.value = collection.name || "";
    els.collectionDescription.value = collection.description || "";
  } else {
    state.editingCollectionSlug = null;
    els.collectionDialogTitle.textContent = "New Collection";
    els.btnSaveCollection.textContent = "Create";
    els.btnDeleteCollection.hidden = true;
    els.collectionForm.reset();
  }
  els.collectionDialog.showModal();
}

async function handleCollectionSubmit(e) {
  e.preventDefault();
  els.collectionFormError.hidden = true;
  const name = els.collectionName.value.trim();
  if (!name) {
    els.collectionFormError.textContent = "Collection name is required.";
    els.collectionFormError.hidden = false;
    return;
  }
  const description = els.collectionDescription.value.trim() || null;

  try {
    if (state.editingCollectionSlug) {
      await apiFetch(`/api/collections/${encodeURIComponent(state.editingCollectionSlug)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, description }),
      });
      showToast(`Updated collection "${name}"`);
      els.collectionDialog.close();
      await refreshAll();
    } else {
      const created = await apiFetch("/api/collections", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, description }),
      });
      showToast(`Created collection "${created.name}"`);
      els.collectionDialog.close();
      state.view = `collection:${created.slug}`;
      await refreshAll();
    }
  } catch (err) {
    els.collectionFormError.textContent = err.message;
    els.collectionFormError.hidden = false;
  }
}

async function handleDeleteCollection() {
  const slug = state.editingCollectionSlug;
  if (!slug) return;
  const name = els.collectionName.value.trim() || slug;
  const ok = await confirmAction({
    title: "Delete Collection?",
    message: `Delete collection "${name}"? All games in this collection will remain safely in your library.`,
    okLabel: "Delete Collection",
  });
  if (!ok) return;
  try {
    await apiFetch(`/api/collections/${encodeURIComponent(slug)}`, { method: "DELETE" });
    els.collectionDialog.close();
    showToast(`Deleted collection "${name}"`);
    state.view = "to_play";
    await refreshAll();
  } catch (err) {
    els.collectionFormError.textContent = err.message;
    els.collectionFormError.hidden = false;
  }
}

// --- Backfill Controls & Progress Polling ---

function renderBackfillBanner(st) {
  const running = Boolean(st && st.running);
  if (!running && (!st || st.total === 0)) {
    els.backfillBanner.hidden = true;
    return;
  }

  els.backfillBanner.hidden = false;
  const total = st.total || 0;
  const processed = st.processed || 0;
  els.backfillProgress.max = Math.max(total, 1);
  els.backfillProgress.value = processed;
  els.btnStopBackfill.hidden = !running;

  const parts = [`${processed} / ${total}`, `${st.igdb || 0} IGDB`, `${st.fallback || 0} fallback`, `${st.missing || 0} missing`];
  if (st.errors) parts.push(`${st.errors} error(s)`);

  if (running) {
    const prefix = st.igdb_configured ? "Fetching covers…" : "Fetching covers (Wikipedia/links only)…";
    els.backfillStatusText.textContent = `${prefix} ${parts.join(" · ")}`;
  } else if (st.cancelled) {
    els.backfillStatusText.textContent = `Cover fetch stopped · ${parts.join(" · ")}`;
  } else {
    els.backfillStatusText.textContent = `Cover fetch complete · ${parts.join(" · ")}`;
  }
}

function stopBackfillPolling() {
  if (state.backfillPollTimer !== null) {
    window.clearInterval(state.backfillPollTimer);
    state.backfillPollTimer = null;
  }
}

async function pollBackfillStatus() {
  try {
    const st = await apiFetch("/api/covers/backfill/status");
    renderBackfillBanner(st);
    const processed = st.processed || 0;
    if (processed - state.lastBackfillProcessed >= 5) {
      state.lastBackfillProcessed = processed;
      refreshAll().catch(() => {});
    }
    if (!st.running) {
      stopBackfillPolling();
      els.btnFetchCovers.disabled = false;
      await refreshAll();
      if (st.total > 0) {
        window.setTimeout(() => {
          if (!state.backfillPollTimer) els.backfillBanner.hidden = true;
        }, 6000);
      }
    }
  } catch (_) {}
}

function startBackfillPolling() {
  stopBackfillPolling();
  state.backfillPollTimer = window.setInterval(pollBackfillStatus, 1200);
}

async function handleStartBackfill() {
  els.btnFetchCovers.disabled = true;
  state.lastBackfillProcessed = 0;
  try {
    const st = await apiFetch("/api/covers/backfill", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    renderBackfillBanner(st);
    if (st.running) {
      startBackfillPolling();
    } else {
      els.btnFetchCovers.disabled = false;
      showToast("All games already have cover art");
    }
  } catch (err) {
    els.btnFetchCovers.disabled = false;
    showToast(err.message, true);
  }
}

async function handleStopBackfill() {
  els.btnStopBackfill.disabled = true;
  try {
    const st = await apiFetch("/api/covers/backfill/cancel", { method: "POST" });
    renderBackfillBanner(st);
  } catch (err) {
    showToast(err.message, true);
  } finally {
    els.btnStopBackfill.disabled = false;
  }
}

async function checkInitialBackfillStatus() {
  try {
    const st = await apiFetch("/api/covers/backfill/status");
    if (st && st.running) {
      state.lastBackfillProcessed = st.processed || 0;
      els.btnFetchCovers.disabled = true;
      renderBackfillBanner(st);
      startBackfillPolling();
    }
  } catch (_) {}
}

// --- Event Wiring ---

function setMobileSidebarOpen(open, { restoreFocus = false } = {}) {
  els.sidebar.classList.toggle("open", open);
  if (els.sidebarBackdrop) els.sidebarBackdrop.hidden = !open;
  els.btnMobileMenu.setAttribute("aria-expanded", String(open));
  if (!open && restoreFocus) {
    els.btnMobileMenu.focus();
  }
}

function switchView(nextView) {
  state.view = nextView;
  state.selectedIds.clear();
  state.lastSelectedId = null;
  closeBulkPopovers();
  // Reset status filter when switching views so hidden filters don't surprise users
  if (nextView !== "all" && !isCollectionView()) {
    state.filters.status = "";
    els.filterStatus.value = "";
  }
  setMobileSidebarOpen(false);
  for (const btn of document.querySelectorAll(".sidebar .nav-item")) {
    btn.classList.toggle("active", btn.dataset.view === state.view);
  }
  loadGames().catch((err) => showToast(err.message, true));
}

function wireEvents() {
  // Sidebar navigation (delegated for dynamic collections)
  els.sidebar.addEventListener("click", (e) => {
    const btn = e.target.closest(".nav-item[data-view]");
    if (!btn) return;
    switchView(btn.dataset.view);
  });

  // Mobile sidebar toggle & dismiss
  els.btnMobileMenu.addEventListener("click", () => {
    setMobileSidebarOpen(!els.sidebar.classList.contains("open"));
  });
  if (els.btnCloseSidebar) {
    els.btnCloseSidebar.addEventListener("click", () => {
      setMobileSidebarOpen(false, { restoreFocus: true });
    });
  }
  if (els.sidebarBackdrop) {
    els.sidebarBackdrop.addEventListener("click", () => {
      setMobileSidebarOpen(false);
    });
  }
  document.addEventListener("keydown", (e) => {
    if (
      e.key === "Escape" &&
      els.sidebar.classList.contains("open") &&
      !document.querySelector("dialog[open]")
    ) {
      setMobileSidebarOpen(false, { restoreFocus: true });
    }
  });
  const mobileMedia = window.matchMedia("(max-width: 900px)");
  mobileMedia.addEventListener("change", (e) => {
    if (!e.matches && els.sidebar.classList.contains("open")) {
      setMobileSidebarOpen(false);
    }
  });

  // Topbar buttons
  document.getElementById("btn-add-game").addEventListener("click", () => openGameDialog(null));
  els.btnFetchCovers.addEventListener("click", handleStartBackfill);
  els.btnStopBackfill.addEventListener("click", handleStopBackfill);
  if (els.btnOpenScans) els.btnOpenScans.addEventListener("click", openScansDialog);
  document.getElementById("btn-open-import").addEventListener("click", openImportDialog);
  document.getElementById("btn-new-collection").addEventListener("click", () => openCollectionDialog(null));
  els.btnEditCollection.addEventListener("click", () => {
    const meta = activeCollectionMeta();
    if (meta) openCollectionDialog(meta);
  });
  els.themeToggle.addEventListener("click", toggleTheme);

  // Table / Grid display mode toggle
  for (const btn of document.querySelectorAll(".display-mode-toggle .mode-btn")) {
    btn.addEventListener("click", () => setDisplayMode(btn.dataset.displayMode));
  }

  // Metadata lookup events inside game dialog
  els.btnMetadataToggle.addEventListener("click", () => {
    const opening = els.metadataLookupBody.hidden;
    els.metadataLookupBody.hidden = !opening;
    els.btnMetadataToggle.setAttribute("aria-expanded", String(opening));
    if (opening) {
      if (!els.metadataSearchInput.value.trim()) {
        els.metadataSearchInput.value = els.gameTitle.value.trim();
      }
      els.metadataSearchInput.focus();
      if (els.metadataSearchInput.value.trim()) runMetadataSearch();
    }
  });
  els.btnMetadataSearchRun.addEventListener("click", runMetadataSearch);
  els.metadataSearchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runMetadataSearch();
    }
  });
  els.gameDialog.addEventListener("close", () => {
    revokePendingPreviewUrl();
    state.pendingCoverAction = null;
    state.pendingExternalMeta = null;
  });

  // Cover editor events inside game dialog
  els.btnCoverAutofetch.addEventListener("click", handleCoverAutofetch);
  els.btnCoverSearchToggle.addEventListener("click", () => {
    const opening = els.coverSearchPanel.hidden;
    els.coverSearchPanel.hidden = !opening;
    if (opening) {
      if (!els.coverSearchInput.value.trim()) {
        els.coverSearchInput.value = els.gameTitle.value.trim();
      }
      els.coverSearchInput.focus();
      if (els.coverSearchInput.value.trim()) runCoverSearch();
    }
  });
  els.btnCoverSearchRun.addEventListener("click", runCoverSearch);
  els.coverSearchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runCoverSearch();
    }
  });
  els.btnCoverUpload.addEventListener("click", () => els.gameCoverFile.click());
  els.gameCoverFile.addEventListener("change", handleCoverUploadChange);
  els.btnCoverRemove.addEventListener("click", handleCoverRemove);
  els.gameCoverUrl.addEventListener("input", () => {
    revokePendingPreviewUrl();
    state.pendingCoverAction = null;
    renderCoverPreview(els.gameCoverUrl.value.trim() || null, null);
  });

  // Close buttons inside dialogs
  for (const btn of document.querySelectorAll("[data-close-dialog]")) {
    btn.addEventListener("click", () => {
      const dialog = document.getElementById(btn.dataset.closeDialog);
      if (dialog) dialog.close();
    });
  }

  // Filters
  let searchTimer = null;
  els.filterSearch.addEventListener("input", () => {
    state.filters.q = els.filterSearch.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      loadGames().catch((err) => showToast(err.message, true));
    }, 120);
  });
  els.filterPlatform.addEventListener("change", () => {
    state.filters.platform = els.filterPlatform.value;
    loadGames().catch((err) => showToast(err.message, true));
  });
  els.filterStatus.addEventListener("change", () => {
    state.filters.status = els.filterStatus.value;
    loadGames().catch((err) => showToast(err.message, true));
  });
  els.filterPlayed.addEventListener("change", () => {
    state.filters.played = els.filterPlayed.value;
    loadGames().catch((err) => showToast(err.message, true));
  });
  els.btnClearFilters.addEventListener("click", () => {
    state.filters = { q: "", platform: "", status: "", played: "" };
    els.filterSearch.value = "";
    els.filterPlatform.value = "";
    els.filterStatus.value = "";
    els.filterPlayed.value = "";
    loadGames().catch((err) => showToast(err.message, true));
  });

  // Keyboard shortcuts: '/' focuses search, 'Esc' clears search or bulk selection
  document.addEventListener("keydown", (e) => {
    const active = document.activeElement;
    const inInput =
      active &&
      (active.tagName === "INPUT" || active.tagName === "TEXTAREA" || active.tagName === "SELECT");
    const anyDialogOpen = document.querySelector("dialog[open]") !== null;

    if (e.key === "/" && !inInput && !anyDialogOpen) {
      e.preventDefault();
      if (els.filterBar && els.filterBar.hidden) clearSelection();
      els.filterSearch.focus();
    } else if (e.key === "Escape" && active === els.filterSearch && !anyDialogOpen) {
      if (els.filterSearch.value) {
        els.filterSearch.value = "";
        state.filters.q = "";
        loadGames().catch((err) => showToast(err.message, true));
      } else {
        els.filterSearch.blur();
      }
    } else if (
      e.key === "Escape" &&
      !anyDialogOpen &&
      !anyPopoverOpen() &&
      !els.sidebar.classList.contains("open") &&
      !inInput &&
      state.selectedIds.size > 0
    ) {
      e.preventDefault();
      clearSelection({ announce: true });
    }
  });

  // Bulk action bar & popovers
  if (els.bulkStatusPopover) {
    els.bulkStatusPopover.addEventListener("toggle", (e) => {
      if (e.newState === "open") {
        positionPopoverFallback(els.bulkStatusPopover, els.btnBulkStatus);
      }
    });
    for (const item of els.bulkStatusPopover.querySelectorAll("[data-bulk-status]")) {
      item.addEventListener("click", () => {
        const raw = item.dataset.bulkStatus;
        const targetStatus = raw === "" ? null : raw;
        const label = statusLabel(targetStatus);
        runBulkAction(
          { action: "set_status", status: targetStatus },
          (res) =>
            res.affected === 1
              ? `Updated 1 game to ${label}`
              : `Updated ${res.affected} games to ${label}`
        );
      });
    }
  }

  if (els.bulkCollectionsPopover) {
    els.bulkCollectionsPopover.addEventListener("toggle", (e) => {
      if (e.newState === "open") {
        state.bulkCollectionMode = isCollectionView() ? "move" : "add";
        renderBulkCollectionsPopover();
        positionPopoverFallback(els.bulkCollectionsPopover, els.btnBulkCollections);
      }
    });
  }

  if (els.btnBulkSkip) {
    els.btnBulkSkip.addEventListener("click", async () => {
      const count = state.selectedIds.size;
      if (count === 0) return;
      const ok = await confirmAction({
        title: count === 1 ? "Skip 1 Game?" : `Skip ${count} Games?`,
        message:
          count === 1
            ? "Move 1 selected game to Skipped? Its notes, collection memberships, and unused cover art will be removed, and future imports or scans won't re-add it."
            : `Move ${count} selected games to Skipped? Their notes, collection memberships, and unused cover art will be removed, and future imports or scans won't re-add them.`,
        okLabel: count === 1 ? "Skip Game" : `Skip ${count} Games`,
      });
      if (!ok) return;
      runBulkAction(
        { action: "skip" },
        (res) =>
          res.affected === 1 ? "Moved 1 game to Skipped" : `Moved ${res.affected} games to Skipped`
      );
    });
  }

  if (els.btnBulkDelete) {
    els.btnBulkDelete.addEventListener("click", async () => {
      const count = state.selectedIds.size;
      if (count === 0) return;
      const ok = await confirmAction({
        title: count === 1 ? "Delete 1 Game?" : `Delete ${count} Games?`,
        message:
          count === 1
            ? "Permanently delete 1 selected game from your library and all collections?"
            : `Permanently delete ${count} selected games from your library and all collections?`,
        okLabel: count === 1 ? "Delete Game" : `Delete ${count} Games`,
      });
      if (!ok) return;
      runBulkAction(
        { action: "delete" },
        (res) => (res.affected === 1 ? "Deleted 1 game" : `Deleted ${res.affected} games`)
      );
    });
  }

  if (els.btnBulkClear) {
    els.btnBulkClear.addEventListener("click", () => clearSelection({ announce: true }));
  }

  // Game form events
  els.gameStatus.addEventListener("change", () => {
    const val = els.gameStatus.value;
    if (val === "played") {
      els.gamePlayed.checked = true;
      if (!els.gameDatePlayed.value) els.gameDatePlayed.value = todayISO();
    } else {
      els.gamePlayed.checked = false;
      els.gameDatePlayed.value = "";
    }
  });
  els.gamePlayed.addEventListener("change", () => {
    if (els.gamePlayed.checked) {
      els.gameStatus.value = "played";
      if (!els.gameDatePlayed.value) els.gameDatePlayed.value = todayISO();
    } else {
      els.gameDatePlayed.value = "";
      if (els.gameStatus.value === "played") {
        const hasCheckedCol =
          els.gameCollectionsBoxes.querySelector("input[type='checkbox']:checked") !== null;
        els.gameStatus.value = hasCheckedCol ? "" : "to_play";
      }
    }
  });
  els.gameForm.addEventListener("submit", handleGameSubmit);
  els.btnDeleteGame.addEventListener("click", handleDeleteCurrentGame);

  // Import form events
  for (const btn of els.importDialog.querySelectorAll("[data-import-mode]")) {
    btn.addEventListener("click", () => setImportMode(btn.dataset.importMode));
  }
  els.importFileInput.addEventListener("change", () => {
    const file = els.importFileInput.files && els.importFileInput.files[0];
    els.importFileName.textContent = file
      ? `Selected: ${file.name}`
      : "Matches the weekly Monday JSON contract or spreadsheet CSV aliases";
  });
  wireScansEvents();
  els.importForm.addEventListener("submit", handleImportSubmit);

  // Collection form events
  els.collectionForm.addEventListener("submit", handleCollectionSubmit);
  els.btnDeleteCollection.addEventListener("click", handleDeleteCollection);
}

// --- Release Scans Dialog ---

const scansState = {
  options: null,
  optionsPromise: null,
  scans: [],
  editingId: null,
  genreStates: new Map(), // id -> 'include' | 'exclude'
  themeStates: new Map(), // id -> 'include' | 'exclude'
};

function clearScansError() {
  els.scansError.hidden = true;
  els.scansError.textContent = "";
}

function showScansError(msg) {
  els.scansError.textContent = msg;
  els.scansError.hidden = false;
}

function formatScanSchedule(days) {
  if (!days) return "Manual only";
  if (days === 1) return "Daily";
  if (days === 7) return "Weekly";
  return `Every ${days} days`;
}

async function openScansDialog() {
  clearScansError();
  els.scanEditorForm.hidden = true;
  els.scansListView.hidden = false;
  els.scanPreviewResults.hidden = true;
  els.scanPreviewResults.replaceChildren();

  const enabled = Boolean(state.stats && state.stats.scans_enabled);
  els.scansSetupBanner.hidden = enabled;
  els.btnNewScan.disabled = !enabled;

  els.scansDialog.showModal();
  if (enabled && !scansState.options) {
    ensureScanOptions().catch(() => {});
  }
  await loadScansList();
}

async function ensureScanOptions() {
  if (scansState.options) return scansState.options;
  if (!scansState.optionsPromise) {
    scansState.optionsPromise = apiFetch("/api/scan-options")
      .then((opts) => {
        scansState.options = opts;
        return opts;
      })
      .finally(() => {
        scansState.optionsPromise = null;
      });
  }
  return scansState.optionsPromise;
}

async function loadScansList() {
  try {
    scansState.scans = await apiFetch("/api/scans");
    renderScansList();
  } catch (err) {
    showScansError(err.message);
  }
}

function renderScansList() {
  els.scansListContainer.replaceChildren();
  const enabled = Boolean(state.stats && state.stats.scans_enabled);
  if (scansState.scans.length === 0) {
    const empty = document.createElement("p");
    empty.className = "scans-intro";
    empty.textContent = "No scans yet. Create one to pull upcoming games from IGDB into your Inbox.";
    els.scansListContainer.appendChild(empty);
    return;
  }

  for (const scan of scansState.scans) {
    const card = document.createElement("div");
    card.className = "scan-card";

    const top = document.createElement("div");
    top.className = "scan-card-top";

    const info = document.createElement("div");
    const title = document.createElement("div");
    title.className = "scan-card-title";
    title.textContent = scan.name + (scan.enabled ? "" : " (disabled)");

    const meta = document.createElement("div");
    meta.className = "scan-card-meta";
    const lastRunText = scan.last_run
      ? `Last run: ${scan.last_run.status} (${scan.last_run.inserted} added, ${scan.last_run.skipped_duplicates} dupes)`
      : "Never run";
    const colText = scan.target_collection
      ? ` → ${scan.target_collection.name}`
      : scan.target_collection_id
      ? " → (Target collection was deleted)"
      : "";
    meta.textContent = `${formatScanSchedule(scan.schedule_days)} · ${lastRunText}${colText}`;
    info.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "scan-card-actions";

    const toggleBtn = makeActionBtn(scan.enabled ? "Disable" : "Enable", "btn btn-sm btn-ghost", async () => {
      try {
        await apiFetch(`/api/scans/${scan.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !scan.enabled }),
        });
        await loadScansList();
      } catch (err) {
        showScansError(err.message);
      }
    });

    const runBtn = makeActionBtn("Run", "btn btn-sm btn-primary", async () => {
      clearScansError();
      runBtn.disabled = true;
      try {
        const res = await apiFetch(`/api/scans/${scan.id}/run`, { method: "POST" });
        if (res.status === "error") {
          showScansError(`Scan "${scan.name}" failed: ${res.error_message || "Unknown error"}`);
        } else {
          showToast(`Scan '${scan.name}': ${res.inserted} added, ${res.skipped_duplicates} already in library.`);
          await refreshAll();
        }
        await loadScansList();
      } catch (err) {
        showScansError(err.message);
      } finally {
        runBtn.disabled = false;
      }
    });
    runBtn.disabled = !enabled;

    const previewBtn = makeActionBtn("Preview", "btn btn-sm", async () => {
      clearScansError();
      previewBtn.disabled = true;
      try {
        const prev = await apiFetch(`/api/scans/${scan.id}/preview`, { method: "POST" });
        await openScanEditor(scan);
        renderScanPreviewResults(prev);
      } catch (err) {
        showScansError(err.message);
      } finally {
        previewBtn.disabled = false;
      }
    });
    previewBtn.disabled = !enabled;

    const exportLink = document.createElement("a");
    exportLink.className = "btn btn-sm";
    exportLink.textContent = "Export";
    exportLink.href = `/api/scans/${scan.id}/export`;
    exportLink.download = "";
    if (!enabled) exportLink.setAttribute("aria-disabled", "true");

    const runsPanel = document.createElement("div");
    runsPanel.className = "scan-runs-panel";
    runsPanel.hidden = true;

    const historyBtn = makeActionBtn("History", "btn btn-sm btn-ghost", async () => {
      if (!runsPanel.hidden) {
        runsPanel.hidden = true;
        return;
      }
      try {
        const runs = await apiFetch(`/api/scans/${scan.id}/runs?limit=20`);
        runsPanel.replaceChildren();
        if (runs.length === 0) {
          const empty = document.createElement("span");
          empty.className = "scan-card-meta";
          empty.textContent = "No runs recorded yet.";
          runsPanel.appendChild(empty);
        } else {
          for (const r of runs) {
            const row = document.createElement("div");
            row.className = "scan-run-row";
            row.textContent = `${r.started_at} · ${r.trigger} · ${r.status} · +${r.inserted} / ${r.skipped_duplicates} dupes${r.error_message ? ` · ${r.error_message}` : ""}`;
            if (Array.isArray(r.inserted_titles) && r.inserted_titles.length > 0) {
              const titles = document.createElement("div");
              titles.className = "scan-card-meta";
              titles.textContent = `Added: ${r.inserted_titles.join(", ")}`;
              row.appendChild(titles);
            }
            runsPanel.appendChild(row);
          }
        }
        runsPanel.hidden = false;
      } catch (err) {
        showScansError(err.message);
      }
    });

    const editBtn = makeActionBtn("Edit", "btn btn-sm", () => openScanEditor(scan, editBtn));
    editBtn.disabled = !enabled;

    const delBtn = makeActionBtn("Delete", "btn btn-sm btn-danger-outline", async () => {
      const ok = await confirmAction({
        title: "Delete Scan",
        message: `Delete saved scan "${scan.name}" and its run history? Games in your library will not be affected.`,
        okLabel: "Delete",
      });
      if (!ok) return;
      try {
        await apiFetch(`/api/scans/${scan.id}`, { method: "DELETE" });
        await loadScansList();
      } catch (err) {
        showScansError(err.message);
      }
    });

    actions.append(toggleBtn, runBtn, previewBtn, exportLink, historyBtn, editBtn, delBtn);
    top.append(info, actions);
    card.append(top, runsPanel);
    els.scansListContainer.appendChild(card);
  }
}

function renderCheckboxGroup(container, items, selectedIds, searchFilter = "") {
  container.replaceChildren();
  const q = searchFilter.trim().toLowerCase();
  const selected = new Set(selectedIds || []);
  for (const item of items) {
    if (q && !item.name.toLowerCase().includes(q) && !(item.abbreviation || "").toLowerCase().includes(q)) {
      if (!selected.has(item.id)) continue;
    }
    const label = document.createElement("label");
    label.className = "checkbox-field";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = String(item.id);
    cb.checked = selected.has(item.id);
    const span = document.createElement("span");
    span.textContent = item.name;
    label.append(cb, span);
    container.appendChild(label);
  }
}

function renderTriChips(container, items, stateMap) {
  container.replaceChildren();
  for (const item of items) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "scan-chip";
    btn.textContent = item.name;
    btn.dataset.itemId = String(item.id);
    const current = stateMap.get(item.id) || "any";
    btn.dataset.tri = current;
    btn.addEventListener("click", () => {
      const cur = stateMap.get(item.id) || "any";
      const next = cur === "any" ? "include" : cur === "include" ? "exclude" : "any";
      if (next === "any") stateMap.delete(item.id);
      else stateMap.set(item.id, next);
      btn.dataset.tri = next;
    });
    container.appendChild(btn);
  }
}

async function openScanEditor(scan = null, triggerBtn = null) {
  clearScansError();
  els.scanPreviewResults.hidden = true;
  els.scanPreviewResults.replaceChildren();

  let options;
  const origLabel = triggerBtn ? triggerBtn.textContent : null;
  if (!scansState.options && triggerBtn) {
    triggerBtn.disabled = true;
    triggerBtn.textContent = "Loading…";
  }
  try {
    options = await ensureScanOptions();
  } catch (err) {
    showScansError(err.message);
    return;
  } finally {
    if (triggerBtn && origLabel !== null) {
      triggerBtn.textContent = origLabel;
      triggerBtn.disabled = false;
    }
  }

  scansState.editingId = scan ? scan.id : null;
  scansState.genreStates.clear();
  scansState.themeStates.clear();

  const filters = (scan && scan.filters) || {};
  for (const id of filters.genre_ids_any || []) scansState.genreStates.set(id, "include");
  for (const id of filters.genre_ids_none || []) scansState.genreStates.set(id, "exclude");
  for (const id of filters.theme_ids_any || []) scansState.themeStates.set(id, "include");
  for (const id of filters.theme_ids_none || []) scansState.themeStates.set(id, "exclude");

  els.scanEditorHeading.textContent = scan ? `Edit Scan: ${scan.name}` : "New Scan";
  els.scanName.value = scan ? scan.name : "";
  els.scanEnabled.checked = scan ? Boolean(scan.enabled) : true;
  els.scanPlatformSearch.value = "";
  els.scanPastDays.value = String((filters.window && filters.window.past_days) ?? 0);
  els.scanFutureDays.value = String((filters.window && filters.window.future_days) ?? 90);
  els.scanNewlyAddedEnabled.checked = Boolean(filters.newly_added_days);
  els.scanNewlyAddedDays.value = String(filters.newly_added_days || 7);
  els.scanMinHypes.value = String(filters.min_hypes || 0);
  els.scanTitleExclude.value = (filters.title_exclude || []).join("\n");
  els.scanTargetStatus.value = scan ? scan.target_status || "" : "inbox";
  els.scanTagExisting.checked = Boolean(scan && scan.tag_existing_with_collection);
  els.scanFetchCovers.checked = scan ? Boolean(scan.fetch_covers) : true;

  populateSelectKeepValue(
    els.scanTargetCollection,
    "None",
    ((state.stats && state.stats.collections) || []).map((c) => [c.slug, c.name])
  );
  els.scanTargetCollection.value = scan && scan.target_collection ? scan.target_collection.slug : "";

  const sched = scan ? scan.schedule_days : null;
  if (!sched) {
    els.scanScheduleMode.value = "manual";
    els.scanScheduleCustomWrap.hidden = true;
  } else if (sched === 1 || sched === 7) {
    els.scanScheduleMode.value = String(sched);
    els.scanScheduleCustomWrap.hidden = true;
  } else {
    els.scanScheduleMode.value = "custom";
    els.scanScheduleDays.value = String(sched);
    els.scanScheduleCustomWrap.hidden = false;
  }

  const knownPlats = options.platforms.filter((p) => p.known);
  const otherPlats = options.platforms.filter((p) => !p.known);
  renderCheckboxGroup(els.scanPlatformsKnown, knownPlats, filters.platform_ids || []);
  renderCheckboxGroup(els.scanPlatformsOther, otherPlats, filters.platform_ids || []);
  renderCheckboxGroup(els.scanRegions, options.release_regions, filters.release_region_ids || []);
  renderCheckboxGroup(els.scanGameTypes, options.game_types, filters.game_type_ids || []);
  renderCheckboxGroup(els.scanGameModes, options.game_modes, filters.game_mode_ids_any || []);
  renderTriChips(els.scanGenresChips, options.genres, scansState.genreStates);
  renderTriChips(els.scanThemesChips, options.themes, scansState.themeStates);

  els.scansListView.hidden = true;
  els.scanEditorForm.hidden = false;
}

function collectCheckedIds(container) {
  return [...container.querySelectorAll('input[type="checkbox"]:checked')].map((cb) => Number(cb.value));
}

function collectScanFormPayload() {
  const platIds = [
    ...collectCheckedIds(els.scanPlatformsKnown),
    ...collectCheckedIds(els.scanPlatformsOther),
  ];
  if (platIds.length === 0) {
    throw new Error("Select at least one platform.");
  }

  const genreAny = [];
  const genreNone = [];
  for (const [id, st] of scansState.genreStates.entries()) {
    if (st === "include") genreAny.push(id);
    else if (st === "exclude") genreNone.push(id);
  }
  const themeAny = [];
  const themeNone = [];
  for (const [id, st] of scansState.themeStates.entries()) {
    if (st === "include") themeAny.push(id);
    else if (st === "exclude") themeNone.push(id);
  }

  let scheduleDays = null;
  if (els.scanScheduleMode.value === "1" || els.scanScheduleMode.value === "7") {
    scheduleDays = Number(els.scanScheduleMode.value);
  } else if (els.scanScheduleMode.value === "custom") {
    scheduleDays = Math.max(1, Number(els.scanScheduleDays.value) || 7);
  }

  const titleExclude = els.scanTitleExclude.value
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);

  return {
    name: els.scanName.value.trim(),
    enabled: els.scanEnabled.checked,
    filters: {
      v: 1,
      platform_ids: platIds,
      window: {
        past_days: Math.max(0, Number(els.scanPastDays.value) || 0),
        future_days: Math.max(0, Number(els.scanFutureDays.value) || 0),
      },
      newly_added_days: els.scanNewlyAddedEnabled.checked
        ? Math.max(1, Number(els.scanNewlyAddedDays.value) || 7)
        : null,
      release_region_ids: collectCheckedIds(els.scanRegions),
      game_type_ids: collectCheckedIds(els.scanGameTypes),
      genre_ids_any: genreAny,
      genre_ids_none: genreNone,
      theme_ids_any: themeAny,
      theme_ids_none: themeNone,
      game_mode_ids_any: collectCheckedIds(els.scanGameModes),
      min_hypes: Math.max(0, Number(els.scanMinHypes.value) || 0),
      title_exclude: titleExclude,
    },
    target_status: els.scanTargetStatus.value || null,
    target_collection: els.scanTargetCollection.value || null,
    tag_existing_with_collection: els.scanTagExisting.checked,
    fetch_covers: els.scanFetchCovers.checked,
    schedule_days: scheduleDays,
  };
}

function renderScanPreviewResults(prev) {
  els.scanPreviewResults.replaceChildren();
  els.scanPreviewResults.hidden = false;

  const summary = document.createElement("div");
  summary.className = "scan-preview-summary";
  summary.textContent = `${prev.fetched_count} fetched from IGDB → ${prev.matched_count} matched → ${prev.new.length} would add, ${prev.duplicates.length} already in library/skipped, ${prev.invalid.length} invalid`;
  els.scanPreviewResults.appendChild(summary);

  const addGroup = (heading, items, fmt) => {
    if (!items || items.length === 0) return;
    const sec = document.createElement("div");
    sec.className = "scan-preview-group";
    const h = document.createElement("h3");
    h.textContent = `${heading} (${items.length})`;
    const ul = document.createElement("ul");
    ul.className = "scan-preview-list";
    for (const item of items) {
      const li = document.createElement("li");
      li.textContent = fmt(item);
      ul.appendChild(li);
    }
    sec.append(h, ul);
    els.scanPreviewResults.appendChild(sec);
  };

  addGroup("Would add", prev.new, (g) => `${g.title}${g.platform ? ` (${g.platform})` : ""}${g.release_date ? ` — ${g.release_date}` : ""}`);
  addGroup("Already in library / skipped", prev.duplicates, (d) => `${d.title} [${d.existing_status === "skipped" ? "Already skipped" : d.existing_status}]`);
  addGroup("Invalid", prev.invalid, (i) => `${i.title || "(untitled)"} — ${i.reason}`);
}

async function runScanPreviewFromForm() {
  clearScansError();
  els.btnPreviewScan.disabled = true;
  try {
    const payload = collectScanFormPayload();
    const prev = await apiFetch("/api/scans/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: payload.name || "Preview",
        filters: payload.filters,
        target_status: payload.target_status,
        target_collection: payload.target_collection,
      }),
    });
    renderScanPreviewResults(prev);
  } catch (err) {
    showScansError(err.message);
  } finally {
    els.btnPreviewScan.disabled = false;
  }
}

async function saveScanFromForm({ runAfter = false } = {}) {
  clearScansError();
  let payload;
  try {
    payload = collectScanFormPayload();
    if (!payload.name) throw new Error("Scan name is required.");
  } catch (err) {
    showScansError(err.message);
    return;
  }

  els.btnSaveScan.disabled = true;
  els.btnSaveAndRunScan.disabled = true;
  try {
    let saved;
    if (scansState.editingId !== null) {
      saved = await apiFetch(`/api/scans/${scansState.editingId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } else {
      saved = await apiFetch("/api/scans", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    }

    if (runAfter) {
      const res = await apiFetch(`/api/scans/${saved.id}/run`, { method: "POST" });
      if (res.status === "error") {
        showScansError(`Scan "${saved.name}" failed: ${res.error_message || "Unknown error"}`);
      } else {
        showToast(`Scan '${saved.name}': ${res.inserted} added, ${res.skipped_duplicates} already in library.`);
        await refreshAll();
      }
    } else {
      showToast(`Saved scan "${saved.name}"`);
    }

    els.scanEditorForm.hidden = true;
    els.scansListView.hidden = false;
    await loadScansList();
  } catch (err) {
    showScansError(err.message);
  } finally {
    els.btnSaveScan.disabled = false;
    els.btnSaveAndRunScan.disabled = false;
  }
}

function wireScansEvents() {
  if (!els.scansDialog) return;
  els.btnNewScan.addEventListener("click", () => openScanEditor(null, els.btnNewScan));
  els.btnScanBack.addEventListener("click", () => {
    clearScansError();
    els.scanEditorForm.hidden = true;
    els.scansListView.hidden = false;
  });
  els.scanScheduleMode.addEventListener("change", () => {
    els.scanScheduleCustomWrap.hidden = els.scanScheduleMode.value !== "custom";
  });
  els.scanPlatformSearch.addEventListener("input", () => {
    if (!scansState.options) return;
    const q = els.scanPlatformSearch.value;
    const curSelected = [
      ...collectCheckedIds(els.scanPlatformsKnown),
      ...collectCheckedIds(els.scanPlatformsOther),
    ];
    renderCheckboxGroup(els.scanPlatformsKnown, scansState.options.platforms.filter((p) => p.known), curSelected, q);
    renderCheckboxGroup(els.scanPlatformsOther, scansState.options.platforms.filter((p) => !p.known), curSelected, q);
  });
  els.btnPreviewScan.addEventListener("click", runScanPreviewFromForm);
  els.btnSaveAndRunScan.addEventListener("click", () => saveScanFromForm({ runAfter: true }));
  els.scanEditorForm.addEventListener("submit", (e) => {
    e.preventDefault();
    saveScanFromForm({ runAfter: false });
  });
}

// --- Boot ---

updateThemeButtonLabel();
wireEvents();
refreshAll()
  .then(() => checkInitialBackfillStatus())
  .catch((err) => {
    showToast(`Failed to load library: ${err.message}`, true);
  });
