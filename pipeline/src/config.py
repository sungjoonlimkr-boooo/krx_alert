"""Central configuration for KRX Pulse batch pipeline.

Time Slot Fine-Tuning Guide (시간 미세 조정 안내)
-------------------------------------------------
기본 스냅샷 슬롯은 KST 기준 10:00 / 12:00 / 14:00 / 16:00 입니다.
만약 장 초반/장 마감 직후 데이터 안정화를 위해 실행 시각을 예를 들어
`10:05`, `12:05`, `14:05`, `16:10` 으로 미세 조정하고 싶다면:
1) `.github/workflows/snapshot.yml` 의 cron 분(minute) 필드를 수정하고 (예: `5 1,3,5 * * 1-5`, `10 7 * * 1-5`),
2) 아래 `SLOT_DEFINITIONS` 의 `target_hm` 만 원하는 KST 시각으로 맞추면 됩니다.
   출력 파일명 슬롯 코드(`"1000"`, `"1200"`, `"1400"`, `"1600"`)는 프론트엔드 타임라인 버튼과
   일관성을 유지하기 위해 그대로 두는 것을 권장합니다.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
SlotCode = Literal["1000", "1200", "1400", "1600"]

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "web" / "public" / "data"


@dataclass(frozen=True)
class SlotDefinition:
    """Metadata for each daily execution slot."""

    code: SlotCode
    label: str
    target_hm: tuple[int, int]  # (hour, minute) in KST — adjust here if fine-tuning schedule
    is_market_close: bool


SLOT_DEFINITIONS: dict[SlotCode, SlotDefinition] = {
    "1000": SlotDefinition(code="1000", label="10:00", target_hm=(10, 0), is_market_close=False),
    "1200": SlotDefinition(code="1200", label="12:00", target_hm=(12, 0), is_market_close=False),
    "1400": SlotDefinition(code="1400", label="14:00", target_hm=(14, 0), is_market_close=False),
    "1600": SlotDefinition(code="1600", label="16:00", target_hm=(16, 0), is_market_close=True),
}

ORDERED_SLOTS: tuple[SlotCode, ...] = ("1000", "1200", "1400", "1600")


@dataclass(frozen=True)
class HttpConfig:
    """Anti-ban & rate-limiting HTTP configuration."""

    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    timeout_sec: float = 10.0
    min_interval_sec: float = 0.12  # Polite rate limit (~8 req/s max per host)
    jitter_sec: float = 0.06
    max_retries: int = 3
    backoff_factor: float = 0.6


@dataclass(frozen=True)
class FunnelConfig:
    """2-stage candidate universe funnel thresholds."""

    top_trading_value_per_market: int = 45
    top_volume_surge_per_market: int = 35
    top_foreign_buy_per_market: int = 30
    top_inst_buy_per_market: int = 30
    top_sectors_count: int = 12
    leaders_per_sector: int = 3
    max_universe_size: int = 180
    ohlcv_lookback_bars: int = 250
    drawer_ohlcv_bars: int = 160
    investor_trend_days: int = 20
    manifest_max_trading_days: int = 20


@dataclass(frozen=True)
class PipelineConfig:
    """Aggregated runtime configuration for the batch pipeline."""

    output_dir: Path = DEFAULT_OUTPUT_DIR
    http: HttpConfig = field(default_factory=HttpConfig)
    funnel: FunnelConfig = field(default_factory=FunnelConfig)
    dart_api_key: str | None = field(default_factory=lambda: os.getenv("DART_API_KEY") or None)
    gemini_api_key: str | None = field(default_factory=lambda: os.getenv("GEMINI_API_KEY") or None)


def resolve_nearest_slot(hour: int, minute: int) -> SlotCode:
    """Pick the closest configured KST slot for automatic cron invocations."""
    current_minutes = hour * 60 + minute
    best_code: SlotCode = "1000"
    best_distance = 10_000
    for code, slot_def in SLOT_DEFINITIONS.items():
        target_minutes = slot_def.target_hm[0] * 60 + slot_def.target_hm[1]
        distance = abs(current_minutes - target_minutes)
        if distance < best_distance:
            best_distance = distance
            best_code = code
    return best_code
