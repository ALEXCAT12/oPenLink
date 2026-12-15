# SPDX-License-Identifier: GPL-3.0-only
"""Dispositivo uinput que representa la tablet y traduce coordenadas normalizadas."""
from __future__ import annotations

import evdev
from evdev import AbsInfo, UInput, ecodes as e

K = 32767                 # rango absoluto interno de X
PRESSURE_MAX = 16384
RES = 100                 # unidades/mm
# libinput decide contacto por ABS_PRESSURE (umbral de unos pocos %), no por
# BTN_TOUCH. Elevamos el suelo para que los trazos suaves tambien escriban.
TIP_FLOOR = 0.06


class VirtualTablet:
    """Tableta grafica virtual con presion, inclinacion, hover y goma."""

    def __init__(self, bbox: tuple[int, int, int, int],
                 name: str = "oPenLink Huawei MatePad") -> None:
        _, _, bw, bh = bbox
        self.max_y = int(K * bh / bw) if bw else K
        cap = {
            e.EV_KEY: [
                e.BTN_TOOL_PEN, e.BTN_TOOL_RUBBER, e.BTN_TOUCH,
                e.BTN_STYLUS, e.BTN_STYLUS2,
            ],
            e.EV_ABS: [
                (e.ABS_X, AbsInfo(0, 0, K, 0, 0, RES)),
                (e.ABS_Y, AbsInfo(0, 0, self.max_y, 0, 0, RES)),
                (e.ABS_PRESSURE, AbsInfo(0, 0, PRESSURE_MAX, 0, 0, 0)),
                (e.ABS_TILT_X, AbsInfo(0, -90, 90, 0, 0, 0)),
                (e.ABS_TILT_Y, AbsInfo(0, -90, 90, 0, 0, 0)),
                (e.ABS_DISTANCE, AbsInfo(0, 0, 100, 0, 0, 0)),
            ],
        }
        self.dev = UInput(cap, name=name, vendor=0x12d1, product=0x107e,
                          version=1, bustype=e.BUS_USB,
                          input_props=[e.INPUT_PROP_DIRECT])
        self.pen = False
        self.eraser = False
        self.touching = False
        self.btn1 = False
        self.btn2 = False

    def emit(self, u: float, v: float, pressure: float, tilt_x: float,
             tilt_y: float, touching: bool, buttons: int, eraser: bool) -> None:
        u = min(max(u, 0.0), 1.0)
        v = min(max(v, 0.0), 1.0)
        ax = int(round(u * K))
        ay = int(round(v * self.max_y))
        tilt_x = int(round(min(max(tilt_x, -90.0), 90.0)))
        tilt_y = int(round(min(max(tilt_y, -90.0), 90.0)))

        # BTN_STYLUS_PRIMARY=32 / SECONDARY=64 en Android
        btn1 = bool(buttons & 32)
        btn2 = bool(buttons & 64) or bool(buttons & 2)

        dev = self.dev
        tool_key = e.BTN_TOOL_RUBBER if eraser else e.BTN_TOOL_PEN

        if not self.pen:
            # Proximidad: frame propio, con presion 0. Si el lapiz llega ya
            # apoyado y metemos presion en el mismo SYN, libinput toma esa
            # presion como reposo y se pierde el inicio del trazo.
            dev.write(e.EV_ABS, e.ABS_X, ax)
            dev.write(e.EV_ABS, e.ABS_Y, ay)
            dev.write(e.EV_ABS, e.ABS_PRESSURE, 0)
            dev.write(e.EV_ABS, e.ABS_TILT_X, tilt_x)
            dev.write(e.EV_ABS, e.ABS_TILT_Y, tilt_y)
            dev.write(e.EV_KEY, tool_key, 1)
            dev.write(e.EV_KEY, e.BTN_TOUCH, 0)
            dev.write(e.EV_ABS, e.ABS_DISTANCE, 50)
            dev.syn()
            self.pen = True
            self.eraser = eraser
            self.touching = False
        elif eraser != self.eraser:
            # Soltar la herramienta anterior antes de anunciar la nueva.
            dev.write(e.EV_ABS, e.ABS_PRESSURE, 0)
            dev.write(e.EV_KEY, e.BTN_TOUCH, 0)
            dev.write(e.EV_KEY, e.BTN_TOOL_PEN if self.eraser else e.BTN_TOOL_RUBBER, 0)
            dev.syn()
            dev.write(e.EV_KEY, tool_key, 1)
            dev.syn()
            self.eraser = eraser
            self.touching = False

        # Presion efectiva con suelo: deja pasar los apoyos muy suaves.
        if touching:
            pres = int(round((TIP_FLOOR + (1.0 - TIP_FLOOR)
                              * min(max(pressure, 0.0), 1.0)) * PRESSURE_MAX))
        else:
            pres = 0
        dev.write(e.EV_ABS, e.ABS_X, ax)
        dev.write(e.EV_ABS, e.ABS_Y, ay)
        dev.write(e.EV_ABS, e.ABS_PRESSURE, pres)
        dev.write(e.EV_ABS, e.ABS_TILT_X, tilt_x)
        dev.write(e.EV_ABS, e.ABS_TILT_Y, tilt_y)
        dev.write(e.EV_ABS, e.ABS_DISTANCE, 0 if touching else 50)
        dev.write(e.EV_KEY, e.BTN_TOUCH, 1 if touching else 0)
        dev.write(e.EV_KEY, e.BTN_STYLUS, 1 if btn1 else 0)
        dev.write(e.EV_KEY, e.BTN_STYLUS2, 1 if btn2 else 0)
        dev.syn()
        self.touching = touching
        self.btn1, self.btn2 = btn1, btn2

    def leave(self) -> None:
        if not self.pen:
            return
        self.dev.write(e.EV_KEY, e.BTN_TOUCH, 0)
        self.dev.write(e.EV_KEY, e.BTN_STYLUS, 0)
        self.dev.write(e.EV_KEY, e.BTN_STYLUS2, 0)
        tool_key = e.BTN_TOOL_RUBBER if self.eraser else e.BTN_TOOL_PEN
        self.dev.write(e.EV_KEY, tool_key, 0)
        self.dev.syn()
        self.pen = False
        self.eraser = False
        self.touching = False

    def close(self) -> None:
        try:
            self.leave()
        finally:
            self.dev.close()
