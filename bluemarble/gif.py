"""Build compact, smooth animated GIFs from a sequence of Blue Marble frames."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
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


def save_mp4(
    images: list[Image.Image | Path | str],
    path: Path | str,
    *,
    labels: list[str] | None = None,
    size: int = 1024,
    hold_s: float = 0.7,
    fade_s: float = 0.2,
    pause_last_s: float = 1.4,
    fps: int = 30,
    crf: int = 20,
) -> Path:
    """Encode a list of frames into a browser-ready H.264 MP4 with optional smooth dissolves.

    Uses ``ffmpeg`` (``libx264``, ``yuv420p``, ``+faststart``) for true 24-bit color
    and instant web autoplay.
    """
    if not images:
        raise ValueError("save_mp4 needs at least one frame")
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required to encode MP4 videos")

    # Even dimensions are required by yuv420p
    if size and size % 2:
        size += 1

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        pngs: list[Path] = []
        for idx, item in enumerate(images):
            im = Image.open(item).convert("RGB") if isinstance(item, (str, Path)) else item.convert("RGB")
            if size and (im.width != size or im.height != size):
                im = im.resize((size, size), Image.LANCZOS)
            if labels and idx < len(labels) and labels[idx]:
                im = _add_label(im, labels[idx])
            p = tmp_dir / f"frame_{idx:03d}.png"
            im.save(p)
            pngs.append(p)

        n = len(pngs)
        cmd = ["ffmpeg", "-y", "-loglevel", "error"]
        if n == 1 or fade_s <= 0:
            for p in pngs:
                cmd += ["-loop", "1", "-t", f"{hold_s:.3f}", "-i", str(p)]
            concat = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0,format=yuv420p[v]"
            cmd += ["-filter_complex", concat, "-map", "[v]"]
        else:
            # Each clip lasts hold_s + fade_s (last clip lasts pause_last_s + fade_s) so xfade overlaps cleanly
            for i, p in enumerate(pngs):
                dur = (pause_last_s if i == n - 1 else hold_s) + fade_s
                cmd += ["-loop", "1", "-t", f"{dur:.3f}", "-framerate", str(fps), "-i", str(p)]
            filters = []
            prev = "[0:v]"
            offset = 0.0
            for i in range(1, n):
                offset += hold_s
                nxt = f"[v{i}]" if i < n - 1 else "[vout]"
                filters.append(f"{prev}[{i}:v]xfade=transition=fade:duration={fade_s:.3f}:offset={offset:.3f}{nxt}")
                prev = nxt
            filters.append("[vout]format=yuv420p[v]")
            cmd += ["-filter_complex", ";".join(filters), "-map", "[v]"]

        cmd += [
            "-c:v", "libx264",
            "-preset", "slow",
            "-crf", str(crf),
            "-r", str(fps),
            "-movflags", "+faststart",
            str(out),
        ]
        subprocess.run(cmd, check=True)
    return out
