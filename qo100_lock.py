#!/usr/bin/env python3
"""
qo100_lock.py - Proxy rtl_tcp con enganche automatico a la baliza PSK de QO-100
Autor: EA5WA (https://www.ea5wa.com) - Licencia MIT
https://github.com/ea5wa/openwebrx_qo100_frequency_autocorrection

  OpenWebRX -> 127.0.0.1:1235 (este proxy) -> rtl_tcp <IP-del-PC>:1234

Que hace:
- Pasa las muestras IQ de rtl_tcp a OpenWebRX sin modificarlas.
- Cada INTERVAL segundos captura 1 s de IQ y mide la baliza BPSK central de
  10489,750 MHz. Para medirla con precision eleva la senal al cuadrado, lo que
  elimina la modulacion BPSK y deja una portadora pura al doble del error.
- Si el error supera THRESHOLD Hz, desplaza en frecuencia las muestras IQ que
  entrega a OpenWebRX (mezcla digital con precision de 1 Hz). No retoca la
  sintonia del dongle: el R820T solo sintoniza en saltos de unos 440 Hz.
  OpenWebRX no se entera y no hay que reiniciar nada.
- Guarda la correccion en STATE_FILE y la reutiliza al reiniciar.

Requisitos: Python 3 y numpy (en Ubuntu/Debian: sudo apt install python3-numpy).

Uso:
1. Indica donde esta tu rtl_tcp, editando UPSTREAM o con la variable de entorno
   QO100_UPSTREAM=ip:puerto  (install.sh lo deja en /etc/default/qo100-lock).
2. Ejecuta:  python3 qo100_lock.py   (o instalalo como servicio con install.sh)
3. En OpenWebRX, dispositivo "RTL-SDR (via rtl_tcp)" apuntando a 127.0.0.1:1235
   y, en el perfil, Oscillator offset = -LNB_LO (por ejemplo -9,75 GHz).
   La correccion gruesa del dongle (ppm) se sigue poniendo en OpenWebRX.
4. Consejo: no pongas la frecuencia central del perfil justo encima de la
   baliza (deja unos kHz de separacion) para alejarla del pico de DC del RTL.
"""
import json
import logging
import os
import socket
import struct
import sys
import threading
import time

import numpy as np

# ---------------- Configuracion ----------------
UPSTREAM = ("192.168.1.100", 1234)     # IP y puerto de tu rtl_tcp (cambialo)
LISTEN = ("127.0.0.1", 1235)           # donde se conecta OpenWebRX
LNB_LO = 9_750_000_000                 # debe coincidir con el Oscillator offset de OpenWebRX (en negativo)
BEACON_RF = 10_489_750_000             # baliza PSK central
BEACON_HW = BEACON_RF - LNB_LO         # 739 750 000 Hz en coordenadas de OpenWebRX
INTERVAL = 30                          # s entre medidas
THRESHOLD = 50                         # Hz: no corregir por debajo
SEARCH = 5000                          # Hz: margen de busqueda alrededor de la baliza
CONFIRM_ABOVE = 1000                   # Hz: saltos mayores requieren 2 medidas coherentes
MAX_CORR = 20000                       # Hz: correccion maxima admitida
CAPTURE_S = 1.0                        # s de IQ por medida
MIN_SNR_DB = 20.0                      # calidad minima de la medida
STATE_FILE = os.environ.get("STATE_DIRECTORY", "/var/lib/qo100-lock") + "/state.json"
# ------------------------------------------------

# Variables de entorno opcionales (las usa el servicio de systemd)
def _env_addr(name, default):
    v = os.environ.get(name)
    if not v:
        return default
    host, port = v.rsplit(":", 1)
    return (host, int(port))

UPSTREAM = _env_addr("QO100_UPSTREAM", UPSTREAM)
LISTEN = _env_addr("QO100_LISTEN", LISTEN)
LNB_LO = int(os.environ.get("QO100_LNB_LO", LNB_LO))
BEACON_HW = BEACON_RF - LNB_LO
INTERVAL = float(os.environ.get("QO100_INTERVAL", INTERVAL))
THRESHOLD = float(os.environ.get("QO100_THRESHOLD", THRESHOLD))

logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("qo100-lock")

CMD_SET_FREQ = 0x01
CMD_SET_SAMPLE_RATE = 0x02


class LockState:
    """Correccion global, compartida entre sesiones y persistente."""

    def __init__(self):
        self.corr = 0.0
        self.pending = None
        self._load()

    def _load(self):
        try:
            with open(STATE_FILE) as f:
                self.corr = float(json.load(f).get("corr", 0.0))
            log.info("Correccion inicial cargada: %+.0f Hz", self.corr)
        except Exception:
            log.info("Sin estado previo: correccion inicial 0 Hz")

    def save(self):
        try:
            os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
            tmp = STATE_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"corr": self.corr, "time": time.time()}, f)
            os.replace(tmp, STATE_FILE)
        except Exception as e:
            log.warning("No se pudo guardar el estado: %s", e)


def measure(z, fs, req_freq):
    """Devuelve (error_hz, snr_db) de la baliza respecto a donde deberia estar.
    error > 0: la baliza aparece por encima de 10489,750."""
    f_exp = BEACON_HW - req_freq                 # posicion esperada en banda base
    half = SEARCH + 1500
    if abs(f_exp) > fs / 2 - half:
        return None, "baliza fuera de la ventana (%.0f Hz del centro)" % f_exp
    n = len(z)
    z = z - z.mean()                             # quitar el pico de DC
    t = np.arange(n, dtype=np.float64) / fs
    z = z * np.exp(-2j * np.pi * f_exp * t).astype(np.complex64)
    Z = np.fft.fft(z)
    k = int(half * n / fs) + 1
    L = 1 << int(np.ceil(np.log2(8 * k)))        # ancho suficiente para elevar al cuadrado sin aliasing
    small = np.zeros(L, dtype=np.complex128)
    small[:k] = Z[:k]
    small[-k:] = Z[-k:]
    y = np.fft.ifft(small)
    fs_d = fs * L / n
    s = y * y                                    # BPSK^2 -> portadora pura a 2*error
    nfft = 4 * L
    S = np.abs(np.fft.fft(s * np.hanning(L), nfft))
    fr = np.fft.fftfreq(nfft, 1 / fs_d)
    win = np.abs(fr) <= 2 * SEARCH
    idx = np.nonzero(win)[0]
    p = idx[np.argmax(S[idx])]
    # interpolacion parabolica
    a, b, c = np.log(S[(p - 1) % nfft] + 1e-12), np.log(S[p] + 1e-12), np.log(S[(p + 1) % nfft] + 1e-12)
    den = a - 2 * b + c
    delta = 0.5 * (a - c) / den if den != 0 else 0.0
    f2 = fr[p] + delta * (fs_d / nfft)
    snr = 20 * np.log10(S[p] / (np.median(S[idx]) + 1e-12))
    return f2 / 2.0, snr


class Rotator:
    """Desplaza en frecuencia un flujo IQ de 8 bits sin signo (rtl_tcp), con fase continua."""

    def __init__(self):
        self.shift = 0.0      # Hz que se suman a todas las senales
        self.phase = 0.0
        self.odd = b""        # byte suelto entre bloques (I sin su Q)

    def process(self, data, fs):
        if self.odd:
            data = self.odd + data
            self.odd = b""
        if len(data) % 2:
            self.odd = data[-1:]
            data = data[:-1]
        if not data or self.shift == 0.0 or not fs:
            return data
        x = np.frombuffer(data, dtype=np.uint8).astype(np.float32) - 127.5
        z = x[0::2] + 1j * x[1::2]
        n = len(z)
        w = 2.0 * np.pi * self.shift / fs
        z = z * np.exp(1j * (self.phase + w * np.arange(n))).astype(np.complex64)
        self.phase = (self.phase + w * n) % (2.0 * np.pi)
        out = np.empty(2 * n, dtype=np.uint8)
        out[0::2] = np.clip(np.rint(z.real + 127.5), 0, 255)
        out[1::2] = np.clip(np.rint(z.imag + 127.5), 0, 255)
        return out.tobytes()


class Session:
    def __init__(self, client, upstream, state):
        self.client = client
        self.up = upstream
        self.state = state
        self.alive = True
        self.req_freq = None
        self.fs = None
        self.gen = 0
        self.last_tune = time.time()
        self.send_lock = threading.Lock()
        self.cap_lock = threading.Lock()
        self.cap_buf = bytearray()
        self.cap_need = 0
        self.cap_done = threading.Event()
        self.rx_total = 0
        self.rot = Rotator()
        self.rot.shift = -state.corr

    # ---------- utilidades ----------
    def close(self):
        if not self.alive:
            return
        self.alive = False
        for s in (self.client, self.up):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        self.cap_done.set()

    def send_cmd(self, cmd, param):
        with self.send_lock:
            self.up.sendall(struct.pack(">BI", cmd, int(param) & 0xFFFFFFFF))

    def tune(self):
        self.send_cmd(CMD_SET_FREQ, int(self.req_freq))
        self.gen += 1
        self.last_tune = time.time()

    # ---------- hilos ----------
    def pump_data(self):
        try:
            while self.alive:
                data = self.up.recv(262144)
                if not data:
                    break
                raw = data
                self.client.sendall(self.rot.process(data, self.fs))
                if self.cap_need > 0:
                    with self.cap_lock:
                        if self.cap_need > 0:
                            start = (self.rx_total % 2) if not self.cap_buf else 0
                            take = raw[start:start + self.cap_need]
                            self.cap_buf += take
                            self.cap_need -= len(take)
                            if self.cap_need <= 0:
                                self.cap_done.set()
                self.rx_total += len(raw)
        except OSError:
            pass
        finally:
            self.close()

    def pump_cmds(self):
        buf = b""
        try:
            while self.alive:
                d = self.client.recv(4096)
                if not d:
                    break
                buf += d
                while len(buf) >= 5:
                    cmd, param = struct.unpack(">BI", buf[:5])
                    buf = buf[5:]
                    if cmd == CMD_SET_FREQ:
                        self.req_freq = param
                        self.tune()
                        continue
                    if cmd == CMD_SET_SAMPLE_RATE:
                        self.fs = param
                        self.gen += 1
                        self.last_tune = time.time()
                    self.send_cmd(cmd, param)
        except OSError:
            pass
        finally:
            self.close()

    def capture(self):
        gen = self.gen
        nbytes = int(self.fs * CAPTURE_S) * 2
        with self.cap_lock:
            self.cap_buf = bytearray()
            self.cap_done.clear()
            self.cap_need = nbytes
        ok = self.cap_done.wait(CAPTURE_S * 5 + 2)
        with self.cap_lock:
            self.cap_need = 0
            raw = bytes(self.cap_buf)
            self.cap_buf = bytearray()
        if not ok or not self.alive or gen != self.gen or len(raw) < nbytes:
            return None
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 127.4) / 128.0
        return (x[0::2] + 1j * x[1::2]).astype(np.complex64)

    def analyzer(self):
        next_t = time.time() + 5
        while self.alive:
            time.sleep(0.5)
            now = time.time()
            if now < next_t or self.req_freq is None or self.fs is None:
                continue
            if now - self.last_tune < 1.5:
                continue
            next_t = now + INTERVAL
            z = self.capture()
            if z is None:
                continue
            try:
                meas, snr = measure(z, self.fs, self.req_freq)
                err = None if meas is None else meas - self.state.corr
            except Exception as e:
                log.warning("Error midiendo: %s", e)
                continue
            if meas is None:
                log.info("Sin medida: %s", snr)
                continue
            if snr < MIN_SNR_DB:
                log.info("Baliza no detectada con claridad (SNR %.1f dB); se mantiene %+.0f Hz", snr, self.state.corr)
                continue
            if abs(err) < THRESHOLD:
                log.info("Baliza OK: error %+.0f Hz (SNR %.0f dB), correccion %+.0f Hz", err, snr, self.state.corr)
                self.state.pending = None
                continue
            if abs(err) > CONFIRM_ABOVE:
                if self.state.pending is None or abs(err - self.state.pending) > 100:
                    log.info("Salto grande %+.0f Hz: esperando confirmacion", err)
                    self.state.pending = err
                    next_t = time.time() + 5
                    continue
            self.state.pending = None
            new = meas
            if abs(new) > MAX_CORR:
                log.warning("Correccion %+.0f Hz fuera de limites; ignorada", new)
                continue
            self.state.corr = new
            self.rot.shift = -new
            self.state.save()
            log.info("Deriva %+.0f Hz (SNR %.0f dB): correccion total %+.0f Hz", err, snr, new)

    def run(self):
        threads = [threading.Thread(target=f, daemon=True)
                   for f in (self.pump_data, self.pump_cmds, self.analyzer)]
        for t in threads:
            t.start()
        for t in threads[:2]:
            t.join()
        self.close()


def wait_upstream():
    """No abrir el puerto hasta que rtl_tcp responda (respeta el orden de arranque)."""
    while True:
        try:
            with socket.create_connection(UPSTREAM, timeout=5):
                pass
            return
        except OSError:
            log.info("Esperando a rtl_tcp en %s:%d ...", *UPSTREAM)
            time.sleep(5)


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        d = sock.recv(n - len(buf))
        if not d:
            raise OSError("conexion cerrada")
        buf += d
    return buf


def main():
    state = LockState()
    wait_upstream()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(LISTEN)
    srv.listen(1)
    log.info("Escuchando en %s:%d -> rtl_tcp %s:%d (baliza %d Hz, LO %d Hz)",
             *LISTEN, *UPSTREAM, BEACON_RF, LNB_LO)
    while True:
        client, addr = srv.accept()
        client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            up = socket.create_connection(UPSTREAM, timeout=10)
            up.settimeout(None)
            up.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            header = recv_exact(up, 12)
            client.sendall(header)
        except OSError as e:
            log.warning("No se pudo conectar con rtl_tcp: %s", e)
            client.close()
            continue
        log.info("Cliente %s:%d conectado", *addr)
        Session(client, up, state).run()
        log.info("Cliente desconectado")


if __name__ == "__main__":
    main()
