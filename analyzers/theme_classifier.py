"""Top-level import bridge (`analyzers/theme_classifier.py`) re-exporting pipeline classifier."""

from __future__ import annotations

import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parents[1] / "pipeline"
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))

from src.analyzers.theme_classifier import (  # noqa: E402
    CustomThemeConfig,
    TickerThemeClassification,
    classify_ticker_theme,
    compute_theme_flows,
    extract_driver_tag,
    load_custom_theme_config,
)

__all__ = [
    "CustomThemeConfig",
    "TickerThemeClassification",
    "classify_ticker_theme",
    "compute_theme_flows",
    "extract_driver_tag",
    "load_custom_theme_config",
]
