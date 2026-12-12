# Progress

Updated 2026-12-12 (Europe/Brussels).

## Milestones

| # | Milestone | By | Notes |
|---|---|---|---|
| 0 | Plan, protocol reference, mapping worksheet | Codex | From the manuals, with page references. |
| 1 | Mock prototype | Codex | Node service + plain browser UI, mock device, 7 test groups. |
| 1b | Read-only device snapshot | Codex | 194 query/reply records: identity, outputs O1–O12, input labels, physical routes. |
| 2 | Live read-only view | Claude Code | Telnet client with command whitelist; login sequence confirmed on hardware. |
| 3 | First write test on O1 | Claude Code | Gain -35 → -37 → -35 dB and mute on/off, confirmed by readback. |
| 4 | Room mapping, gain and mute | Claude Code | O1 Toilet, O2 Kitchen extension, O3 Laundry room; per-room caps. |
| 5 | Source mixing per room | Claude Code | Arylic (processing A), Birds (M3), Alexa (M4) on/off per room. |
| 6 | Reliability | Claude Code | Fixed idle socket timeout bug; auto-reconnect with back-off; server starts without device. |
| 7 | Settings dialog | Claude Code | Editable per-room caps, stored in `config/caps.local.json`. |
| 8 | Inputs tab | Claude Code | Input gain per source. (A per-room crosspoint-level version was built first and reverted at the user's request.) |
| 9 | AGC | Claude Code | On/off and settings (threshold, target, response, max gain) in a dialog. |
| 10 | Layout v2 | Claude Code | Cards first; connection details at the bottom; status pill and warning banner. |
| 11 | "Playing" indicator | Claude Code | Audio presence (`ADPRESENT`) every 3 s. |
| 12 | Repository clean-up | Claude Code | Renamed client to `clearone-telnet.js`, removed obsolete template, rewrote docs, prepared for GitHub. |
| 23 | Second unit: Living room and Turntable | Claude Code | Second 880T (#D1) over the expansion bus; Living room room (O13, stereo O1+O2 selectable); Turntable source (L9+L10); expansion routes set up; second power switch with "switch on with the main unit" (v0.4.0). |
| 24 | Power icon on phones | Claude Code | The ⏻ character was missing from Android fonts; the power buttons now draw the icon (v0.4.1). |
| 25 | Sync switch in Settings | Claude Code | "Switch on with the main unit" moved from the main view to Settings → Auto power (v0.4.2). |
| 28 | Fast volume, source select | Claude Code | Live volume without a full refresh per step, newest value wins; `select.<room>_source`; made for the owner's SmartKnob (v0.6.0). |
| 27 | Radio source | Claude Code | Radio on the second unit's L9+L10 (expansion U); Turntable moved to L11+L12 (expansion V) (v0.5.0). |
| 26 | Integration icon | Claude Code | `brand/icon.png` and `icon@2x.png` for Home Assistant 2026.3+ (v0.4.3). |
| 22 | Settings tabs | Claude Code | Rooms (show/hide, caps), Auto power, Devices, Connection in the panel; hidden rooms (v0.3.6). |
| 21 | Mac app removed | Claude Code | Only the Home Assistant integration remains. |
| 20 | Automatic power | Claude Code | Switch on with the Arylic or a room speaker, switch off after N minutes without sound (level threshold, ignored sources), countdown sensor (v0.3.5). |
| 19 | Pause / reconnect | Claude Code | Pause communication and Reconnect now in the panel (v0.3.4). |
| 18 | Six rooms | Claude Code | Kitchen (O4), Dining room (O5), Terrace (O6) added (v0.3.3). |
| 17 | Reconfigure | Claude Code | Change the ClearOne's address/login in place (v0.3.2), keeping caps, scenes and options. |
| 16 | Power switch | Claude Code | ClearOne/amplifier relay on/off in the panel; quick reconnect while booting. |
| 15 | Scenes | Claude Code | Saved room states applied in one tap; scene entities for dashboards, automations and Alexa. |
| 14 | Room speakers (Music Assistant) | Claude Code | media_player per room streaming via the Arylic; Arylic kept at full volume. |
| 13 | Home Assistant integration | Claude Code | `custom_components/clearone_multiroom`: Python device layer, sidebar panel, room entities, config flow. Hardware read + gain write confirmed via the Python code. |

## Code map

Milestones 1–12 were built as a stand-alone Mac app (Node.js), removed on 2026-11-02 (still in the git history up to b885eb8). Everything below is the Home Assistant integration.

## Home Assistant integration (`custom_components/clearone_multiroom`)

- `clearone.py`: asyncio Telnet client with the QUERY/WRITE whitelists; writes scoped per unit (no HA imports).
- `device.py`: units/rooms/sources model (rooms with one or two outputs, per-unit crosspoints), refresh (1.2 s on hardware for both units), presence/level poll (0.1 s), offline handling of the second unit, run loop with back-off, validated changes with readback, live changes (`set_room_gain_live`, `select_room_source`: newest value wins, refresh gives way and follows 1 s later) (no HA imports).
- `const.py`: installation mapping (units, rooms, sources with their per-unit feeds, ranges).
- `__init__.py`: config entry setup, background task, hub device, static path and sidebar panel.
- `websocket.py`: `clearone_multiroom/subscribe`, `/room`, `/input`, `/cap`, `/scene_save`, `/scene_update`, `/scene_delete`, `/scene_apply`, `/power` (optional `unit`), `/power_sync`, `/connection`, `/settings` (admin).
- `scene.py`: one scene entity per saved scene (added/removed live).
- `power.py`: automatic power (switch-on with the Arylic / room speakers, switch-off after minutes without sound; the second unit follows the main relay when power sync is on); `sensor.py`: the switch-off countdown.
- `select.py`: one source per room (switches the others off; attribute `sources_on`).
- `number.py`, `switch.py`, `binary_sensor.py`, `media_player.py`, `entity.py`: room entities; `media_player.py` is the room speaker that streams via the Arylic.
- `config_flow.py`: host/port/login/device ID, checked by connecting; reconfigure (same fields, password optional); options: Arylic media player, power switches, power sync, stereo rooms.
- `frontend/multiroom-panel.js`: the sidebar panel.
- Tests: `tests/test_device.py` (stateful simulated ClearOne, `python3 -m unittest discover -s tests`), `tests_ha/` (Home Assistant test instance, `python -m pytest tests_ha`).
