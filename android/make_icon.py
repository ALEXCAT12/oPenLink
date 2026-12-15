#!/usr/bin/env python3
"""Genera los iconos desde el logo ArtCraft de oPenLink con esquinas transparentes."""
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / "assets" / "openlink-logo.png"
SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def transparent_corners(logo: Image.Image) -> Image.Image:
    """Quita el fondo blanco de las esquinas; deja el cuadrado azul redondeado."""
    img = logo.convert("RGBA")
    s = img.width
    px = img.load()
    # Radio del redondeo del logo original (~12% del lado).
    radius = int(s * 0.12)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, s - 1, s - 1), radius=radius, fill=255)
    img.putalpha(mask)
    # Recuperamos el blanco del pincel dentro del area azul: el plano del
    # logo ya trae ese blanco, solo fue enmascarado fuera del redondeo.
    return img


def main() -> None:
    logo = transparent_corners(Image.open(SOURCE))
    for folder, size in SIZES.items():
        path = HERE / "res" / f"mipmap-{folder}"
        path.mkdir(parents=True, exist_ok=True)
        logo.resize((size, size), Image.LANCZOS).save(path / "ic_launcher.png")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    logo.resize((256, 256), Image.LANCZOS).save(dist / "penlink.png")
    print("iconos oPenLink con esquinas transparentes listos")


if __name__ == "__main__":
    main()
