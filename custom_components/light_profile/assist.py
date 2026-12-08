"""Register local Assist sentences for profile and group switches."""

import re

from hassil.recognize import RecognizeResult
from hassil.util import normalize_for_matching
from homeassistant.components.conversation import ConversationInput
from homeassistant.components.conversation.agent_manager import get_agent_manager
from homeassistant.const import SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, group_switch_id

type VoiceTarget = tuple[str, str | None, str]


def _escape_sentence(text: str) -> str:
    return re.sub(r"([\\()[\]{}<>|;])", r"\\\1", text)


def _key(text: str) -> str:
    return normalize_for_matching(text).text.casefold()


def _ru_locations(name: str) -> set[str]:
    # Common room names such as «Гостиная», «Ванная» and «Кухня».
    if name.startswith(("в ", "во ", "на ")):
        return {name}
    locations = {f"в {name}"}
    for suffix, ending in (("ая", "ой"), ("яя", "ей"), ("ня", "не")):
        if name.endswith(suffix):
            locations.add(f"в {name[: -len(suffix)]}{ending}")
            break
    return locations


class VoiceCommands:
    """Route a spoken name to the profile or the explicitly named room."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._profiles: dict[str, tuple[str, dict[str, set[str]]]] = {}
        self._unregister = None
        self._targets: dict[str, set[VoiceTarget]] = {}
        self._room_commands: dict[str, str] = {}

    @callback
    def update(self, entry_id: str, name: str, areas: dict[str, set[str]]) -> None:
        self._profiles[entry_id] = (name, areas)
        self._refresh()

    @callback
    def remove(self, entry_id: str) -> None:
        self._profiles.pop(entry_id, None)
        self._refresh()

    def profile_ids(self, name: str | None = None) -> list[str]:
        if name is None:
            return list(self._profiles)
        key = _key(name)
        return [
            entry_id
            for entry_id, (title, _) in self._profiles.items()
            if key == _key(title)
        ]

    def area_ids(self, entry_id: str) -> set[str]:
        return set(self._profiles[entry_id][1])

    def switch_ids(self, entry_id: str, area_ids: set[str] | None = None) -> list[str]:
        areas = self._profiles[entry_id][1]
        unique_ids = (
            [entry_id]
            if area_ids is None
            else [
                group_switch_id(entry_id, group_id)
                for area_id in sorted(area_ids)
                for group_id in sorted(areas[area_id])
            ]
        )
        registry = er.async_get(self.hass)
        return [
            entity_id
            for unique_id in unique_ids
            if (entity_id := registry.async_get_entity_id("switch", DOMAIN, unique_id))
        ]

    @callback
    def _refresh(self) -> None:
        targets: dict[str, set[VoiceTarget]] = {}
        room_commands = {}
        registry = ar.async_get(self.hass)
        for entry_id, (title, areas) in self._profiles.items():
            name = _key(title)
            if not name:
                continue
            for enabled, ru, en in (
                (True, "включи", "turn on"),
                (False, "выключи", "turn off"),
            ):
                action = SERVICE_TURN_ON if enabled else SERVICE_TURN_OFF
                for sentence in (f"{ru} {name}", f"{en} {name}"):
                    targets.setdefault(sentence, set()).add((entry_id, None, action))
                for area_id in areas:
                    if not (area := registry.async_get_area(area_id)):
                        continue
                    target = (entry_id, area_id, action)
                    room_commands[f"{ru} {name}"] = "и"
                    room_commands[f"{en} {name}"] = "and"
                    for label in (area.name, *area.aliases):
                        label = _key(label)
                        if not label:
                            continue
                        for location in _ru_locations(label):
                            targets.setdefault(f"{ru} {name} {location}", set()).add(
                                target
                            )
                        targets.setdefault(f"{en} {name} in {label}", set()).add(target)

        if targets == self._targets and room_commands == self._room_commands:
            return
        self._targets = targets
        self._room_commands = room_commands
        if self._unregister is not None:
            self._unregister()
            self._unregister = None
        if targets:
            self._unregister = get_agent_manager(self.hass).register_trigger(
                sentences=[_escape_sentence(sentence) for sentence in targets]
                + [
                    f"{_escape_sentence(prefix)} {{first_room}} {joiner} {{last_room}}"
                    for prefix, joiner in room_commands.items()
                ],
                trigger_callback=self._handle,
            )

    def _resolve_rooms(self, text: str, prefix: str, joiner: str) -> set[VoiceTarget]:
        """Resolve every room of a compound command before switching any group."""
        targets = set()
        prepositions = ("в ", "во ", "на ") if joiner == "и" else ("in ",)
        for room in text[len(prefix) + 1 :].split(f" {joiner} "):
            if not room:
                return set()
            matches = self._targets.get(f"{prefix} {room}", set())
            if not matches:
                matches = set().union(
                    *(
                        self._targets.get(f"{prefix} {prep}{room}", set())
                        for prep in prepositions
                    )
                )
            if len(matches) != 1:
                return set()
            targets.update(matches)
        return targets

    async def _handle(
        self, user_input: ConversationInput, _result: RecognizeResult
    ) -> str | None:
        russian = user_input.language.split("-", 1)[0] == "ru"
        text = _key(user_input.text)
        targets = self._targets.get(text, set())
        ambiguous = len(targets) > 1
        if not targets:
            for prefix in sorted(self._room_commands, key=len, reverse=True):
                if text.startswith(f"{prefix} "):
                    joiner = self._room_commands[prefix]
                    text = _key(
                        re.sub(
                            rf",\s*(?:{joiner}\b)?",
                            f" {joiner} ",
                            user_input.text,
                            flags=re.IGNORECASE,
                        )
                    )
                    targets = self._resolve_rooms(text, prefix, joiner)
                    break
        profiles = {(entry_id, action) for entry_id, _, action in targets}
        if ambiguous or len(profiles) != 1:
            return (
                "Уточните название режима или комнаты"
                if russian
                else "Specify the profile or room name"
            )

        ((entry_id, action),) = profiles
        area_ids = {area_id for _, area_id, _ in targets if area_id is not None}
        entity_ids = [
            entity_id
            for entity_id in self.switch_ids(entry_id, area_ids or None)
            if self.hass.states.get(entity_id)
        ]
        if not entity_ids:
            return (
                "Режим недоступен" if russian else "The lighting profile is unavailable"
            )

        await self.hass.services.async_call(
            "switch",
            action,
            {"entity_id": entity_ids},
            blocking=True,
            context=user_input.context,
        )
        return None
