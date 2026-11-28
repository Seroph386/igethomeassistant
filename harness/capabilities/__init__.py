"""Modular capability handlers for the offline Nibbler harness."""

from .base import CapabilityHandler, HandlerContext
from .lighting import LightingHandler
from .registry import CapabilityRegistry

__all__ = ["CapabilityHandler", "HandlerContext", "LightingHandler", "CapabilityRegistry"]
