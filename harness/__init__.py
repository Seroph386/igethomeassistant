"""Pre-alpha, offline harness for the planned Nibbler conversation integration.

This package is intentionally not a Home Assistant integration. It must never
perform service calls, network requests, or device actions.
"""

__version__ = "0.0.0.dev0"
PRE_ALPHA = True

__all__ = ["PRE_ALPHA", "__version__"]
