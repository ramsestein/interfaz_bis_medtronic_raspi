# Layer 1: BIS, with a Raspberry Pi as protocol converter

**Status: tested.** Masimo takes the Pi's ASCII and VitalRecorder records the
EEG through the Pi.

## Why a converter

The BIS (Medtronic's new model; on BIS VISTA the same options apply) has one
serial port and one serial protocol at a time. VitalDB's
[BIS VISTA guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md)
lists them:

| Serial protocol | Who reads it | What it carries |
| :--- | :--- | :--- |
| ASCII | Masimo; VitalRecorder as device `VISTA` | BIS, SQI, EMG, SR, SEF… No EEG. On our model: 9600 8N1, one line every 5 s |
| Legacy Binary | VitalRecorder as device `BIS (binary)` | The same values every second, and 2 EEG channels at 128 Hz. 57600 8N1 |
| VISTA Binary | Not used by VitalRecorder | — |

Our model's menu offers only two protocols, **ASCII** and **Binary**. Its
Binary is the one VitalRecorder reads with the EEG, that is, the guide's Legacy
Binary. We record it with VitalRecorder device **`VISTA`**, not `BIS (binary)`,
and VitalRecorder records the EEG (tracks `VISTA/EEG1_WAV` and
`VISTA/EEG2_WAV`). We have not tried `BIS (binary)` with this model.

A Y cable does not help: Masimo needs ASCII and research needs the EEG, which
only the binary carries. So the BIS is set to Binary and a Raspberry Pi
translates: it reads the binary and gives each side its own.

| Pi port | Role | To | What it does |
| :--- | :--- | :--- | :--- |
| 1 | `bis` | The BIS | Reads the binary (EEG and values) at 57600 8N1. If the BIS is silent, sends it the start request, as VitalRecorder does. Sends nothing else |
| 2 | `masimo` | Masimo | One ASCII line every 5 s at 9600 8N1, in the format of the BIS in ASCII mode, built from the latest values. Nothing while the BIS is silent, like a disconnected monitor |
| 3 | `pc` | Research PC | Forwards the binary as it arrives: VitalRecorder sees a BIS (device `VISTA`) and records the EEG as usual. If VitalRecorder sends its start request, the Pi acknowledges it as the BIS would; it never reaches the BIS |

The Pi is the BIS's only host. Masimo does not depend on the research PC: if the
PC goes off, port 2 carries on. All three ports open with DTR and RTS off, like
the real BIS, which drives no handshake line.

## Setup

```
BIS ── USB-RS232 adapter ── Pi, port 1

Pi, port 2 ── adapter ══ F-F null-modem ══ Masimo's cable ── Masimo concentrator

Pi, port 3 ── adapter ══ F-F null-modem ══ USB-RS232 adapter ── research PC
```

### Parts

| Part | Notes |
| :--- | :--- |
| Raspberry Pi 3B (or later) with Raspberry Pi OS, SD card and official power supply | With 3 or 4 USB adapters a weak supply causes brown-outs (`vcgencmd get_throttled` must print `0x0`) |
| 3 USB-RS232 adapters for the Pi | FTDI preferred: they have a serial number, so the Pi recognises them in any socket. Adapters without one (many Prolific or CH340) are recognised by their USB socket, so **each must always go in the same socket**. Galvanically isolated when there is a patient |
| 1 USB-RS232 adapter on the research PC | The BIS's adapter on the PC's hub |
| 2 female-female null-modems | Pi ⇄ Masimo and Pi ⇄ PC. A female-male one plus a female-female gender changer also works |
| Masimo's cable that went to the BIS | Unchanged |

**Why null-modems.** A USB-RS232 adapter (male, like a PC's port) plugs straight
into the BIS and works: the BIS port is female and transmits on pin 2, where the
adapter receives. VitalDB's guide agrees: direct cable only, as a crossover
cable can drive the monitor into an "Unrecoverable Monitor Exception". When the
Pi takes the BIS's place, its adapter transmits on pin 3, so between the Pi and
Masimo, or the Pi and the PC, pins 2 and 3 must be crossed (and pin 5 joined).
Details in [cables.md](cables.md).

### The BIS

Serial protocol set to **Binary** (our model's menu offers only ASCII and
Binary). On BIS VISTA the option is called Legacy Binary, and VitalDB's guide
gives the menu path: MENU → Next → Next → Maintenance → Serial Protocol → Legacy
Binary → Save Setting, then power-cycle the monitor. After power-on or a change
of protocol, the BIS stays silent until a host sends the start request; the Pi
sends it.

### The research PC

VitalRecorder reads the BIS as device `VISTA` on the COM port of the adapter
connected to the Pi, as if it were the monitor ([research_pc.md](research_pc.md)).

## Install (once)

The software is in this repository. It needs only Python 3 and `pyserial`, and
also runs on Windows. Over SSH on the Pi:

```bash
git clone https://github.com/ramsestein/interfaz_bis_medtronic_raspi.git
```

```bash
cd interfaz_bis_medtronic_raspi && ./install.sh
```

`install.sh` creates `venv/` with `pyserial`, installs `tmux` if missing and adds
the user to the `dialout` group (to open serial ports). If it adds the user, log
out of SSH and back in.

## Set up: one cable at a time

```bash
./bridge setup
```

It asks for the three ports in order. For each one:

1. Connect its cable to what it says and plug its adapter into the Pi.
2. Press Enter: the adapter that has just appeared is assigned to that port.
   You can also type the number of one already plugged in, `s` to skip that
   port or `q` to quit. The assignment is saved in `bridge.json` after each port.
3. Its cable is tested:

| Port | What to connect | The test | Good if |
| :--- | :--- | :--- | :--- |
| `bis` | The BIS, on, with its serial protocol in Binary | Listens 3 s at 57600. If the BIS is silent and a start request is saved, sends it and listens again. If nothing, listens at 9600 in case it is in ASCII | BIS frames arrive; it shows BIS, SQI and EMG |
| `masimo` | Masimo, with the null-modem and its cable. Without Masimo: an adapter on a PC, also with a null-modem, and a terminal at 9600 8N1 (PuTTY), or a loopback plug on the adapter (pins 2 and 3 joined) | Sends 3 ASCII lines, one every 5 s, with the BIS's values (or 0.0 if the BIS gives none) | You confirm they reach the other end. With a loopback plug the echo comes back and it does not ask |
| `pc` | The null-modem to the PC's adapter, with VitalRecorder open | 1) Waits up to 60 s for VitalRecorder's start request: in VitalRecorder, add the BIS on that adapter's COM port (if it was already there, remove it and add it again). 2) Forwards the BIS to the PC for 15 s | The request arrives (PC to Pi) and you confirm VitalRecorder shows the EEG (Pi to PC) |

Each test ends in **OK**, **FAIL** (with what to check) or **UNCONFIRMED**.
If it does not go well, it offers to repeat it. At the end it shows the summary
and offers to start the bridge.

To reassign a single port (for example, after changing an adapter):
`./bridge setup masimo`. An adapter that is already another port is listed
apart; if you choose it, it asks before moving it, and the other port is left
unassigned.

### The start request

After power-on or a change of mode, the BIS sends nothing until a program sends
it the start request (VitalRecorder does when it connects). The bridge does the
same, but it needs that request. **The `pc` cable test learns it from
VitalRecorder** and saves it in `bridge.json`; then, if the BIS test did not go
well, it repeats it by itself. It can also be given by hand:

```bash
./bridge request "ba ab 00 00 0d 00 ..."
```

or with the `_H2D.bin` file of a capture of VitalRecorder starting the BIS.
`./bridge request` shows the saved one.

## Start

Inside `tmux`, so it keeps running after the SSH session closes:

```bash
tmux new -A -s bridge ./bridge start
```

Ctrl+B then D leaves it running; the same command goes back in. From the PC, in
one step (`-t` because `tmux` needs a terminal):

```bash
ssh -t USER@PI_ADDRESS 'cd interfaz_bis_medtronic_raspi && tmux new -A -s bridge ./bridge start'
```

Every 5 s it prints a status line:

```
10:15:02  BIS 45.2  SQI 98.0  EMG 30.1  SEF 15.3 | in 862 B/s, EEG 8.0/s, values 1.0/s, bad checksums 0 | port 2 open: 12 lines, 0 without data | port 3 open: 540 sent, 0 not sent
```

- Normal: about 862 B/s in, EEG 8/s, values 1/s and `bad checksums 0`; the
  lines sent on port 2 and the frames sent on port 3 keep growing.
- Instead of the values it may say `nothing from the BIS yet`, `nothing from
  the BIS for N s` or `EEG only, no values yet`.
- `BIS -` with `SQI 0.0` is what the monitor sends when it is not computing the
  BIS (poor sensor signal). The Pi passes it on: Masimo shows dashes, as with the
  BIS connected directly.
- If an adapter is unplugged, the Pi looks for it every 2 s and reopens it when
  it comes back, even with another `/dev/ttyUSBn`. Ports 2 and 3 never stop the
  reading of the BIS.
- With `--record` it saves the BIS frames in `recordings/`.

### Start at boot

Once set up:

```bash
./install.sh --service
```

It installs the `bis-bridge` service, which starts the bridge with the saved
configuration every time the Pi boots and restarts it if it stops.

| To | Command |
| :--- | :--- |
| See what it does | `journalctl -u bis-bridge -f` |
| Stop it (before `setup` or `test`, which need the ports) | `sudo systemctl stop bis-bridge` |
| Start it | `sudo systemctl start bis-bridge` |
| Remove it | `./install.sh --remove-service` |

## Other commands

| Command | What it does |
| :--- | :--- |
| `./bridge show` | Which adapter is each port, where it is now, the last test of each cable and whether a start request is saved |
| `./bridge test` | Repeats the tests of every cable (or `./bridge test pc`, just one) |
| `./bridge test bis --port /dev/ttyUSB0` | Tests a given port, without touching the configuration |
| `--listen-only` | In `setup`, `test` and `start`: send nothing to the BIS, not even the start request |

Pis installed with the earlier Spanish interface keep working: `./puente`,
`configurar`, `probar`, `arrancar`, `ver`, `peticion` and the Spanish options
are aliases, and an existing `puente.json` is still read. Running
`./install.sh --service` again replaces the old `bis-puente` service with
`bis-bridge`.

## Update

```bash
git pull
```

The configuration is kept. With the service installed, then:
`sudo systemctl restart bis-bridge`.

## Windows

With Python 3 installed: `py -m pip install pyserial`, and from the repository
folder `bridge setup`, `bridge start`... (`bridge.bat`). Ports are `COM3`,
`COM4`...

## Compare with the real BIS

Two tools in [gwi_ma](https://github.com/ramsestein/gwi_ma), the toolkit we
used to reverse engineer the protocols, compare a capture of the BIS connected
directly to the PC with one of the Pi's port. Captures are taken with Wireshark
+ USBPcap (or gwi_ma's `serial_tap`), with the same PC adapter both times.

**Port 2 against the BIS in ASCII:**

```bash
py -m src.protocols.bis_ascii_compare dumps\bis_real.pcapng dumps\pi_port2.pcapng
```

Line length and ending, extra bytes, period, the line's clock, header and
handshake lines.

**Port 3 against the BIS in Binary** (with VitalRecorder opening the port):

```bash
py -m src.protocols.bis_binary_compare dumps\bis_binary.pcapng dumps\pi_port3.pcapng
```

Frame kinds, sizes and rates, sequence gaps, checksums, extra bytes, EEG
regularity, unacknowledged requests and handshake lines. If the BIS capture
starts with the BIS silent, it also prints VitalRecorder's start request in hex.

Results so far:

| Comparison | Result |
| :--- | :--- |
| Port 2 against the real ASCII | Same form: 329 bytes, ending `0d 0a 00`, one line every 5 s, same fields and header. The real BIS drives no handshake line, so the Pi's ports keep DTR and RTS off |
| Port 3 against the real binary | No differences: same frame kinds and sizes, 8 EEG and 1 values frame per second, same regularity, no lost frames or bad checksums |
| Masimo on port 2 | Takes it with the current version. It did not at the first try; the current version turns DTR and RTS off on ports 2 and 3 |

Step-by-step capture procedure:
[gwi_ma's bridge prototype notes](https://github.com/ramsestein/gwi_ma/blob/main/docs/development/bridge_prototype.md).

## Troubleshooting

| Message or symptom | Check |
| :--- | :--- |
| `... is open in another program` | The service is running (`sudo systemctl stop bis-bridge`), or on Windows VitalRecorder or another window has the port |
| `no permission to open ...` | The user is not in `dialout`: `./install.sh` and log in again over SSH |
| `the BIS is sending ASCII (9600)` | Set the BIS serial protocol to Binary (Legacy Binary on BIS VISTA) |
| Nothing from the BIS | Power, protocol and cable. If no start request is saved yet, `./bridge test pc` learns it from VitalRecorder |
| Masimo gets nothing | The female-female null-modem between the adapter and Masimo's cable. A loopback plug (pins 2 and 3 joined) tests the adapter alone |
| `port 2 (Masimo): bytes arriving` | Masimo is sending something. It is counted and shown, never forwarded to the BIS |
| VitalRecorder does not show the BIS | The null-modem between the two adapters, and the PC adapter's COM port in VitalRecorder, device `VISTA` |
| The SSH session drops | With `tmux` or the service the bridge keeps running. If the Pi rebooted (`uptime`), check the power supply (`vcgencmd get_throttled`) |

## Known limitations

- **Impedance is 0 in the ASCII.** The real BIS prints 3 to 8. In the binary it
  is probably in the header of the values message (bytes 24 and 28), not yet
  confirmed.
- **Unconfirmed fields.** SR, BISBIT and artifact flags are taken from the
  binary by position, not yet confirmed against the monitor. The ASCII line's
  header is fixed, with our monitor's values.
- **The ASCII line's time is the Pi's.** The Pi 3B has no real-time clock:
  without a network it does not know the exact time. The real BIS keeps its own
  clock too (ours was 10 minutes fast).
- **The start request** is learnt from VitalRecorder in the `pc` cable test; it
  is not yet built into the code.

## Protocols

The code that reads and writes them is `bisbridge/protocol.py` (binary frames,
checksum, acknowledgements, values) and `bisbridge/ascii_out.py` (the ASCII
line, which rebuilds real lines byte for byte). How they were reverse
engineered, from VitalRecorder's traffic and checked against `.vital` files, is
in gwi_ma:

- [bis_ascii.md](https://github.com/ramsestein/gwi_ma/blob/main/docs/protocols/bis_ascii.md):
  the ASCII line, field by field.
- [bis_binary.md](https://github.com/ramsestein/gwi_ma/blob/main/docs/protocols/bis_binary.md):
  the binary frames, the start request, the EEG and the values.
