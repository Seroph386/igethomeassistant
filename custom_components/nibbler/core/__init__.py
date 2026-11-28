"""Portable Nibbler core shared by the harness and the integration.

This package deliberately has no Home Assistant imports. The offline harness
and the installable integration both use these contracts so routing, sessions,
handoffs, authorization checks, and capability handlers cannot drift apart.
"""

from __future__ import annotations

CORE_VERSION = "0.0.0.dev0"

__all__ = ["CORE_VERSION"]
