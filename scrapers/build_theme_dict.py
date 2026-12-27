#!/usr/bin/env python3
"""Top-level CLI wrapper (`python scrapers/build_theme_dict.py`) invoking pipeline scraper."""

from __future__ import annotations

import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parents[1] / "pipeline"
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))

from src.scrapers.build_theme_dict import main

if __name__ == "__main__":
    main()
