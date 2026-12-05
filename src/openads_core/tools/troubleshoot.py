"""Troubleshooting tools. Playbooks (delivery, fill, VAST, ads.txt) arrive in later releases."""

from __future__ import annotations

from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from openads_core.runtime import Runtime
from openads_core.tools.base import RANGE_WORDS, ToolSpec, resolve_range


def build(rt: Runtime) -> list[ToolSpec]:
    def change_history(
        start_date: str | None = None,
        end_date: str | None = None,
        platform: str = "all",
        entity_id: str | None = None,
    ) -> dict[str, Any]:
        """What changed, when and by whom (GAM change history, SpringServe changelog).

        start_date / end_date: {range_words}. Defaults to the last 7 days.
        entity_id: only changes to this entity.
        """
        start, end = resolve_range(rt, start_date, end_date)
        events = []
        for c in rt.select(platform):
            tz = ZoneInfo(c.timezone)
            for ev in c.changes(
                datetime.combine(start, time.min, tz), datetime.combine(end, time.max, tz)
            ):
                if entity_id and ev.entity_id != entity_id:
                    continue
                events.append(ev)
        events.sort(key=lambda e: e.at, reverse=True)
        return {
            "verdict": f"{len(events)} change(s) between {start} and {end}"
            + (f" on {entity_id}." if entity_id else "."),
            "changes": [e.model_dump(mode="json") for e in events],
        }

    change_history.__doc__ = (change_history.__doc__ or "").format(range_words=RANGE_WORDS)

    return [ToolSpec("change_history", change_history, ("troubleshoot", "yield"))]
