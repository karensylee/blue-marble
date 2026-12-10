#!/usr/bin/env python3
"""Build the pixel-distortion figures for docs/ (GitHub Pages "Pixel Distortion" section).

Outputs to ``docs/img/distortion/``:
  * ``{himawari,goes,composite}.jpg``          bare true-color disks (1400 px)
  * ``{himawari,goes,composite}_overlay.webp`` transparent red distortion overlays, pixel-aligned
  * ``{himawari,goes,composite}_annotated.png`` static annotated figures with colorbars
  * ``geometry.png``, ``curves.png``, ``blend_panels.png``, ``triptych.jpg``
and ``docs/distortion.json`` (instrument specs, location error budget, coverage stats).

Native single-satellite disks need the granules for ``--when`` (downloaded and
cached on first run); the composite reuses the gallery JPEG for that frame.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

from bluemarble.composite import GEO_ALT_KM, make_single_satellite, native_area, target_area
from bluemarble.distortion import (
    INSTRUMENTS,
    central_angle,
    central_angle_for_vza,
    composite_distortion,
    footprint_factors,
    ifov_urad,
    location_report,
    parallax_shift_km,
)

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
OUT = DOCS / "img" / "distortion"
CACHE = Path.home() / ".cache" / "bluemarble" / "figures"

SURFACE = "#0d1426"
PAGE = "#050811"
TEXT = "#e6eefb"
MUTED = "#98abc9"
GRID = "#24324d"
SERIES = ["#338ced", "#e76624", "#00a888"]
SEAM = "#5ee7ff"
RED_LO, RED_HI = "#ff8a73", "#e3171b"
AREA_LEVELS = [1.25, 2, 4, 8]

LOCATIONS = {
    "Honolulu, Hawaiʻi": (-157.86, 21.31),
    "Composite centre (178.25°W, 0°)": (-178.25, 0.0),
    "Tahiti": (-149.57, -17.65),
    "Auckland": (174.76, -36.85),
    "Guam": (144.79, 13.44),
    "Tokyo": (139.69, 35.68),
    "Kamchatka (M8.8 epicentre)": (160.4, 52.5),
    "Anchorage": (-149.9, 61.2),
    "Los Angeles": (-118.24, 34.05),
}


# --------------------------------------------------------------------------- helpers
def overlay_color(s):
    """Overlay colour and opacity for normalised distortion ``s`` (0 = nadir, 1 = 8× area)."""
    from matplotlib.colors import to_rgb

    s = np.asarray(s, dtype=np.float64)
    lo, hi = np.array(to_rgb(RED_LO)), np.array(to_rgb(RED_HI))
    return lo + (hi - lo) * s[..., None], 0.9 * s**1.5


def red_cmap():
    """The overlay as seen over a dark background, so colorbars match the overlays exactly."""
    from matplotlib.colors import ListedColormap, to_rgb

    rgb, alpha = overlay_color(np.linspace(0, 1, 256))
    bg = np.array(to_rgb("#111827"))
    cmap = ListedColormap(bg + (rgb - bg) * alpha[:, None], name="distortion_red")
    cmap.set_bad((0, 0, 0, 0))
    return cmap


def area_colorbar(fig, mappable, cax=None, ax=None, **kw):
    from matplotlib.ticker import NullLocator

    cb = fig.colorbar(mappable, cax=cax, ax=ax, orientation="horizontal", ticks=[1, 2, 4, 8], **kw)
    cb.ax.xaxis.set_minor_locator(NullLocator())
    cb.ax.set_xticklabels(["1× (nadir)", "2×", "4×", "≥8×"])
    cb.ax.tick_params(colors=MUTED, labelsize=8.5)
    cb.outline.set_edgecolor(GRID)
    return cb


def orange_cmap():
    from matplotlib.colors import LinearSegmentedColormap

    cmap = LinearSegmentedColormap.from_list("parallax_orange", ["#1c1510", "#6b2f12", "#e76624", "#ffb07a", "#ffe3cc"])
    cmap.set_bad((0, 0, 0, 0))
    return cmap


def style_axes(ax):
    ax.set_facecolor(SURFACE)
    for s in ax.spines.values():
        s.set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.xaxis.label.set_color(TEXT)
    ax.yaxis.label.set_color(TEXT)
    ax.grid(color=GRID, lw=0.6, alpha=0.8)


def lonlat(area):
    lon, lat = area.get_lonlats()
    ok = np.isfinite(lon) & (np.abs(lon) <= 360) & np.isfinite(lat) & (np.abs(lat) <= 90)
    return np.where(ok, lon, np.nan), np.where(ok, lat, np.nan), ok


def area_factor_native(area, satellite):
    lon, lat, ok = lonlat(area)
    _, _, f = footprint_factors(central_angle(lon, lat, INSTRUMENTS[satellite]["sublon"]))
    return np.where(ok, f, np.nan), ok


def strength(f):
    return np.clip(np.log2(np.nan_to_num(f, nan=64.0)) / 3.0, 0.0, 1.0)


def overlay_rgba(f, on_disk):
    """Transparent at nadir, opaque red at ≥ 8× pixel area."""
    rgb, alpha = overlay_color(strength(f))
    return np.dstack([rgb, np.where(on_disk, alpha, 0.0)]).astype(np.float32)


def save_overlay(f, on_disk, path, seam=None):
    """Write a pixel-aligned RGBA overlay with labelled iso-distortion contours."""
    import matplotlib.pyplot as plt

    n = f.shape[0]
    fig = plt.figure(figsize=(n / 100, n / 100), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.imshow(overlay_rgba(f, on_disk), interpolation="bilinear")
    cs = ax.contour(np.where(on_disk, f, np.nan), levels=AREA_LEVELS, colors="white", linewidths=1.1, alpha=0.85)
    ax.clabel(cs, fmt=lambda v: f"{v:g}× area", fontsize=n / 120, colors="white")
    if seam is not None:
        ax.contour(seam, levels=[0.5], colors=SEAM, linewidths=2.0, linestyles="--")
    ax.set_xlim(-0.5, n - 0.5)
    ax.set_ylim(n - 0.5, -0.5)
    tmp = path.with_suffix(".png")
    fig.savefig(tmp, transparent=True, dpi=100)
    plt.close(fig)
    Image.open(tmp).save(path, "WEBP", quality=82, method=6)
    tmp.unlink()


def to_pixel(area, lon, lat):
    col, row = area.get_array_indices_from_lonlat(lon, lat)
    return float(col), float(row)


# --------------------------------------------------------------------------- native renders
def native_rgb(satellite: str, when: str, tz: str, size: int, refresh: bool) -> tuple[np.ndarray, dict]:
    CACHE.mkdir(parents=True, exist_ok=True)
    stem = f"{satellite}_{when.replace(' ', 'T').replace(':', '')}_{size}"
    npz = CACHE / f"{stem}.npz"
    if npz.exists() and not refresh:
        d = np.load(npz, allow_pickle=True)
        return d["rgb"], d["meta"].item()
    comp = make_single_satellite(when, satellite, tz=tz, size=size, verbose=True)
    meta = {
        "himawari_scan": comp.himawari_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "goes_scan": comp.goes_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    rgb = comp.to_uint8()
    np.savez_compressed(npz, rgb=rgb, meta=np.array(meta, dtype=object))
    return rgb, meta


# --------------------------------------------------------------------------- figures
def fig_annotated(img, f, on_disk, area, title, subtitle, markers, path, seam=None):
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm

    fig = plt.figure(figsize=(8.6, 9.4), facecolor=PAGE)
    ax = fig.add_axes([0.03, 0.1, 0.94, 0.8])
    ax.set_axis_off()
    ax.imshow(img)
    ax.imshow(overlay_rgba(f, on_disk), interpolation="bilinear")
    cs = ax.contour(np.where(on_disk, f, np.nan), levels=AREA_LEVELS, colors="white", linewidths=0.9, alpha=0.85)
    ax.clabel(cs, fmt=lambda v: f"{v:g}×", fontsize=8.5, colors="white")
    if seam is not None:
        ax.contour(seam, levels=[0.5], colors=SEAM, linewidths=1.6, linestyles="--")
    for m in markers:
        c, r = to_pixel(area, m["lon"], m["lat"])
        ax.plot(c, r, marker=m.get("marker", "o"), ms=m.get("ms", 11), mfc="none", mec=m.get("color", "#ffd166"), mew=1.8)
        ax.annotate(
            m["text"], (c, r), xytext=m.get("offset", (14, -14)), textcoords="offset points",
            color=TEXT, fontsize=9, weight="bold",
            bbox={"boxstyle": "round,pad=0.35", "fc": "#050811cc", "ec": "#94bdff40"},
            arrowprops={"arrowstyle": "-", "color": m.get("color", "#ffd166"), "lw": 1.0, "shrinkB": 7},
        )
    fig.text(0.03, 0.955, title, color=TEXT, fontsize=15, weight="bold")
    fig.text(0.03, 0.925, subtitle, color=MUTED, fontsize=9.5)
    cax = fig.add_axes([0.2, 0.065, 0.6, 0.018])
    sm = plt.cm.ScalarMappable(norm=LogNorm(1, 8), cmap=red_cmap())
    area_colorbar(fig, sm, cax=cax)
    fig.text(0.5, 0.02, "Ground area of one pixel relative to the sub-satellite point (nadir)", color=MUTED,
             fontsize=9, ha="center")
    fig.savefig(path, dpi=130, facecolor=PAGE)
    plt.close(fig)


def fig_geometry(path):
    """Two-panel schematic: equatorial-plane geometry to scale, and the local footprint/parallax effect."""
    import matplotlib.pyplot as plt
    from matplotlib.patches import Arc, Circle, Polygon

    R, r = 1.0, 42164.16 / 6371.0
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(13.5, 6.4), facecolor=PAGE, gridspec_kw={"width_ratios": [1.1, 1]})
    for ax in (a1, a2):
        ax.set_facecolor(SURFACE)
        ax.set_aspect("equal")
        ax.set_axis_off()

    # (a) to scale, seen from below the South Pole so west is on the left as in the images; +y = 178.25°W
    def xy(lon_deg, rad):
        th = np.deg2rad(np.asarray(lon_deg) + 178.25 + 90.0)
        return -rad * np.cos(th), rad * np.sin(th)

    hawaii_lon = -157.86
    rep = location_report(hawaii_lon, 0.0)
    a1.add_patch(Circle((0, 0), R, fc="#16305c", ec="#56b4ff", lw=1.2, zorder=2))
    for key, color, ring in (("himawari", SERIES[0], 1.05), ("goes", SERIES[1], 1.11)):
        inst = INSTRUMENTS[key]
        lon0 = inst["sublon"]
        sx, sy = xy(lon0, r)
        horizon = np.degrees(np.arccos(R / r))
        for side in (-1, 1):
            hx, hy = xy(lon0 + side * horizon, R)
            a1.plot([sx, hx], [sy, hy], color=color, lw=0.8, ls=":", alpha=0.7)
        arc = np.linspace(lon0 - horizon, lon0 + horizon, 200)
        ax_, ay_ = xy(arc, R * ring)
        a1.plot(ax_, ay_, color=color, lw=3, solid_capstyle="round", zorder=3)
        nx, ny = xy(lon0, R)
        a1.plot([sx, nx], [sy, ny], color=color, lw=0.9, ls="--", alpha=0.7)
        px, py = xy(hawaii_lon, R)
        a1.plot([sx, px], [sy, py], color=color, lw=1.8)
        a1.plot(sx, sy, marker="s", ms=10, color=color)
        lon_txt = f"{abs(lon0):.1f}°{'E' if lon0 > 0 else 'W'}"
        a1.annotate(f"{inst['satellite']}  {lon_txt}\nVZA at 157.9°W, 0°: {rep[key]['vza_deg']:.0f}°",
                    (sx, sy), xytext=(0, 14), textcoords="offset points", ha="center", color=TEXT, fontsize=9,
                    weight="bold")
    px, py = xy(hawaii_lon, R)
    a1.plot(px, py, "o", ms=8, mfc="#ffd166", mec=PAGE, zorder=5)
    a1.annotate("157.9°W", (px, py), xytext=(-8, 8), textcoords="offset points", ha="right", color="#ffd166",
                fontsize=8.5, zorder=5)
    vx, vy = xy(-178.25, r)
    a1.plot(vx, vy, marker="s", ms=8, mfc="none", mec=MUTED, mew=1.4)
    a1.plot([vx, 0], [vy, R], color=MUTED, lw=0.8, ls="--")
    a1.annotate("composite's virtual viewpoint\n178.25°W, 35,786 km", (vx, vy), xytext=(0, 12),
                textcoords="offset points", ha="center", color=MUTED, fontsize=8.5)
    a1.set_xlim(-r * 0.98, r * 0.98)
    a1.set_ylim(-2.7, r * 1.16)
    a1.set_title("(a) Equatorial plane to scale, west on the left as in the images", color=TEXT, fontsize=11, loc="left")
    a1.text(-r * 0.95, -2.55, "Coloured arcs: each satellite's visible disk, out to its horizon 81.3° from nadir.\n"
            "Solid lines: lines of sight to Hawaiʻi's longitude on the equator (157.9°W, 0°). Dashed: lines to each nadir.\n"
            "GOES-18 looks down steeply; Himawari-9's line meets the curved surface at a grazing angle.",
            color=MUTED, fontsize=8.5, va="bottom")

    # (b) close-up, not to scale: the same angular pixel at nadir and at VZA 60°, plus cloud-top parallax
    th = np.deg2rad(60)
    top, w = 8.0, 1.0
    a2.set_xlim(-0.5, 13.0)
    a2.set_ylim(-2.2, 8.6)
    a2.fill_between([-0.5, 13.0], -2.2, 0, color="#16305c")
    a2.plot([-0.5, 13.0], [0, 0], color="#56b4ff", lw=2)
    a2.add_patch(Polygon([[0.8, top], [0.8 + w, top], [0.8 + w, 0], [0.8, 0]], fc="#94bdff", alpha=0.3, ec="#94bdff"))
    a2.plot([0.8, 0.8 + w], [-0.3, -0.3], color=TEXT, lw=2.5)
    a2.text(0.8 + w / 2, -0.6, "s₀\nnadir pixel", color=TEXT, ha="center", va="top", fontsize=9)

    x0, foot = 4.6, w / np.cos(th)
    dx = top * np.tan(th)
    a2.add_patch(Polygon([[x0 - dx, top], [x0 - dx + foot, top], [x0 + foot, 0], [x0, 0]],
                         fc="#e3171b", alpha=0.35, ec="#ff8a73"))
    a2.plot([x0, x0 + foot], [-0.3, -0.3], color="#ff8a73", lw=2.5)
    a2.text(x0 + foot / 2, -0.6, "s₀·(D/h)/cos VZA\n≈ 2.2× at VZA 60°", color=TEXT, ha="center", va="top", fontsize=9)
    a2.plot([x0 + foot, x0 + foot], [0, 3.2], color=MUTED, lw=0.9, ls=":")
    a2.add_patch(Arc((x0 + foot, 0), 4.2, 4.2, theta1=90, theta2=90 + 60, color=MUTED, lw=1))
    a2.text(x0 + foot - 1.35, 2.35, "VZA", color=MUTED, fontsize=9, ha="center")

    H, cx = 1.6, 8.6
    a2.add_patch(Polygon([[cx, 0], [cx + 1.3, 0], [cx + 1.3, H], [cx, H]], fc="#e6eefb", alpha=0.9, ec="none"))
    a2.text(cx + 0.65, H / 2, "cloud\ntop H", ha="center", va="center", color=PAGE, fontsize=8.5, weight="bold")
    a2.plot([cx - (top - H) * np.tan(th), cx], [top, H], color="#ffd166", lw=1.6)
    shift = H * np.tan(th)
    a2.plot([cx, cx + shift], [H, 0], color="#ffd166", lw=1.6, ls="--")
    a2.annotate("", xy=(cx + shift, -0.3), xytext=(cx, -0.3),
                arrowprops={"arrowstyle": "->", "color": "#ffd166", "lw": 1.8})
    a2.text(cx + shift / 2, -0.6, "parallax\nH·tan VZA", color="#ffd166", ha="center", va="top", fontsize=9)
    a2.text(-0.3, 8.25, "↓ lines of sight from the satellite", color=MUTED, fontsize=8.5)
    a2.set_title("(b) Close-up, not to scale: one angular pixel, two ground footprints", color=TEXT, fontsize=11,
                 loc="left")
    fig.tight_layout(w_pad=2)
    fig.savefig(path, dpi=140, facecolor=PAGE)
    plt.close(fig)


def fig_curves(path, markers):
    import matplotlib.pyplot as plt

    vza = np.linspace(0, 80, 400)
    gamma = central_angle_for_vza(vza)
    _, radial, _ = footprint_factors(gamma)
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(13.5, 5.0), facecolor=PAGE)
    for ax in (a1, a2):
        style_axes(ax)
        ax.set_xlim(0, 80)
        ax.set_xlabel("Satellite zenith angle, VZA (°)  ·  0° = nadir")
        for m in markers:
            ax.axvline(m["vza"], color=MUTED, lw=0.8, ls=":")

    for i, (km, label) in enumerate([(0.5, "0.5 km band"), (1.0, "1 km band\n= 1 km nav. spec"), (2.0, "2 km band")]):
        y = radial * km
        a1.plot(vza, y, color=SERIES[i], lw=2)
        a1.annotate(label, (80, y[-1]), xytext=(6, 0), textcoords="offset points", va="center",
                    color=TEXT, fontsize=8.5, annotation_clip=False)
    a1.set_yscale("log")
    a1.set_ylim(0.4, 20)
    a1.set_yticks([0.5, 1, 2, 4, 8, 16])
    a1.set_yticklabels(["0.5", "1", "2", "4", "8", "16"])
    a1.set_ylabel("Pixel length toward nadir (km)")
    a1.set_title("(a) Pixel length toward nadir; navigation error scales the same way", color=TEXT, fontsize=11,
                 loc="left")

    for i, h in enumerate([3, 10, 16]):
        y = parallax_shift_km(gamma, h)
        a2.plot(vza, y, color=SERIES[i], lw=2)
        j = min(int(np.argmax(y > 80)) if (y > 80).any() else len(y) - 1, len(y) - 1)
        xy = (vza[j], min(y[j], 80))
        a2.annotate(f"{h} km\ncloud top", xy, xytext=(6, 0 if j == len(y) - 1 else 8), textcoords="offset points",
                    va="center", color=TEXT, fontsize=8.5, annotation_clip=False)
    a2.set_ylim(0, 80)
    a2.set_ylabel("Horizontal displacement away from nadir (km)")
    a2.set_title("(b) Cloud-top parallax displacement", color=TEXT, fontsize=11, loc="left")

    for ax in (a1, a2):
        for m in markers:
            ax.text(m["vza"], 0.985, m["label"], transform=ax.get_xaxis_transform(), color=MUTED, fontsize=7.8,
                    ha="center", va="top", bbox={"boxstyle": "round,pad=0.2", "fc": SURFACE, "ec": "none"})
    fig.text(0.01, 0.01, "Spherical-Earth geometry, satellite at 35,786 km. Pixel length = s₀·(D/h)/cos VZA; "
             "area grows by (D/h)²/cos VZA. Navigation error is angular, so it grows exactly like the 1 km curve.",
             color=MUTED, fontsize=8.5)
    fig.tight_layout(rect=(0, 0.04, 1, 1), w_pad=4)
    fig.savefig(path, dpi=140, facecolor=PAGE)
    plt.close(fig)


def fig_blend_panels(d, ok, path, stats):
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm

    fig, axes = plt.subplots(1, 4, figsize=(17, 5.2), facecolor=PAGE)
    norm = LogNorm(1, 8)
    panels = [
        ("area_himawari", f"(a) Himawari-9 alone\n{stats['himawari']['lt2']:.0%} of disk under 2×"),
        ("area_goes", f"(b) GOES-18 alone\n{stats['goes']['lt2']:.0%} of disk under 2×"),
        ("area_blend", f"(c) bluemarble zenith-angle blend\n{stats['blend']['lt2']:.0%} of disk under 2×"),
    ]
    for ax, (key, title) in zip(axes[:3], panels):
        ax.set_facecolor(PAGE)
        ax.set_axis_off()
        img = np.where(ok, np.clip(d[key], 1, 8), np.nan)
        im = ax.imshow(np.ma.masked_invalid(img), cmap=red_cmap(), norm=norm)
        invisible = ok & ~np.isfinite(d[key])
        ax.imshow(np.ma.masked_where(~invisible, invisible), cmap="gray", vmin=0, vmax=4, alpha=0.9)
        cs = ax.contour(np.where(ok, d[key], np.nan), levels=AREA_LEVELS, colors="white", linewidths=0.7, alpha=0.7)
        ax.clabel(cs, fmt=lambda v: f"{v:g}×", fontsize=7.5, colors="white")
        ax.set_title(title, color=TEXT, fontsize=11)
    axes[2].contour(d["w_himawari"], levels=[0.5], colors=SEAM, linewidths=1.6, linestyles="--")
    axes[2].contour(d["w_himawari"], levels=[0.1, 0.9], colors=SEAM, linewidths=0.7, linestyles=":")
    cb = area_colorbar(fig, im, ax=axes[:3], fraction=0.04, pad=0.04)
    cb.set_label("Pixel ground area relative to nadir  ·  grey = satellite cannot see", color=MUTED, fontsize=9)

    ax = axes[3]
    ax.set_facecolor(PAGE)
    ax.set_axis_off()
    gap = np.where(ok & np.isfinite(d["parallax_gap_km"]) & (d["parallax_gap_km"] < 200), d["parallax_gap_km"], np.nan)
    im2 = ax.imshow(np.ma.masked_invalid(np.clip(gap, 0, 80)), cmap=orange_cmap(), vmin=0, vmax=80)
    single = ok & ~np.isfinite(gap)
    ax.imshow(np.ma.masked_where(~single, single), cmap="gray", vmin=0, vmax=4, alpha=0.9)
    ax.contour(d["w_himawari"], levels=[0.5], colors=SEAM, linewidths=1.6, linestyles="--")
    cs = ax.contour(gap, levels=[20, 40, 60], colors="white", linewidths=0.7, alpha=0.7)
    ax.clabel(cs, fmt=lambda v: f"{v:g} km", fontsize=7.5, colors="white")
    ax.set_title(f"(d) Parallax gap between views, 10 km cloud\n{stats['seam_gap_km']:.0f} km on the seam at the equator",
                 color=TEXT, fontsize=11)
    cb2 = fig.colorbar(im2, ax=ax, orientation="horizontal", fraction=0.04, pad=0.04)
    cb2.ax.tick_params(colors=MUTED, labelsize=8.5)
    cb2.set_label("km · grey = only one satellite sees", color=MUTED, fontsize=9)
    cb2.outline.set_edgecolor(GRID)
    fig.text(axes[0].get_position().x0, -0.05, "Water Hemisphere disk as the composite shows it (nsper from 35,786 km over 178.25°W). "
             "Cyan dashed: equal-zenith seam (50/50 weight); dotted: 10%/90% feather edges.", color=MUTED, fontsize=8.5)
    fig.savefig(path, dpi=130, facecolor=PAGE, bbox_inches="tight")
    plt.close(fig)


def fig_triptych(paths, path):
    imgs = [Image.open(p).convert("RGB") for p in paths]
    h = min(i.height for i in imgs)
    imgs = [i.resize((round(i.width * h / i.height), h), Image.LANCZOS) for i in imgs]
    out = Image.new("RGB", (sum(i.width for i in imgs), h), PAGE)
    x = 0
    for i in imgs:
        out.paste(i, (x, 0))
        x += i.width
    out.thumbnail((2400, 2400), Image.LANCZOS)
    out.save(path, quality=88, optimize=True)


# --------------------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--when", default="2026-09-04 12:00", help="Frame to render (HST by default)")
    p.add_argument("--tz", default="Pacific/Honolulu")
    p.add_argument("--composite", default=str(DOCS / "img" / "conga-line-2026_sep04.jpg"),
                   help="Gallery nsper composite JPEG for the same frame")
    p.add_argument("--work-size", type=int, default=1816, help="Native render size (6 km pixels)")
    p.add_argument("--out-size", type=int, default=1400)
    p.add_argument("--refresh", action="store_true", help="Re-render native disks even if cached")
    args = p.parse_args()

    import matplotlib

    matplotlib.use("Agg")
    matplotlib.rcParams["font.family"] = "DejaVu Sans"

    OUT.mkdir(parents=True, exist_ok=True)
    n = args.out_size
    honolulu = LOCATIONS["Honolulu, Hawaiʻi"]
    rep_hnl = location_report(*honolulu)
    meta = {}
    annotated = []

    for sat in ("himawari", "goes"):
        inst = INSTRUMENTS[sat]
        rgb, m = native_rgb(sat, args.when, args.tz, args.work_size, args.refresh)
        meta.update(m)
        img = Image.fromarray(rgb).resize((n, n), Image.LANCZOS)
        img.save(OUT / f"{sat}.jpg", quality=88, optimize=True)
        area = native_area(sat, size=n)
        f, on = area_factor_native(area, sat)
        save_overlay(f, on, OUT / f"{sat}_overlay.webp")
        h = rep_hnl[sat]
        scan = m["himawari_scan"] if sat == "himawari" else m["goes_scan"]
        markers = [
            {"lon": inst["sublon"], "lat": 0.0, "marker": "+", "ms": 16, "color": "#ffffff",
             "text": f"nadir {abs(inst['sublon']):.1f}°{'E' if inst['sublon'] > 0 else 'W'}", "offset": (12, 10)},
            {"lon": honolulu[0], "lat": honolulu[1],
             "text": f"Honolulu · VZA {h['vza_deg']:.0f}°\npixel {h['radial_factor']:.1f}× longer, "
                     f"{h['area_factor']:.1f}× area", "offset": (-150, 26) if sat == "himawari" else (14, -30)},
        ]
        out_png = OUT / f"{sat}_annotated.png"
        fig_annotated(
            np.asarray(img), f, on, area,
            f"{inst['satellite']} {inst['instrument']} · native full disk",
            f"Scan {scan.replace('T', ' ').replace('Z', ' UTC')} · seen from {abs(inst['sublon']):.1f}°"
            f"{'E' if inst['sublon'] > 0 else 'W'}, 35,786 km · red = larger pixel footprint than at nadir",
            markers, out_png,
        )
        annotated.append(out_png)
        print(f"Wrote {sat} figures")

    comp = Image.open(args.composite).convert("RGB")
    comp_area = target_area(size=comp.width, projection="nsper")
    comp.resize((n, n), Image.LANCZOS).save(OUT / "composite.jpg", quality=88, optimize=True)
    area_n = target_area(size=n, projection="nsper")
    lon, lat, ok = lonlat(area_n)
    d = composite_distortion(lon, lat)
    f_blend = np.where(ok, np.where(np.isfinite(d["area_blend"]), d["area_blend"], 64.0), np.nan)
    seam = np.where(ok, d["w_himawari"], np.nan)
    save_overlay(f_blend, ok, OUT / "composite_overlay.webp", seam=seam)
    out_png = OUT / "composite_annotated.png"
    fig_annotated(
        np.asarray(comp.resize((n, n), Image.LANCZOS)), f_blend, ok, area_n,
        "bluemarble composite · Himawari-9 + GOES-18",
        "Each pixel weighted toward the satellite with the smaller zenith angle · cyan dashed = 50/50 seam",
        [
            {"lon": honolulu[0], "lat": honolulu[1], "color": "#ffd166",
             "text": f"Honolulu · GOES-18 only\n{rep_hnl['goes']['area_factor']:.2f}× area "
                     f"(vs {rep_hnl['himawari']['area_factor']:.1f}× from Himawari-9)", "offset": (-40, 62)},
            {"lon": -178.25, "lat": 0.0, "marker": "+", "ms": 16, "color": "#ffffff",
             "text": "seam at equator · VZA 47° from both\n1.63× area", "offset": (-190, 18)},
        ],
        out_png, seam=seam,
    )
    annotated.append(out_png)
    fig_triptych(annotated, OUT / "triptych.jpg")

    # Stats on a lighter grid for the panel figure
    area_s = target_area(size=720, projection="nsper")
    lon_s, lat_s, ok_s = lonlat(area_s)
    ds = composite_distortion(lon_s, lat_s)
    disk = ok_s.sum()
    stats = {}
    for key, name in (("area_himawari", "himawari"), ("area_goes", "goes"), ("area_blend", "blend")):
        x = np.where(ok_s, ds[key], np.nan)
        stats[name] = {
            "visible": float(np.isfinite(x).sum() / disk),
            "lt2": float((x < 2).sum() / disk),
            "lt4": float((x < 4).sum() / disk),
        }
    vza_used = np.where(ds["w_himawari"] >= 0.5, ds["vza_himawari"], ds["vza_goes"])
    seam_eq = ok_s & (np.abs(ds["w_himawari"] - 0.5) < 0.05) & (np.abs(lat_s) < 5)
    seam_all = ok_s & (np.abs(ds["w_himawari"] - 0.5) < 0.05) & (np.abs(lat_s) < 60)
    stats["seam_gap_km"] = float(np.nanmedian(ds["parallax_gap_km"][seam_eq]))
    stats["seam_gap_60_km"] = float(np.nanmax(ds["parallax_gap_km"][seam_all]))
    stats["max_vza_within_60lat"] = float(np.nanmax(np.where(ok_s & (np.abs(lat_s) <= 60), vza_used, np.nan)))
    fig_blend_panels(ds, ok_s, OUT / "blend_panels.png", stats)

    fig_geometry(OUT / "geometry.png")
    fig_curves(OUT / "curves.png", [
        {"vza": rep_hnl["goes"]["vza_deg"], "label": "Honolulu\nfrom GOES-18"},
        {"vza": 47.4, "label": "Seam\n178.25°W, 0°"},
        {"vza": rep_hnl["himawari"]["vza_deg"], "label": "Honolulu from\nHimawari-9"},
    ])

    instruments = {
        k: {
            "satellite": v["satellite"],
            "instrument": v["instrument"],
            "sublon": v["sublon"],
            "bands": [
                {"band": b, "nadir_km": km, "ifov_urad": round(ifov_urad(km), 1)} for b, km in v["bands"].items()
            ],
            "navigation_km": v["navigation_km"],
            "navigation_typical_km": v["navigation_typical_km"],
            "used_km": v["used_km"],
            "used_note": v["used_note"],
        }
        for k, v in INSTRUMENTS.items()
    }
    vza_table = []
    for v in (0, 20, 30, 40, 50, 60, 70, 75, 80):
        g = float(central_angle_for_vza(v))
        t, rad, a = (float(x) for x in footprint_factors(g))
        vza_table.append({
            "vza": v, "distance_km": round(g * np.pi / 180 * 6371), "tangential": round(t, 2),
            "radial": round(rad, 2), "area": round(a, 2), "parallax_10km": round(float(parallax_shift_km(g, 10)), 1),
        })
    payload = {
        "frame": {"when": args.when, "tz": args.tz, **meta},
        "geo_altitude_km": GEO_ALT_KM,
        "instruments": instruments,
        "vza_table": vza_table,
        "locations": [{"name": k, "lon": lo, "lat": la, **location_report(lo, la)} for k, (lo, la) in LOCATIONS.items()],
        "coverage": stats,
        "composite_pixel_km": round(2 * comp_area.area_extent[2] / comp_area.width / 1000, 2),
    }
    (DOCS / "distortion.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    print(json.dumps(stats, indent=2))
    print(f"Wrote {OUT} and {DOCS / 'distortion.json'}")


if __name__ == "__main__":
    main()
