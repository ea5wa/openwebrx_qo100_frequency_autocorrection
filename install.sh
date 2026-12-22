#!/bin/bash
# Instalador de openwebrx_qo100_frequency_autocorrection
# Uso:  sudo bash install.sh <IP-de-rtl_tcp>:<puerto>     ejemplo: sudo bash install.sh 192.168.1.100:1234
set -e
if [ "$(id -u)" -ne 0 ]; then echo "Ejecuta con sudo / Run with sudo"; exit 1; fi
UP="${1:-}"
if [ -z "$UP" ]; then
  read -rp "Direccion de rtl_tcp (ip:puerto) / rtl_tcp address (ip:port): " UP
fi
case "$UP" in *:*) ;; *) echo "Formato ip:puerto / Format ip:port"; exit 1;; esac
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "== numpy =="
apt-get update -qq && apt-get install -y -qq python3-numpy

echo "== /opt/qo100-lock =="
install -d /opt/qo100-lock
install -m 755 "$DIR/qo100_lock.py" /opt/qo100-lock/qo100_lock.py

echo "== /etc/default/qo100-lock =="
if [ ! -f /etc/default/qo100-lock ]; then
cat > /etc/default/qo100-lock <<CFG
# Configuracion de qo100-lock / qo100-lock settings
QO100_UPSTREAM=$UP
#QO100_LISTEN=127.0.0.1:1235
#QO100_LNB_LO=9750000000
#QO100_INTERVAL=30
#QO100_THRESHOLD=50
CFG
else
  sed -i "s|^QO100_UPSTREAM=.*|QO100_UPSTREAM=$UP|" /etc/default/qo100-lock
fi

echo "== systemd =="
install -m 644 "$DIR/systemd/qo100-lock.service" /etc/systemd/system/qo100-lock.service
if systemctl list-unit-files openwebrx.service >/dev/null 2>&1; then
  install -d /etc/systemd/system/openwebrx.service.d
  install -m 644 "$DIR/systemd/openwebrx-wait-qo100-lock.conf" /etc/systemd/system/openwebrx.service.d/wait-qo100-lock.conf
fi
systemctl daemon-reload
systemctl enable qo100-lock
systemctl restart qo100-lock
sleep 3
systemctl --no-pager --lines=5 status qo100-lock || true

cat <<MSG

Listo / Done.
OpenWebRX -> Settings -> SDR devices and profiles:
  - Device type: RTL-SDR (via rtl_tcp)   Remote: 127.0.0.1:1235
  - Profile: Oscillator offset = -9.75 GHz (o el LO de tu LNB, en negativo)
Log:  journalctl -u qo100-lock -f
MSG
