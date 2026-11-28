"""Backward-compatible import path for the portable Nibbler core."""

from __future__ import annotations

from custom_components.nibbler.core import CORE_VERSION

__version__ = CORE_VERSION
__all__ = ["CORE_VERSION"]
