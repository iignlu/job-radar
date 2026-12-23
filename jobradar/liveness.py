"""How long has the bot been quiet, in hours that count?

Shared by the watchdog, which asks while the silence is still going on, and by
each run, which knows exactly how long the gap it has just ended was.
"""

from datetime import datetime, time, timedelta, timezone

RIYADH = timezone(timedelta(hours=3))

# datetime.weekday(): Friday and Saturday, when nothing is scheduled.
WEEKEND = (4, 5)


def parse_stamp(raw) -> datetime | None:
    """An ISO timestamp from the state file, or None if absent or malformed."""
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def working_silence_hours(since: datetime, now: datetime) -> float:
    """Hours from `since` to `now`, leaving out Friday and Saturday in Riyadh.

    Without this, every Sunday morning looks like a three-day outage.
    """
    since, now = since.astimezone(RIYADH), now.astimezone(RIYADH)
    if now <= since:
        return 0.0
    total = now - since
    day = since.date()
    while day <= now.date():
        if day.weekday() in WEEKEND:
            start = datetime.combine(day, time(), RIYADH)
            overlap = min(now, start + timedelta(days=1)) - max(since, start)
            total -= max(overlap, timedelta())
        day += timedelta(days=1)
    return total.total_seconds() / 3600


def is_night(now: datetime) -> bool:
    """True from 21:00 to 07:00 in Riyadh."""
    hour = now.astimezone(RIYADH).hour
    return hour >= 21 or hour < 7
