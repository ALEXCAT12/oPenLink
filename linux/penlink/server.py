# SPDX-License-Identifier: GPL-3.0-only
"""Servidores TCP locales: video H.264 y eventos del lapiz."""
from __future__ import annotations

import base64
import json
import queue
import select
import socket
import struct
import threading
import time
from collections import deque

VIDEO_MAGIC = b"PNLK"
PROTO_VERSION = 1
PEN_STRUCT = struct.Struct("<BBHffffffI")  # 32 bytes (6 floats)
FRAME_HEADER = struct.Struct(">I")


def recv_exact(sock: socket.socket, size: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < size:
        try:
            chunk = sock.recv(size - len(buf))
        except (ConnectionError, OSError):
            return None
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


class _VideoClient:
    __slots__ = ("sock", "queue", "addr", "alive", "waiting_keyframe",
                 "credits", "credit_event", "sent_times", "acks", "lat_sum")

    def __init__(self, sock: socket.socket, addr) -> None:
        self.sock = sock
        self.addr = addr
        # Un solo frame en vuelo: menos imagen vieja en la cola.
        self.queue: queue.Queue[bytes | None] = queue.Queue(maxsize=2)
        self.waiting_keyframe = False
        self.credits = 2
        self.credit_event = threading.Event()
        self.sent_times: deque[float] = deque()
        self.acks = 0
        self.lat_sum = 0.0
        self.alive = True


class VideoServer:
    def __init__(self, port: int, get_encoder, get_size, get_mode=None,
                 on_control=None, log=None) -> None:
        self.port = port
        self.get_encoder = get_encoder
        self.get_size = get_size
        self.get_mode = get_mode or (lambda: "mirror")
        self.on_control = on_control
        self.log = log or (lambda *_: None)
        self.sock: socket.socket | None = None
        self.thread: threading.Thread | None = None
        self.clients: set[_VideoClient] = set()
        self.lock = threading.Lock()
        self.running = False
        self.last_client = 0.0
        self._stat_t = time.monotonic()
        self._stat_frames = 0
        self._stat_bytes = 0
        self.fps_now = 0.0
        self.mbps_now = 0.0

    def start(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", self.port))
        self.sock.listen(4)
        self.running = True
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.running = False
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        with self.lock:
            clients = list(self.clients)
            self.clients.clear()
        for client in clients:
            client.alive = False
            try:
                client.queue.put_nowait(None)
            except Exception:
                pass
            try:
                client.sock.close()
            except Exception:
                pass

    @property
    def count(self) -> int:
        with self.lock:
            return len(self.clients)

    # ------------------------------------------------------------------ aceptar
    def _accept(self) -> None:
        while self.running and self.sock:
            try:
                conn, addr = self.sock.accept()
            except OSError:
                return
            except Exception:
                continue
            threading.Thread(target=self._serve, args=(conn, addr), daemon=True).start()

    def _serve(self, conn: socket.socket, addr) -> None:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        conn.settimeout(20)
        mode = self.get_mode()
        enc = None
        if mode == "mirror":
            enc = self.get_encoder(start=True)
            if enc is None:
                conn.close()
                return
            if not enc.wait_config(8):
                self.log("video: el codificador no entrego configuracion")
                conn.close()
                return
        w, h = self.get_size()
        desc = {"t": "cfg", "ver": PROTO_VERSION, "mode": mode, "w": w, "h": h,
                "ts": time.time_ns() // 1000}
        if enc is not None:
            desc.update({
                "fps": enc.fps, "codec": enc.codec,
                "avcc": base64.b64encode(enc.avcc or b"").decode("ascii"),
                "sps": base64.b64encode(enc.sps or b"").decode("ascii"),
                "pps": base64.b64encode(enc.pps or b"").decode("ascii"),
            })
        payload = json.dumps(desc).encode("utf-8")
        try:
            conn.sendall(VIDEO_MAGIC + bytes((PROTO_VERSION,))
                         + FRAME_HEADER.pack(len(payload)) + payload)
            # Solo el ultimo IDR: garantiza arranque sin enviar todo el GOP
            # (antes eso era hasta 1s de imagen vieja y retrasaba la vista).
            key = enc.cached_key() if enc is not None else None
            if key is not None:
                conn.sendall(FRAME_HEADER.pack(len(key)) + key)
        except Exception:
            conn.close()
            return
        client = _VideoClient(conn, addr)
        with self.lock:
            self.clients.add(client)
        self.last_client = time.monotonic()
        self.log(f"video: cliente conectado ({self.count}, modo {mode})")
        # hilo lector: detecta desconexiones y comandos del cliente
        reader = threading.Thread(target=self._read_from_client,
                                  args=(conn, client), daemon=True)
        reader.start()
        try:
            while client.alive:
                if client.credits <= 0:
                    client.credit_event.wait(timeout=0.5)
                    client.credit_event.clear()
                    continue
                try:
                    msg = client.queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                if msg is None:
                    break
                conn.sendall(FRAME_HEADER.pack(len(msg)) + msg)
                client.sent_times.append(
                    (int.from_bytes(msg[1:9], "little"), time.monotonic()))
                client.credits -= 1
                if msg[:1] == b"\xfe":
                    client.credits += 1
                    continue
                with self.lock:
                    self._stat_frames += 1
                    self._stat_bytes += len(msg)
                    now = time.monotonic()
                    dt = now - self._stat_t
                    if dt >= 1.0:
                        self.fps_now = self._stat_frames / dt
                        self.mbps_now = self._stat_bytes * 8 / dt / 1_000_000
                        self._stat_t = now
                        self._stat_frames = 0
                        self._stat_bytes = 0
        except Exception:
            pass
        finally:
            client.alive = False
            with self.lock:
                self.clients.discard(client)
            try:
                conn.close()
            except Exception:
                pass
            self.log(f"video: cliente desconectado ({self.count})")

    def _read_from_client(self, conn: socket.socket, client: _VideoClient) -> None:
        try:
            while client.alive:
                # select() espera sin imponer timeout al socket, que comparte
                # el hilo que hace sendall().
                readable, _, _ = select.select([conn], [], [], 1.0)
                if not readable:
                    continue
                header = recv_exact(conn, 4)
                if not header:
                    break
                size = FRAME_HEADER.unpack(header)[0]
                if size <= 0 or size > 65536:
                    break
                raw = recv_exact(conn, size)
                if not raw:
                    break
                if raw[:1] == b"\x7f":       # ACK de recepcion (credito)
                    while len(client.sent_times) > 8:
                        client.sent_times.popleft()
                    client.credits = min(client.credits + 1, 2)
                    client.credit_event.set()
                elif raw[:1] == b"\x7e" and len(raw) >= 9:
                    # El cliente ya renderizo ese frame: latencia real.
                    seq = int.from_bytes(raw[1:9], "little")
                    for i, (sent_seq, sent_at) in enumerate(client.sent_times):
                        if sent_seq == seq:
                            elapsed = (time.monotonic() - sent_at) * 1000
                            if 0 <= elapsed < 2000:
                                client.acks += 1
                                client.lat_sum += elapsed
                                if client.acks % 120 == 0:
                                    self.log(f"video: latencia real media "
                                             f"{client.lat_sum / client.acks:.0f} ms "
                                             f"({client.acks} frames)")
                            del client.sent_times[i]
                            break
                elif raw[:1] == b"\xfe" and self.on_control:
                    try:
                        self.on_control(json.loads(raw[1:].decode("utf-8")))
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            client.alive = False
            try:
                client.queue.put_nowait(None)
            except Exception:
                pass

    def broadcast_control(self, data: dict) -> None:
        """Envia un mensaje de control (cambio de modo) a todos los clientes."""
        payload = b"\xfe" + json.dumps(data).encode("utf-8")
        with self.lock:
            clients = list(self.clients)
        for client in clients:
            if not client.alive:
                continue
            try:
                while True:
                    client.queue.get_nowait()
            except queue.Empty:
                pass
            try:
                client.queue.put_nowait(payload)
            except queue.Full:
                pass

    # ------------------------------------------------------------------ broadcast
    def broadcast(self, msg: bytes, key: bool) -> None:
        with self.lock:
            clients = list(self.clients)
        for client in clients:
            if not client.alive:
                continue
            if key:
                # An IDR resets decoder history; discard queued deltas so the
                # client resumes from the newest complete frame.
                while True:
                    try:
                        client.queue.get_nowait()
                    except queue.Empty:
                        break
                client.waiting_keyframe = False
            elif client.waiting_keyframe:
                continue
            try:
                client.queue.put_nowait(msg)
            except queue.Full:
                # Dropping an arbitrary H.264 delta frame can corrupt later
                # frames. Drop the backlog and resume at the next IDR instead.
                while True:
                    try:
                        client.queue.get_nowait()
                    except queue.Empty:
                        break
                client.waiting_keyframe = True


class InputServer:
    def __init__(self, port: int, on_pen, on_hello=None, on_leave=None,
                 log=None) -> None:
        self.port = port
        self.on_pen = on_pen
        self.on_hello = on_hello
        self.on_leave = on_leave
        self.log = log or (lambda *_: None)
        self.sock: socket.socket | None = None
        self.thread: threading.Thread | None = None
        self.running = False
        self.connected = False
        self.info: dict = {}
        self.events = 0
        self._times: deque[float] = deque(maxlen=240)
        self._lock = threading.Lock()

    def start(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", self.port))
        self.sock.listen(2)
        self.running = True
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.running = False
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass

    @property
    def hz(self) -> float:
        with self._lock:
            if len(self._times) < 2:
                return 0.0
            span = self._times[-1] - self._times[0]
            return (len(self._times) - 1) / span if span > 0 else 0.0

    def _keepalive(self, conn: socket.socket) -> None:
        while self.running:
            try:
                conn.sendall(b"\x00")
            except OSError:
                return
            time.sleep(2.0)

    def _accept(self) -> None:
        while self.running and self.sock:
            try:
                conn, addr = self.sock.accept()
            except OSError:
                return
            except Exception:
                continue
            threading.Thread(target=self._serve, args=(conn, addr), daemon=True).start()

    def _serve(self, conn: socket.socket, addr) -> None:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(10)
        try:
            header = recv_exact(conn, 4)
            if not header:
                return
            size = FRAME_HEADER.unpack(header)[0]
            if size <= 0 or size > 65536:
                return
            raw = recv_exact(conn, size)
            if not raw:
                return
            info = json.loads(raw.decode("utf-8"))
            if info.get("t") != "hello":
                return
            self.info = info
            self.connected = True
            self.log("lapiz: app conectada "
                     f"({info.get('w')}x{info.get('h')}, "
                     f"modelo {info.get('model', '?')})")
            if self.on_hello:
                self.on_hello(info)
            conn.settimeout(None)
            # keepalive: la APK detecta cierre remoto y se reconecta sola
            threading.Thread(target=self._keepalive, args=(conn,),
                             daemon=True).start()
            while self.running:
                raw = recv_exact(conn, PEN_STRUCT.size)
                if not raw:
                    break
                typ, tool, buttons, x, y, pressure, tx, ty, orient, ts = \
                    PEN_STRUCT.unpack(raw)
                if typ == 4:
                    if self.on_leave:
                        self.on_leave()
                    continue
                if typ in (1, 2, 3):
                    with self._lock:
                        self._times.append(time.monotonic())
                    self.events += 1
                    self.on_pen(typ, tool, buttons, x, y, pressure, tx, ty,
                                orient, ts)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass
            self.connected = False
            self.info = {}
            if self.on_leave:
                self.on_leave()
            self.log("lapiz: app desconectada")
