"""Shared contracts for logical AI asset identity and validation failures."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class AssetRef(BaseModel):
    """Identify an immutable asset without exposing its physical location."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str = Field(min_length=1)
    asset_key: str = Field(min_length=1)
    revision: str = Field(min_length=1)


class AssetManifestError(ValueError):
    """Raised when an AI asset manifest cannot be trusted or loaded."""
