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

    on: Mapping[tuple[int, time], tuple[str, ...]]
    off: Mapping[tuple[int, time], tuple[str, ...]]
    duration: timedelta

    @classmethod
    def from_config(cls, data: Mapping[str, Any]) -> "ProfileSchedule":
        def slots(key: str) -> dict[tuple[int, time], tuple[str, ...]]:
            scripts_by_slot: dict[tuple[int, time], list[str]] = {}
            for row in data.get(key, ()):
                when = cv.time(row["time"]).replace(microsecond=0)
                for day in row["days"]:
                    scripts = scripts_by_slot.setdefault(
                        (WEEKDAYS.index(day), when), []
                    )
                    if (script := row.get("script")) and script not in scripts:
                        scripts.append(script)
            return {slot: tuple(scripts) for slot, scripts in scripts_by_slot.items()}

        duration = data.get(AUTO_OFF)
        return cls(
            slots(SCHEDULE_ON),
            slots(SCHEDULE_OFF),
            cv.time_period_dict(duration) if duration else timedelta(),
        )
