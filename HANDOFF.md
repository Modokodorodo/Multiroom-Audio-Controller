# Handoff

Current state of the project for whoever continues (Claude Code, Codex or a person). Updated 2026-12-19, Europe/Brussels.

## Status

The Home Assistant integration controls the real ClearOne CONVERGE Pro 880T and is in daily use by the owner.

**New (Milestone 13): Home Assistant integration** in `custom_components/clearone_multiroom` (install: README). Python port of the device logic (same whitelist, validation and readback), a **Multiroom** sidebar panel (port of the web UI, using Home Assistant theme colors, state pushed over the HA WebSocket), and per-room entities: Volume (number), Mute (switch), one switch per source, Playing (binary sensor). Input gain and AGC are panel-only by the user's choice. Caps are stored in the config entry options. Tested: 8 Python device tests against a simulated ClearOne; 2 tests in a real Home Assistant 2025.1 test instance (setup, entities, services, panel registration, WebSocket commands, config flow incl. wrong password, unload); hardware read and one gain write/restore through the Python code. **Not yet tested: installation in the user's Home Assistant and the panel in a browser.** 

**Milestone 14: room speakers for Music Assistant** (version 0.2.0). `media_player.py`: one speaker per room; state and track info mirror the Arylic's media player while Arylic is routed to the room; play/play_media route Arylic into the room first and forward to the Arylic; turn_off removes the route and pauses the Arylic when no room has it; volume_level maps linearly onto the room's dB range up to the cap; mute = room mute. Arylic entity chosen in the integration options (caps are preserved; changing the Arylic reloads the entry). By user decision the Arylic stays at 100 % volume: the integration sets it back to 1.0 when something lowers it (max once per 30 s). Tested in a Home Assistant test instance with a simulated Arylic (4 HA tests + 8 device tests pass). **Confirmed by the user (2026-10-17): the room speakers appear in Music Assistant (LinkPlay entity chosen) and playback on a room works quickly.**

**Milestone 15: scenes** (version 0.3.0). Stored in the config entry options (`scenes`); created, updated (rename / capture current state), deleted and applied from the panel's Scenes tab, with quick-apply buttons above the room cards; each scene is a `scene` entity (added/removed live). Applying: per room, mute first, sources, volume clamped to today's cap, unmute last; only differing values are written; one refresh at the end. Tests: 9 device + 5 Home Assistant tests pass (simulated). Not yet tested on hardware or in the user's Home Assistant.

**Milestone 16: power switch in the panel** (version 0.3.1). Options: `power_entity` (switch / input_boolean / light; the KinCony relay that powers the ClearOne and the amplifier). Panel: ⏻ button with confirmation on switch-off, "switched off" banner with Turn on, "starting up" while connecting. `clearone_multiroom/power` calls homeassistant.turn_on/off, then `device.kick()` retries every 5 s for 3 minutes. Panel subscriptions are now held at hass level and look the device up on every push, so the panel keeps working after the entry reloads. A tests-found bug (state listener without @callback ran in a worker thread) was fixed before release. 9 device + 6 HA tests pass. Not tested with the real relay.

**Version 0.6.1 (2026-12-19): fix for `invalid literal for int() with base 10: 'F'`.** The `ADPRESENT` input bitmap is hexadecimal; with Arylic and Alexa both playing the device answered `F` and every presence poll failed, so the connection showed an error with last known values. Now parsed as hex; an odd reply leaves presence unknown instead of failing the connection. No new commands. 16 device + 12 HA tests pass (simulated). **Installed; the user confirmed the error is gone (2026-12-19).**

**Version 0.6.0 (2026-12-12): fast volume and a source select, for a SmartKnob.** The owner's SmartKnob (firmware repo `~/Documents/VS/smartknob-firmware`, see "Living room audio app" in its `CLAUDE.md`) controls the Living room through Home Assistant automations.
- **Live volume:** `device.set_room_gain_live()`, now used by the Volume number, the room speaker and the panel slider. Before, every step ended in a full refresh (1.2 s), so turning a knob lagged. Now per room only the newest value is written (still validated against the cap, written as absolute gain and read back), a running refresh gives way (`RefreshInterrupted`), and `run()` does one refresh 1 s after the last change (`SETTLE_S`). Entities update at most every 0.2 s while turning (`NOTIFY_S`).
- **`select.<room>_source`** (`select.py`): chooses exactly one source with `device.select_room_source()`: the others off first, then this one on. State `unknown` while none or several are on; attribute `sources_on` lists them. The source switches still mix.
- No new commands and no whitelist change. Scenes, mute and the source switches work as before.
- Tests: 16 device + 12 HA tests pass (simulated). With the SmartKnob automations and a simulator slowed to the real refresh time: 23 ms average, 77 ms worst from knob message to gain write. **Not yet tested:** on the real ClearOne, and by ear. Needs installing in Home Assistant (restart).

**Version 0.5.0 (2026-12-12): Radio source.** The user wired a radio to the second unit's L9+L10 and the turntable (via the phono preamp) to L11+L12. New source **Radio** (L9/L10, expansion U) in every room; **Turntable** moved to L11/L12 and expansion V. Two routes written once and confirmed (HARDWARE.md); no signal seen on L9–L12 yet. Until 0.5.0 is installed, the Turntable button of older versions plays the radio inputs, and rooms or scenes saved with Turntable on need a check. This replaces the L9+L10 turntable wiring in the 0.4.0 notes below.

**Version 0.4.3 (2026-12-10):** integration icon in `custom_components/clearone_multiroom/brand/` (icon.png 256 px, icon@2x.png 512 px; a rack DSP with level meters feeding three room speakers, own drawing, no ClearOne logo). Home Assistant 2026.3+ shows local brand images.

**Version 0.4.2 (2026-12-10):** the Living room unit's "switch on with the main unit" switch moved from the unit bar to Settings → Auto power (saved with Save, admin only); the unit bar keeps its state and power button.

**Version 0.4.1 (2026-12-10):** the power buttons draw their icon instead of using the ⏻ character, which phone fonts (Android) showed as an empty box.

**Version 0.4.0: second unit, Living room and Turntable (2026-12-10).** A second CONVERGE Pro 880T is linked to the first with the expansion (RJ45) cable and has its own power relay. It is reached through the same Telnet session as `#D1`. Expansion routes set up once with the user's approval (HARDWARE.md): Arylic L/R → P/Q, Birds → R, Alexa → T (main → second), Turntable L9+L10 → U (second → main); the old fixed Arylic+Alexa mix on the second unit's O13 was switched off, so the Living room is silent until sources are switched on for it. New room **Living room** on the second unit's built-in amplifier (O13, mono; the speakers are physically in the kitchen for now); Settings → Rooms switches it to stereo on O1 (L) + O2 (R) for the future amplifier. New source **Turntable** (Kenwood KD-1033 via a phono preamp into L9/L10; no AGC) in every room; every source is available in the Living room. Second power switch (`power2_entity`, Settings → Devices) with its own ⏻ button in a unit bar above the rooms, and a "Switch on with the main unit" toggle there (`power_sync`, default on, usable by every user): the second unit follows the main relay on and off; playing a Living room speaker switches both on. When the second unit does not answer, its room and the Turntable input show "Unit off" and the main rooms keep working (it is asked again every 30 s, at once after its relay turns on). 13 device + 12 HA tests pass (simulated). Read of both units through the new code confirmed on hardware (1.2 s). **Not yet done:** the hardware write test of the new write kinds (listed in HARDWARE.md; blocked by the agent's permission check, needs the user's go-ahead), the real relay, the panel in a browser.

**Version 0.3.6: settings in the panel.** The panel's Settings dialog has tabs Rooms (show/hide + cap), Auto power (toggles, minutes with stepper and quick picks, threshold slider with live per-source level bars and Ignore switches, live countdown), Devices (Arylic and power switch pickers) and Connection (status, pause/resume, reconnect now, pointer to Reconfigure). Per-tab drafts with Save/Discard and an unsaved-changes prompt; full-screen on phones. Backend `clearone_multiroom/settings` (admin only, voluptuous-validated, same options as Configure; `cap` is now admin only too); the subscribe event carries `settings` and `isAdmin`. Hidden rooms (`hidden_rooms` option): no card, not offered for new scenes, entities `hidden_by=integration` (still working). Source buttons always reserve the signal dot (no layout shift); the "Sources can play together" line was removed. 11 device + 11 HA tests pass. Panel not yet seen in a browser.

**Version 0.3.5: automatic power and level meters.** `power.py` (`AutoPower`): switch on when the Arylic's media player goes to `playing` (optionally pausing it until the ClearOne is ready, then resuming) and when a room speaker plays/turns on (`device.ensure_power`; room speakers stay available while the system is off). Switch off after N minutes without sound; countdown only while connected and not paused, restarted at every power-on; Arylic `playing` counts as activity. Sound = input level (`LVL <ch> M I`, read every 3 s) above a threshold for monitored sources (not ignored, on in an unmuted room). The "Playing"/signal indicators now also use the threshold instead of the ClearOne's presence flag, which fires on the Arylic's noise floor (~-60 dB when idle). Options: auto_on, hold_playback, auto_off, idle_minutes, sound_threshold_db (default -45), ignored_sources. Sensor `sensor.clearone_converge_pro_880t_automatic_switch_off` (timestamp). Hardware: levels read correctly (Arylic idle ≈ -60 dB, Birds -44…-48 dB, Alexa ≈ -80 dB; poll 0.09 s). Not yet tested with the real relay or real playback levels. 11 device + 10 HA tests pass.

**Version 0.3.4: pause and reconnect.** Panel connection section: Pause/Resume communication (device closes the session and stops polling; status `paused`; entities unavailable; not persisted across restarts) and Reconnect now (drops the session and connects immediately, also skipping a back-off wait). `clearone_multiroom/connection {action: pause|resume|reconnect}`. Run loop sleeps are interruptible. Confirmed on hardware (connect 0.8 s, resume 0.9 s, reconnect 0.8 s; no writes). 10 device + 8 HA tests pass.

**Version 0.3.3: six rooms.** Added Kitchen (O4), Dining room (O5) and Terrace (O6) to the integration (`const.py`); write whitelist widened from outputs 1–3 to 1–6. Caps -15 dB are proposed defaults. Terrace was at 0 dB on 2026-11-02 (above its cap; flagged in the panel, not changed). Read of all six rooms through the integration code confirmed on hardware (0.9 s).

**Version 0.3.2: Reconfigure.** Settings → Devices & services → ClearOne Multiroom → ⋮ → Reconfigure changes host, port, login and device ID in place (empty password = keep), validated by connecting, entry reloaded; options (caps, scenes, Arylic, power) kept. 7 HA tests + 9 device tests pass.

| Area | State |
|---|---|
| Units | Main unit (#D0, 192.168.1.241) and Living room unit (#D1, via the main unit's session, own relay). |
| Rooms | Main: Toilet (O1), Kitchen extension (O2), Laundry room (O3), Kitchen (O4), Dining room (O5), Terrace (O6), mono. Second unit: Living room (O13 built-in amplifier; stereo O1+O2 selectable). |
| Per room | Volume with cap, mute, source on/off (Arylic, Birds, Alexa, Turntable, Radio; sources mix), one-source select (entity only), "Playing" badge. |
| Inputs tab | Input gain per source; AGC on/off and settings in a dialog. Arylic = M1+M2 written together. |
| Settings | Per-room volume caps (Toilet -25, Kitchen extension -15, Laundry room -20 dB confirmed by the user; Kitchen, Dining room, Terrace -15 dB proposed). |
| Connection | Status pill, warning banner, automatic reconnect with back-off (5–30 s); no writes are replayed. |
| Tests | Python: 16 device tests + 12 Home Assistant tests passing. The HA tests need Python 3.12 with `pytest-homeassistant-custom-component` and the pinned `home-assistant-frontend` (e.g. in a venv). |

See [docs/PROGRESS.md](docs/PROGRESS.md) for the milestone list and code map, and [docs/HARDWARE.md](docs/HARDWARE.md) for every hardware test performed.

## Device and permissions

- Second ClearOne (Living room unit) on the expansion bus as device ID 1, reached through the main unit's session; no own address configured.
- ClearOne at **192.168.1.241** since 2026-11 (was 192.168.1.175; new address confirmed read-only with VER/DID on 2026-11-02), TCP 23, device type D, ID 0, firmware 4.4.0.31. Change it in Home Assistant with **Reconfigure** (v0.3.2).
- Login: Console credentials (factory default; the user has decided to keep it, do not raise this again). Credentials are passed via environment variables and are not stored in this repository.
- The user has authorized live changes made through the app: room gain, mute, source routing on/off for the configured rooms, input gain, AGC on/off and AGC settings. On 2026-12-10 they approved the one-time expansion routes and the Living room/Turntable controls; the first hardware test of each new write kind is still to be run (HARDWARE.md). For any **new kind** of write, or settings outside the app, ask the user first and read the current value before changing it.
- Never clear the matrix, run presets/macros, change reporting settings, or change unrelated routes or DSP. Never replay writes after a reconnect.

## Run

The project is only the Home Assistant integration (`custom_components/clearone_multiroom`, install via HACS; see README). The stand-alone Mac app (Node.js) was removed on 2026-11-02 at the user's request; it is still in the git history (last commit containing it: b885eb8).

## Hardware-confirmed vs not yet tested

Confirmed on the device: login sequence, all reads, room gain and mute writes (O1), source on/off (Alexa on O3), input gain (Alexa), AGC on/off and AGCSET (Birds), automatic recovery after the device was powered off and on, audio presence for inputs.

Not yet tested on the device: Arylic and Birds source toggles, input gain and AGC writes for Arylic and Alexa, whether a paused Arylic drops to "no signal", audibility of any change (left to the user). Browser rendering has been checked by the user from screenshots, not by automation.

## Next steps

Ranked in [docs/OPPORTUNITIES.md](docs/OPPORTUNITIES.md). In short:

1. A double-click launcher for the Mac with the password stored outside the command line (Keychain).
2. Scenes and schedules, ideally via Home Assistant. First find out how Home Assistant is installed.
3. Later phases: run the service on the home server, KinCony amplifier power, idle shutdown using audio presence.

User actions recommended: full site-file backup from Converge Console, try AGC off on Arylic.

## History

1. **Codex**: plan, protocol reference, mock prototype, read-only device snapshot (`docs/READ_ONLY_SNAPSHOT.json`).
2. **Claude Code**: live Telnet client and controller, read-only live view, first write test on O1, room mapping, gain/mute controls, source mixing, editable caps, offline handling, input gain tab, AGC switch and settings, layout redesign, "Playing" indicator, repository clean-up.

Details per milestone are in [docs/PROGRESS.md](docs/PROGRESS.md).
