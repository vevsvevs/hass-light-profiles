"""Constants for Light Profiles."""

from collections.abc import Mapping
from typing import Any

DOMAIN = "light_profile"
GROUP = "light_group"
GROUP_ENABLED = "enabled"
GROUP_AREA = "area"
DATA_ASSIST = "light_profile.assist"
PROFILE_STATE_UPDATED = "light_profile_state_updated"

LIGHTS = "lights"
LIGHTING = "lighting"
SOURCES = "sources"
INCLUDE_UI = "include_ui"
DEVICE_PREFIX = "device:"
ENTITY_PREFIX = "entity:"
BRIGHTNESS = "brightness"
TEMPERATURE = "temperature"
COLOR = "color"
COLOR_MODE = "color_mode"
MODE_OFF = "off"
TRANSITION_MS = "transition_ms"
LIGHTING_FIELDS = (BRIGHTNESS, TEMPERATURE, COLOR, TRANSITION_MS)
EFFECT = "effect"
EFFECTS = "effects"
INDIVIDUAL = "individual"
CONFIGURE_EFFECTS = "configure_effects"
PRIORITY = "priority"
AUTO_OFF = "auto_off"
SCHEDULE_ON = "schedule_on"
SCHEDULE_OFF = "schedule_off"
ACTION_ON = "action_on"
ACTION_OFF = "action_off"
PROFILE_FIELDS = (ACTION_ON, ACTION_OFF, AUTO_OFF, SCHEDULE_ON, SCHEDULE_OFF)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
IDENTIFIER = "identifier"


SWITCH_CODE = "switch_code"


def switch_object_id(profile_code: str, group_code: str | None = None) -> str:
    """Build the entity object ID from a profile and optional group code."""
    base = f"{DOMAIN}_{profile_code}"
    return f"{base}_group_{group_code}" if group_code else base


def group_switch_id(entry_id: str, group_id: str) -> str:
    """Return the registry key of a group's switch."""
    return f"{entry_id}:group:{group_id}"


def group_color_mode(settings: Mapping[str, Any]) -> str:
    """Use the explicit mode or interpret an existing group preset."""
    mode = settings.get(COLOR_MODE)
    if mode in (TEMPERATURE, COLOR):
        return mode
    return COLOR if COLOR in settings and not settings.get(TEMPERATURE) else TEMPERATURE


def lighting_flags(
    settings: Mapping[str, Any], *, group: bool = False
) -> dict[str, Any]:
    """Return the saved controls or express an existing preset as checked fields."""
    if group and settings.get(COLOR_MODE) == MODE_OFF:
        settings = {**settings, BRIGHTNESS: 0}
    if LIGHTING in settings:
        result = dict(settings[LIGHTING])
        if BRIGHTNESS in settings:
            result[BRIGHTNESS] = settings[BRIGHTNESS]
            result[f"set_{BRIGHTNESS}"] = ["enabled"]
        return result

    mode = group_color_mode(settings) if group else None
    result = {}
    for key in LIGHTING_FIELDS:
        if key in settings and (key != TEMPERATURE or settings[key]):
            result[key] = settings[key]
            if mode is None or key in (BRIGHTNESS, TRANSITION_MS, mode):
                result[f"set_{key}"] = ["enabled"]
    if group and TRANSITION_MS not in result:
        result[TRANSITION_MS] = 0
        result[f"set_{TRANSITION_MS}"] = ["enabled"]
    return result


def lighting_values(
    settings: Mapping[str, Any], *, group: bool = False
) -> dict[str, Any]:
    """Keep the enabled lighting settings, with RGB winning within a preset."""
    flags = lighting_flags(settings, group=group)
    values = {
        key: flags[key]
        for key in LIGHTING_FIELDS
        if flags.get(f"set_{key}") and key in flags
    }
    if COLOR in values:
        values.pop(TEMPERATURE, None)
    return values
