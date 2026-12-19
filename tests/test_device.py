"""Tests for the Home Assistant integration's device layer, against a SIMULATED ClearOne.

Run: python3 -m unittest discover -s tests   (Python 3.11+; Home Assistant is not needed)
"""
from __future__ import annotations

import asyncio
import pathlib
import re
import sys
import types
import unittest

# Import the integration's modules without running its Home Assistant __init__.py.
PKG_DIR = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "clearone_multiroom"
pkg = types.ModuleType("cmr")
pkg.__path__ = [str(PKG_DIR)]
sys.modules["cmr"] = pkg
from cmr.clearone import ClearOneAuthError, ClearOneError, ClearOneTelnet  # noqa: E402
from cmr.device import MultiroomDevice  # noqa: E402


class FakeClearOne:
    """Minimal stateful 880T pair: login, Telnet option offer, fragmented replies, writes applied.
    #D0 is the main unit; #D1 the second unit on the expansion bus, which gives no reply at all while
    `online1` is False (as when it is switched off)."""

    def __init__(self, apply_writes: bool = True, password: str = "p") -> None:
        self.apply_writes, self.password = apply_writes, password
        self.received: list[str] = []
        self.v = {"GAIN 1 O": "-35.00 A", "GAIN 2 O": "-25.00 A", "GAIN 3 O": "-30.00 A",
                  "MUTE 1 O": "0", "MUTE 2 O": "0", "MUTE 3 O": "0",
                  "GAIN 1 M": "10.00 A", "GAIN 2 M": "10.00 A", "GAIN 3 M": "-5.00 A", "GAIN 4 M": "0.00 A",
                  "VER": "4.4.0.31", "ADPRESENT": "5 0 0 0 0"}
        # Input levels (LVL position I): Arylic and Birds have sound, Alexa only noise.
        self.v.update({"LVL 1 M I": "-30.00", "LVL 2 M I": "-32.00", "LVL 3 M I": "-40.00", "LVL 4 M I": "-80.00"})
        for n in (1, 2, 3, 4):
            self.v[f"AGC {n} M"] = "0" if n == 3 else "1"
            self.v[f"AGCSET {n} M"] = "-25 0 2.00 " + ("6.00" if n == 3 else "18.00")
        # Outputs 4-6 as read from the real device on 2026-11-02 (no managed sources routed there).
        self.v.update({"GAIN 4 O": "-47.50 A", "GAIN 5 O": "-38.50 A", "GAIN 6 O": "0.00 A",
                       "MUTE 4 O": "0", "MUTE 5 O": "0", "MUTE 6 O": "0"})
        for o in (1, 2, 3, 4, 5, 6):
            self.v[f"LABEL {o} O 0"] = ["WC", "2de Kelder", "Waskot", "Kitchen", "Dining Room", "Terras"][o - 1]
            self.v[f"MTRX A P {o} O"] = "1" if o <= 3 else "0"
            self.v[f"MTRX 3 M {o} O"] = "3" if o == 1 else "0"
            self.v[f"MTRX 4 M {o} O"] = "0"
            self.v[f"MTRX U E {o} O"] = self.v[f"MTRX V E {o} O"] = "0"  # radio, turntable from the second unit
        # Second unit (#D1) as read on 2026-12-10, after the expansion routes were set up.
        self.online1 = True
        self.v1 = {"VER": "4.4.0.31", "GAIN 13 O": "-20.00 A", "MUTE 13 O": "0", "LABEL 13 O 0": "Speaker",
                   "GAIN 1 O": "-20.00 A", "GAIN 2 O": "-22.00 A", "MUTE 1 O": "0", "MUTE 2 O": "0",
                   "LABEL 1 O 0": "Output 1", "LABEL 2 O 0": "Output 2",
                   "GAIN 9 L": "0.00 A", "GAIN 10 L": "0.00 A", "LVL 9 L I": "-85.40", "LVL 10 L I": "-86.87",
                   "GAIN 11 L": "0.00 A", "GAIN 12 L": "0.00 A", "LVL 11 L I": "-85.40", "LVL 12 L I": "-86.87"}
        for o in (1, 2, 13):
            for src in ("P E", "Q E", "R E", "T E", "9 L", "10 L", "11 L", "12 L"):
                self.v1[f"MTRX {src} {o} O"] = "0"

    async def start(self) -> int:
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self.server.close()
        await self.server.wait_closed()

    async def handle(self, reader, writer) -> None:
        writer.write(bytes([255, 253, 1]) + b"\r\n* Converge *\r\nuser: ")
        stage, buf = 0, b""
        try:
            while data := await reader.read(1024):
                buf += bytes(b for b in data if b not in (255, 252, 254))  # drop IAC replies
                while b"\r" in buf:
                    line, buf = buf.split(b"\r", 1)
                    line = line.decode().strip()
                    if not line:
                        continue
                    self.received.append(line)
                    if stage == 0:
                        stage = 1
                        writer.write(b"\r\npass: ")
                    elif stage == 1:
                        if line != self.password:
                            writer.write(b"\r\nLogin failed\r\nuser: ")
                            stage = 0
                            continue
                        stage = 2
                        writer.write(b"\r\n\r\nAuthenticated.\r\nText Mode Engaged\r\n")
                    else:
                        cmd = line[4:]
                        values = {"#D0": self.v, "#D1": self.v1 if self.online1 else None}.get(line[:3])
                        if values is None:
                            continue  # no such unit, or switched off: no reply (the client times out)
                        m = re.fullmatch(r"(GAIN [0-9]+ [OML]|MUTE [0-9]+ O|AGC [0-9]+ M|AGCSET [0-9]+ M|MTRX [0-9A-Z]+ [MPEL] [0-9]+ O) (.+)", cmd)
                        if m and m[1] in values:
                            if self.apply_writes:
                                val = m[2]
                                if val.endswith(" A"):
                                    val = f"{float(val[:-2]):.2f} A"
                                if m[1].startswith("AGCSET"):
                                    t, g, r, x = val.split(" ")
                                    val = f"{int(t)} {int(g)} {float(r):.2f} {float(x):.2f}"
                                values[m[1]] = val
                            reply = f"{line[:3]} {cmd}"
                        elif cmd in values:
                            reply = f"{line[:3]} {cmd} {values[cmd]}"
                        else:
                            reply = f"{line[:3]} ERROR ARGUMENT ERROR."
                        writer.write(f"\r\nOK> {reply[:7]}".encode())
                        await writer.drain()
                        writer.write(f"{reply[7:]}\r\nOK> ".encode())
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            writer.close()


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = FakeClearOne()
        self.port = await self.fake.start()

    async def asyncTearDown(self) -> None:
        await self.fake.stop()

    async def test_refuses_commands_outside_whitelist_without_sending(self) -> None:
        c = ClearOneTelnet("127.0.0.1", self.port, timeout=1)
        await c.connect("u", "p")
        for bad in ["#D0 GAIN 1 O -30.0 A", "#D0 MTRX 1 M 1 O 0", "#D* VER", "#D0 VER\r#D0 MUTE 1 O 1",
                    "#D0 PRESET 1", "#D0 GAIN 14 O", "#D0 VER\n", "#D1 MTRX 1 M 13 O 3"]:
            with self.assertRaisesRegex(ClearOneError, "Refused"):
                await c.query(bad)
        for bad in ["#D0 GAIN 1 O -30.0", "#D0 GAIN 1 O -30.0 R", "#D0 GAIN 7 O -30.0 A", "#D0 MUTE 1 O 2",
                    "#D0 MTRX 4 M 1 O 1", "#D0 MTRX 1 M 1 O 3", "#D0 MTRX B P 1 O 1", "#D0 MTRXLVL 3 M 1 O -10.0 A",
                    "#D0 GAIN 5 M -10.0 A", "#D0 AGC 1 M 2", "#D0 AGCSET 1 M -25 0 2 18", "#D0 MTRXCLEAR",
                    "#D0 MUTE 1 O 1\n", "#D0 GAIN 13 O -30.0 A", "#D1 GAIN 3 O -30.0 A", "#D1 MTRX O E 13 O 1",
                    "#D1 MTRX 1 M 13 O 3", "#D1 MTRX A P 1 O 1", "#D0 MTRX P E 1 O 1", "#D1 GAIN 9 L 3.0",
                    "#D1 AGC 9 L 1", "#D2 MUTE 1 O 1", "#D0 MTRX U E 7 O 1", "#D0 MTRX V E 7 O 1",
                    "#D1 MTRX 11 L V E 0", "#D1 GAIN 13 L 0.0 A"]:
            with self.assertRaisesRegex(ClearOneError, "Refused write"):
                await c.write(bad)
        self.assertEqual(await c.query("#D0 VER"), "4.4.0.31")
        self.assertEqual(await c.query("#D0 GAIN 3 O"), "-30.00 A")  # reply split mid-line
        self.assertEqual(self.fake.received[2:], ["#D0 VER", "#D0 GAIN 3 O"])
        c.close()

    async def test_bad_password_is_reported(self) -> None:
        c = ClearOneTelnet("127.0.0.1", self.port, timeout=1)
        with self.assertRaises(ClearOneAuthError):
            await c.connect("u", "wrong")

    async def test_unreachable_and_silent_device_time_out(self) -> None:
        silent = await asyncio.start_server(lambda r, w: w.write(b"user: "), "127.0.0.1", 0)
        c = ClearOneTelnet("127.0.0.1", silent.sockets[0].getsockname()[1], timeout=0.2)
        with self.assertRaisesRegex(ClearOneError, "timeout"):
            await c.connect("u", "p")
        silent.close()


class DeviceTests(unittest.IsolatedAsyncioTestCase):
    async def make(self, **kw) -> MultiroomDevice:
        self.fake = FakeClearOne(**kw)
        port = await self.fake.start()
        d = MultiroomDevice("127.0.0.1", port, "u", "p", timeout=1)
        self.devices = [*getattr(self, "devices", []), d]
        await d.connect()
        return d

    async def asyncTearDown(self) -> None:
        for d in getattr(self, "devices", []):
            d.close()  # also after a failed assertion, so the fake server can shut down
        await self.fake.stop()

    async def test_reads_rooms_inputs_and_presence(self) -> None:
        d = await self.make()
        s = d.state()
        self.assertEqual(s["status"], "ready")
        self.assertEqual([r["name"] for r in s["rooms"]], ["Toilet", "Kitchen extension", "Laundry room", "Kitchen", "Dining room", "Terrace", "Living room"])
        terrace = s["rooms"][5]
        self.assertEqual((terrace["gainDb"], terrace["maxDb"], terrace["playing"]), (0.0, -15.0, []))  # above cap: shown, not changed
        toilet = s["rooms"][0]
        self.assertEqual((toilet["gainDb"], toilet["muted"], toilet["deviceLabel"]), (-35.0, False, "WC"))
        self.assertEqual([(m["id"], m["on"], m["present"]) for m in toilet["mix"]],
                         [("arylic", True, True), ("birds", True, True), ("alexa", False, False), ("turntable", False, False), ("radio", False, False)])
        self.assertEqual(toilet["playing"], ["Arylic", "Birds"])
        self.assertEqual([(i["id"], i["gainDb"], i["agc"], i["present"]) for i in s["inputs"]],
                         [("arylic", 10.0, True, True), ("birds", -5.0, False, True), ("alexa", 0.0, True, False),
                          ("turntable", 0.0, None, False), ("radio", 0.0, None, False)])
        living = s["rooms"][6]
        self.assertEqual((living["unit"], living["outputs"], living["online"], living["gainDb"], living["deviceLabel"]),
                         ("living", [13], True, -20.0, "Speaker"))
        self.assertEqual([u["online"] for u in s["units"]], [True, True])
        writes = [l for l in self.fake.received[2:] if not re.fullmatch(
            r"#D[01] (VER|ADPRESENT|LVL [0-9]+ [ML] I|LABEL [0-9]+ O 0|GAIN [0-9]+ [OML]|MUTE [0-9]+ O|MTRX [0-9A-Z]+ [MPEL] [0-9]+ O|AGC [0-9]+ M|AGCSET [0-9]+ M)", l)]
        self.assertEqual(writes, [])  # reading never writes
        d.close()

    async def test_changes_are_written_once_and_confirmed(self) -> None:
        d = await self.make()
        await d.set_room_gain("toilet", -37)
        await d.set_room_mute("toilet", True)
        await d.set_room_source("laundry", "alexa", True)
        await d.set_input_gain("arylic", 8)
        await d.set_input_agc("birds", True)
        await d.set_input_agc_settings("birds", {"thresholdDb": -25, "targetDb": 0, "responseS": 2, "maxGainDb": 5})
        s = d.state()
        self.assertEqual((s["rooms"][0]["gainDb"], s["rooms"][0]["muted"], s["rooms"][0]["playing"]), (-37.0, True, []))
        self.assertTrue(s["rooms"][2]["mix"][2]["on"])
        self.assertEqual([c["gainDb"] for c in s["inputs"][0]["channels"]], [8.0, 8.0])  # M1 and M2 together
        self.assertTrue(s["inputs"][1]["agc"])
        self.assertEqual(s["inputs"][1]["channels"][0]["agcSettings"]["maxGainDb"], 5.0)
        writes = [l for l in self.fake.received if re.search(r" (-?[0-9.]+ A|[0-9]|[0-9.]+ [0-9.]+)$", l)
                  and " LABEL " not in l]
        self.assertEqual(writes, ["#D0 GAIN 1 O -37.0 A", "#D0 MUTE 1 O 1", "#D0 MTRX 4 M 3 O 3",
                                  "#D0 GAIN 1 M 8.0 A", "#D0 GAIN 2 M 8.0 A", "#D0 AGC 3 M 1",
                                  "#D0 AGCSET 3 M -25 0 2.00 5.00"])
        d.close()

    async def test_validation_rejects_before_sending(self) -> None:
        d = await self.make()
        n = len(self.fake.received)
        bad = [d.set_room_gain("toilet", -20), d.set_room_gain("toilet", -61), d.set_room_gain("toilet", True),
               d.set_room_gain("nope", -40), d.set_room_mute("toilet", 1), d.set_room_source("toilet", "x", True),
               d.set_room_source("toilet", "birds", "yes"), d.set_input_gain("birds", 16), d.set_input_agc("birds", 1),
               d.set_input_agc_settings("birds", {"thresholdDb": -25.5, "targetDb": 0, "responseS": 2, "maxGainDb": 5}),
               d.set_input_agc_settings("birds", {"thresholdDb": -25, "targetDb": 0, "responseS": 2, "maxGainDb": 19}),
               d.set_input_agc_settings("birds", None)]
        for coro in bad:
            with self.assertRaises(ClearOneError):
                await coro
        self.assertEqual(len(self.fake.received), n)
        with self.assertRaisesRegex(ClearOneError, "Cap must be"):
            d.set_cap("toilet", 1)
        saved = []
        d.on_caps_changed = saved.append
        d.set_cap("toilet", -30)
        self.assertEqual(saved[-1]["toilet"], -30)
        with self.assertRaisesRegex(ClearOneError, "Volume must be"):
            await d.set_room_gain("toilet", -28)  # above the new cap
        d.close()

    async def test_unconfirmed_write_is_an_error(self) -> None:
        d = await self.make(apply_writes=False)
        with self.assertRaisesRegex(ClearOneError, "Readback did not confirm"):
            await d.set_room_gain("toilet", -40)
        self.assertEqual(d.state()["rooms"][0]["gainDb"], -35.0)  # shows the real value
        d.close()

    async def test_scenes_save_apply_update_delete(self) -> None:
        d = await self.make()
        saved = []
        d.on_scenes_changed = saved.append
        sid = d.save_scene("Downstairs", ["kitchen-ext", "laundry"])
        self.assertEqual(saved[-1][0]["rooms"]["laundry"], {"gainDb": -30.0, "muted": False,
                         "sources": {"arylic": True, "birds": False, "alexa": False, "turntable": False, "radio": False}})
        for bad in [lambda: d.save_scene("downstairs", ["laundry"]), lambda: d.save_scene("", ["laundry"]),
                    lambda: d.save_scene("X", []), lambda: d.save_scene("Y", ["nope"]), lambda: d.update_scene("nope")]:
            with self.assertRaises(ClearOneError):
                bad()
        # Change the rooms, then apply: only differing values are written, mute before sources, unmute last.
        await d.set_room_source("laundry", "alexa", True)
        await d.set_room_gain("laundry", -45)
        await d.set_room_mute("kitchen-ext", True)
        n = len(self.fake.received)
        await d.apply_scene(sid)
        writes = [l for l in self.fake.received[n:] if re.search(r" (-?[0-9.]+ A|[0-9])$", l) and " O " in l and "LABEL" not in l and not re.fullmatch(r"#D0 (GAIN|MUTE) [0-9] O|#D0 MTRX \S+ \S+ [0-9] O", l)]
        self.assertEqual(writes, ["#D0 MUTE 2 O 0", "#D0 MTRX 4 M 3 O 0", "#D0 GAIN 3 O -30.0 A"])
        s = d.state()
        self.assertEqual((s["rooms"][2]["gainDb"], s["rooms"][1]["muted"]), (-30.0, False))
        self.assertEqual(s["scenes"][0]["rooms"][1], {"id": "laundry", "name": "Laundry room", "gainDb": -30.0, "muted": False, "sources": ["Arylic"]})
        # A scene volume above today's cap is clamped to the cap.
        d.scenes[0]["rooms"]["laundry"]["gainDb"] = -10.0
        await d.apply_scene(sid)
        self.assertEqual(d.room("laundry")["gainDb"], -20.0)
        d.update_scene(sid, name="Beneden", capture=True)
        self.assertEqual((d.scenes[0]["name"], d.scenes[0]["rooms"]["laundry"]["gainDb"]), ("Beneden", -20.0))
        d.delete_scene(sid)
        self.assertEqual((d.scenes, saved[-1]), ([], []))
        d.close()

    async def test_sound_detection_threshold_and_ignored_sources(self) -> None:
        d = await self.make()
        self.assertEqual(d.levels, {"arylic": -30.0, "birds": -40.0, "alexa": -80.0, "turntable": -85.4, "radio": -85.4})
        # Monitored = not ignored and switched on in an unmuted room (Alexa is routed nowhere here).
        self.assertEqual(d.monitored_sources(), ["arylic", "birds"])
        self.assertIsNotNone(d.last_sound_at)
        s = d.state()
        self.assertEqual([(i["id"], i["levelDb"], i["present"]) for i in s["inputs"]],
                         [("arylic", -30.0, True), ("birds", -40.0, True), ("alexa", -80.0, False), ("turntable", -85.4, False), ("radio", -85.4, False)])
        # Arylic paused: only noise left. Birds is ignored, so nothing counts as sound any more.
        self.fake.v.update({"LVL 1 M I": "-61.00", "LVL 2 M I": "-62.00"})
        d.ignored_sources = {"birds"}
        d.last_sound_at = None
        await d.poll_presence()
        self.assertEqual(d.monitored_sources(), ["arylic"])
        self.assertIsNone(d.last_sound_at)
        self.assertEqual(d.room("toilet")["playing"], ["Birds"])  # the badge still shows Birds
        # A noisy channel below the threshold does not count either; raising the level does.
        self.fake.v["LVL 1 M I"] = "-46.00"
        await d.poll_presence()
        self.assertIsNone(d.last_sound_at)
        self.fake.v["LVL 1 M I"] = "-20.00"
        await d.poll_presence()
        self.assertIsNotNone(d.last_sound_at)
        # The presence bitmap is hexadecimal ("F" = inputs 1-4); an odd reply keeps the connection.
        self.fake.v["ADPRESENT"] = "F 0 0 0 0"
        await d.poll_presence()
        self.assertEqual((d.presence_bits, d.status), (0xF, "ready"))
        self.fake.v["ADPRESENT"] = "?"
        await d.poll_presence()
        self.assertEqual((d.presence_bits, d.status), (None, "ready"))
        self.fake.v["ADPRESENT"] = "5 0 0 0 0"
        await d.poll_presence()
        # A source switched on only in muted rooms does not count.
        for room in ("toilet", "kitchen-ext", "laundry"):
            await d.set_room_mute(room, True)
        self.assertEqual(d.monitored_sources(), [])
        d.close()

    async def test_living_room_on_second_unit_mono_and_stereo(self) -> None:
        d = await self.make()
        n = len(self.fake.received)
        await d.set_room_gain("living-room", -30)
        await d.set_room_mute("living-room", True)
        await d.set_room_source("living-room", "arylic", True)  # stereo source into the mono amplifier: L and R
        await d.set_room_source("living-room", "birds", True)
        await d.set_room_source("living-room", "turntable", True)
        await d.set_room_source("toilet", "turntable", True)  # via expansion V on the main unit
        await d.set_input_gain("turntable", 6)  # L11 and L12 together
        with self.assertRaisesRegex(ClearOneError, "no automatic gain"):
            await d.set_input_agc("turntable", True)
        writes = [l for l in self.fake.received[n:] if re.search(r" (-?[0-9.]+ A|[0-9])$", l) and "LABEL" not in l
                  and not re.fullmatch(r"#D[01] (GAIN [0-9]+ [OML]|MUTE [0-9]+ O|MTRX \S+ \S+ [0-9]+ O)", l)]
        self.assertEqual(writes, ["#D1 GAIN 13 O -30.0 A", "#D1 MUTE 13 O 1", "#D1 MTRX P E 13 O 1", "#D1 MTRX Q E 13 O 1",
                                  "#D1 MTRX R E 13 O 1", "#D1 MTRX 11 L 13 O 1", "#D1 MTRX 12 L 13 O 1",
                                  "#D0 MTRX V E 1 O 1", "#D1 GAIN 11 L 6.0 A", "#D1 GAIN 12 L 6.0 A"])
        living = d.room("living-room")
        self.assertEqual((living["gainDb"], living["muted"], [m["id"] for m in living["mix"] if m["on"]]),
                         (-30.0, True, ["arylic", "birds", "turntable"]))
        self.assertTrue(next(m["on"] for m in d.room("toilet")["mix"] if m["id"] == "turntable"))
        # Switching off writes only the crosspoints that are on.
        n = len(self.fake.received)
        await d.set_room_source("living-room", "arylic", False)
        self.assertEqual([l for l in self.fake.received[n:] if l.endswith(" O 0") and "MTRX" in l],
                         ["#D1 MTRX P E 13 O 0", "#D1 MTRX Q E 13 O 0"])
        # Stereo amplifier on outputs 1 (L) and 2 (R).
        self.assertTrue(d.set_stereo_rooms(["living-room"]))
        await d.refresh()
        living = d.room("living-room")
        self.assertEqual((living["outputs"], living["stereo"], living["gainDb"], [m["on"] for m in living["mix"]]),
                         ([1, 2], True, -20.0, [False] * 5))
        n = len(self.fake.received)
        await d.set_room_source("living-room", "arylic", True)
        await d.set_room_source("living-room", "alexa", True)  # mono source into both sides
        await d.set_room_source("living-room", "turntable", True)
        await d.set_room_gain("living-room", -25)
        writes = [l for l in self.fake.received[n:] if re.search(r" (-?[0-9.]+ A|[0-9])$", l) and "LABEL" not in l
                  and not re.fullmatch(r"#D[01] (GAIN [0-9]+ [OML]|MUTE [0-9]+ O|MTRX \S+ \S+ [0-9]+ O)", l)]
        self.assertEqual(writes, ["#D1 MTRX P E 1 O 1", "#D1 MTRX Q E 2 O 1", "#D1 MTRX T E 1 O 1", "#D1 MTRX T E 2 O 1",
                                  "#D1 MTRX 11 L 1 O 1", "#D1 MTRX 12 L 2 O 1", "#D1 GAIN 1 O -25.0 A", "#D1 GAIN 2 O -25.0 A"])
        self.assertEqual(self.fake.v1["MTRX 11 L 13 O"], "1")  # the mono route is left as it was
        # Radio has its own inputs (L9 + L10) and expansion channel (U).
        n = len(self.fake.received)
        await d.set_room_source("living-room", "radio", True)
        await d.set_room_source("toilet", "radio", True)
        await d.set_input_gain("radio", 3)
        for cmd in ("#D1 MTRX 9 L 1 O 1", "#D1 MTRX 10 L 2 O 1", "#D0 MTRX U E 1 O 1", "#D1 GAIN 9 L 3.0 A", "#D1 GAIN 10 L 3.0 A"):
            self.assertIn(cmd, self.fake.received[n:])
        self.assertEqual(self.fake.v1["GAIN 11 L"], "6.00 A")  # the turntable is untouched
        d.close()

    async def test_live_volume_newest_wins_and_refresh_gives_way(self) -> None:
        d = await self.make()
        runner = asyncio.create_task(d.run())  # as in Home Assistant; reconnects once at the start
        await asyncio.sleep(0.3)
        self.assertEqual(d.status, "ready")
        try:
            n = len(self.fake.received)
            # A refresh is running when the knob is turned quickly: 40 steps at once.
            refresh = asyncio.create_task(d.refresh())
            await asyncio.sleep(0)
            await asyncio.gather(*(d.set_room_gain_live("living-room", -50 + i / 2) for i in range(40)))
            await refresh
            sent = self.fake.received[n:]
            writes = [c for c in sent if re.fullmatch(r"#D1 GAIN 13 O \S+ A", c)]
            self.assertLessEqual(len(writes), 3)
            self.assertEqual(writes[-1], "#D1 GAIN 13 O -30.5 A")
            self.assertEqual(self.fake.v1["GAIN 13 O"], "-30.50 A")
            self.assertEqual(d.room("living-room")["gainDb"], -30.5)  # known before any refresh
            self.assertLess(len(sent), 20)  # the refresh stopped early; no refresh per step
            # One full refresh follows when the knob rests; it shows changes made elsewhere too.
            self.fake.v["GAIN 1 O"] = "-41.00 A"
            await asyncio.sleep(1.4)
            self.assertEqual((d.room("toilet")["gainDb"], d.room("living-room")["gainDb"]), (-41.0, -30.5))
            self.assertEqual(d.status, "ready")
            with self.assertRaisesRegex(ClearOneError, "Volume must be"):
                await d.set_room_gain_live("living-room", -14.5)  # above the cap: refused, nothing sent
            self.assertEqual(self.fake.v1["GAIN 13 O"], "-30.50 A")
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def test_live_volume_reports_unconfirmed_write(self) -> None:
        d = await self.make(apply_writes=False)
        with self.assertRaisesRegex(ClearOneError, "did not confirm"):
            await d.set_room_gain_live("living-room", -30)
        self.assertEqual(d.room("living-room")["gainDb"], -20.0)

    async def test_select_source_switches_the_others_off(self) -> None:
        d = await self.make()
        await d.set_room_source("living-room", "arylic", True)
        await d.set_room_source("living-room", "birds", True)
        n = len(self.fake.received)
        await d.select_room_source("living-room", "radio")
        writes = [c for c in self.fake.received[n:] if re.fullmatch(r"#D1 MTRX \S+ \S+ 13 O [0-9]", c)]
        self.assertEqual(writes, ["#D1 MTRX P E 13 O 0", "#D1 MTRX Q E 13 O 0", "#D1 MTRX R E 13 O 0",
                                  "#D1 MTRX 9 L 13 O 1", "#D1 MTRX 10 L 13 O 1"])
        on = lambda: [m["id"] for m in d.room("living-room")["mix"] if m["on"]]  # noqa: E731
        self.assertEqual(on(), ["radio"])
        await d.refresh()
        self.assertEqual(on(), ["radio"])  # the device agrees
        self.assertEqual(self.fake.v["MTRX A P 1 O"], "1")  # other rooms untouched
        with self.assertRaisesRegex(ClearOneError, "Unknown source"):
            await d.select_room_source("living-room", "tape")

    async def test_second_unit_switched_off(self) -> None:
        self.fake = FakeClearOne()
        self.fake.online1 = False
        port = await self.fake.start()
        d = MultiroomDevice("127.0.0.1", port, "u", "p", timeout=0.3)
        self.devices = [d]
        await d.connect()
        s = d.state()
        self.assertEqual(s["status"], "ready")  # the main unit works as usual
        self.assertEqual([(u["id"], u["online"]) for u in s["units"]], [("main", True), ("living", False)])
        living = s["rooms"][6]
        self.assertEqual((living["online"], living["gainDb"], living["playing"]), (False, None, []))
        self.assertNotIn("turntable", d.levels)
        self.assertEqual(next(i for i in s["inputs"] if i["id"] == "turntable")["present"], None)
        n = len(self.fake.received)
        with self.assertRaisesRegex(ClearOneError, "Living room unit is switched off"):
            await d.set_room_gain("living-room", -30)
        self.assertFalse([l for l in self.fake.received[n:] if l.startswith("#D1")])  # nothing sent to it
        await d.set_room_mute("toilet", True)  # main rooms still work
        # Not asked again at every refresh while off (only every 30 s, or after power-on).
        n = len(self.fake.received)
        await d.refresh()
        self.assertNotIn("#D1 VER", self.fake.received[n:])
        # Switched on: asked again at once.
        self.fake.online1 = True
        d.unit_powered("living", True)
        await d.refresh()
        self.assertTrue(d.room("living-room")["online"])
        self.assertEqual(d.room("living-room")["gainDb"], -20.0)
        # Switched off while connected: its relay going off marks it offline without waiting for timeouts.
        self.fake.online1 = False
        d.unit_powered("living", False)
        self.assertFalse(d.room("living-room")["online"])
        self.assertNotIn("living-room", d.room_state)
        # Or noticed by the 3 s poll when it stops answering, without dropping the connection.
        self.fake.online1 = True
        d.unit_powered("living", True)
        await d.refresh()
        self.fake.online1 = False
        await d.poll_presence()
        self.assertEqual((d.status, d.unit_online["living"]), ("ready", False))
        d.close()

    async def test_pause_resume_and_reconnect(self) -> None:
        self.fake = FakeClearOne()
        port = await self.fake.start()
        d = MultiroomDevice("127.0.0.1", port, "u", "p", timeout=0.5)
        task = asyncio.create_task(d.run())

        async def until(cond) -> None:
            for _ in range(100):
                await asyncio.sleep(0.02)
                if cond():
                    return
            self.fail(f"condition not reached (status={d.status}, logins={logins()}, error={d.error})")

        logins = lambda: self.fake.received.count("p")  # noqa: E731 - one password line per login
        try:
            await self._pause_resume_steps(d, until, logins)
        finally:
            await self._stop(task)

    async def _pause_resume_steps(self, d, until, logins) -> None:
        await until(lambda: d.status == "ready")
        self.assertEqual(logins(), 1)
        d.pause()
        await until(lambda: d.status == "paused")
        self.assertIsNone(d.client)
        n = len(self.fake.received)
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.fake.received), n)  # nothing sent while paused
        with self.assertRaisesRegex(ClearOneError, "not ready"):
            await d.set_room_mute("toilet", True)
        d.reconnect()  # ignored while paused
        await asyncio.sleep(0.1)
        self.assertEqual(d.status, "paused")
        d.resume()
        await until(lambda: d.status == "ready")
        self.assertEqual(logins(), 2)
        d.reconnect()
        await until(lambda: d.status == "ready" and logins() == 3)

    @staticmethod
    async def _stop(task) -> None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def test_run_loop_recovers_after_device_restart(self) -> None:
        self.fake = FakeClearOne()
        port = await self.fake.start()
        d = MultiroomDevice("127.0.0.1", port, "u", "p", timeout=0.5)
        task = asyncio.create_task(d.run())
        for _ in range(50):
            await asyncio.sleep(0.05)
            if d.status == "ready":
                break
        self.assertEqual(d.status, "ready")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task


if __name__ == "__main__":
    unittest.main()
