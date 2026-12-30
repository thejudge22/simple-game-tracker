"""Pydantic models for the Nintendo Game Tracker REST API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

GameStatus = Literal["inbox", "playing", "to_play", "played"]
PlayStatus = Literal["unplayed", "playing", "completed", "dropped", "on_hold"]
DisplayMode = Literal["table", "grid"]


class GameCreate(BaseModel):
    title: str = Field(..., min_length=1)
    edition_key: str | None = ""
    platform: str | None = None
    release_date: str | None = None
    genre_tags: str | None = None
    source_batch: str | None = None
    status: GameStatus | None = "inbox"
    played: bool = False
    date_played: str | None = None
    notes: str | None = None
    link: str | None = None
    play_status: PlayStatus | None = None
    cover_url: str | None = None
    external_source: str | None = None
    external_id: str | None = None
    collections: list[str] = Field(default_factory=list)


class GameUpdate(BaseModel):
    title: str | None = None
    edition_key: str | None = None
    platform: str | None = None
    release_date: str | None = None
    genre_tags: str | None = None
    source_batch: str | None = None
    status: GameStatus | None = None
    played: bool | None = None
    date_played: str | None = None
    notes: str | None = None
    link: str | None = None
    play_status: PlayStatus | None = None
    cover_url: str | None = None
    external_source: str | None = None
    external_id: str | None = None
    collections: list[str] | None = None


class CollectionCreate(BaseModel):
    name: str = Field(..., min_length=1)
    slug: str | None = None
    description: str | None = None
    display_mode: DisplayMode = "table"
    sort_order: int = 0


class CollectionUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    display_mode: DisplayMode | None = None
    sort_order: int | None = None


class IgnoredCreate(BaseModel):
    title: str = Field(..., min_length=1)
    edition_key: str | None = ""
    external_source: str | None = None
    external_id: str | None = None


class IgnoredRestore(BaseModel):
    status: GameStatus = "inbox"


class ImportResult(BaseModel):
    inserted: int
    skipped_duplicates: int
    errors: int
    inserted_titles: list[str]
    duplicate_titles: list[str]
    error_details: list[str]
    ignored_inserted: int = 0
    scans_inserted: int = 0


class CoverFetchRequest(BaseModel):
    image_url: str | None = None
    external_source: str | None = None
    external_id: str | None = None


class BackfillRequest(BaseModel):
    game_ids: list[int] | None = None
    collection: str | None = None
    status: str | None = None
    overwrite: bool = False


class ScanWindow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    past_days: int = Field(default=0, ge=0)
    future_days: int = Field(default=90, ge=0)


class ScanFilters(BaseModel):
    model_config = ConfigDict(extra="ignore")

    v: int = 1
    platform_ids: list[int] = Field(..., min_length=1)
    window: ScanWindow = Field(default_factory=ScanWindow)
    newly_added_days: int | None = Field(default=None, ge=1)
    release_region_ids: list[int] = Field(default_factory=list)
    game_type_ids: list[int] = Field(default_factory=list)
    genre_ids_any: list[int] = Field(default_factory=list)
    genre_ids_none: list[int] = Field(default_factory=list)
    theme_ids_any: list[int] = Field(default_factory=list)
    theme_ids_none: list[int] = Field(default_factory=list)
    game_mode_ids_any: list[int] = Field(default_factory=list)
    min_hypes: int = Field(default=0, ge=0)
    title_exclude: list[str] = Field(default_factory=list)


class ScanCreate(BaseModel):
    name: str = Field(..., min_length=1)
    enabled: bool = True
    filters: ScanFilters
    target_status: GameStatus | None = "inbox"
    target_collection: str | None = None
    tag_existing_with_collection: bool = False
    fetch_covers: bool = True
    schedule_days: int | None = Field(default=None, ge=1)


class ScanUpdate(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    filters: ScanFilters | None = None
    target_status: GameStatus | None = None
    target_collection: str | None = None
    tag_existing_with_collection: bool | None = None
    fetch_covers: bool | None = None
    schedule_days: int | None = Field(default=None, ge=1)


class ScanPreviewRequest(BaseModel):
    name: str | None = None
    filters: ScanFilters
    target_status: GameStatus | None = "inbox"
    target_collection: str | None = None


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

    @model_validator(mode="after")
    def validate_action_fields(self) -> "BulkGameAction":
        if self.action == "set_status" and "status" not in self.model_fields_set:
            raise ValueError("status must be explicitly provided for set_status (use null for Collection Only).")
        if self.action in {"add_collection", "remove_collection", "move_collection"}:
            if not (self.collection and self.collection.strip()):
                raise ValueError(f"collection is required for {self.action}.")
        if self.action == "move_collection":
            if not (self.from_collection and self.from_collection.strip()):
                raise ValueError("from_collection is required for move_collection.")
        return self

