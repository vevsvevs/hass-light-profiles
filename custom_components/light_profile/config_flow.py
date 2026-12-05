"""Configure Light Profiles and its groups in Home Assistant."""

import asyncio
import re
from collections import Counter
from functools import partial
from secrets import choice
from string import ascii_lowercase, digits
from typing import Any

import probatio as vol
from homeassistant.components.http import KEY_HASS_USER
from homeassistant.components.light.const import ColorMode, LightEntityFeature
from homeassistant.components.light.helper import brightness_supported, color_supported
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.helpers.http import current_request
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)
from homeassistant.helpers.translation import async_get_translations

from .const import (
    ACTION_OFF,
    ACTION_ON,
    AUTO_OFF,
    BRIGHTNESS,
    COLOR,
    CONFIGURE_EFFECTS,
    DEVICE_PREFIX,
    DOMAIN,
    EFFECT,
    ENTITY_PREFIX,
    GROUP,
    GROUP_AREA,
    GROUP_ENABLED,
    IDENTIFIER,
    INCLUDE_UI,
    INDIVIDUAL,
    LIGHTING,
    LIGHTING_FIELDS,
    LIGHTS,
    PRIORITY,
    PROFILE_FIELDS,
    SCHEDULE_OFF,
    SCHEDULE_ON,
    SOURCES,
    SWITCH_CODE,
    TEMPERATURE,
    TRANSITION_MS,
    WEEKDAYS,
    group_switch_id,
    lighting_flags,
    switch_object_id,
)
from .daylight import available_effects, individual_settings

LIGHTING_SELECTORS = {
    BRIGHTNESS: selector.NumberSelector({"min": 0, "max": 100, "mode": "box"}),
    TEMPERATURE: selector.NumberSelector({"min": 1000, "max": 10000, "mode": "box"}),
    COLOR: selector.ColorRGBSelector(),
    TRANSITION_MS: selector.NumberSelector(
        {"min": 0, "max": 60_000, "step": 1, "mode": "box"}
    ),
}
LIGHTING_LABELS = {
    BRIGHTNESS: "Set brightness",
    TEMPERATURE: "Set color temperature",
    COLOR: "Set RGB color",
    TRANSITION_MS: "Set transition time",
}


async def _lighting_section(hass: HomeAssistant, language: str, keys=LIGHTING_FIELDS):
    labels = await async_get_translations(hass, language, "selector", {DOMAIN})
    fields = {}
    for key in keys:
        flag = f"set_{key}"
        label = labels.get(
            f"component.{DOMAIN}.selector.lighting.options.{flag}",
            LIGHTING_LABELS[key],
        )
        fields[vol.Optional(flag)] = selector.SelectSelector(
            {
                "options": [{"value": "enabled", "label": label}],
                "mode": selector.SelectSelectorMode.LIST,
                "multiple": True,
            }
        )
        fields[vol.Optional(key)] = LIGHTING_SELECTORS[key]
    return section(vol.Schema(fields))


def _lighting_errors(settings: dict[str, Any]) -> dict[str, str]:
    if any(
        settings.get(f"set_{key}") and key not in settings for key in LIGHTING_FIELDS
    ):
        return {"base": "select_lighting_value"}
    return {}


async def _profile_schema(hass: HomeAssistant) -> vol.Schema:
    language = await _form_language(hass)
    labels = await async_get_translations(hass, language, "selector", {DOMAIN})
    prefix = f"component.{DOMAIN}.selector.schedule"
    weekday_names = (
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    )
    schedule = selector.ObjectSelector(
        {
            "multiple": True,
            "label_field": "time",
            "description_field": "days",
            "fields": {
                "time": {
                    "label": labels.get(f"{prefix}.time", "Time"),
                    "selector": selector.TimeSelector(),
                },
                "days": {
                    "label": labels.get(f"{prefix}.days", "Days of the week"),
                    "selector": selector.SelectSelector(
                        {
                            "options": [
                                {
                                    "value": day,
                                    "label": labels.get(
                                        f"{prefix}.options.{day}", name
                                    ),
                                }
                                for day, name in zip(
                                    WEEKDAYS, weekday_names, strict=True
                                )
                            ],
                            "mode": selector.SelectSelectorMode.LIST,
                            "multiple": True,
                        }
                    ),
                },
            },
        }
    )
    return vol.Schema(
        {
            vol.Optional(CONF_NAME): selector.TextSelector(),
            vol.Optional(PRIORITY): selector.NumberSelector({"mode": "box", "step": 1}),
            vol.Optional(ACTION_ON): selector.EntitySelector(
                {"domain": ["scene", "script"]}
            ),
            vol.Optional(ACTION_OFF): selector.EntitySelector(
                {"domain": ["scene", "script"]}
            ),
            vol.Optional(AUTO_OFF): selector.DurationSelector(),
            vol.Optional(SCHEDULE_ON): schedule,
            vol.Optional(SCHEDULE_OFF): schedule,
        }
    )


def _profile_settings(data: dict[str, Any]) -> dict[str, Any]:
    settings = {key: data[key] for key in PROFILE_FIELDS if data.get(key)}
    # Older schedules can contain a per-row script. The profile now owns actions.
    for key in (SCHEDULE_ON, SCHEDULE_OFF):
        if key in settings:
            settings[key] = [
                {field: row[field] for field in ("time", "days") if field in row}
                for row in settings[key]
            ]
    return settings


def _new_switch_code(
    hass: HomeAssistant, used: set[str], profile_code: str | None = None
) -> str:
    registry = er.async_get(hass)
    while True:
        code = "".join(choice(ascii_lowercase + digits) for _ in range(4))
        object_id = (
            switch_object_id(profile_code, code)
            if profile_code
            else switch_object_id(code)
        )
        entity_id = f"switch.{object_id}"
        if (
            code not in used
            and not registry.async_get(entity_id)
            and not hass.states.get(entity_id)
        ):
            return code


def _switch_identifier(hass: HomeAssistant, registry_id: str, object_id: str) -> str:
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, registry_id) or (
        f"switch.{object_id}"
    )


def _target_selection(hass: HomeAssistant, target: dict[str, Any]) -> TargetSelection:
    selection = TargetSelection(vol.Schema(cv.TARGET_SERVICE_FIELDS)(target))
    registry = er.async_get(hass)
    for item in (selection, selection.exclude):
        if item is not None:
            item.entity_ids = {
                er.async_resolve_entity_id(registry, entity_id) or entity_id
                for entity_id in item.entity_ids
            }
    return selection


def _selected_lights(hass: HomeAssistant, target: dict[str, Any]) -> list[str]:
    selected = async_extract_referenced_entity_ids(
        hass,
        _target_selection(hass, target),
        expand_group=False,
        primary_entities_only=False,
    )
    return sorted(
        entity_id
        for entity_id in selected.referenced | selected.indirectly_referenced
        if entity_id.startswith("light.")
    )


def _source_target(sources: list[str]) -> dict[str, list[str]]:
    return {
        key: [
            source.removeprefix(prefix)
            for source in sources
            if source.startswith(prefix)
        ]
        for key, prefix in (("device_id", DEVICE_PREFIX), ("entity_id", ENTITY_PREFIX))
    }


def _selected_sources(hass: HomeAssistant, target: dict[str, Any]) -> list[str]:
    selection = _target_selection(hass, target)
    devices, entities = selection.device_ids, selection.entity_ids
    if (
        selection.area_ids
        or selection.floor_ids
        or selection.label_ids
        or selection.exclude
    ):
        selected = async_extract_referenced_entity_ids(
            hass, selection, expand_group=False, primary_entities_only=False
        )
        devices = selected.referenced_devices
        entities = selected.referenced | selected.indirectly_referenced
    sources = [f"{DEVICE_PREFIX}{device}" for device in sorted(devices)]
    sources.extend(f"{ENTITY_PREFIX}{entity}" for entity in sorted(entities))
    if not sources and selection.has_any_target:
        raise vol.Invalid("No sources selected")
    return sources


class LightProfileConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create and edit independent lighting profiles."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        priorities = {entry.data[PRIORITY] for entry in self._async_current_entries()}
        errors = {}
        defaults = {PRIORITY: max(priorities, default=0) + 10}
        if user_input is not None:
            defaults = user_input
            title, priority, errors = _profile_values(self.hass, user_input, priorities)
            if not errors:
                await self.async_set_unique_id(str(priority))
                self._abort_if_unique_id_configured()
                used = {
                    entry.data[SWITCH_CODE]
                    for entry in self._async_current_entries()
                    if SWITCH_CODE in entry.data
                }
                return self.async_create_entry(
                    title=title,
                    data={
                        PRIORITY: priority,
                        **_profile_settings(user_input),
                        SWITCH_CODE: _new_switch_code(self.hass, used),
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                await _profile_schema(self.hass), defaults
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return LightProfileOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Expose light groups on the integration page."""
        return {GROUP: LightGroupFlow}


class LightProfileOptionsFlow(OptionsFlow):
    """Open profile settings from the gear on the integration page."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self.config_entry
        defaults = {
            CONF_NAME: entry.title,
            PRIORITY: entry.data[PRIORITY],
            **_profile_settings(entry.data),
        }
        errors = {}
        if user_input is not None:
            defaults = user_input
            priorities = {
                other.data[PRIORITY]
                for other in self.hass.config_entries.async_entries(
                    DOMAIN, include_ignore=False
                )
                if other is not entry
            }
            title, priority, errors = _profile_values(self.hass, user_input, priorities)
            if not errors:
                self.hass.config_entries.async_update_entry(
                    entry,
                    title=title,
                    data={
                        **{
                            key: value
                            for key, value in entry.data.items()
                            if key not in PROFILE_FIELDS
                        },
                        PRIORITY: priority,
                        **_profile_settings(user_input),
                    },
                    unique_id=str(priority),
                )
                return self.async_create_entry(title="", data=entry.options)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                await _profile_schema(self.hass), defaults
            ),
            errors=errors,
            description_placeholders={
                IDENTIFIER: _switch_identifier(
                    self.hass, entry.entry_id, switch_object_id(entry.data[SWITCH_CODE])
                )
            },
        )


@callback
def _profile_values(
    hass: HomeAssistant, user_input: dict[str, Any], priorities: set[int]
) -> tuple[str, int | None, dict[str, str]]:
    title = user_input.get(CONF_NAME, "").strip()
    value = user_input.get(PRIORITY)
    priority = int(value) if value is not None and float(value).is_integer() else None
    errors = {}
    if not title:
        errors[CONF_NAME] = "empty_profile_name"
    if priority is None:
        errors[PRIORITY] = "invalid_priority"
    elif priority in priorities or hass.config_entries.flow.async_progress_by_handler(
        DOMAIN, match_context={"unique_id": str(priority)}
    ):
        errors[PRIORITY] = "duplicate_priority"
    for key in (SCHEDULE_ON, SCHEDULE_OFF):
        if any(
            not row.get("time") or not row.get("days")
            for row in user_input.get(key, ())
        ):
            errors[key] = "incomplete_schedule"
    return title, priority, errors


class LightGroupFlow(ConfigSubentryFlow):
    """Create or edit one group."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the group creation form."""
        return await self._group_form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the existing group configuration."""
        return await self._group_form(
            "reconfigure", user_input, self._get_reconfigure_subentry()
        )

    async def async_step_individual(self, user_input=None) -> SubentryFlowResult:
        options = {
            f"choose_{entity_id.split('.', 1)[1]}": (
                f"✓ {name}" if entity_id in self._individual else name
            )
            for entity_id, name in self._light_names.items()
        }
        labels = await async_get_translations(
            self.hass, self._language, "selector", {DOMAIN}
        )
        options["save_group"] = labels.get(
            f"component.{DOMAIN}.selector.individual.options.done", "Done"
        )
        return self.async_show_menu(step_id="individual", menu_options=options)

    async def _open_light(self, entity_id: str, user_input=None) -> SubentryFlowResult:
        self._editing_light = entity_id
        return await self.async_step_light()

    async def async_step_save_group(self, user_input=None) -> SubentryFlowResult:
        subentry = (
            self._get_reconfigure_subentry()
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        return await self._group_form(
            self.source, self._draft, subentry, individual=self._individual
        )

    async def async_step_light(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        entity_id = self._editing_light
        saved = self._individual.get(entity_id, {})
        state = self.hass.states.get(entity_id)
        attrs = state.attributes if state else {}
        modes = attrs.get("supported_color_modes") or ()
        features = attrs.get("supported_features")
        fields = {}
        # Core can convert between color temperature and RGB-capable modes.
        supports_color = (
            not modes or ColorMode.COLOR_TEMP in modes or color_supported(modes)
        )
        saved_lighting = lighting_flags(saved)
        defaults = {**saved, LIGHTING: saved_lighting}
        supported = {
            BRIGHTNESS: not modes or brightness_supported(modes),
            TEMPERATURE: supports_color,
            COLOR: supports_color,
            TRANSITION_MS: features is None or features & LightEntityFeature.TRANSITION,
        }
        lighting_keys = [
            key for key in LIGHTING_FIELDS if supported[key] or key in saved_lighting
        ]
        if lighting_keys:
            fields[vol.Optional(LIGHTING)] = await _lighting_section(
                self.hass, self._language, lighting_keys
            )
        available = _selected_effects(
            self.hass,
            [entity_id],
            {entity_id: saved[EFFECT]} if EFFECT in saved else {},
        )
        if available:
            effect_options = await _effect_options(self.hass, available, self._language)
            labels = effect_options[entity_id]
            fields[vol.Optional(EFFECT)] = selector.SelectSelector(
                {
                    "options": [{"value": "", "label": "—"}]
                    + [
                        {"value": effect, "label": label}
                        for effect, label in labels.items()
                    ],
                    "mode": selector.SelectSelectorMode.DROPDOWN,
                }
            )
            if saved.get(EFFECT) not in labels:
                defaults.pop(EFFECT, None)

        errors = {}
        if user_input is not None:
            lighting = user_input.get(LIGHTING, {})
            errors = _lighting_errors(lighting)
            if not errors:
                settings = (
                    {EFFECT: effect} if (effect := user_input.get(EFFECT)) else {}
                )
                if any(key in lighting for key in LIGHTING_FIELDS):
                    settings[LIGHTING] = lighting
                if settings:
                    self._individual[entity_id] = settings
                else:
                    self._individual.pop(entity_id, None)
                return await self.async_step_individual()
            defaults = user_input

        return self.async_show_form(
            step_id="light",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), defaults
            ),
            errors=errors,
            description_placeholders={"light": self._light_names[entity_id]},
        )

    async def _group_form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        subentry: ConfigSubentry | None = None,
        *,
        individual: dict[str, dict[str, Any]] | None = None,
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        defaults = dict(subentry.data, name=subentry.title) if subentry else {}
        defaults[LIGHTING] = lighting_flags(defaults, group=True) if subentry else {}
        defaults[LIGHTING].setdefault(COLOR, [255, 220, 180])
        defaults[LIGHTING].setdefault(BRIGHTNESS, 10)
        saved = individual_settings(subentry.data) if subentry else {}
        if subentry:
            defaults.setdefault(CONFIGURE_EFFECTS, bool(saved))
            defaults.setdefault(GROUP_ENABLED, True)
            defaults[LIGHTS] = {"entity_id": subentry.data[LIGHTS]}
            defaults[SOURCES] = _source_target(subentry.data.get(SOURCES, []))

        if user_input is not None:
            defaults = user_input
            data = dict(user_input)
            title = data.pop(CONF_NAME, "").strip()
            data.setdefault(LIGHTING, {})
            errors.update(_lighting_errors(data[LIGHTING]))
            try:
                data[LIGHTS] = _selected_lights(self.hass, data.get(LIGHTS, {}))
            except vol.Invalid:
                data[LIGHTS] = []
            try:
                data[SOURCES] = _selected_sources(self.hass, data.get(SOURCES, {}))
            except vol.Invalid:
                errors[SOURCES] = "select_sources"

            if not title:
                errors[CONF_NAME] = "empty_name"
            if not data[LIGHTS]:
                errors[LIGHTS] = "select_lights"

            lights = set(data[LIGHTS])
            entry = self._get_entry()
            for existing in entry.subentries.values():
                if existing.subentry_type != GROUP or existing is subentry:
                    continue
                if existing.title.casefold() == title.casefold():
                    errors[CONF_NAME] = "duplicate_name"
                if lights.intersection(existing.data[LIGHTS]):
                    errors[LIGHTS] = "light_already_grouped"

            if not errors:
                if individual is None:
                    individual = {
                        entity_id: settings
                        for entity_id, settings in saved.items()
                        if entity_id in lights
                    }
                    if data[CONFIGURE_EFFECTS]:
                        self._draft = {
                            **data,
                            CONF_NAME: title,
                            LIGHTS: {"entity_id": data[LIGHTS]},
                            SOURCES: _source_target(data[SOURCES]),
                        }
                        self._individual = individual
                        self._language = await _form_language(self.hass)
                        self._light_names = {
                            entity_id: _light_name(self.hass, entity_id)
                            for entity_id in data[LIGHTS]
                        }
                        counts = Counter(self._light_names.values())
                        self._light_names = {
                            entity_id: f"{name} ({entity_id})"
                            if counts[name] > 1
                            else name
                            for entity_id, name in self._light_names.items()
                        }
                        # Native menu options resolve to step methods on this flow.
                        for entity_id in self._light_names:
                            object_id = entity_id.split(".", 1)[1]
                            setattr(
                                self,
                                f"async_step_choose_{object_id}",
                                partial(self._open_light, entity_id),
                            )
                        return await self.async_step_individual()
                data[INDIVIDUAL] = individual
                if subentry is None:
                    used = {
                        item.data[SWITCH_CODE]
                        for item in entry.subentries.values()
                        if item.subentry_type == GROUP
                    }
                    data[SWITCH_CODE] = _new_switch_code(
                        self.hass, used, entry.data[SWITCH_CODE]
                    )
                    return self.async_create_entry(title=title, data=data)
                data[SWITCH_CODE] = subentry.data[SWITCH_CODE]
                return self.async_update_and_abort(
                    entry, subentry, title=title, data=data
                )

        fields = {
            vol.Optional(CONF_NAME): selector.TextSelector(),
            vol.Optional(GROUP_AREA): selector.AreaSelector(),
            vol.Optional(GROUP_ENABLED, default=True): selector.BooleanSelector(),
            vol.Optional(LIGHTS): selector.TargetSelector(
                {"entity": {"domain": "light"}, "primary_entities_only": False}
            ),
        }
        schema = vol.Schema(
            {
                **fields,
                vol.Optional(LIGHTING): await _lighting_section(
                    self.hass, await _form_language(self.hass)
                ),
                vol.Optional(SOURCES): selector.TargetSelector(
                    {"primary_entities_only": False}
                ),
                vol.Optional(INCLUDE_UI, default=False): selector.BooleanSelector(),
                vol.Optional(
                    CONFIGURE_EFFECTS, default=False
                ): selector.BooleanSelector(),
            }
        )
        placeholders = None
        if subentry is not None:
            entry = self._get_entry()
            placeholders = {
                IDENTIFIER: _switch_identifier(
                    self.hass,
                    group_switch_id(entry.entry_id, subentry.subentry_id),
                    switch_object_id(
                        entry.data[SWITCH_CODE], subentry.data[SWITCH_CODE]
                    ),
                )
            }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, defaults),
            errors=errors,
            description_placeholders=placeholders,
            last_step=False,
        )


@callback
def _selected_effects(
    hass: HomeAssistant, lights: list[str], saved: dict[str, str]
) -> dict[str, tuple[str, ...]]:
    """Read effects only from the lights selected for this group."""
    available = {}
    for entity_id in lights:
        effects = available_effects(hass.states.get(entity_id))
        if effects is None and entity_id in saved:
            effects = (saved[entity_id],)
        if effects:
            available[entity_id] = effects
    return available


async def _form_language(hass: HomeAssistant) -> str:
    """Follow the authenticated user's frontend language when it is saved."""
    request = current_request.get()
    if request is not None and (user := request.get(KEY_HASS_USER)) is not None:
        from homeassistant.components.frontend.storage import async_user_store

        store = await async_user_store(hass, user.id)
        locale = store.data.get("language")
        if isinstance(locale, dict) and isinstance(
            language := locale.get("language"), str
        ):
            if re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", language):
                return language
    return hass.config.language


def _light_name(hass: HomeAssistant, entity_id: str) -> str:
    if state := hass.states.get(entity_id):
        return state.name
    if entry := er.async_get(hass).async_get(entity_id):
        if name := entry.name or entry.original_name:
            return name
    return entity_id.split(".", 1)[1].replace("_", " ")


async def _effect_options(
    hass: HomeAssistant, available: dict[str, tuple[str, ...]], language: str
) -> dict[str, dict[str, str]]:
    registry = er.async_get(hass)
    entries = {entity_id: registry.async_get(entity_id) for entity_id in available}
    platforms = {
        entry.platform for entry in entries.values() if entry and entry.translation_key
    }
    entity_labels, light_labels = await asyncio.gather(
        async_get_translations(hass, language, "entity", platforms),
        async_get_translations(hass, language, "entity_component", {"light"}),
    )

    options = {}
    for entity_id, effects in available.items():
        entry = entries[entity_id]
        labels = {}
        for effect in effects:
            suffix = f"state_attributes.effect.state.{effect}"
            translated = None
            if entry and entry.translation_key:
                translated = entity_labels.get(
                    f"component.{entry.platform}.entity.light.{entry.translation_key}.{suffix}"
                )
            label = translated or light_labels.get(
                f"component.light.entity_component._.{suffix}", effect
            )
            labels[effect] = label
        options[entity_id] = labels
    return options
