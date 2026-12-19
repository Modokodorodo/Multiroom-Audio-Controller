"""Unit/room/source model and connection lifecycle for the ClearOne. No Home Assistant imports.

Every change is validated, sent once through the whitelisted client, and confirmed by an
independent readback. Nothing is retried or replayed after a reconnect.

All units on the expansion bus are reached through the one Telnet session to the main unit
(`#D<id> ...`). A second unit that does not answer (switched off) is marked offline: its rooms
and inputs become unavailable, but the connection and the main unit's rooms keep working.
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from .clearone import ClearOneError, ClearOneTelnet, write_pattern
from .const import INPUT_GAIN_RANGE, MAIN_UNIT, ROOMS, SOURCES, UNITS

_LOGGER = logging.getLogger(__name__)
_GAIN = re.compile(r"(-?[0-9]+(?:\.[0-9]+)?) A")
_AGCSET = re.compile(r"(-?[0-9]+(?:\.[0-9]+)?) (-?[0-9]+(?:\.[0-9]+)?) ([0-9]+(?:\.[0-9]+)?) ([0-9]+(?:\.[0-9]+)?)")

DEFAULT_THRESHOLD_DB = -45.0
FULL_REFRESH_S = 15
PRESENCE_S = 3
HARD_MAX_CAP_DB = 0.0
SETTLE_S = 1.0  # full refresh this long after the last live change (a volume knob being turned)
NOTIFY_S = 0.2  # live changes update the entities at most this often
UNIT_RECHECK_S = 30  # how often an offline second unit is asked again


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RefreshInterrupted(Exception):
    """A live change is waiting; the refresh gives way. Not a ClearOneError: nothing failed."""


class MultiroomDevice:
    """Owns the single ClearOne session used by the panel and all entities."""

    def __init__(self, host: str, port: int, user: str, password: str, device_id: str = "0",
                 caps: dict[str, float] | None = None, scenes: list[dict[str, Any]] | None = None,
                 timeout: float = 3.0, stereo_rooms: list[str] | None = None,
                 client_factory: Callable[[], ClearOneTelnet] | None = None) -> None:
        self.host, self.port, self.user, self.password, self.id = host, port, user, password, device_id
        self.timeout = timeout
        self.units = [dict(u, deviceId=device_id if u["id"] == MAIN_UNIT else u["deviceId"]) for u in UNITS]
        # Second units: None = not asked yet, False = did not answer (switched off), True = answering.
        self.unit_online: dict[str, bool | None] = {u["id"]: None for u in self.units}
        self._unit_check_at: dict[str, float] = {}
        self.room_state: dict[str, dict[str, Any]] = {}
        self.rooms = [dict(r, maxDb=(caps or {}).get(r["id"], r["maxDb"]), monoOutputs=list(r["outputs"]))
                      for r in ROOMS]
        self.set_stereo_rooms(stereo_rooms or [])
        self.sources = [dict(s) for s in SOURCES]
        second = next((u["deviceId"] for u in self.units if u["id"] != MAIN_UNIT), "1")
        write_re = write_pattern(device_id, second)
        self._client_factory = client_factory or (lambda: ClearOneTelnet(host, port, timeout, write_re))
        self.client: ClearOneTelnet | None = None
        self.status = "disconnected"
        self.error: str | None = None
        self.firmware: str | None = None
        self.updated_at: str | None = None
        self.next_retry_at: str | None = None
        self.presence_bits: int | None = None
        self.input_state: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[], None]] = []
        self._level_listeners: list[Callable[[], None]] = []
        # Sound detection for auto-off: input levels (dB, LVL position I) compared with a threshold.
        self.levels: dict[str, float] = {}          # source id -> loudest of its inputs
        self.sound_threshold_db = DEFAULT_THRESHOLD_DB
        self.ignored_sources: set[str] = set()
        self.hidden_rooms: set[str] = set()  # not shown in the panel (e.g. not wired yet); still polled
        self.last_sound_at: datetime | None = None  # last time a monitored source had sound
        self._op = asyncio.Lock()  # a refresh and a change never interleave
        # Live changes (set_room_gain_live, select_room_source): per room only the newest value is written,
        # a running refresh gives way, and one refresh follows when no change came for SETTLE_S.
        self._want: dict[tuple[str, str], Any] = {}
        self._want_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._live = 0  # live changes in progress or waiting
        self._refreshing = False
        self._settle_at: float | None = None
        self._notified_at = 0.0
        self._notify_timer: asyncio.TimerHandle | None = None
        self._wake = asyncio.Event()
        self._fast_until = 0.0
        self.paused = False
        self._restart = False
        self.power_entity: str | None = None  # set by the integration; shown in the panel
        self.power2_entity: str | None = None  # the second unit's relay
        self.auto_off_info: dict[str, Any] | None = None  # set by the integration's auto-power logic
        self.ensure_power: Callable[[str], Any] | None = None  # set when auto power is configured; takes a unit id
        self.on_caps_changed: Callable[[dict[str, float]], None] | None = None
        self.scenes: list[dict[str, Any]] = [dict(sc) for sc in (scenes or [])]
        self.on_scenes_changed: Callable[[list[dict[str, Any]]], None] | None = None

    # ---- listeners -------------------------------------------------------------------------
    def add_listener(self, cb: Callable[[], None], levels: bool = False) -> Callable[[], None]:
        """Called on every state change; with levels=True also on input-level updates (every 3 s)."""
        target = self._level_listeners if levels else self._listeners
        target.append(cb)
        return lambda: target.remove(cb) if cb in target else None

    def _notify(self, levels_only: bool = False) -> None:
        for cb in list(self._level_listeners) + ([] if levels_only else list(self._listeners)):
            try:
                cb()
            except Exception:  # a broken listener must not stop the device
                _LOGGER.exception("Listener failed")

    def _notify_soon(self) -> None:
        """Notify now, or shortly when that was just done: entities and panel need not follow every step."""
        loop = asyncio.get_running_loop()
        wait = self._notified_at + NOTIFY_S - loop.time()
        if wait <= 0:
            self._notify_live()
        elif self._notify_timer is None:
            self._notify_timer = loop.call_later(wait, self._notify_live)

    def _notify_live(self) -> None:
        self._notify_timer = None
        self._notified_at = asyncio.get_running_loop().time()
        self._notify()

    # ---- lifecycle ---------------------------------------------------------------------------
    async def _sleep(self, seconds: float) -> None:
        """Sleep, but wake early for pause, resume, reconnect or power-on."""
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    async def run(self) -> None:
        """Connect, poll, and reconnect with back-off (5 s doubling to 30 s) until cancelled.
        While paused: no connection and no polling until resume() or reconnect()."""
        delay = 5
        loop = asyncio.get_running_loop()
        while True:
            if self.paused:
                self.close()
                self.status, self.error, self.next_retry_at = "paused", None, None
                self._notify()
                while self.paused:
                    await self._sleep(3600)
                continue
            try:
                self._restart = False
                await self.connect()
                delay = 5
                last_full = loop.time()
                while not (self.paused or self._restart):
                    due = self._settle_at
                    await self._sleep(PRESENCE_S if due is None else max(0.0, min(PRESENCE_S, due - loop.time())))
                    if self.paused or self._restart:
                        break
                    if self._settle_at is not None:
                        if loop.time() < self._settle_at:
                            continue  # still being turned: leave the line free
                        self._settle_at = None
                        await self.refresh()
                        last_full = loop.time()
                    elif loop.time() - last_full >= FULL_REFRESH_S:
                        await self.refresh()
                        last_full = loop.time()
                    else:
                        await self.poll_presence()
            except asyncio.CancelledError:
                self.close()
                raise
            except Exception as err:  # noqa: BLE001 - any failure leads to a clean reconnect
                if self.paused or self._restart:
                    continue
                self._fail(err)
                self.next_retry_at = datetime.fromtimestamp(
                    datetime.now(timezone.utc).timestamp() + delay, timezone.utc).isoformat()
                self._notify()
                await self._sleep(delay)
                if self._restart:
                    delay = 5
                    continue
                delay = 5 if loop.time() < self._fast_until else min(delay * 2, 30)

    def pause(self) -> None:
        """Stop talking to the ClearOne (e.g. while using Converge Console) until resume()."""
        self.paused = True
        self.close()
        self.status, self.error, self.next_retry_at = "paused", None, None
        self._wake.set()
        self._notify()

    def resume(self) -> None:
        self.paused = False
        self.reconnect()

    def reconnect(self) -> None:
        """Drop the connection and connect again now (also skips a back-off wait)."""
        if self.paused:
            return
        self._restart = True
        self.close()
        self.status, self.next_retry_at = "connecting", None
        self._wake.set()
        self._notify()

    def kick(self) -> None:
        """Power was just switched on: retry now and every 5 s for 3 minutes while the ClearOne boots."""
        self._fast_until = asyncio.get_running_loop().time() + 180
        self._unit_check_at.clear()  # ask offline units again at the next refresh
        self._wake.set()

    # ---- units ---------------------------------------------------------------------------------
    def unit(self, unit_id: str) -> dict[str, Any]:
        return next(u for u in self.units if u["id"] == unit_id)

    def online(self, unit_id: str) -> bool:
        """The unit answers: the main unit when connected, a second unit when it answered its last query."""
        if self.status != "ready":
            return False
        return unit_id == MAIN_UNIT or self.unit_online.get(unit_id) is True

    def unit_powered(self, unit_id: str, on: bool) -> None:
        """The second unit's power switch changed: off = offline at once (no waiting for timeouts);
        on = ask it again at every refresh while it boots."""
        if unit_id == MAIN_UNIT:
            return
        if on:
            self._unit_check_at.pop(unit_id, None)
            self._fast_until = max(self._fast_until, asyncio.get_running_loop().time() + 180)
            self._wake.set()
        elif self.unit_online.get(unit_id) is not False:
            self._unit_lost(unit_id)
            self._notify()

    def _unit_lost(self, unit_id: str) -> None:
        if self.unit_online.get(unit_id) is not False:
            _LOGGER.info("ClearOne %s does not answer (switched off?)", self.unit(unit_id)["name"])
        self.unit_online[unit_id] = False
        self._unit_check_at[unit_id] = asyncio.get_running_loop().time() + UNIT_RECHECK_S
        for room in self.rooms:
            if room["unit"] == unit_id:
                self.room_state.pop(room["id"], None)
        for src in self.sources:
            if any(i["unit"] == unit_id for i in src["inputs"]):
                self.input_state.pop(src["id"], None)
                self.levels.pop(src["id"], None)

    async def _check_units(self) -> None:
        """Ask each second unit for VER: at every refresh while it answers or after power-on, otherwise every 30 s."""
        now = asyncio.get_running_loop().time()
        for u in self.units:
            if u["id"] == MAIN_UNIT:
                continue
            if self.unit_online[u["id"]] is False and now < self._unit_check_at.get(u["id"], 0):
                continue
            try:
                await self._q("VER", u["id"])
            except ClearOneError:
                self._require_session()
                self._unit_lost(u["id"])
                continue
            if self.unit_online[u["id"]] is not True:
                _LOGGER.info("ClearOne %s answers", u["name"])
            self.unit_online[u["id"]] = True

    def _require_session(self) -> None:
        """A failed query to a second unit is that unit's problem only while the session itself is alive."""
        if self.client is None or not self.client.connected:
            raise ClearOneError("Connection closed")

    # ---- rooms: outputs and crosspoints --------------------------------------------------------
    def set_stereo_rooms(self, room_ids: list[str]) -> bool:
        """Use the stereo outputs of these rooms (others: mono). Returns True when an output changed."""
        changed = False
        for room in self.rooms:
            outs = room["stereoOutputs"] if room["id"] in room_ids and room.get("stereoOutputs") else room["monoOutputs"]
            if outs != room["outputs"]:
                room["outputs"] = list(outs)
                self.room_state.pop(room["id"], None)  # read again on the new outputs
                changed = True
        return changed

    @staticmethod
    def crosspoints(room: dict[str, Any], src: dict[str, Any]) -> list[tuple[str, int]]:
        """The matrix crosspoints (query text, on-value) that play this source in this room.
        Mono room: every leg of the source into the one output (L+R summed). Stereo room: left into the
        first output, right into the second (a mono source into both)."""
        feed = src["feeds"].get(room["unit"])
        if not feed:
            return []
        outs = room["outputs"]
        if len(outs) == 1:
            pairs = [(leg, outs[0]) for leg in ([feed["mono"]] if "mono" in feed else [feed["left"], feed["right"]])]
        else:
            left, right = (feed["mono"], feed["mono"]) if "mono" in feed else (feed["left"], feed["right"])
            pairs = [(left, outs[0]), (right, outs[1])]
        return [(f"MTRX {leg['channel']} {leg['group']} {out} O", leg["on"]) for leg, out in pairs]

    async def connect(self) -> None:
        self.close()
        self.status = "connecting"
        self._notify()
        self.client = self._client_factory()
        await self.client.connect(self.user, self.password)
        await self.refresh()

    def close(self) -> None:
        if self.client is not None:
            self.client.close()
        self.client = None
        if self._notify_timer is not None:
            self._notify_timer.cancel()
            self._notify_timer = None
        self._settle_at = None
        if self.status == "ready":
            self.status = "disconnected"

    def _fail(self, err: Exception) -> None:
        _LOGGER.warning("ClearOne %s: %s", self.host, err)
        if self.client is not None:
            self.client.close()
        self.client = None
        self.status, self.error = "error", str(err) or err.__class__.__name__

    # ---- reads -------------------------------------------------------------------------------
    async def _q(self, cmd: str, unit: str = MAIN_UNIT) -> str:
        if self.client is None:
            raise ClearOneError("Not connected")
        if self._refreshing and self._live and self.status == "ready":
            raise RefreshInterrupted
        return await self.client.query(f"#D{self.unit(unit)['deviceId']} {cmd}")

    async def _presence(self) -> None:
        # The input bitmap is hexadecimal: "7" = inputs 1-3, "F" = inputs 1-4 (seen 2026-12-19 with
        # Arylic and Alexa playing). Presence is only a fallback indicator, so an odd reply must not
        # drop the connection: the bitmap is then left unknown.
        reply = await self._q("ADPRESENT")
        field = reply.split(" ")[0]
        if not re.fullmatch(r"[0-9A-Fa-f]{1,4}", field):
            _LOGGER.debug("ClearOne %s: unparseable audio presence %r", self.host, reply)
            self.presence_bits = None
            return
        self.presence_bits = int(field, 16)

    async def _levels(self) -> None:
        levels = {}
        for src in self.sources:
            vals = []
            for i in src["inputs"]:
                if not self._unit_ok(i["unit"]):
                    continue
                try:
                    v = await self._q(f"LVL {i['channel']} {i['group']} I", i["unit"])
                except ClearOneError:
                    if i["unit"] == MAIN_UNIT:
                        raise
                    self._require_session()
                    self._unit_lost(i["unit"])
                    continue
                if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", v):
                    raise ClearOneError(f"Unparseable level for {i['group']}{i['channel']}")
                vals.append(float(v))
            if vals:
                levels[src["id"]] = max(vals)
        self.levels = levels
        if any(self.has_sound(s) for s in self.monitored_sources()):
            self.last_sound_at = datetime.now(timezone.utc)

    def _unit_ok(self, unit_id: str) -> bool:
        """Query this unit now? (Inside a refresh/poll, before status is 'ready'.)"""
        return unit_id == MAIN_UNIT or self.unit_online.get(unit_id) is True

    def has_sound(self, source_id: str) -> bool:
        level = self.levels.get(source_id)
        return level is not None and level > self.sound_threshold_db

    def monitored_sources(self) -> list[str]:
        """Sources that count for auto-off: not ignored, and switched on in at least one unmuted room."""
        out = []
        for src in self.sources:
            if src["id"] in self.ignored_sources:
                continue
            for st in self.room_state.values():
                if st["routes"].get(src["id"]) and not st["muted"]:  # rooms of an offline unit are not in room_state
                    out.append(src["id"])
                    break
        return out

    async def poll_presence(self) -> None:
        if self._op.locked():
            return
        async with self._op:
            before = (self.presence_bits, {k: self.has_sound(k) for k in self.levels}, dict(self.unit_online))
            await self._presence()
            await self._levels()
        after = (self.presence_bits, {k: self.has_sound(k) for k in self.levels}, dict(self.unit_online))
        self._notify(levels_only=after == before)

    async def refresh(self) -> None:
        """Read everything the integration shows (VER doubles as heartbeat). Rooms and inputs of a second
        unit that does not answer are left out. Gives way to a live change (the old state stays; the live
        change itself schedules the next refresh)."""
        async with self._op:
            self._refreshing = True
            try:
                await self._refresh()
            except RefreshInterrupted:
                return
            finally:
                self._refreshing = False
        self._notify()

    async def _refresh(self) -> None:
        self.firmware = await self._q("VER")
        await self._presence()
        await self._check_units()
        rooms: dict[str, dict[str, Any]] = {}
        for room in self.rooms:
            st = await self._on_unit(room["unit"], self._read_room(room))
            if st is not None:
                rooms[room["id"]] = st
        inputs: dict[str, dict[str, Any]] = {}
        for src in self.sources:
            st = await self._on_unit(src["inputs"][0]["unit"], self._read_input(src))
            if st is not None:
                inputs[src["id"]] = st
        self.room_state, self.input_state = rooms, inputs
        await self._levels()
        self.status, self.error, self.next_retry_at, self.updated_at = "ready", None, None, _now()

    async def _on_unit(self, unit: str, coro):
        """Run reads for one unit. A second unit that is offline (or stops answering) gives None."""
        if not self._unit_ok(unit):
            coro.close()
            return None
        if unit == MAIN_UNIT:
            return await coro
        try:
            return await coro
        except ClearOneError:
            self._require_session()
            self._unit_lost(unit)
            return None

    async def _read_room(self, room: dict[str, Any]) -> dict[str, Any]:
        unit, gains, mutes = room["unit"], [], []
        for ch in room["outputs"]:
            gain = _GAIN.fullmatch(await self._q(f"GAIN {ch} O", unit))
            mute = await self._q(f"MUTE {ch} O", unit)
            if not gain or mute not in ("0", "1"):
                raise ClearOneError(f"Unparseable gain/mute for output {ch}")
            gains.append(float(gain[1]))
            mutes.append(mute == "1")
        routes, xps = {}, {}
        for src in self.sources:
            vals = []
            for q, _on in self.crosspoints(room, src):
                m = await self._q(q, unit)
                if not re.fullmatch(r"[0-6]", m):
                    raise ClearOneError("Unparseable matrix reply")
                vals.append(int(m))
            xps[src["id"]] = vals
            routes[src["id"]] = any(vals)  # on when any of its crosspoints is on
        # Stereo: the left output's volume is shown; any muted side shows the room as muted.
        return {"label": await self._q(f"LABEL {room['outputs'][0]} O 0", unit), "gainDb": gains[0],
                "muted": any(mutes), "routes": routes, "crosspoints": xps}

    async def _read_input(self, src: dict[str, Any]) -> dict[str, Any]:
        channels = []
        for inp in src["inputs"]:
            c, g, unit = inp["channel"], inp["group"], inp["unit"]
            gain = _GAIN.fullmatch(await self._q(f"GAIN {c} {g}", unit))
            if not gain:
                raise ClearOneError(f"Unparseable input gain for {g}{c}")
            ch = {"channel": c, "group": g, "gainDb": float(gain[1]), "agc": None, "agcSettings": None}
            if src.get("agc", True):
                agc = await self._q(f"AGC {c} {g}", unit)
                st = _AGCSET.fullmatch(await self._q(f"AGCSET {c} {g}", unit))
                if agc not in ("0", "1") or not st:
                    raise ClearOneError(f"Unparseable input settings for {g}{c}")
                ch.update(agc=agc == "1", agcSettings={"thresholdDb": float(st[1]), "targetDb": float(st[2]),
                                                      "responseS": float(st[3]), "maxGainDb": float(st[4])})
            channels.append(ch)
        return {"channels": channels}

    # ---- derived state -------------------------------------------------------------------------
    def present(self, source_id: str) -> bool | None:
        """Signal on this source: its input level is above the sound threshold (the ClearOne's own
        presence flag also fires on a streamer's noise floor, so it is only a fallback)."""
        if self.status != "ready":
            return None
        if source_id in self.levels:
            return self.has_sound(source_id)
        src = next((s for s in self.sources if s["id"] == source_id), None)
        if self.presence_bits is None or not src or any(i["unit"] != MAIN_UNIT for i in src["inputs"]):
            return None  # the presence bitmap only covers the main unit's inputs
        return any((self.presence_bits >> (i["channel"] - 1)) & 1 for i in src["inputs"])

    def room(self, room_id: str) -> dict[str, Any]:
        room = next((r for r in self.rooms if r["id"] == room_id), None)
        if room is None:
            raise ClearOneError("Unknown room")
        st = self.room_state.get(room_id)
        mix = [{"id": s["id"], "name": s["name"], "on": bool(st and st["routes"][s["id"]]),
                "present": self.present(s["id"])} for s in self.sources if s["feeds"].get(room["unit"])]
        muted = st["muted"] if st else None
        return {"id": room_id, "name": room["name"], "output": room["outputs"][0], "outputs": list(room["outputs"]),
                "stereo": len(room["outputs"]) == 2, "canStereo": bool(room.get("stereoOutputs")),
                "monoOutputs": room["monoOutputs"], "stereoOutputs": room.get("stereoOutputs"),
                "unit": room["unit"], "unitName": self.unit(room["unit"])["name"], "online": self.online(room["unit"]),
                "minDb": room["minDb"], "hidden": room_id in self.hidden_rooms,
                "maxDb": room["maxDb"], "deviceLabel": st and st["label"], "gainDb": st and st["gainDb"],
                "muted": muted, "mix": mix,
                "playing": [] if muted or not st else [m["name"] for m in mix if m["on"] and m["present"]]}

    def input(self, source_id: str) -> dict[str, Any]:
        src = next((s for s in self.sources if s["id"] == source_id), None)
        if src is None:
            raise ClearOneError("Unknown source")
        chans = (self.input_state.get(source_id) or {}).get("channels", [])
        same = lambda k: chans[0][k] if chans and all(c[k] == chans[0][k] for c in chans) else None  # noqa: E731
        unit = src["inputs"][0]["unit"]
        return {"id": source_id, "name": src["name"], "channels": chans, "gainDb": same("gainDb"),
                "agc": same("agc"), "agcSupported": src.get("agc", True), "present": self.present(source_id),
                "inputs": [i["group"] + str(i["channel"]) for i in src["inputs"]],
                "unit": unit, "unitName": self.unit(unit)["name"], "online": self.online(unit)}

    def state(self) -> dict[str, Any]:
        return {"status": self.status, "paused": self.paused, "error": self.error, "updatedAt": self.updated_at,
                "nextRetryAt": self.next_retry_at,
                "device": {"host": self.host, "id": self.id, "firmware": self.firmware},
                "units": [{"id": u["id"], "name": u["name"], "deviceId": u["deviceId"], "online": self.online(u["id"]),
                           "main": u["id"] == MAIN_UNIT} for u in self.units],
                "inputRange": dict(INPUT_GAIN_RANGE), "rooms": [self.room(r["id"]) for r in self.rooms],
                "inputs": [dict(self.input(s["id"]), levelDb=self.levels.get(s["id"]), ignored=s["id"] in self.ignored_sources)
                           for s in self.sources],
                "activity": {"thresholdDb": self.sound_threshold_db, "monitored": self.monitored_sources(),
                             "lastSoundAt": self.last_sound_at.isoformat() if self.last_sound_at else None,
                             "autoOff": self.auto_off_info},
                "scenes": [self.scene_summary(sc) for sc in self.scenes]}

    # ---- changes ---------------------------------------------------------------------------------
    async def _change(self, command: str, check_query: str, expect: Callable[[str], bool], unit: str = MAIN_UNIT) -> None:
        if self.status != "ready" or self.client is None:
            raise ClearOneError("Device is not ready; retry shortly")
        if not self.online(unit):
            raise ClearOneError(f"The {self.unit(unit)['name']} is switched off or not reachable")
        async with self._op:
            await self.client.write(f"#D{self.unit(unit)['deviceId']} {command}")
            if not expect(await self._q(check_query, unit)):
                raise ClearOneError("Readback did not confirm requested value")

    def _room_cfg(self, room_id: str) -> dict[str, Any]:
        room = next((r for r in self.rooms if r["id"] == room_id), None)
        if room is None:
            raise ClearOneError("Unknown room")
        return room

    def _source_cfg(self, source_id: str) -> dict[str, Any]:
        src = next((s for s in self.sources if s["id"] == source_id), None)
        if src is None:
            raise ClearOneError("Unknown source")
        return src

    @staticmethod
    def _check_gain(room: dict[str, Any], gain_db: float) -> None:
        if isinstance(gain_db, bool) or not isinstance(gain_db, (int, float)) or not room["minDb"] <= gain_db <= room["maxDb"]:
            raise ClearOneError(f"Volume must be {room['minDb']} to {room['maxDb']} dB")

    async def set_room_gain(self, room_id: str, gain_db: float, refresh: bool = True) -> None:
        room = self._room_cfg(room_id)
        self._check_gain(room, gain_db)
        text = f"{round(gain_db * 2) / 2:.1f}"
        try:
            for ch in room["outputs"]:  # stereo: left and right together
                await self._change(f"GAIN {ch} O {text} A", f"GAIN {ch} O",
                                   lambda r: bool(_GAIN.fullmatch(r)) and float(_GAIN.fullmatch(r)[1]) == float(text),
                                   room["unit"])
        finally:
            if refresh:
                await self._safe_refresh()

    async def _newest(self, room_id: str, kind: str, value: Any, write: Callable[[Any], Any]) -> None:
        """Write `value` unless a newer one for the same room and kind arrives while waiting. Callers whose
        value was replaced return when the newer one is written."""
        key = (room_id, kind)
        self._want[key] = value
        self._live += 1
        try:
            async with self._want_locks.setdefault(key, asyncio.Lock()):
                if key in self._want:
                    await write(self._want.pop(key))
                    self._notify_soon()
        finally:
            self._live -= 1
            if self.client is not None:
                self._settle_at = asyncio.get_running_loop().time() + SETTLE_S
                self._wake.set()  # run() plans the refresh

    async def set_room_gain_live(self, room_id: str, gain_db: float) -> None:
        """Room volume for sliders and knobs: the same validated and confirmed write, without a full
        refresh (1.2 s) after every step."""
        room = self._room_cfg(room_id)
        self._check_gain(room, gain_db)

        async def write(value: float) -> None:
            await self.set_room_gain(room_id, value, refresh=False)
            if room_id in self.room_state:
                self.room_state[room_id]["gainDb"] = round(value * 2) / 2

        await self._newest(room_id, "gain", gain_db, write)

    async def select_room_source(self, room_id: str, source_id: str) -> None:
        """Play only this source in the room: the others off first, then this one on."""
        room = self._room_cfg(room_id)
        if not self.crosspoints(room, self._source_cfg(source_id)):
            raise ClearOneError(f"{self._source_cfg(source_id)['name']} cannot play in {room['name']}")

        async def write(wanted: str) -> None:
            for src in sorted(self.sources, key=lambda s: s["id"] == wanted):  # the wanted one last
                if not self.crosspoints(room, src):
                    continue
                on = src["id"] == wanted
                await self.set_room_source(room_id, src["id"], on, refresh=False)
                st = self.room_state.get(room_id)
                if st:
                    st["crosspoints"][src["id"]] = [v if on else 0 for _q, v in self.crosspoints(room, src)]
                    st["routes"][src["id"]] = on

        await self._newest(room_id, "source", source_id, write)

    async def set_room_mute(self, room_id: str, muted: bool, refresh: bool = True) -> None:
        room = self._room_cfg(room_id)
        if not isinstance(muted, bool):
            raise ClearOneError("Mute must be on or off")
        v = str(int(muted))
        try:
            for ch in room["outputs"]:
                await self._change(f"MUTE {ch} O {v}", f"MUTE {ch} O", lambda r: r == v, room["unit"])
        finally:
            if refresh:
                await self._safe_refresh()

    async def set_room_source(self, room_id: str, source_id: str, on: bool, refresh: bool = True) -> None:
        room, src = self._room_cfg(room_id), self._source_cfg(source_id)
        if not isinstance(on, bool):
            raise ClearOneError("Source on/off must be on or off")
        xps = self.crosspoints(room, src)
        if not xps:
            raise ClearOneError(f"{src['name']} cannot play in {room['name']}")
        current = (self.room_state.get(room_id) or {}).get("crosspoints", {}).get(source_id) or [None] * len(xps)
        try:
            # Only these crosspoints change (their levels are untouched); ones already right are skipped.
            for (q, on_value), cur in zip(xps, current):
                v = str(on_value if on else 0)
                if cur is not None and (bool(cur) == on and (not on or cur == on_value)):
                    continue
                await self._change(f"{q} {v}", q, lambda r, v=v: r == v, room["unit"])
        finally:
            if refresh:
                await self._safe_refresh()

    async def set_input_gain(self, source_id: str, gain_db: float) -> None:
        src = self._source_cfg(source_id)
        lo, hi = INPUT_GAIN_RANGE["min"], INPUT_GAIN_RANGE["max"]
        if isinstance(gain_db, bool) or not isinstance(gain_db, (int, float)) or not lo <= gain_db <= hi:
            raise ClearOneError(f"Input gain must be {lo} to {hi} dB")
        text = f"{round(gain_db * 2) / 2:.1f}"
        try:
            for i in src["inputs"]:  # Arylic: M1 and M2 together; Radio: L9 and L10
                q = f"GAIN {i['channel']} {i['group']}"
                await self._change(f"{q} {text} A", q,
                                   lambda r: bool(_GAIN.fullmatch(r)) and float(_GAIN.fullmatch(r)[1]) == float(text),
                                   i["unit"])
        finally:
            await self._safe_refresh()

    async def set_input_agc(self, source_id: str, on: bool) -> None:
        src = self._source_cfg(source_id)
        if not isinstance(on, bool):
            raise ClearOneError("AGC must be on or off")
        if not src.get("agc", True):
            raise ClearOneError(f"{src['name']} has no automatic gain control")
        v = str(int(on))
        try:
            for i in src["inputs"]:
                q = f"AGC {i['channel']} {i['group']}"
                await self._change(f"{q} {v}", q, lambda r: r == v)
        finally:
            await self._safe_refresh()

    async def set_input_agc_settings(self, source_id: str, settings: dict[str, Any]) -> None:
        src = self._source_cfg(source_id)
        if not src.get("agc", True):
            raise ClearOneError(f"{src['name']} has no automatic gain control")
        s = settings if isinstance(settings, dict) else {}

        def num(key: str, lo: float, hi: float, label: str, unit: str, integer: bool = False) -> float:
            x = s.get(key)
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo <= x <= hi or (integer and x != int(x)):
                kind = "a whole number from " if integer else ""
                raise ClearOneError(f"{label} must be {kind}{lo:g} to {hi:g} {unit}")
            return x

        thr = int(num("thresholdDb", -50, 0, "Threshold", "dB", True))
        tgt = int(num("targetDb", -30, 20, "Target", "dB", True))
        resp = f"{round(num('responseS', 0.1, 10, 'Response time', 's') * 100) / 100:.2f}"
        mx = f"{round(num('maxGainDb', 0, 18, 'Maximum gain', 'dB') * 100) / 100:.2f}"
        want = [thr, tgt, float(resp), float(mx)]
        try:
            for i in src["inputs"]:
                q = f"AGCSET {i['channel']} {i['group']}"
                await self._change(f"{q} {thr} {tgt} {resp} {mx}", q,
                                   lambda r: [float(x) for x in r.split(" ")] == want)
        finally:
            await self._safe_refresh()

    def set_cap(self, room_id: str, max_db: float) -> None:
        """App-side cap only: never writes to the device or changes the current volume."""
        room = self._room_cfg(room_id)
        lo = room["minDb"] + 5
        if isinstance(max_db, bool) or not isinstance(max_db, (int, float)) or not lo <= max_db <= HARD_MAX_CAP_DB:
            raise ClearOneError(f"Cap must be between {lo:g} and {HARD_MAX_CAP_DB:g} dB")
        room["maxDb"] = round(max_db * 2) / 2
        if self.on_caps_changed:
            self.on_caps_changed({r["id"]: r["maxDb"] for r in self.rooms})
        self._notify()

    async def _safe_refresh(self) -> None:
        """Show the device's real state after any change attempt; connection errors go to the run loop."""
        try:
            await self.refresh()
        except ClearOneError as err:
            _LOGGER.debug("Refresh after change failed: %s", err)

    # ---- scenes ------------------------------------------------------------------------------------
    # A scene stores, per included room: mute, volume and which sources are on. Stored in the app
    # (config entry options), never as ClearOne presets.
    MAX_SCENES = 30

    def scene_summary(self, scene: dict[str, Any]) -> dict[str, Any]:
        names = {r["id"]: r["name"] for r in self.rooms}
        src = {s["id"]: s["name"] for s in self.sources}
        rooms = []
        for room_id, t in scene["rooms"].items():
            if room_id in names:
                on = [src[k] for k, v in t["sources"].items() if v and k in src]
                rooms.append({"id": room_id, "name": names[room_id], "gainDb": t["gainDb"], "muted": t["muted"], "sources": on})
        return {"id": scene["id"], "name": scene["name"], "rooms": rooms}

    def _snapshot_rooms(self, room_ids: list[str]) -> dict[str, Any]:
        if not room_ids:
            raise ClearOneError("Choose at least one room")
        rooms = {}
        for room_id in room_ids:
            r = self.room(room_id)  # raises for unknown rooms
            if r["gainDb"] is None or r["muted"] is None:
                raise ClearOneError("Room state is not known yet; wait until the ClearOne is connected")
            rooms[room_id] = {"gainDb": r["gainDb"], "muted": r["muted"], "sources": {m["id"]: m["on"] for m in r["mix"]}}
        return rooms

    @staticmethod
    def _clean_name(name: Any) -> str:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
            raise ClearOneError("Scene name must be 1 to 40 characters")
        return name.strip()

    def _scene(self, scene_id: str) -> dict[str, Any]:
        sc = next((x for x in self.scenes if x["id"] == scene_id), None)
        if sc is None:
            raise ClearOneError("Unknown scene")
        return sc

    def _scenes_changed(self) -> None:
        if self.on_scenes_changed:
            self.on_scenes_changed([dict(x) for x in self.scenes])
        self._notify()

    def save_scene(self, name: str, room_ids: list[str]) -> str:
        """New scene from the current state of the given rooms."""
        name = self._clean_name(name)
        if any(x["name"].lower() == name.lower() for x in self.scenes):
            raise ClearOneError("A scene with this name already exists")
        if len(self.scenes) >= self.MAX_SCENES:
            raise ClearOneError(f"At most {self.MAX_SCENES} scenes")
        scene = {"id": uuid.uuid4().hex[:8], "name": name, "rooms": self._snapshot_rooms(room_ids)}
        self.scenes.append(scene)
        self._scenes_changed()
        return scene["id"]

    def update_scene(self, scene_id: str, name: str | None = None, capture: bool = False) -> None:
        """Rename and/or replace the stored values with the rooms' current state."""
        sc = self._scene(scene_id)
        if name is not None:
            name = self._clean_name(name)
            if any(x["name"].lower() == name.lower() and x["id"] != scene_id for x in self.scenes):
                raise ClearOneError("A scene with this name already exists")
        rooms = self._snapshot_rooms(list(sc["rooms"])) if capture else sc["rooms"]
        if name is not None:
            sc["name"] = name
        sc["rooms"] = rooms
        self._scenes_changed()

    def delete_scene(self, scene_id: str) -> None:
        self._scene(scene_id)
        self.scenes = [x for x in self.scenes if x["id"] != scene_id]
        self._scenes_changed()

    async def apply_scene(self, scene_id: str) -> None:
        """Apply room by room: mute first, then sources, then volume (clamped to today's cap), unmute last.
        Only values that differ are written; one refresh at the end."""
        sc = self._scene(scene_id)
        if self.status != "ready":
            raise ClearOneError("Device is not ready; retry shortly")
        errors = []
        try:
            for room_id, t in sc["rooms"].items():
                room = next((r for r in self.rooms if r["id"] == room_id), None)
                if room is None:
                    continue
                try:
                    cur = self.room(room_id)
                    if not cur["online"]:
                        raise ClearOneError(f"the {cur['unitName']} is switched off or not reachable")
                    if t["muted"] and cur["muted"] is not True:
                        await self.set_room_mute(room_id, True, refresh=False)
                    for m in cur["mix"]:
                        want = t["sources"].get(m["id"])
                        if want is not None and want != m["on"]:
                            await self.set_room_source(room_id, m["id"], want, refresh=False)
                    gain = min(max(t["gainDb"], room["minDb"]), room["maxDb"])
                    if gain != cur["gainDb"]:
                        await self.set_room_gain(room_id, gain, refresh=False)
                    if not t["muted"] and cur["muted"] is not False:
                        await self.set_room_mute(room_id, False, refresh=False)
                except ClearOneError as err:
                    errors.append(f"{room['name']}: {err}")
        finally:
            await self._safe_refresh()
        if errors:
            raise ClearOneError("; ".join(errors))
