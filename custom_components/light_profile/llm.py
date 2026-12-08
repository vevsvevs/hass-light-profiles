"""Offer room-scoped Light Profiles control through the Assist LLM API."""

import asyncio

import probatio as vol
from homeassistant.components.homeassistant import async_should_expose
from homeassistant.components.llm import LLMTools
from homeassistant.const import SERVICE_TURN_ON, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.llm import (
    LLM_API_ASSIST,
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)

from .assist import VoiceCommands, _key, _ru_locations
from .const import DATA_ASSIST, DOMAIN


class SetProfileTool(Tool):
    """Set a profile or its groups in the requested rooms."""

    name = f"{DOMAIN}__set_profile"
    integration = DOMAIN
    title = "Set a lighting profile"
    description = (
        "Turn a Light Profiles mode such as Night mode (Ночной режим) on or off. "
        "Pass the profile name, not a group or ceiling switch name, and list every "
        "area requested by the user. The tool finds all groups in each area. "
        "Pass an empty areas list only to control the whole profile."
    )
    parameters = vol.Schema(
        {
            vol.Required("profile", description="Name of the lighting profile"): str,
            vol.Required("action"): vol.In(("turn_on", "turn_off")),
            vol.Required(
                "areas", description="Every requested area, or [] for the whole profile"
            ): [str],
        }
    )
    annotations = ToolAnnotations(idempotent=True)

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        try:
            args = self.parameters(tool_input.tool_args)
        except vol.Invalid:
            return ToolResult(
                error=True, data={"error": "Invalid profile, action or areas"}
            )
        voice = hass.data[DATA_ASSIST]
        profiles = [
            entry_id
            for entry_id in voice.profile_ids(args["profile"])
            if _has_exposed_switch(hass, voice, entry_id, llm_context)
        ]
        if len(profiles) != 1:
            return ToolResult(
                error=True, data={"error": "Profile unavailable or ambiguous"}
            )
        (entry_id,) = profiles

        area_ids = None
        if args["areas"]:
            registry = ar.async_get(hass)
            assigned_areas = [
                area
                for area_id in voice.area_ids(entry_id)
                if (area := registry.async_get_area(area_id)) is not None
            ]
            area_ids = set()
            for requested in args["areas"]:
                matches = [
                    area.id for area in assigned_areas if _matches_area(requested, area)
                ]
                if len(matches) != 1:
                    return ToolResult(
                        error=True,
                        data={
                            "error": "Area unavailable or ambiguous for this profile",
                            "area": requested,
                        },
                    )
                area_ids.add(matches[0])

        targets = voice.switch_ids(entry_id, area_ids)
        exposed = [
            entity_id
            for entity_id in targets
            if async_should_expose(hass, llm_context.assistant, entity_id)
        ]
        if not exposed:
            return ToolResult(
                error=True,
                data={"error": "No selected profile switches are exposed to Assist"},
            )

        action = args["action"]
        state = STATE_ON if action == SERVICE_TURN_ON else STATE_OFF
        results = await asyncio.gather(
            *(
                self._set_switch(hass, llm_context, entity_id, action, state)
                for entity_id in exposed
            )
        )
        success = [
            entity_id for entity_id, ok in zip(exposed, results, strict=True) if ok
        ]
        failed = [
            entity_id for entity_id, ok in zip(exposed, results, strict=True) if not ok
        ]
        unexposed = len(targets) - len(exposed)
        return ToolResult(
            error=not success,
            data={
                "success": success,
                "failed": failed,
                "unexposed": unexposed,
                "complete": not failed and not unexposed,
            },
        )

    @staticmethod
    async def _set_switch(
        hass: HomeAssistant,
        llm_context: LLMContext,
        entity_id: str,
        action: str,
        state: str,
    ) -> bool:
        try:
            await hass.services.async_call(
                "switch",
                action,
                {"entity_id": entity_id},
                blocking=True,
                context=llm_context.context,
            )
        except HomeAssistantError:
            return False
        return hass.states.is_state(entity_id, state)


def _matches_area(requested: str, area: ar.AreaEntry) -> bool:
    requested = _key(requested)
    labels = {_key(label) for label in (area.name, *area.aliases)}
    return requested == area.id or any(
        requested in {label, f"in {label}", *_ru_locations(label)}
        or f"в {requested}" in _ru_locations(label)
        for label in labels
    )


def _has_exposed_switch(
    hass: HomeAssistant, voice: VoiceCommands, entry_id: str, llm_context: LLMContext
) -> bool:
    return any(
        hass.states.get(entity_id)
        and async_should_expose(hass, llm_context.assistant, entity_id)
        for entity_id in voice.switch_ids(entry_id)
        + voice.switch_ids(entry_id, voice.area_ids(entry_id))
    )


@callback
def async_get_tools(
    hass: HomeAssistant, llm_context: LLMContext, api_id: str
) -> LLMTools | None:
    """Contribute profile control to standard Device control."""
    if api_id != LLM_API_ASSIST or (voice := hass.data.get(DATA_ASSIST)) is None:
        return None
    if not any(
        _has_exposed_switch(hass, voice, entry_id, llm_context)
        for entry_id in voice.profile_ids()
    ):
        return None
    return LLMTools(
        tools=[SetProfileTool()],
        prompt=(
            "Use light_profile__set_profile for Light Profiles modes, including "
            "requests naming multiple rooms. Use the named profile and all "
            "requested areas. Report a partial result when complete is false."
        ),
    )
