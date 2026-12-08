# Light Profiles

[Русская версия](README.ru.md)

Light Profiles is a custom Home Assistant integration that applies lighting presets without changing the automations that turn your lights on. Each profile has its own switch, a unique numeric priority, and one or more groups of lights.

## What it does

- Check the lighting options you want the group to apply. With brightness unchecked, each light keeps its brightness from before the profile was enabled. RGB takes precedence when both color options are checked. A brightness of 0% turns lights off. Enable individual settings to override brightness, color temperature or RGB, and transition, or choose an effect for a compatible light. The light list lets you edit just the lights that need overrides.
- Set brightness to 0% to turn off lights in a group when the profile takes over and keep them off on matching turn-on commands.
- Temporarily disable individual groups from their settings while keeping the rest of the profile active.
- Filters turn-on commands by device, entity, automation, or script. Commands from the Home Assistant interface are controlled separately.
- Uses the highest-priority active profile for each light. Already-on lights follow the new profile when it takes over. After the last applicable profile is switched off, each affected light follows the latest requested on/off state and settings. If no command arrived while a profile was active, the light returns to its previous state.

New switches use stable IDs such as `switch.light_profile_k4f7` and `switch.light_profile_k4f7_group_n5q7`. When editing a profile or group, its entity ID appears below the name. Select lights by area, device, entity, or label. Saving records the lights in the selection at that moment. Recreate profiles and groups made with earlier versions to use this ID format.

## Profile actions and schedules

You can choose one Home Assistant scene or script for activation and another for deactivation. Each runs after the whole profile changes state, including via the main switch, schedule or auto-off timer.

In the profile settings, add as many turn-on and turn-off schedules as needed. Each selects a local Home Assistant time and one or more weekdays. If turn-on and turn-off are due at the same time, turn-off takes precedence. Weekly events missed while Home Assistant was stopped are skipped.

The optional auto-off timer starts when the entire profile turns on, including by schedule or voice. Turning on an individual group leaves the timer alone. The timer keeps its deadline across restarts and turns the profile off on startup if the deadline has passed.

## Assist

In a group's settings, select an optional **Area**. Each group has its own switch. Voice commands that name an area control all groups currently assigned to it.

- “Turn on Night mode” activates every group in the profile, including groups without an area
- “Turn on Night mode in the living room” activates only the groups assigned to that area, leaving other areas as they are

Local Assist also accepts several named areas in one command, such as “Turn off Night mode in the bathroom and in the shower room”. English and Russian sentences are registered automatically. Use an area alias if you prefer another spoken name. The main switch shows on when every group scope is on.

LLM agents using Home Assistant's **Device control** API get a separate tool for switching a profile across named areas. Expose the group switches you want the model to control in those areas, and expose the main switch to let it control the whole profile.

## Example setups

| Profile | Priority | Use case |
| --- | ---: | --- |
| Evening | 10 | Set the living room to a warm, dim light |
| Night | 30 | Turn on the bathroom at 8% when a motion sensor triggers an automation |
| Movie | 50 | Dim the lights and select an effect for a compatible LED strip |

If Evening and Movie are active and share a light, Movie takes precedence. Turning Movie off returns the light to Evening.

## Install

Copy `custom_components/light_profile` into the `custom_components` folder of your Home Assistant configuration. Restart Home Assistant, then go to **Settings → Devices & services → Add integration → Light Profiles**. Give the profile a name and priority, add a group, and turn on the profile switch.

Tested on Home Assistant Core 2026.11.0 and 2026.11.3. The integration hooks into `light.turn_on` and `light.toggle` and may conflict with integrations that also replace those handlers.

Built with AI assistance.
