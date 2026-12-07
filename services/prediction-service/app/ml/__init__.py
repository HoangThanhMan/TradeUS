"""
ML module for prediction service.

Everything torch-backed is resolved lazily. Importing a torch-free member of
this package - app.ml.indicators, say - must not drag the ML runtime in with
it, which is what lets the indicator unit tests run without torch installed.
"""

import importlib
from typing import Any

from app.ml.indicators import TechnicalIndicatorCalculator

__all__ = [
    "TechnicalIndicatorCalculator",
    "ModelManager",
    "CryptoPredictor",
]

# The ModelManager singleton is not exported here: its name collides with the
# app.ml.model_manager submodule. Import it with
# `from app.ml.model_manager import model_manager`.
_LAZY = {"ModelManager", "CryptoPredictor"}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        # importlib, not `from app.ml import ...`: the latter probes this
        # package's attributes first and re-enters __getattr__ forever.
        module = importlib.import_module("app.ml.model_manager")
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
