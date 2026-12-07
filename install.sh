#!/usr/bin/env bash
# Instala el puente BIS en la Raspberry Pi (o en otro Linux):
#   - Python con pyserial en ./venv (y python3-venv y tmux si faltan);
#   - el usuario en el grupo dialout, para poder abrir los puertos serie.
# Con --servicio, además, el servicio bis-puente, que arranca el puente al
# encender la Pi con la configuración guardada (./puente configurar antes).
# --quitar-servicio lo quita.
#
#   ./install.sh                 ./install.sh --servicio
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
DIR="$(pwd)"
SERVICE=bis-puente
UNIT="/etc/systemd/system/$SERVICE.service"
RUN_USER="${SUDO_USER:-${USER:-$(id -un)}}"

usage() { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; }

install_service() {
    if [ ! -f "$DIR/puente.json" ]; then
        echo "Antes del servicio, configura los puertos: ./puente configurar"
        exit 1
    fi
    echo "Instalando el servicio $SERVICE (usuario $RUN_USER)..."
    sudo tee "$UNIT" >/dev/null <<UNIT_EOF
[Unit]
Description=Puente BIS (BIS binario -> Masimo ASCII y PC binario)

[Service]
Type=simple
User=$RUN_USER
SupplementaryGroups=dialout
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$DIR/puente arrancar --servicio --estado 60
Restart=always
RestartSec=5
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
UNIT_EOF
    sudo systemctl daemon-reload
    sudo systemctl enable --now "$SERVICE"
    echo
    echo "Servicio en marcha; arrancará solo al encender la Pi."
    echo "  Ver qué hace:     journalctl -u $SERVICE -f"
    echo "  Pararlo:          sudo systemctl stop $SERVICE    (antes de ./puente configurar o probar)"
    echo "  Arrancarlo:       sudo systemctl start $SERVICE"
}

remove_service() {
    if [ -f "$UNIT" ]; then
        sudo systemctl disable --now "$SERVICE" || true
        sudo rm -f "$UNIT"
        sudo systemctl daemon-reload
        echo "Servicio $SERVICE quitado."
    else
        echo "El servicio $SERVICE no está instalado."
    fi
}

case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    --quitar-servicio) remove_service; exit 0 ;;
    --servicio|"") ;;
    *) usage; exit 2 ;;
esac

if ! command -v tmux >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then
    echo "Instalando tmux..."
    sudo apt-get update && sudo apt-get install -y tmux
fi

if [ ! -x venv/bin/python ]; then
    echo "Creando el entorno de Python en venv/..."
    if ! python3 -m venv --system-site-packages venv; then
        rm -rf venv
        echo "Falta python3-venv; lo instalo..."
        sudo apt-get update && sudo apt-get install -y python3-venv
        python3 -m venv --system-site-packages venv
    fi
fi
if ! venv/bin/python -c 'import serial' 2>/dev/null; then
    echo "Instalando pyserial..."
    if ! venv/bin/pip install -r requirements.txt; then
        echo "Sin internet para pip; pruebo con el paquete del sistema (python3-serial)..."
        sudo apt-get install -y python3-serial
    fi
fi
venv/bin/python -c 'import serial; print("pyserial", serial.__version__)'

if ! id -nG "$RUN_USER" | tr ' ' '\n' | grep -qx dialout; then
    sudo usermod -aG dialout "$RUN_USER"
    echo "Añadido $RUN_USER al grupo dialout: sal de la sesión SSH y vuelve a entrar para que valga."
fi

if [ "${1:-}" = "--servicio" ]; then
    install_service
else
    echo
    echo "Instalado. Ahora:"
    echo "  ./puente configurar     asignar los adaptadores de uno en uno y probar cada cable"
    echo "  ./puente arrancar       arrancar el puente (dentro de tmux para que siga al cerrar el SSH)"
    echo "  ./install.sh --servicio que arranque solo al encender la Pi"
fi
