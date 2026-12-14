# The research PC

One Windows PC with VitalRecorder collects every device in the operating room.
Each device arrives through its own USB-RS232 adapter, all on a USB hub.

| Device | The PC's adapter connects to | VitalRecorder device |
| :--- | :--- | :--- |
| BIS | Pi port 3, through a null-modem ([layer 1](layer1_bis.md)) | `VISTA`, as if it were the monitor |
| Maquet/Getinge Servo ventilator | The Y cable's branch without TX ([layer 2](layer2_ventilator.md)) | `Servo-i` (Servo-i, Servo-s) or `Servo-u` (Servo-U) |
| Dräger Infinity C700 monitor | The splitter's branch without TX ([layer 3](layer3_monitor.md)) | `Infinity` |

The device types are those of VitalDB's
[Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md),
except the BIS: the guide gives `BIS (binary)` for its Legacy Binary, and we
record the new model's Binary with `VISTA` ([layer 1](layer1_bis.md)).

## Parts

- PC with Windows and VitalRecorder (vitaldb.net).
- Self-powered USB hub: several adapters draw more than one PC socket gives.
- One USB-RS232 adapter per device. FTDI preferred: they have a serial number,
  so Windows keeps the same COM port in any socket. With adapters that have none
  (many Prolific), the COM port depends on the socket: keep each in the same one.
  The Servo's port is opto-isolated: its adapter must be properly powered, not
  powered from the handshake lines.

## Windows

1. Plug in each adapter and note its COM port in Device Manager → Ports (COM &
   LPT). None should show a yellow warning (a Prolific with a warning is usually
   an old or counterfeit chip: replace it with an FTDI).
2. Label each adapter with its device.
3. Keep Windows from putting the adapters to sleep: Power Options → Advanced
   settings → USB settings → **USB selective suspend: Disabled**, and no system
   sleep.
4. Keep the PC's clock right (network time if possible): VitalRecorder stamps
   the data with the PC's time.

## VitalRecorder

Add each device with its type on its adapter's COM port. VitalRecorder does not
know the BIS comes through the Pi: it treats it as the monitor.

`.vital` files are kept on the PC or the study's storage. They can carry patient
data: they never go into this repository.

## Checking tools

From a checkout of [gwi_ma](https://github.com/ramsestein/gwi_ma), the toolkit we used to reverse engineer the
protocols, on the PC ([its Windows setup](https://github.com/ramsestein/gwi_ma/blob/main/docs/development/windows_setup.md)):

| To | Command |
| :--- | :--- |
| List the adapters | `py -m src.utils.serial_ports` |
| Listen on a port without sending anything (speed, format, text or binary) | `py -m src.connection.passive_probe COMx` |
| Record what arrives on a port, with timestamps | `py -m src.acquisition.serial_tap COMx --baud 9600 --prefix dumps\capture` |
| Test an adapter with a loopback plug, or two with a null-modem | `py -m src.utils.serial_loopback COMx COMy --baud 57600` |

`COMx` and `COMy` are the adapters' COM ports. A COM port can be open in only one
program at a time: for these tools, close VitalRecorder (or remove that device).
