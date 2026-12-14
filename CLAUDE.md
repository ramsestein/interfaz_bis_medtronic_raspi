# interfaz_bis_medtronic_raspi

Deployable BIS bridge for a Raspberry Pi 3B (Python 3, stdlib + pyserial only),
installed with `git clone` + `./install.sh`. Port 1 reads the BIS binary stream
(Medtronic's new model, with EEG); port 2 emulates the BIS ASCII output towards
Masimo; port 3 forwards the binary to VitalRecorder on a research PC. The
protocol work (captures, decoders, notes) lives in github.com/ramsestein/gwi_ma.


This is also the repository the user shares with the VitalDB team (Dec 2026),
so it holds the Método Clínic documentation, in English: README.md is the entry
point, `docs/` has the method (`method.md`), one page per layer
(`layer1_bis.md`: this software and how to install, set up and run it;
`layer2_ventilator.md`: Maquet/Getinge Servo, listen-only Y cable, device
`Servo-i`/`Servo-u`; `layer3_monitor.md`: Dräger Infinity C700, listen-only
splitter, device `Infinity`, bench only; the user does not want the splitter's
model or wiring documented), `cables.md`, `research_pc.md` and
`operating_room.md`. VitalRecorder records the BIS Binary as device `VISTA`.
Device data comes from VitalDB's Hardware Connection Guide, linked from each
page. The BIS protocol notes and the reverse-engineering tools stay in gwi_ma
and are linked from here.

- `bisbridge/protocol.py` frames, checksum, acks, processed values, START_REQUEST
- `bisbridge/ascii_out.py` the ASCII line (rebuilds real lines byte for byte)
- `bisbridge/ports.py` opening ports, finding adapters (serial number, else USB
  socket), Port that reopens
- `bisbridge/bridge.py` the bridge (ports 2 and 3 in their own threads)
- `bisbridge/cable_tests.py` the per-cable tests run by `setup` and `test`
- `bisbridge/cli.py` `./bridge setup | test | start | show | request`
- `install.sh` venv, dialout, tmux; `--service` installs the systemd unit
  `bis-bridge`

Rules:
- Public repository: never commit captures, `.vital` files, patient data, IP
  addresses, usernames of the Pi or hospital names. The only exception is the
  method's name, "Método Clínic", which the user chose to publish. `bridge.json` and
  `recordings/` are gitignored.
- User-facing text (CLI messages, README) in English, with the Spanish command
  and option names kept as aliases for installed Pis (`./puente`, `configurar`,
  `--solo-escuchar`..., the `bis-puente` service, `puente.json`, which is read
  while there is no `bridge.json`). Code and comments in English.
- Active probing of the BIS only on the bench. The only bytes ever sent to the BIS
  are VitalRecorder's start request, while it is silent (`--listen-only`: none).
- Tests: `python -m unittest` (or pytest), unittest style, with ptys or fakes
  instead of real ports.
- Cloud sessions cannot reach the Pi: write code here, push to `main`, the user
  pulls on the Pi and pastes the output back. Commit straight to `main`.
