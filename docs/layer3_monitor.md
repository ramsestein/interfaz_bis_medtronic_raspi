# Layer 3: Dräger Infinity C700 monitor, with a listen-only splitter

**Status: bench.** On the bench, VitalRecorder records the monitor through the
branch that only listens. Not yet tested in the operating room.

## Why a listen-only splitter

The monitor does not send its data on its own: Masimo asks for it. Only one
host may talk to the monitor at a time. If VitalRecorder asked for data on the
same line, it would break Masimo's session.

So the monitor ⇄ Masimo link stays as it is and an RS-232 splitter copies it.
The PC branch **has no transmit line**: the PC receives what the monitor answers
Masimo, but cannot send anything. Masimo stays the monitor's only host, and
nothing the PC does can reach the monitor.

## The monitor's serial port

From VitalDB's
[Infinity C500 / C700 guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fpatient_monitors%2Fdrager_infinity_c500.md)
(Infinity Acute Care System):

| | |
| :--- | :--- |
| Port | Export port (RJ-10) on the P2500 |
| Cable | Dräger export protocol cable MS22948, or a custom RJ-10 to DB-9F cable. No null-modem |
| Pinout (RJ-10 → DB-9F, PC end) | 3 → 2, 2 → 3, 4 → 5 |
| Monitor settings | None needed for numeric data |
| VitalRecorder device | `Infinity` |
| Serial | Not stated for the C500/C700. VitalDB's [supported devices list](https://vitaldb.net/docs/?documentId=VitalRecorder%2FSupported_Devices.md) gives 19200 baud for the Infinity entry (Delta/Kappa/Gamma) |
| Waveforms | Only as analog voltages, through the Analog/Sync connection on the M540 and an ADC. Not covered by this layer |

With that pinout the monitor transmits on RJ-10 pin 3 (to the PC's pin 2) and
receives on RJ-10 pin 2 (from the PC's pin 3). A listen-only branch therefore
carries RJ-10 pin 3 → DB-9 pin 2 and pin 4 → pin 5, and leaves DB-9 pin 3
unconnected.

## Setup

```
Infinity C700 (P2500 export port) ◄──► splitter ◄──────────────► Masimo concentrator (polls)
                                            └── branch without TX ── USB-RS232 adapter ── research PC (listens only)
```

In VitalRecorder, add the monitor as `Infinity` on the COM port of the
splitter branch's adapter ([research_pc.md](research_pc.md)).

## What it implies

- **The PC only receives while Masimo asks.** If Masimo is off or disconnected
  from the monitor, VitalRecorder receives nothing from the monitor.
- **The PC receives what Masimo asks for, nothing more.** If Masimo does not ask
  for a value, VitalRecorder will not have it either.
- **Patient data.** The monitor's answers can carry data that identifies the
  patient. Captures of this branch are never uploaded to the repository or
  shared.

## Checks

On the bench (done) and then in the operating room (pending):

1. **Masimo does not notice the splitter.** Masimo shows the monitor as with the
   original cable, with VitalRecorder open, closed, and with the PC's adapter
   unplugged.
2. **VitalRecorder records** the monitor's values for the whole case.
3. **To see what reaches the PC branch**, with VitalRecorder closed:

   ```bash
   py -m src.connection.passive_probe COMx
   ```

   from a checkout of [gwi_ma](https://github.com/ramsestein/gwi_ma), the
   toolkit we used to reverse engineer the protocols, with the splitter
   adapter's COM port instead of `COMx`. Nothing can be transmitted on that
   branch, so nothing ever reaches the monitor.

## Troubleshooting

| Symptom | Check |
| :--- | :--- |
| VitalRecorder gets nothing | That Masimo is connected and reading the monitor; the adapter's COM port and device type (`Infinity`) in VitalRecorder |
| Masimo loses the monitor | Remove the splitter and go back to the original cable (fallback). Then check the splitter on the bench |

## Pending

- Test in the operating room, with Masimo connected, over whole cases.
