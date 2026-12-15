# SPDX-License-Identifier: GPL-3.0-only
"""Captura de pantalla y codificacion H.264 con wf-recorder."""
from __future__ import annotations

import shutil
import subprocess
import threading
import time

from .h264 import H264Assembler

GOP_MAX_BYTES = 6_000_000


class Encoder:
    """Ejecuta wf-recorder y entrega access units H.264 (AVCC) ya listos."""

    def __init__(self, output: str | None, fps: int = 60, qp: int = 26,
                 encoder: str = "auto", on_frame=None, on_config=None,
                 log=None) -> None:
        self.output = output
        self.fps = max(5, min(int(fps), 120))
        self.qp = max(1, min(int(qp), 51))
        self.encoder = encoder
        self.on_frame = on_frame
        self.on_config = on_config
        self.log = log or (lambda *_: None)
        self.proc: subprocess.Popen | None = None
        self.thread: threading.Thread | None = None
        self.assembler = H264Assembler()
        self.assembler.on_config = self._config
        self.assembler.on_access_unit = self._access_unit
        self.codec: str | None = None
        self.avcc: bytes | None = None
        self.sps: bytes | None = None
        self.pps: bytes | None = None
        self.config_event = threading.Event()
        self.used: str | None = None
        self.frames = 0
        self.gop: list[bytes] = []
        self.gop_bytes = 0
        self.last_key: bytes | None = None
        self.seq = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._stats_lock = threading.Lock()
        self._stat_t = time.monotonic()
        self._stat_frames = 0
        self._stat_bytes = 0
        self.fps_now = 0.0
        self.mbps_now = 0.0
        self.error = ""

    # ------------------------------------------------------------------ control
    @property
    def running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def start(self) -> bool:
        if self.running:
            return True
        self._stop.clear()
        self.config_event.clear()
        with self._lock:
            self.codec = self.avcc = self.sps = self.pps = None
            self.assembler._parser = None
            self.assembler.reset_stream()
            self.gop = []
            self.gop_bytes = 0
            self.last_key = None
            self.frames = 0
            self.seq = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        if self.thread:
            self.thread.join(timeout=4)
        self.proc = None

    def wait_config(self, timeout: float = 8.0) -> bool:
        return self.config_event.wait(timeout)

    # ---------------------------------------------------------------- ejecucion
    def _cmd(self, enc: str) -> list[str]:
        # GOP corto: un cliente nuevo espera como maximo 1/4 s a su primer IDR.
        gop = str(max(1, self.fps // 4))
        base = ["-r", str(self.fps), "-D", "-b", "0", "-m", "h264",
                "-f", "/dev/stdout"]
        if self.output:
            base += ["-o", self.output]
        if enc == "vaapi":
            return [
                "wf-recorder", "-c", "h264_vaapi", "-d", "/dev/dri/renderD128",
                "-p", "rc_mode=CQP", "-p", f"qp={self.qp}", "-p", f"g={gop}",
                "-p", "async_depth=1", "-F", "scale_vaapi=format=nv12",
            ] + base
        return [
            "wf-recorder", "-c", "libx264",
            "-p", "preset=ultrafast", "-p", "tune=zerolatency",
            "-p", f"crf={max(10, min(self.qp - 2, 40))}",
            "-p", f"g={gop}", "-p", "slices=1", "-p", "aud=1",
        ] + base

    def _run(self) -> None:
        if not shutil.which("wf-recorder"):
            self.error = "wf-recorder no esta instalado"
            self.log(self.error)
            return
        encs = [self.encoder] if self.encoder in ("vaapi", "x264") else ["vaapi", "x264"]
        for enc in encs:
            if self._stop.is_set():
                return
            try:
                proc = subprocess.Popen(
                    self._cmd(enc), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, bufsize=0,
                )
            except Exception as exc:
                self.error = f"no pude lanzar wf-recorder: {exc}"
                continue
            self.proc = proc
            self.used = enc
            threading.Thread(target=self._drain_err, args=(proc,), daemon=True).start()
            got = False
            t0 = time.monotonic()
            while not self._stop.is_set():
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                self.assembler.feed(chunk)
                if self.config_event.is_set() and not got:
                    got = True
                    self.log(f"video: encoder {enc} ({self.fps} fps, qp {self.qp})")
                if not got and time.monotonic() - t0 > 5:
                    break
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    proc.kill()
            if self._stop.is_set():
                return
            if got:
                self.error = "el codificador se detuvo"
                self.log(self.error)
                return
            self.error = f"{enc} no arranco"
            self.log(f"video: {enc} fallo, probando el siguiente")
        self.log(f"video: sin codificador ({self.error})")

    def _drain_err(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stderr:
                text = line.decode("utf-8", "replace").strip()
                if text and ("error" in text.lower() or "failed" in text.lower()):
                    self.error = text[:200]
        except Exception:
            pass

    # ------------------------------------------------------------------ eventos
    def _config(self, codec: str, avcc: bytes, sps: bytes, pps: bytes) -> None:
        self.codec, self.avcc, self.sps, self.pps = codec, avcc, sps, pps
        self.config_event.set()

    def _access_unit(self, key: bool, ts: int, payload: bytes) -> None:
        if not self.avcc:
            return
        msg = bytes((1 if key else 0,)) + self.seq.to_bytes(8, "little") + payload
        self.seq += 1
        self.frames += 1
        with self._lock:
            if key:
                self.gop = []
                self.gop_bytes = 0
                self.last_key = msg
            if self.gop is not None:
                self.gop.append(msg)
                self.gop_bytes += len(msg)
                if self.gop_bytes > GOP_MAX_BYTES:
                    self.gop = []
                    self.gop_bytes = 0
        with self._stats_lock:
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
        if self.on_frame:
            self.on_frame(msg, key)

    def cached_key(self) -> bytes | None:
        with self._lock:
            return self.last_key

    def cached_gop(self) -> list[bytes]:
        with self._lock:
            return list(self.gop)
