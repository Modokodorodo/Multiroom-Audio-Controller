"""Constants and the unit/room/source mapping of this installation (see docs/MAPPING.md)."""
from __future__ import annotations

DOMAIN = "clearone_multiroom"
CONF_DEVICE_ID = "device_id"
OPT_CAPS = "caps"
OPT_ARYLIC_ENTITY = "arylic_entity"
OPT_SCENES = "scenes"
OPT_POWER_ENTITY = "power_entity"
OPT_POWER2_ENTITY = "power2_entity"  # relay of the second (Living room) unit
OPT_POWER_SYNC = "power_sync"  # the second unit switches on and off with the main unit
# Automatic power (needs the power switch); see power.py.
OPT_AUTO_ON = "auto_on"
OPT_HOLD_PLAYBACK = "hold_playback"
OPT_AUTO_OFF = "auto_off"
OPT_IDLE_MINUTES = "idle_minutes"
OPT_THRESHOLD = "sound_threshold_db"
OPT_IGNORED_SOURCES = "ignored_sources"
OPT_HIDDEN_ROOMS = "hidden_rooms"
OPT_STEREO_ROOMS = "stereo_rooms"  # rooms that use their stereo outputs instead of the mono one
DEFAULTS = {OPT_AUTO_ON: True, OPT_HOLD_PLAYBACK: True, OPT_AUTO_OFF: True, OPT_IDLE_MINUTES: 20,
            OPT_THRESHOLD: -45.0, OPT_IGNORED_SOURCES: [], OPT_HIDDEN_ROOMS: [], OPT_POWER_SYNC: True,
            OPT_STEREO_ROOMS: []}
ARYLIC_SOURCE_ID = "arylic"
PANEL_URL = "multiroom"
PANEL_COMPONENT = "clearone-multiroom-panel"
STATIC_URL = "/clearone_multiroom_static"

# Units on the expansion bus. Both are reached through the one Telnet session to the main unit;
# the main unit's device ID comes from the config entry, the others are fixed here.
MAIN_UNIT = "main"
SECOND_UNIT = "living"
UNITS = [
    {"id": MAIN_UNIT, "name": "Main unit"},
    {"id": SECOND_UNIT, "name": "Living room unit", "deviceId": "1"},
]

# Rooms. "outputs": one output (mono) or two (left, right). A room with "stereoOutputs" can be switched
# to them in the settings (option stereo_rooms). Caps can be changed in the panel.
ROOMS = [
    {"id": "toilet", "name": "Toilet", "unit": MAIN_UNIT, "outputs": [1], "minDb": -60.0, "maxDb": -25.0},
    {"id": "kitchen-ext", "name": "Kitchen extension", "unit": MAIN_UNIT, "outputs": [2], "minDb": -60.0, "maxDb": -15.0},
    {"id": "laundry", "name": "Laundry room", "unit": MAIN_UNIT, "outputs": [3], "minDb": -60.0, "maxDb": -20.0},
    # Added 2026-11-02. Caps are proposed defaults; change them in the panel's Settings.
    {"id": "kitchen", "name": "Kitchen", "unit": MAIN_UNIT, "outputs": [4], "minDb": -60.0, "maxDb": -15.0},
    {"id": "dining-room", "name": "Dining room", "unit": MAIN_UNIT, "outputs": [5], "minDb": -60.0, "maxDb": -15.0},
    {"id": "terrace", "name": "Terrace", "unit": MAIN_UNIT, "outputs": [6], "minDb": -60.0, "maxDb": -15.0},
    # Added 2026-12-10 on the second unit: its built-in amplifier (O13) now; later a stereo amplifier on O1 (L) + O2 (R).
    {"id": "living-room", "name": "Living room", "unit": SECOND_UNIT, "outputs": [13], "stereoOutputs": [1, 2],
     "minDb": -60.0, "maxDb": -15.0},
]


def _xp(channel, group, on):
    return {"channel": channel, "group": group, "on": on}


# Sources. "inputs": the input channels whose gain/level belong to the source (written together).
# "feeds": per unit, how the source reaches that unit's matrix: "mono", or "left" + "right".
# Mic inputs are switched on with 3 (non-gated); processing, line and expansion channels with 1.
# Expansion channels (set up once on 2026-12-10, docs/HARDWARE.md): P/Q Arylic L/R, R Birds, T Alexa
# (main unit -> Living room unit), U Radio L+R, V Turntable L+R (Living room unit -> main unit; V added 2026-12-12).
SOURCES = [
    {"id": "arylic", "name": "Arylic",
     "inputs": [{"unit": MAIN_UNIT, "channel": 1, "group": "M"}, {"unit": MAIN_UNIT, "channel": 2, "group": "M"}],
     "feeds": {MAIN_UNIT: {"mono": _xp("A", "P", 1)},  # L/R summed in processing block A
               SECOND_UNIT: {"left": _xp("P", "E", 1), "right": _xp("Q", "E", 1)}}},
    {"id": "birds", "name": "Birds", "inputs": [{"unit": MAIN_UNIT, "channel": 3, "group": "M"}],
     "feeds": {MAIN_UNIT: {"mono": _xp(3, "M", 3)}, SECOND_UNIT: {"mono": _xp("R", "E", 1)}}},
    {"id": "alexa", "name": "Alexa", "inputs": [{"unit": MAIN_UNIT, "channel": 4, "group": "M"}],
     "feeds": {MAIN_UNIT: {"mono": _xp(4, "M", 3)}, SECOND_UNIT: {"mono": _xp("T", "E", 1)}}},
    # Kenwood KD-1033 through a phono preamp into line inputs 11 (L) and 12 (R). No AGC on a turntable.
    {"id": "turntable", "name": "Turntable", "agc": False,
     "inputs": [{"unit": SECOND_UNIT, "channel": 11, "group": "L"}, {"unit": SECOND_UNIT, "channel": 12, "group": "L"}],
     "feeds": {MAIN_UNIT: {"mono": _xp("V", "E", 1)},
               SECOND_UNIT: {"left": _xp(11, "L", 1), "right": _xp(12, "L", 1)}}},
    # Radio (line level) into line inputs 9 (L) and 10 (R).
    {"id": "radio", "name": "Radio", "agc": False,
     "inputs": [{"unit": SECOND_UNIT, "channel": 9, "group": "L"}, {"unit": SECOND_UNIT, "channel": 10, "group": "L"}],
     "feeds": {MAIN_UNIT: {"mono": _xp("U", "E", 1)},
               SECOND_UNIT: {"left": _xp(9, "L", 1), "right": _xp(10, "L", 1)}}},
]

INPUT_GAIN_RANGE = {"min": -40.0, "max": 15.0}
