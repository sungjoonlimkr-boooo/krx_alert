"""Slot-over-Slot Delta & Persistence (`streak_slots`) Calculator.

Compares the current snapshot against earlier intraday snapshots from the same
trading day (`1000.json`, `1200.json`, `1400.json`) to annotate:
- `is_new: true` (`NEW` badge when entering a ranking relative to the immediate prior slot)
- `rank_delta` (`+3` => `▲3`, `-2` => `▼2`)
- `streak_slots` (consecutive intraday appearances today, e.g. 3+ => `지속 유입`)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, TypeVar

from src.config import ORDERED_SLOTS, SlotCode
from src.schemas import (
    ConfluenceItem,
    DeltaInfo,
    MarketSnapshot,
    RankedStockItem,
    SectorMomentumItem,
    SmartMoneyStockItem,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")


def load_prior_same_day_snapshots(
    date_dir: Path,
    current_slot: SlotCode,
) -> list[MarketSnapshot]:
    """Load all existing snapshots from earlier slots on the same trading date, ordered chronologically."""
    if not date_dir.exists():
        return []

    priors: list[MarketSnapshot] = []
    for slot_code in ORDERED_SLOTS:
        if slot_code >= current_slot:
            break
        candidate_path = date_dir / f"{slot_code}.json"
        if candidate_path.is_file():
            try:
                priors.append(
                    MarketSnapshot.model_validate_json(candidate_path.read_text(encoding="utf-8"))
                )
            except Exception as exc:
                logger.warning("Failed to parse prior slot snapshot %s: %s", candidate_path, exc)
    return priors


def compute_ranked_deltas(
    current_items: list[T],
    prior_lists: list[list[T]],
    key_fn: Callable[[T], str],
    attach_fn: Callable[[T, DeltaInfo], T],
) -> list[T]:
    """Compute rank, prev_rank, rank_delta, is_new, and streak_slots for an ordered list."""
    prior_rank_maps: list[dict[str, int]] = [
        {key_fn(item): idx for idx, item in enumerate(plist, start=1)}
        for plist in prior_lists
    ]
    has_immediate_prev = len(prior_rank_maps) > 0
    immediate_prev_map = prior_rank_maps[-1] if has_immediate_prev else {}

    annotated: list[T] = []
    for rank_idx, item in enumerate(current_items, start=1):
        k = key_fn(item)
        prev_rank = immediate_prev_map.get(k)
        is_new = bool(has_immediate_prev and prev_rank is None)
        rank_delta = (prev_rank - rank_idx) if prev_rank is not None else None

        streak = 1
        for rmap in reversed(prior_rank_maps):
            if k in rmap:
                streak += 1
            else:
                break

        delta = DeltaInfo(
            rank=rank_idx,
            prev_rank=prev_rank,
            rank_delta=rank_delta,
            is_new=is_new,
            streak_slots=streak,
        )
        annotated.append(attach_fn(item, delta))

    return annotated


def apply_intraday_deltas(
    *,
    trading_value_top: list[RankedStockItem],
    volume_surge_top: list[RankedStockItem],
    leading_sectors: list[SectorMomentumItem],
    smart_money_items: list[SmartMoneyStockItem],
    confluence_items: list[ConfluenceItem],
    prior_snapshots: list[MarketSnapshot],
) -> tuple[
    list[RankedStockItem],
    list[RankedStockItem],
    list[SectorMomentumItem],
    list[SmartMoneyStockItem],
    list[ConfluenceItem],
    SlotCode | None,
]:
    """Apply slot-to-slot Delta annotations across all ranked tables."""
    prev_slot: SlotCode | None = prior_snapshots[-1].meta.slot if prior_snapshots else None

    tv_out = compute_ranked_deltas(
        trading_value_top,
        [s.money_flow.trading_value_top for s in prior_snapshots],
        key_fn=lambda x: x.code,
        attach_fn=lambda x, d: x.model_copy(update={"delta": d}),
    )
    vs_out = compute_ranked_deltas(
        volume_surge_top,
        [s.money_flow.volume_surge_top for s in prior_snapshots],
        key_fn=lambda x: x.code,
        attach_fn=lambda x, d: x.model_copy(update={"delta": d}),
    )
    sec_out = compute_ranked_deltas(
        leading_sectors,
        [s.money_flow.leading_sectors for s in prior_snapshots],
        key_fn=lambda x: f"{x.group_type}:{x.group_id}",
        attach_fn=lambda x, d: x.model_copy(update={"delta": d}),
    )
    sm_out = compute_ranked_deltas(
        smart_money_items,
        [s.smart_money.items for s in prior_snapshots],
        key_fn=lambda x: x.code,
        attach_fn=lambda x, d: x.model_copy(update={"delta": d}),
    )
    conf_out = compute_ranked_deltas(
        confluence_items,
        [s.confluence_radar for s in prior_snapshots],
        key_fn=lambda x: x.code,
        attach_fn=lambda x, d: x.model_copy(update={"delta": d}),
    )

    return tv_out, vs_out, sec_out, sm_out, conf_out, prev_slot
