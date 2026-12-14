# Layer 2: Maquet/Getinge Servo ventilator, with a listen-only Y cable

**Status: tested.**

Ventilators of the Maquet/Getinge Servo family: Servo-i, Servo-s and Servo-U.

## Why a listen-only Y cable

Masimo and VitalRecorder read the ventilator with the same protocol, so nothing
needs translating. But the ventilator answers commands: only one host may send
them, and that host is Masimo.

So the ventilator ⇄ Masimo link stays as it is and a Y cable copies it to the
PC. The PC branch **has no transmit line**: the PC receives what the ventilator
answers Masimo, but cannot send anything. VitalRecorder's `Servo-i` driver
records the ventilator from those answers alone (tested). It is the same
principle as the monitor's splitter ([layer 3](layer3_monitor.md)).

## The ventilator's serial port

From VitalDB's
[Servo guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fmechanical_ventilators%2Fmaquet_servo.md):

| | Servo-i / Servo-s | Servo-U |
| :--- | :--- | :--- |
| Port | The **bottom** of the two RS 232 ports at the rear of the patient unit (the top one is for service) | RS-232 port (not verified by VitalDB) |
| Serial | 9600 baud, even parity, XON/XOFF. 7 or 8 data bits and 1 or 2 stop bits, auto-detected | 19200 baud |
| Direct connection to a PC | Null-modem adapter (M/F) on the port, then a straight cable to the USB-RS232 adapter | Not verified |
| VitalRecorder device | `Servo-i` | `Servo-u` |

- The port is served by the ventilator's Computer Interface Emulator (CIE),
  which answers the commands of its host: the host asks and the ventilator
  answers. Nothing has to be enabled on the ventilator.
- The port is opto-isolated on both input and output: use a properly powered
  USB-RS232 adapter, not one that takes its power from the handshake lines.

## Setup

```
Servo (bottom RS-232 port) ◄──► Y cable ◄─────────────────────────────► Masimo concentrator (sends the commands)
                                    └── branch without TX, null-modem ── USB-RS232 adapter ── research PC (listens only)
```

- An RS-232 Y cable: one connector on the ventilator's port and two branches.
- One branch goes to Masimo, as the ventilator's cable did before, with both
  directions.
- The other branch carries only the ventilator's transmit line and ground. The
  null-modem crossing is built in (the crossing VitalDB's guide puts on a direct
  connection), so the ventilator's transmit line lands on the receive pin of the
  research PC's USB-RS232 adapter. The PC's transmit line is not connected.

In VitalRecorder, add the ventilator as `Servo-i` (Servo-i and Servo-s) or
`Servo-u` (Servo-U) on that adapter's COM port ([research_pc.md](research_pc.md)).

## What it implies

- **The PC only receives while Masimo asks.** If Masimo is off or disconnected
  from the ventilator, VitalRecorder receives nothing from the ventilator.
- **The PC receives what Masimo asks for, nothing more.** If Masimo does not ask
  for a value, VitalRecorder will not have it either.
- **Nothing the PC does reaches the ventilator**, so Masimo stays its only host.

## Checks

1. **Masimo does not notice the Y.** Masimo shows the ventilator as with the
   original cable, with VitalRecorder open, closed, and with the PC's adapter
   unplugged.
2. **VitalRecorder records** the ventilator's values for the whole case.
3. **To see what reaches the PC branch**, with VitalRecorder closed:

   ```bash
   py -m src.connection.passive_probe COMx
   ```

   from a checkout of [gwi_ma](https://github.com/ramsestein/gwi_ma), the
   toolkit we used to reverse engineer the protocols, with the Y adapter's COM
   port instead of `COMx` (`py -m src.utils.serial_ports` lists the adapters).
   It reports the speed, the format, and whether the data is text or binary.
   Nothing can be transmitted on that branch, so nothing ever reaches the
   ventilator.

## Troubleshooting

| Symptom | Check |
| :--- | :--- |
| VitalRecorder gets nothing | That Masimo is connected and reading the ventilator; the adapter's COM port and device type in VitalRecorder (`Servo-i` at 9600, `Servo-u` at 19200), and that the adapter is on the PC branch |
| Masimo loses the ventilator | Remove the Y and go back to the original cable (fallback). Then check the Y on the bench |
