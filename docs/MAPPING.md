# Unit, room, source and channel mapping

Confirmed by the user on 2026-10-16 unless noted. The machine-readable version is `UNITS`, `ROOMS` and `SOURCES` in `custom_components/clearone_multiroom/const.py`.

## Units

Two CONVERGE Pro 880T units linked with the RJ45 expansion (E-bus) cable (second unit added 2026-12-10). Both are reached through the one Telnet session to the main unit, addressed by device ID.

| Unit | Host | Type / ID | Firmware | Power | Evidence |
|---|---|---|---|---|---|
| Main unit | 192.168.1.241:23 (since 2026-11; was 192.168.1.175) | D / 0 | 4.4.0.31 | KinCony relay (`power_entity`), also the amplifier | `VER`/`DID`, 2026-11-02 |
| Living room unit | via the main unit's session (`#D1`) | D / 1 | 4.4.0.31 | its own relay (`power2_entity`) | `VER`/`DID` through the main unit, 2026-12-10 |

## Rooms

Based on the ClearOne output labels (Converge Console screenshot, confirmed by the user on 2026-11-02).

| Room | Output | Device label | Mono/stereo | App range | Cap | Since |
|---|---|---|---|---|---|---|
| Toilet | O1 | WC | Mono | -60 dB to cap | -25 dB | 2026-10-16 |
| Kitchen extension | O2 | 2de Kelder | Mono | -60 dB to cap | -15 dB | 2026-10-16 |
| Laundry room | O3 | Waskot | Mono | -60 dB to cap | -20 dB | 2026-10-16 |
| Kitchen | O4 | Kitchen | Mono | -60 dB to cap | -15 dB (proposed) | 2026-11-02 |
| Dining room | O5 | Dining Room | Mono | -60 dB to cap | -15 dB (proposed) | 2026-11-02 |
| Terrace | O6 | Terras | Mono | -60 dB to cap | -15 dB (proposed) | 2026-11-02 |
| Living room | second unit O13 (built-in amplifier); later O1 (L) + O2 (R) to a stereo amplifier | Speaker | Mono now; stereo selectable in Settings → Rooms | -60 dB to cap | -15 dB (proposed) | 2026-12-10 |

The Living room speakers are physically in the kitchen until the living room is finished (user, 2026-12-10). The main unit's Kitchen room (O4) stays.

Read-only state on 2026-11-02: O4 Kitchen -47.5 dB, O5 Dining Room -38.5 dB, **O6 Terras 0 dB (above the proposed cap; not changed by the app)**; none of them had Arylic, Birds or Alexa routed. O5 has a route from M5 ("Input 5") and O6 from M6 ("Input 6"); both are left alone. O7–O12 are not used as rooms (O7 carries M7). O13 is the integrated amplifier ("Speaker"), not inspected.

## Sources

Every room may play every source; sources mix (independent on/off per room).

| Source | Main unit rooms (O1–O6) | Living room (second unit) | Input channels (gain, AGC) | Notes |
|---|---|---|---|---|
| Arylic | Processing A (1) | Expansion P (L) + Q (R) (1) | main M1 + M2, written together | Arylic L/R summed in processing A for the main rooms (Console screenshot: block A labelled "Arylic"); sent as L/R over the bus, so it is stereo in a stereo Living room. Its own volume stays at 100 % (user decision). |
| Birds | M3 (3, mic non-gated) | Expansion R (1) | main M3 | |
| Alexa | M4 (3) | Expansion T (1) | main M4 | |
| Turntable | Expansion V (1) | second unit L11 (L) + L12 (R) (1) | second unit L11 + L12, written together; no AGC | Kenwood KD-1033 through a phono (RIAA) preamp, 3.5 mm jack cable (user, 2026-12-12; planned on L9 + L10 before that). |
| Radio | Expansion U (1) | second unit L9 (L) + L10 (R) (1) | second unit L9 + L10, written together; no AGC | Radio on the RCA cable (user, 2026-12-12). |

A stereo source into a mono room switches both legs on (summed); a mono source into a stereo room goes to both sides.

## Expansion bus

Set up once on 2026-12-10 (user-approved, docs/HARDWARE.md): main unit M1 → P, M2 → Q, M3 → R, M4 → T; second unit L9 + L10 → U (Radio). Added 2026-12-12: second unit L11 + L12 → V (Turntable). The second unit's former fixed route expansion O → O13 (Arylic + Alexa mix) was switched off. Expansion O and S (main unit O9–O12) are not used by the app and are left alone.

## Preserved, never changed by the app

Crosspoint levels (all 0 dB for these routes), routes to O7–O12, other inputs routed to O5/O6 (M5, M6), processing blocks B–H, faders, expansion routes other than the ones above, telco routes, filters, compressors, delays, presets and macros. On the second unit: its M1 + M2 → processing A ("Up2Stream Pro") → O1–O6 routes (these will play on the stereo amplifier once it is on O1/O2; switch them off in Console if nothing is connected to M1/M2), and everything except the Living room's outputs, its source crosspoints and L9–L12 gain.
