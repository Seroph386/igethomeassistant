"""Capability-provider interfaces shared by harness and integration."""

from __future__ import annotations

from .base import CapabilityHandler, HandlerContext
from .lighting import LightingHandler
from .metadata import (
    EffectCandidate,
    EffectMetadata,
    EffectMetadataStore,
    MetadataFilterResult,
)
from .registry import CapabilityRegistry

__all__ = [
    "CapabilityHandler",
    "HandlerContext",
    "EffectCandidate",
    "EffectMetadata",
    "EffectMetadataStore",
    "LightingHandler",
    "MetadataFilterResult",
    "CapabilityRegistry",
]
