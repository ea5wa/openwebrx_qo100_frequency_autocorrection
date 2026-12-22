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
- Si rtl_tcp se cae o deja de enviar datos (p. ej. un microcorte del USB al
  alimentar el LNB), se reconecta solo y repite la sintonia, la ganancia y el
  ppm. Mientras tanto envia silencio a OpenWebRX para que no se desconecte.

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
STALL_S = 5.0                          # s sin datos de rtl_tcp = conexion caida
RECONNECT_S = 3.0                      # s entre intentos de reconexion a rtl_tcp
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


# Orden en que se repiten los comandos de rtl_tcp al reconectar (la frecuencia, al final)
REPLAY_ORDER = [0x02, 0x05, 0x09, 0x0A, 0x03, 0x08, 0x0D, 0x04, 0x06, 0x0E, 0x01]
HEADER = {"bytes": None}               # cabecera RTL0 de rtl_tcp, guardada para reconexiones


class Session:
    def __init__(self, client, up, state):
        self.client = client
        self.up = up                   # socket hacia rtl_tcp (None mientras esta caido)
        self.state = state
        self.alive = True
        self.up_ok = threading.Event()
        if up is not None:
            self.up_ok.set()
        self.req_freq = None
        self.fs = None
        self.cmds = {}                 # ultimo valor de cada comando, para repetirlo al reconectar
        self.gen = 0
        self.last_tune = time.time()
        self.send_lock = threading.Lock()
        self.client_lock = threading.Lock()
        self.cap_lock = threading.Lock()
        self.cap_buf = bytearray()
        self.cap_need = 0
        self.cap_done = threading.Event()
        self.rx_total = 0
        self.last_rx = time.time()      # ultima vez que llegaron datos reales de rtl_tcp
        self.outage_since = None        # inicio del corte en curso
        self.rot = Rotator()
        self.rot.shift = -state.corr

    # ---------- utilidades ----------
    def close(self):
        if not self.alive:
            return
        self.alive = False
        for s in (self.client, self.up):
            if s is None:
                continue
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        self.cap_done.set()

    def to_client(self, data):
        with self.client_lock:
            self.client.sendall(data)

    def send_cmd(self, cmd, param):
        """Envia un comando a rtl_tcp si esta conectado (si no, se repetira al reconectar)."""
        up = self.up
        if up is None or not self.up_ok.is_set():
            return
        try:
            with self.send_lock:
                up.sendall(struct.pack(">BI", cmd, int(param) & 0xFFFFFFFF))
        except OSError:
            self.drop_upstream("error al enviar comando")

    def tune(self):
        self.send_cmd(CMD_SET_FREQ, int(self.req_freq))
        self.gen += 1
        self.last_tune = time.time()

    def drop_upstream(self, why):
        if not self.up_ok.is_set():
            return
        self.up_ok.clear()
        self.gen += 1                  # invalida una captura en curso
        self.cap_done.set()
        up, self.up = self.up, None
        try:
            up.close()
        except Exception:
            pass
        if self.outage_since is None:
            self.outage_since = time.time()
            log.warning("rtl_tcp caido (%s): enviando silencio a OpenWebRX y reintentando cada %.0f s", why, RECONNECT_S)

    def connect_upstream(self):
        up = socket.create_connection(UPSTREAM, timeout=5)
        up.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        hdr = recv_exact(up, 12)
        HEADER["bytes"] = hdr
        up.settimeout(STALL_S)
        for cmd in sorted(self.cmds, key=lambda c: REPLAY_ORDER.index(c) if c in REPLAY_ORDER else 5):
            param = self.cmds[cmd]
            if cmd == CMD_SET_FREQ:
                param = int(self.req_freq)
            up.sendall(struct.pack(">BI", cmd, int(param) & 0xFFFFFFFF))
        self.rx_total = 0
        self.rot.odd = b""
        self.up = up
        self.gen += 1
        self.last_tune = time.time()
        self.up_ok.set()

    # ---------- hilos ----------
    def pump_data(self):
        """Lee de rtl_tcp y entrega a OpenWebRX; se reconecta si rtl_tcp cae."""
        reconnecting = False
        while self.alive:
            if not self.up_ok.is_set():
                try:
                    self.connect_upstream()
                    reconnecting = False
                except OSError:
                    if not reconnecting:
                        reconnecting = True
                    time.sleep(RECONNECT_S)
                    continue
            up = self.up
            try:
                data = up.recv(262144)
                if not data:
                    self.drop_upstream("conexion cerrada")
                    continue
            except socket.timeout:
                self.drop_upstream("%.0f s sin datos" % STALL_S)
                continue
            except OSError as e:
                self.drop_upstream(str(e))
                continue
            raw = data
            self.last_rx = time.time()
            if self.outage_since is not None:
                log.info("rtl_tcp recuperado tras %.0f s: sintonia, ganancia y ppm restaurados", time.time() - self.outage_since)
                self.outage_since = None
            try:
                self.to_client(self.rot.process(data, self.fs))
            except OSError:
                break                  # OpenWebRX se ha ido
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
        self.close()

    def filler(self):
        """Si no llegan datos de rtl_tcp (caido o colgado), envia silencio para que OpenWebRX no se desconecte."""
        while self.alive:
            time.sleep(0.1)
            if time.time() - self.last_rx < 1.0:
                continue
            fs = self.fs or 1024000
            block = b"\x7f\x80" * int(fs * 0.1)
            try:
                self.to_client(block)
            except OSError:
                self.close()
                return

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
                    self.cmds[cmd] = param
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
        if not self.up_ok.is_set():
            return None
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
            if now < next_t or self.req_freq is None or self.fs is None or not self.up_ok.is_set():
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
                   for f in (self.pump_data, self.pump_cmds, self.analyzer, self.filler)]
        for t in threads:
            t.start()
        for t in threads[:2]:
            t.join()
        self.close()


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        d = sock.recv(n - len(buf))
        if not d:
            raise OSError("conexion cerrada")
        buf += d
    return buf


def wait_upstream():
    """No abrir el puerto hasta que rtl_tcp responda (respeta el orden de arranque)."""
    while True:
        try:
            with socket.create_connection(UPSTREAM, timeout=5) as s:
                s.settimeout(5)
                HEADER["bytes"] = recv_exact(s, 12)
            return
        except OSError:
            log.info("Esperando a rtl_tcp en %s:%d ...", *UPSTREAM)
            time.sleep(5)


def main():
    state = LockState()
    wait_upstream()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(LISTEN)
    srv.listen(4)
    log.info("Escuchando en %s:%d -> rtl_tcp %s:%d (baliza %d Hz, LO %d Hz)",
             *LISTEN, *UPSTREAM, BEACON_RF, LNB_LO)
    current = {"s": None}
    while True:
        client, addr = srv.accept()
        client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        old = current["s"]
        if old is not None and old.alive:
            log.info("Nuevo cliente: se cierra la sesion anterior")
            old.close()
            time.sleep(0.5)
        up = None
        try:
            up = socket.create_connection(UPSTREAM, timeout=5)
            up.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            up.settimeout(5)
            HEADER["bytes"] = recv_exact(up, 12)
            up.settimeout(STALL_S)
        except OSError as e:
            log.warning("rtl_tcp no responde (%s): se atiende al cliente y se reintenta", e)
            if up is not None:
                up.close()
            up = None
        try:
            client.sendall(HEADER["bytes"] or b"RTL0" + struct.pack(">II", 5, 29))
        except OSError:
            client.close()
            if up is not None:
                up.close()
            continue
        log.info("Cliente %s:%d conectado", *addr)
        sess = Session(client, up, state)
        current["s"] = sess
        threading.Thread(target=lambda s=sess: (s.run(), log.info("Cliente desconectado")), daemon=True).start()


if __name__ == "__main__":
    main()
