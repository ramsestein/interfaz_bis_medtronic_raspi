#!/usr/bin/env bash
# Installs the BIS bridge on the Raspberry Pi (or another Linux):
#   - Python with pyserial in ./venv (and python3-venv and tmux if missing);
#   - the user in the dialout group, to be able to open the serial ports.
# With --service, also the bis-bridge service, which starts the bridge when the
# Pi boots, with the saved configuration (run ./bridge setup first).
# --remove-service removes it. (--servicio and --quitar-servicio also work.)
#
#   ./install.sh                 ./install.sh --service
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
DIR="$(pwd)"
SERVICE=bis-bridge
# The service's name before the English rename: --service replaces it with
# bis-bridge, and --remove-service removes either.
OLD_SERVICE=bis-puente
RUN_USER="${SUDO_USER:-${USER:-$(id -un)}}"

usage() { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; }

unit() { echo "/etc/systemd/system/$1.service"; }

# Stops, disables and removes a service if its unit is installed; false if it was not.
drop_service() {
    [ -f "$(unit "$1")" ] || return 1
    sudo systemctl stop "$1" || true
    sudo systemctl disable "$1" || true
    sudo rm -f "$(unit "$1")"
    sudo systemctl daemon-reload
}

install_service() {
    # puente.json: the configuration's name before the English rename, still read
    if [ ! -f "$DIR/bridge.json" ] && [ ! -f "$DIR/puente.json" ]; then
        echo "Set up the ports before the service: ./bridge setup"
        exit 1
    fi
    if drop_service "$OLD_SERVICE"; then
        echo "Removed the old $OLD_SERVICE service; $SERVICE replaces it."
    fi
    echo "Installing the $SERVICE service (user $RUN_USER)..."
    sudo tee "$(unit "$SERVICE")" >/dev/null <<UNIT_EOF
[Unit]
Description=BIS bridge (BIS binary -> Masimo ASCII and PC binary)

[Service]
Type=simple
User=$RUN_USER
SupplementaryGroups=dialout
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$DIR/bridge start --service --status 60
Restart=always
RestartSec=5
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
UNIT_EOF
    sudo systemctl daemon-reload
    sudo systemctl enable --now "$SERVICE"
    echo
    echo "Service running; it starts on its own when the Pi boots."
    echo "  See what it does:  journalctl -u $SERVICE -f"
    echo "  Stop it:           sudo systemctl stop $SERVICE    (before ./bridge setup or test)"
    echo "  Start it:          sudo systemctl start $SERVICE"
}

remove_service() {
    local removed=""
    for name in "$SERVICE" "$OLD_SERVICE"; do
        if drop_service "$name"; then
            echo "Service $name removed."
            removed=yes
        fi
    done
    if [ -z "$removed" ]; then
        echo "The $SERVICE service is not installed."
    fi
}

# The Spanish options are their names before the English rename.
WANT_SERVICE=""
case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    --remove-service|--quitar-servicio) remove_service; exit 0 ;;
    --service|--servicio) WANT_SERVICE=yes ;;
    "") ;;
    *) usage; exit 2 ;;
esac

if ! command -v tmux >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then
    echo "Installing tmux..."
    sudo apt-get update && sudo apt-get install -y tmux
fi

if [ ! -x venv/bin/python ]; then
    echo "Creating the Python environment in venv/..."
    if ! python3 -m venv --system-site-packages venv; then
        rm -rf venv
        echo "python3-venv is missing; installing it..."
        sudo apt-get update && sudo apt-get install -y python3-venv
        python3 -m venv --system-site-packages venv
    fi
fi
if ! venv/bin/python -c 'import serial' 2>/dev/null; then
    echo "Installing pyserial..."
    if ! venv/bin/pip install -r requirements.txt; then
        echo "pip failed (no internet?); trying the system package (python3-serial)..."
        sudo apt-get install -y python3-serial
    fi
fi
venv/bin/python -c 'import serial; print("pyserial", serial.__version__)'

if ! id -nG "$RUN_USER" | tr ' ' '\n' | grep -qx dialout; then
    sudo usermod -aG dialout "$RUN_USER"
    echo "Added $RUN_USER to the dialout group: log out of SSH and back in for it to take effect."
fi

if [ -n "$WANT_SERVICE" ]; then
    install_service
else
    echo
    echo "Installed. Now:"
    echo "  ./bridge setup              assign the adapters one at a time and test each cable"
    echo "  ./bridge start              start the bridge (inside tmux, so it keeps running when SSH closes)"
    echo "  ./install.sh --service      start it on its own when the Pi boots"
    if [ -f "$(unit "$OLD_SERVICE")" ]; then
        echo
        echo "The service is still installed under its old name, $OLD_SERVICE."
        echo "./install.sh --service replaces it with $SERVICE."
    fi
fi
