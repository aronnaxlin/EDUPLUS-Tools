from __future__ import annotations

from datetime import datetime, timedelta, timezone


CHINA_TZ = timezone(timedelta(hours=8))
# How long an overdue task that accepts late submissions is still worth surfacing once its course has ended.
LATE_SUBMISSION_WINDOW = timedelta(days=30)


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=CHINA_TZ)
