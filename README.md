# Método Clínic: VitalRecorder alongside a Masimo concentrator

How to record operating-room devices with **VitalRecorder** on a research PC
while a **Masimo concentrator** keeps receiving them for clinical use, without
changing what Masimo receives and without Masimo depending on the research PC.

Each device's serial port is already taken by Masimo. The method solves it with
one technique per device:

| Layer | Device | Technique | Masimo receives | VitalRecorder receives (device type) | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Medtronic BIS | **Raspberry Pi as protocol converter**: reads the BIS's Legacy Binary and emulates its ASCII output | The usual ASCII | The binary with the EEG (`VISTA`) | Tested |
| 2 | Maquet/Getinge Servo-i, Servo-s, Servo-U ventilator | **RS-232 Y cable** whose PC branch **only listens** (no TX, null-modem built in) | As usual: Masimo sends the commands | The ventilator's answers to Masimo (`Servo-i` / `Servo-u`) | Tested |
| 3 | Dräger Infinity C700 monitor | **RS-232 splitter** whose PC branch **only listens** (no TX) | As usual: Masimo polls the monitor | The monitor's answers to Masimo (`Infinity`) | Bench |

```
 BIS (Binary) ──► Raspberry Pi ──┬── ASCII ───────────────────► Masimo concentrator
                                 └── binary with EEG ─────────► research PC

 Servo ventilator ◄──► Y cable ──┬── both ways ───────────────► Masimo concentrator (sends the commands)
                                 └── no TX, null-modem ───────► research PC (listens only)

 Dräger Infinity C700 ◄──► splitter ──┬── both ways ──────────► Masimo concentrator (polls)
                                      └── no TX ──────────────► research PC (listens only)

 Research PC: USB hub, one USB-RS232 adapter per device, and VitalRecorder.
```

Each device's port, cable and serial settings come from VitalDB's
[Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md);
the method adds how to share that port with Masimo.

## Where to start

1. [The method](docs/method.md): principles, the three techniques, how to choose
   one for a new device, validation and safety.
2. Each layer: [BIS](docs/layer1_bis.md), [Servo ventilator](docs/layer2_ventilator.md)
   and [Infinity C700 monitor](docs/layer3_monitor.md).
3. [Cables](docs/cables.md) and the [research PC](docs/research_pc.md).
4. [In the operating room](docs/operating_room.md): checks, what to do if
   something fails, and fallback.

Full index: [docs/README.md](docs/README.md).

## Findings that may help other VitalRecorder users

- **Medtronic's new BIS model** (exact name to be confirmed, possibly BIS
  Advance) has a menu with only two serial protocols, ASCII (here at 9600 8N1,
  one 329-byte line every 5 s, no EEG) and Binary (57600 8N1, 2 EEG channels at
  128 Hz). Its Binary is what VitalDB's guide calls Legacy Binary, for which the
  guide gives device `BIS (binary)`; we record it with device **`VISTA`**, and
  VitalRecorder records the EEG (tracks `VISTA/EEG1_WAV` and `VISTA/EEG2_WAV`).
  We have not tried `BIS (binary)` with this model. After power-on or a change
  of protocol it stays silent until a host sends the start request, then keeps
  streaming even after the host closes the port. The protocols, reverse
  engineered from VitalRecorder's traffic and checked against `.vital` files,
  are in [gwi_ma's docs/protocols/](https://github.com/ramsestein/gwi_ma/tree/main/docs/protocols).
- **A BIS can feed Masimo and VitalRecorder at once** through a Raspberry Pi that
  reads the binary and serves ASCII to Masimo and the binary to VitalRecorder
  ([layer 1](docs/layer1_bis.md)). Its software is this repository.
- **VitalRecorder's `Servo-i` and `Infinity` drivers record without
  transmitting**: through a branch with no TX, from the device's answers to
  Masimo's requests. Servo tested ([layer 2](docs/layer2_ventilator.md)),
  Infinity C700 on the bench ([layer 3](docs/layer3_monitor.md)).

## The Raspberry Pi software (layer 1)

This repository is also the software the Pi runs. It needs only Python 3 and
`pyserial`; the same code runs on Windows. On the Pi, over SSH:

```bash
git clone https://github.com/ramsestein/interfaz_bis_medtronic_raspi.git
```

```bash
cd interfaz_bis_medtronic_raspi && ./install.sh
```

```bash
./bridge setup
```

```bash
tmux new -A -s bridge ./bridge start
```

`setup` assigns each USB-RS232 adapter to its port (BIS, Masimo, research PC)
by plugging them in one at a time, and tests each cable. `./install.sh
--service` makes the bridge start at boot. Full guide, cable tests and
troubleshooting: [docs/layer1_bis.md](docs/layer1_bis.md).

## What is in this repository

| Path | Contents |
| :--- | :--- |
| `docs/` | The method: one document per layer, cables, the research PC and the operating room |
| `bisbridge/` | The bridge: BIS binary protocol (`protocol.py`), the ASCII line (`ascii_out.py`), ports and adapters (`ports.py`), the bridge (`bridge.py`), cable tests (`cable_tests.py`) and the command line (`cli.py`) |
| `bridge`, `bridge.bat` | The command, on the Pi and on Windows |
| `install.sh` | Installs the Pi's environment, and with `--service` the systemd service |
| `tests/` | Tests, with pseudo-terminals instead of real ports |

The captures, decoders and analysis tools that led to the BIS protocols are in
[gwi_ma](https://github.com/ramsestein/gwi_ma).

Tests:

```bash
venv/bin/python -m unittest
```

## Safety

- Everything is tested first on the bench, without a patient. A device connected
  to a patient is never sent anything its usual host does not already send: the
  only bytes the Pi ever sends to the BIS are VitalRecorder's start request,
  while the BIS is silent (`--listen-only`: none).
- Anything plugged into the serial port of a device connected to a patient is
  galvanically isolated. Clinical engineering reviews the setup as a medical
  electrical system (IEC 60601-1).
- The Pi and the cables are an in-house device (article 5.5 of the EU MDR); their
  use in research, with the ethics committee's approval.
- Every layer has a fallback: go back to the original cable.
- Follow each manufacturer's instructions; where this documentation and a
  manufacturer's manual disagree, the manual wins.

## Data

This repository is public. Captures, `.vital` files, patient data and IP
addresses are never committed. `bridge.json` (the Pi's configuration) and
`recordings/` are in `.gitignore`.
