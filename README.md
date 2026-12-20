# openwebrx_qo100_frequency_autocorrection

**Español** · [English](#english)

Estabilización automática en frecuencia mediante enganche a la baliza PSK Intermedia del satélite QO-100 para [OpenWebRX](https://github.com/jketterl/openwebrx) / [OpenWebRX+](https://github.com/luarvique/openwebrx) con un RTL-SDR servido por `rtl_tcp`.

Los LNB y los RTL-SDR económicos derivan con la temperatura: unas pocas ppm del oscilador de 9750 MHz se convierten en kHz en la bajada, y la baliza se va moviendo por la cascada a lo largo del día. SDR Console lo resuelve con su *beacon lock*, pero OpenWebRX no tiene nada parecido. Este pequeño proxy lo añade.

Lo uso en mi receptor público **[sdr.ea5wa.com](https://sdr.ea5wa.com)**. Explicación completa del montaje: [ea5wa.com](https://www.ea5wa.com/rtl-sdr/sdr-qo-100-openwebrx).

## Cómo funciona

```
RTL-SDR → rtl_tcp (:1234) → qo100_lock.py (127.0.0.1:1235) → OpenWebRX
                                   │
                    mide la baliza en el IQ y corrige
                    la frecuencia que se envía al dongle
```

1. El proxy se coloca entre OpenWebRX y `rtl_tcp` y pasa las muestras IQ sin tocarlas.
2. Cada 30 s captura 1 s de IQ y mide la **baliza BPSK central de 10489,750 MHz**. Eleva la señal al cuadrado, lo que elimina la modulación BPSK y deja una portadora pura al doble del error, que una FFT larga sitúa con precisión de pocos Hz.
3. Si el error supera 50 Hz, suma la corrección a la frecuencia que OpenWebRX pide al dongle. OpenWebRX no se entera y no hay que reiniciar nada.

Protecciones incluidas:
- **Umbral de 50 Hz:** no corrige por menos.
- **Saltos de más de 1 kHz:** tienen que confirmarse con una segunda medida antes de aplicarse.
- **Calidad mínima:** si la baliza no se ve clara (SNR de la medida < 20 dB), mantiene la última corrección buena.
- **Memoria:** guarda la corrección en `/var/lib/qo100-lock/state.json` y la reutiliza al reiniciar.

## Requisitos

- OpenWebRX u OpenWebRX+ en Linux con systemd (probado en Ubuntu 24.04).
- `rtl_tcp` accesible por red: en la misma máquina o en otra, por ejemplo un PC con Windows.
- Python 3 y numpy (el instalador instala `python3-numpy`).
- LNB con oscilador local de 9750 MHz. Se puede cambiar con `QO100_LNB_LO`.

## Instalación

```bash
git clone https://github.com/ea5wa/openwebrx_qo100_frequency_autocorrection.git
cd openwebrx_qo100_frequency_autocorrection
sudo bash install.sh 192.168.1.100:1234    # IP y puerto de TU rtl_tcp
```

Después, en OpenWebRX (*Settings → SDR devices and profiles*):

| Dónde | Ajuste | Valor |
|---|---|---|
| Dispositivo | Device type | RTL-SDR (via rtl_tcp) |
| Dispositivo | Remote IP and Port | `127.0.0.1:1235` |
| Dispositivo | Frequency correction | La corrección gruesa de tu dongle en ppm (calíbrala una vez) |
| Perfil | Oscillator offset | **−9,75 GHz** (negativo: OpenWebRX hace *centro + offset = frecuencia del SDR*) |
| Perfil | Center frequency | Unos kHz **apartada** de 10489,750 MHz, para alejar la baliza del pico de DC del RTL |
| Perfil | Sample rate | 0,96 o 1,024 MS/s |

Comprueba que se engancha:

```bash
journalctl -u qo100-lock -f
```

```
INFO Cliente 127.0.0.1:42184 conectado
INFO Salto grande +1350 Hz: esperando confirmacion
INFO Deriva +1350 Hz (SNR 61 dB): correccion total +1350 Hz
INFO Baliza OK: error +0 Hz (SNR 61 dB), correccion +1350 Hz
```

## Configuración

`/etc/default/qo100-lock`:

| Variable | Por defecto | Qué es |
|---|---|---|
| `QO100_UPSTREAM` | (la que pasaste a `install.sh`) | Dirección de `rtl_tcp` |
| `QO100_LISTEN` | `127.0.0.1:1235` | Dónde escucha el proxy para OpenWebRX |
| `QO100_LNB_LO` | `9750000000` | Oscilador local del LNB, en Hz |
| `QO100_INTERVAL` | `30` | Segundos entre medidas |
| `QO100_THRESHOLD` | `50` | Error mínimo en Hz para corregir |

Tras cambiarla: `sudo systemctl restart qo100-lock`.

El instalador añade además un *drop-in* a `openwebrx.service` para que OpenWebRX **espere a que el proxy responda** antes de arrancar. Sin él, si OpenWebRX arranca antes que `rtl_tcp`, marca el dispositivo como fallido y no vuelve a intentarlo.

## Notas

- La corrección solo se recalcula mientras alguien está escuchando, porque OpenWebRX suelta el dongle si no hay oyentes. Al volver, se aplica la última corrección guardada.
- Cada corrección provoca un salto mínimo en la cascada.
- `rtl_tcp` admite un solo cliente. Mientras OpenWebRX está conectado, no puedes usar el dongle desde otro programa.
- Rangos válidos de sample rate del RTL2832U: 225–300 kS/s y 900 kS/s–3,2 MS/s. Los valores intermedios se rechazan sin avisar.

## Desinstalar

```bash
sudo bash uninstall.sh
```

Y vuelve a apuntar OpenWebRX directamente a tu `rtl_tcp` (`ip:1234`).

## Licencia

MIT © 2026 EA5WA. Ver [LICENSE](LICENSE).

---

<a name="english"></a>
## English

Automatic QO-100 beacon lock for [OpenWebRX](https://github.com/jketterl/openwebrx) / [OpenWebRX+](https://github.com/luarvique/openwebrx) using an RTL-SDR served by `rtl_tcp`.

Cheap LNBs and RTL-SDR dongles drift with temperature: a few ppm on the 9750 MHz oscillator become kHz on the IF, so the beacon wanders across the waterfall during the day. SDR Console solves this with its beacon lock; OpenWebRX has nothing similar. This small proxy adds it.

Running on my public receiver **[sdr.ea5wa.com](https://sdr.ea5wa.com)**.

### How it works

The proxy sits between OpenWebRX and `rtl_tcp` and passes IQ samples through untouched. Every 30 s it captures 1 s of IQ and measures the **central BPSK beacon at 10489.750 MHz**. Squaring the signal removes the BPSK modulation and leaves a pure carrier at twice the frequency error, which a long FFT locates to within a few Hz. If the error exceeds 50 Hz, the correction is added to the frequency OpenWebRX asks the dongle for. OpenWebRX is unaware of it and nothing needs restarting.

Safeguards:
- **50 Hz threshold:** smaller errors are not corrected.
- **Jumps over 1 kHz:** must be confirmed by a second measurement before being applied.
- **Minimum measurement SNR (20 dB):** if the beacon isn't clear, the last good correction is kept.
- **Persistence:** the correction is saved in `/var/lib/qo100-lock/state.json` and reused after a restart.

### Install

```bash
git clone https://github.com/ea5wa/openwebrx_qo100_frequency_autocorrection.git
cd openwebrx_qo100_frequency_autocorrection
sudo bash install.sh 192.168.1.100:1234    # YOUR rtl_tcp IP and port
```

Then in OpenWebRX (*Settings → SDR devices and profiles*):

- **Device:** type *RTL-SDR (via rtl_tcp)*, remote `127.0.0.1:1235`, and your dongle's coarse ppm correction.
- **Profile:** oscillator offset **−9.75 GHz** (negative: OpenWebRX computes *center + offset = SDR frequency*).
- **Profile:** set the center frequency a few kHz away from 10489.750 MHz, to keep the beacon off the RTL's DC spike.
- **Profile:** sample rate 0.96 or 1.024 MS/s.

Watch it lock: `journalctl -u qo100-lock -f`

### Configuration

Settings live in `/etc/default/qo100-lock` (see the table above): `QO100_UPSTREAM`, `QO100_LISTEN`, `QO100_LNB_LO`, `QO100_INTERVAL`, `QO100_THRESHOLD`. After editing, run `sudo systemctl restart qo100-lock`.

The installer also adds a drop-in to `openwebrx.service` so that OpenWebRX waits for the proxy before starting.

### Uninstall

```bash
sudo bash uninstall.sh
```

Then point OpenWebRX back to your `rtl_tcp`.

### License

MIT © 2026 EA5WA. See [LICENSE](LICENSE).

73 de EA5WA
