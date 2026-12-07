# interfaz_bis_medtronic_raspi

Deployable BIS bridge for a Raspberry Pi 3B (Python 3, stdlib + pyserial only),
installed with `git clone` + `./install.sh`. Port 1 reads the BIS binary stream
(Medtronic's new model, with EEG); port 2 emulates the BIS ASCII output towards
Masimo; port 3 forwards the binary to VitalRecorder on a research PC. The
protocol work (captures, decoders, notes) lives in github.com/ramsestein/gwi_ma.

- `bisbridge/protocol.py` frames, checksum, acks, processed values, START_REQUEST
- `bisbridge/ascii_out.py` the ASCII line (rebuilds real lines byte for byte)
- `bisbridge/ports.py` opening ports, finding adapters (serial number, else USB
  socket), Port that reopens
- `bisbridge/bridge.py` the bridge (ports 2 and 3 in their own threads)
- `bisbridge/cable_tests.py` the per-cable tests run by `configurar` and `probar`
- `bisbridge/cli.py` `./puente configurar | probar | arrancar | ver | peticion`
- `install.sh` venv, dialout, tmux; `--servicio` installs the systemd unit

Rules:
- Public repository: never commit captures, `.vital` files, patient data, IP
  addresses, usernames of the Pi or hospital names. `puente.json` and
  `grabaciones/` are gitignored.
- User-facing text (CLI messages, README) in Spanish; code and comments in English.
- Active probing of the BIS only on the bench. The only bytes ever sent to the BIS
  are VitalRecorder's start request, while it is silent (`--solo-escuchar`: none).
- Tests: `python -m unittest` (or pytest), unittest style, with ptys or fakes
  instead of real ports.
- Cloud sessions cannot reach the Pi: write code here, push to `main`, the user
  pulls on the Pi and pastes the output back. Commit straight to `main`.
