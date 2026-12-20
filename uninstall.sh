#!/bin/bash
# Desinstala openwebrx_qo100_frequency_autocorrection / Uninstall
set -e
[ "$(id -u)" -eq 0 ] || { echo "Ejecuta con sudo / Run with sudo"; exit 1; }
systemctl disable --now qo100-lock 2>/dev/null || true
rm -f /etc/systemd/system/qo100-lock.service /etc/systemd/system/openwebrx.service.d/wait-qo100-lock.conf
rm -rf /opt/qo100-lock
systemctl daemon-reload
echo "Desinstalado. Recuerda volver a apuntar OpenWebRX a tu rtl_tcp (ip:1234)."
echo "Uninstalled. Point OpenWebRX back to your rtl_tcp (ip:1234)."
echo "(/etc/default/qo100-lock y /var/lib/qo100-lock se conservan / are kept)"
