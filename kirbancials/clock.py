"""America/Phoenix is the dashboard's clock. Arizona does not observe DST."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd

PHOENIX = ZoneInfo("America/Phoenix")
PHOENIX_TZ = "America/Phoenix"


def phoenix_now() -> datetime:
    return datetime.now(PHOENIX)


def phoenix_today() -> date:
    return phoenix_now().date()


def to_phoenix(stamp: pd.Timestamp | datetime) -> pd.Timestamp:
    """Interpret naive stamps as UTC (Finance/Plaid), then convert to Phoenix."""
    value = pd.Timestamp(stamp)
    if value.tzinfo is None:
        value = value.tz_localize("UTC")
    return value.tz_convert(PHOENIX_TZ)


def phoenix_date(stamp: pd.Timestamp | datetime) -> date:
    return to_phoenix(stamp).date()
