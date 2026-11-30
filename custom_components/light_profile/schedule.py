"""Read the weekly schedule and countdown settings of a profile."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time, timedelta
from typing import Any

from homeassistant.helpers import config_validation as cv

from .const import AUTO_OFF, SCHEDULE_OFF, SCHEDULE_ON, WEEKDAYS


@dataclass(frozen=True, slots=True)
class ProfileSchedule:
    """Actions indexed by weekday and local time."""

    on: frozenset[tuple[int, time]]
    off: frozenset[tuple[int, time]]
    duration: timedelta

    @classmethod
    def from_config(cls, data: Mapping[str, Any]) -> "ProfileSchedule":
        def slots(key: str) -> frozenset[tuple[int, time]]:
            return frozenset(
                (WEEKDAYS.index(day), cv.time(row["time"]).replace(microsecond=0))
                for row in data.get(key, ())
                for day in row["days"]
            )

        duration = data.get(AUTO_OFF)
        return cls(
            slots(SCHEDULE_ON),
            slots(SCHEDULE_OFF),
            cv.time_period_dict(duration) if duration else timedelta(),
        )
