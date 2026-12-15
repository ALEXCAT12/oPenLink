# SPDX-License-Identifier: GPL-3.0-only
"""Separacion y ensamblado de unidades H.264 (Annex B -> AVCC)."""
from __future__ import annotations

import struct
import time


class AnnexBParser:
    """Convierte un flujo Annex B incremental en unidades NAL completas."""

    def __init__(self) -> None:
        self.buf = b""

    def feed(self, data: bytes) -> list[bytes]:
        self.buf += data
        out: list[bytes] = []
        while True:
            i = self.buf.find(b"\x00\x00\x01")
            if i < 0:
                if len(self.buf) > 8:
                    self.buf = self.buf[-4:]
                break
            j = self.buf.find(b"\x00\x00\x01", i + 3)
            if j < 0:
                if i > 0:
                    self.buf = self.buf[i:]
                if len(self.buf) > 8_000_000:
                    self.buf = self.buf[-4:]
                break
            end = j
            if end > i + 3 and self.buf[end - 1] == 0:
                end -= 1
            out.append(self.buf[i + 3:end])
            self.buf = self.buf[j:]
        return out


class H264Assembler:
    """Agrupa NALs en access units listos para MediaCodec (AVCC)."""

    def __init__(self) -> None:
        self.sps: bytes | None = None
        self.pps: bytes | None = None
        self.codec: str | None = None
        self.avcc: bytes | None = None
        self.seen_aud = False
        self.cur: list[bytes] | None = None
        self.cur_ts = 0
        self.cur_key = False
        self.on_config = None
        self.on_access_unit = None

    def reset_stream(self) -> None:
        self.sps = self.pps = self.codec = self.avcc = None
        self.seen_aud = False
        self.cur = None
        self.cur_ts = 0
        self.cur_key = False

    def feed(self, data: bytes) -> list[bytes]:
        parser = getattr(self, "_parser", None)
        if parser is None:
            parser = self._parser = AnnexBParser()
        for nal in parser.feed(data):
            self._on_nal(nal)
        return []

    def _update_config(self) -> None:
        if not self.sps or not self.pps or self.avcc:
            return
        sps, pps = self.sps, self.pps
        if len(sps) < 4:
            return
        prof, cons, lvl = sps[1], sps[2], sps[3]
        self.codec = f"avc1.{prof:02x}{cons:02x}{lvl:02x}"
        self.avcc = b"".join((
            b"\x01", bytes((prof, cons, lvl)), b"\xff", b"\xe1",
            len(sps).to_bytes(2, "big"), sps,
            b"\x01", len(pps).to_bytes(2, "big"), pps,
        ))
        if self.on_config:
            self.on_config(self.codec, self.avcc, sps, pps)

    def _on_nal(self, nal: bytes) -> None:
        if not nal:
            return
        typ = nal[0] & 0x1F
        now = time.monotonic_ns() // 1000
        if typ == 9:                       # AUD: delimita access unit
            self.seen_aud = True
            self._flush()
            self.cur = []
            self.cur_ts = now
            self.cur_key = False
            return
        if typ == 7:
            self.sps = nal
            self._update_config()
        elif typ == 8:
            self.pps = nal
            self._update_config()
        elif typ not in (1, 5, 6):
            return
        if self.cur is None:
            self.cur = []
            self.cur_ts = now
            self.cur_key = False
        self.cur.append(nal)
        if typ == 5:
            self.cur_key = True
        # VAAPI no emite AUD y manda una slice por frame
        if typ in (1, 5) and not self.seen_aud:
            self._flush()

    def _flush(self) -> None:
        au = self.cur
        key = self.cur_key
        ts = self.cur_ts
        self.cur = None
        self.cur_key = False
        if not au or not self.avcc:
            return
        payload = b"".join(
            struct.pack(">I", len(nal)) + nal
            for nal in au if (nal[0] & 0x1F) in (1, 5, 6)
        )
        if payload and self.on_access_unit:
            self.on_access_unit(key, ts, payload)
