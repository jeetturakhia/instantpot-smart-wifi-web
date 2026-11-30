"""Time math for scheduled starts.

The pot's own "delay start" field is a time of day on the pot's clock (the
original app filled it from a clock-time picker, defaulting to 7:30 am), so it
only works if the pot's clock is set correctly. This app never uses it.
Instead the server keeps the schedule and sends an ordinary "start now"
command when the time comes, using the server's clock.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

MAX_AHEAD = timedelta(hours=24)
# A scheduled start is only sent if the server notices it within this window.
# If the server was off or asleep for longer, the start is marked "missed"
# instead of cooking food hours later than planned.
GRACE = timedelta(minutes=10)

# Rough time for the pot to heat up and build pressure before the cook timer
# starts counting. Presets that don't pressurise need no allowance.
NO_PREHEAT = {"slow_cook", "saute", "yogurt", "keep_warm"}
DEFAULT_PREHEAT = 15


class ScheduleError(ValueError):
    pass


def default_preheat(preset: str) -> int:
    return 0 if preset in NO_PREHEAT else DEFAULT_PREHEAT


def parse_clock(value: str) -> tuple[int, int]:
    try:
        hour, minute = (int(part) for part in str(value).split(":")[:2])
    except ValueError:
        raise ScheduleError("Ready-by time must look like 18:30.") from None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ScheduleError("Ready-by time must look like 18:30.")
    return hour, minute


def plan(*, now: datetime, mode: str, cook_time: int, preheat: int,
         start_in: Optional[int] = None, ready_at: Optional[str] = None
         ) -> tuple[datetime, datetime]:
    """Return (start, estimated ready) as timezone-aware datetimes.

    mode "in":       start = now + start_in minutes
    mode "ready_by": start = next occurrence of ready_at - cook - preheat
    """
    if not 0 <= preheat <= 60:
        raise ScheduleError("Heat-up allowance must be 0-60 minutes.")
    work = timedelta(minutes=cook_time + preheat)
    if mode == "in":
        if start_in is None or not 1 <= start_in <= MAX_AHEAD.total_seconds() // 60:
            raise ScheduleError("Start-in must be between 1 minute and 24 hours.")
        start = now + timedelta(minutes=start_in)
        return start, start + work
    if mode == "ready_by":
        hour, minute = parse_clock(ready_at or "")
        ready = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if ready <= now:
            ready += timedelta(days=1)
        start = ready - work
        if start <= now:
            raise ScheduleError(
                f"Too soon: cooking needs about {cook_time + preheat} minutes, "
                f"so it would have to start {_ago(now - start)}. Pick a later "
                "time or start now.")
        if start - now > MAX_AHEAD:
            raise ScheduleError("Schedules can be at most 24 hours ahead.")
        return start, ready
    raise ScheduleError("Unknown schedule mode.")


def _ago(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    return "now" if minutes <= 0 else f"{minutes} min ago"
