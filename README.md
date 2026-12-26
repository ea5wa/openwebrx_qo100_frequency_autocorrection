# openwebrx_qo100_frequency_autocorrection

**Español** · [English](#english)

Estabilización automática en frecuencia mediante enganche a la baliza PSK Intermedia del satélite QO-100 para [OpenWebRX](https://github.com/jketterl/openwebrx) / [OpenWebRX+](https://github.com/luarvique/openwebrx) con un RTL-SDR servido por `rtl_tcp`.

Los LNB y los RTL-SDR económicos derivan con la temperatura: unas pocas ppm del oscilador de 9750 MHz se convierten en kHz en la bajada, y la baliza se va moviendo por la cascada a lo largo del día. SDR Console lo resuelve con su *beacon lock*, pero OpenWebRX no tiene nada parecido. Este pequeño proxy lo añade.

Lo uso en mi receptor público **[sdr.ea5wa.com](https://sdr.ea5wa.com)**. Explicación completa del montaje: [ea5wa.com](https://www.ea5wa.com/rtl-sdr/sdr-qo-100-openwebrx).

> 📘 **¿Empiezas desde cero?** Sigue la [guía de instalación paso a paso](GUIA.md): RTL-SDR y rtl_tcp en Windows, máquina virtual, OpenWebRX+, corrección automática y publicación en internet.

## Cómo funciona

![Esquema del sistema](docs/arquitectura_es.svg)

1. El proxy se coloca entre OpenWebRX y `rtl_tcp` y pasa las muestras IQ sin tocarlas.
2. Cada 30 s captura 1 s de IQ y mide la **baliza BPSK central de 10489,750 MHz**. Eleva la señal al cuadrado, lo que elimina la modulación BPSK y deja una portadora pura al doble del error, que una FFT larga sitúa con precisión de pocos Hz.
3. Si el error supera 50 Hz, **desplaza en frecuencia las muestras IQ** que entrega a OpenWebRX, con una mezcla digital con precisión de 1 Hz. No retoca la sintonía del dongle, porque el R820T solo sintoniza en saltos de unos 440 Hz y el ajuste fino no se aplicaría. OpenWebRX no se entera y no hay que reiniciar nada. El coste es de alrededor de un 3 % de CPU de un núcleo a 1 MS/s.

Protecciones incluidas:
- **Umbral de 50 Hz:** no corrige por menos.
- **Saltos de más de 1 kHz:** tienen que confirmarse con una segunda medida antes de aplicarse.
- **Margen de búsqueda de ±12 kHz:** encuentra la baliza aunque el LNB haya derivado mucho mientras nadie escuchaba.
- **Calidad mínima:** si la baliza no se ve clara (SNR de la medida < 30 dB), mantiene la última corrección buena y no se engancha a otra señal.
- **Memoria:** guarda la corrección en `/var/lib/qo100-lock/state.json` y la reutiliza al reiniciar.
- **Recuperación automática:** si `rtl_tcp` se cae o deja de enviar datos (por ejemplo, por un microcorte del USB al alimentar el LNB), el proxy envía silencio a OpenWebRX para que no se desconecte, se reconecta solo y restaura la sintonía, la ganancia y el ppm.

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

> **Importante: el Oscillator offset tiene que ser exactamente el LO del LNB en negativo** (−9,75 GHz, o `-QO100_LNB_LO`). No metas en él ningún ajuste fino: de eso se encarga el proxy. Si el offset no coincide, el proxy centrará la baliza en su referencia y OpenWebRX la mostrará desplazada justo en esa diferencia. Ojo también: **el offset del perfil manda sobre el del dispositivo**, así que revisa los dos.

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

## Usar el RTL-SDR en local (SDR Console, SDR#…)

`rtl_tcp` tiene el dongle ocupado todo el tiempo. Para usarlo directamente con otro programa en la máquina donde está enchufado, hay que liberarlo y, al terminar, devolvérselo a OpenWebRX.

### 1. Parar OpenWebRX y el proxy

En la máquina de OpenWebRX. Así no se queda reintentando conectar mientras usas el dongle:

```bash
sudo systemctl stop openwebrx qo100-lock
```

### 2. Parar `rtl_tcp`

En la máquina donde está enchufado el RTL-SDR. Depende de cómo lo arranques:

| Cómo corre `rtl_tcp` | Para pararlo |
|---|---|
| En una ventana (Windows o Linux) | Ciérrala o pulsa **Ctrl+C** |
| Windows, como tarea programada | `Stop-ScheduledTask "NOMBRE_DE_LA_TAREA"; Stop-Process -Name rtl_tcp -ErrorAction SilentlyContinue` (PowerShell como administrador) |
| Linux, como servicio de systemd | `sudo systemctl stop rtl_tcp` (o el nombre de tu servicio) |
| Linux, lanzado a mano en segundo plano | `pkill rtl_tcp` |

Si al parar una tarea programada de Windows `rtl_tcp` sigue vivo, el `Stop-Process` lo cierra. Así el dongle queda realmente libre.

### 3. Usar el dongle en local

Abre SDR Console, SDR# o el programa que quieras. El RTL-SDR ya está disponible.

### 4. Devolverlo a OpenWebRX

Cierra el programa local, arranca de nuevo `rtl_tcp` como lo hagas normalmente (por ejemplo `Start-ScheduledTask "NOMBRE_DE_LA_TAREA"` o `sudo systemctl start rtl_tcp`) y, después, en la máquina de OpenWebRX:

```bash
sudo systemctl start qo100-lock openwebrx
```

El orden importa: primero `rtl_tcp` y después el proxy y OpenWebRX. Si arrancas OpenWebRX con `rtl_tcp` parado, se quedará esperando a que el proxy responda, y el proxy esperará a `rtl_tcp`. En cuanto `rtl_tcp` vuelva, todo se conecta solo. Mientras tanto, el comando `systemctl start` se quedará esperando sin devolver el control; es normal (puedes añadir `--no-block` para que no espere).

La corrección de frecuencia guardada se conserva, así que al volver la baliza aparece directamente en su sitio.

## Vigilante de `rtl_tcp` en Windows (opcional)

Si `rtl_tcp` corre en Windows, la carpeta [`windows/`](windows) trae:

- `rtl_tcp_loop.bat`: lanza `rtl_tcp` y lo vuelve a lanzar si se cierra. Ajusta la ruta, la IP y el sample rate, y ejecútalo como tarea programada al arrancar.
- `instalar_vigilante_rtltcp.ps1`: crea una tarea que comprueba cada pocos segundos si `rtl_tcp` tiene un cliente conectado pero no envía datos, que es lo que pasa cuando el dongle se cuelga. Tras tres medidas malas, cierra `rtl_tcp` y el bucle del `.bat` lo relanza. Si la tarea de `rtl_tcp` está parada a propósito, no hace nada.

```powershell
# PowerShell como administrador
powershell -ExecutionPolicy Bypass -File .\windows\instalar_vigilante_rtltcp.ps1 -Dir C:\RADIO -TaskName "rtl_tcp QO-100"
```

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

> 📘 A step-by-step [installation guide from scratch](GUIA.md) is available in Spanish.

### How it works

![System diagram](docs/architecture_en.svg)

The proxy sits between OpenWebRX and `rtl_tcp` and passes IQ samples through untouched. Every 30 s it captures 1 s of IQ and measures the **central BPSK beacon at 10489.750 MHz**. Squaring the signal removes the BPSK modulation and leaves a pure carrier at twice the frequency error, which a long FFT locates to within a few Hz. If the error exceeds 50 Hz, the proxy **frequency-shifts the IQ samples** it hands to OpenWebRX (digital mixing, 1 Hz resolution). It does not retune the dongle, because the R820T only tunes in steps of about 440 Hz, which would make fine corrections fail. OpenWebRX is unaware of it and nothing needs restarting. Cost: about 3% of one CPU core at 1 MS/s.

Safeguards:
- **50 Hz threshold:** smaller errors are not corrected.
- **Jumps over 1 kHz:** must be confirmed by a second measurement before being applied.
- **±12 kHz search range:** finds the beacon even if the LNB drifted a lot while nobody was listening.
- **Minimum measurement SNR (30 dB):** if the beacon isn't clear, the last good correction is kept, so it does not lock onto another signal.
- **Persistence:** the correction is saved in `/var/lib/qo100-lock/state.json` and reused after a restart.
- **Automatic recovery:** if `rtl_tcp` dies or stops sending data (for example, after a USB glitch when the LNB is powered up), the proxy feeds silence to OpenWebRX so it doesn't disconnect, reconnects on its own and restores tuning, gain and ppm.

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

> **Important: the oscillator offset must be exactly the LNB LO, negative** (−9.75 GHz, or `-QO100_LNB_LO`). Don't put any fine tuning into it, because the proxy does that. If it doesn't match, the proxy centers the beacon in its own reference and OpenWebRX shows it shifted by exactly that difference. Note that **the profile's offset overrides the device's**, so check both.

Watch it lock: `journalctl -u qo100-lock -f`

### Configuration

Settings live in `/etc/default/qo100-lock` (see the table above): `QO100_UPSTREAM`, `QO100_LISTEN`, `QO100_LNB_LO`, `QO100_INTERVAL`, `QO100_THRESHOLD`. After editing, run `sudo systemctl restart qo100-lock`.

The installer also adds a drop-in to `openwebrx.service` so that OpenWebRX waits for the proxy before starting.

### Using the RTL-SDR locally (SDR Console, SDR#…)

`rtl_tcp` keeps the dongle busy. To use it directly with another program on the machine it is plugged into:

1. **Stop OpenWebRX and the proxy** on the OpenWebRX machine:
   ```bash
   sudo systemctl stop openwebrx qo100-lock
   ```
2. **Stop `rtl_tcp`** on the machine with the dongle:
   - In a window: close it or press **Ctrl+C**.
   - Windows scheduled task (PowerShell as administrator): `Stop-ScheduledTask "TASK_NAME"; Stop-Process -Name rtl_tcp -ErrorAction SilentlyContinue`
   - Linux systemd service: `sudo systemctl stop rtl_tcp` (or your service name).
   - Linux background process: `pkill rtl_tcp`.
3. **Use the dongle locally** with SDR Console, SDR# or any other program.
4. **Give it back to OpenWebRX:** close the local program, start `rtl_tcp` again the way you normally do, and then run:
   ```bash
   sudo systemctl start qo100-lock openwebrx
   ```

Start `rtl_tcp` first. If OpenWebRX starts while `rtl_tcp` is down, it waits for the proxy, and the proxy waits for `rtl_tcp`, so everything connects on its own as soon as `rtl_tcp` is back. Meanwhile `systemctl start` will not return; that is expected (add `--no-block` if you don't want it to wait). The saved frequency correction is kept.

### `rtl_tcp` watchdog for Windows (optional)

If `rtl_tcp` runs on Windows, the [`windows/`](windows) folder contains:

- `rtl_tcp_loop.bat`: starts `rtl_tcp` and restarts it if it exits.
- `instalar_vigilante_rtltcp.ps1`: creates a task that checks every few seconds whether `rtl_tcp` has a client but sends no data (a hung dongle). After three bad readings it kills `rtl_tcp`, and the `.bat` loop starts it again.

### Uninstall

```bash
sudo bash uninstall.sh
```

Then point OpenWebRX back to your `rtl_tcp`.

### License

MIT © 2026 EA5WA. See [LICENSE](LICENSE).

73 de EA5WA
