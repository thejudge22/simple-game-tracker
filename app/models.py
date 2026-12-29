"""Pydantic models for the Nintendo Game Tracker REST API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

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
