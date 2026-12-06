"""Build compact, smooth animated GIFs from a sequence of Blue Marble frames."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
)


def _load_font(px: int):
    for fp in _FONT_CANDIDATES:
        if Path(fp).exists():
            return ImageFont.truetype(fp, px)
    return ImageFont.load_default()


def _add_label(img: Image.Image, text: str) -> Image.Image:
    """Stamp a subtle dark-glass timestamp pill in the lower-left corner."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = _load_font(max(13, round(base.width * 0.021)))
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 12, 7
    margin = max(12, round(base.width * 0.02))
    x0 = margin
    y0 = base.height - margin - th - 2 * pad_y
    x1 = x0 + tw + 2 * pad_x
    y1 = y0 + th + 2 * pad_y
    draw.rounded_rectangle((x0, y0, x1, y1), radius=10, fill=(5, 10, 22, 196), outline=(148, 189, 255, 95), width=1)
    draw.text((x0 + pad_x - bbox[0], y0 + pad_y - bbox[1]), text, font=font, fill=(238, 244, 255, 255))
    return Image.alpha_composite(base, overlay).convert("RGB")


def _quantize_preserving_yellow(im: Image.Image) -> Image.Image:
    """Quantize an RGB image to 256 colors while guaranteeing crisp golden-yellow entries."""
    q = im.quantize(colors=252, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal = list(q.getpalette() or [])
    pal.extend([0] * (768 - len(pal)))
    # Reserve the last 4 slots for the thin yellow Hawaiian Islands outline shades
    reserved = [(255, 224, 72), (235, 200, 62), (185, 160, 58), (120, 110, 52)]
    for i, rgb in enumerate(reserved):
        idx = (252 + i) * 3
        pal[idx : idx + 3] = rgb
    ref = Image.new("P", (1, 1))
    ref.putpalette(pal[:768])
    return im.quantize(palette=ref, dither=Image.Dither.FLOYDSTEINBERG)


def save_gif(
    images: list[Image.Image | Path | str],
    path: Path | str,
    *,
    labels: list[str] | None = None,
    size: int = 768,
    duration_ms: int = 950,
    pause_last_ms: int | None = 1600,
    loop: int = 0,
) -> Path:
    """Save a list of PIL images (or paths) as a palette-optimized animated GIF."""
    if not images:
        raise ValueError("save_gif needs at least one frame")

    frames: list[Image.Image] = []
    for idx, item in enumerate(images):
        im = Image.open(item).convert("RGB") if isinstance(item, (str, Path)) else item.convert("RGB")
        if size and (im.width != size or im.height != size):
            im = im.resize((size, size), Image.LANCZOS)
        if labels and idx < len(labels) and labels[idx]:
            im = _add_label(im, labels[idx])
        frames.append(_quantize_preserving_yellow(im))

    durations = [duration_ms] * len(frames)
    if pause_last_ms and len(durations) > 1:
        durations[-1] = pause_last_ms

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        out,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=loop,
        optimize=True,
        disposal=2,
    )
    return out
