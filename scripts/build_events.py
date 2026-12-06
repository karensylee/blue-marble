#!/usr/bin/env python3
"""Precompute full-disk Blue Marble images + Hawaiʻi crops for the GitHub Pages site.

Reads ``events.yaml``, renders every frame onto a 3072x3072 orthographic disk
(~4.15 km/px at nadir), exports:
  * ``docs/img/<event>_<frame>.jpg``      — 2048x2048 full-disk Blue Marble
  * ``docs/img/<event>_<frame>_crop.jpg`` — 900x900 regional zoom crop
and writes ``docs/events.json`` with exact Himawari-9 and GOES-18 scan times.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

from bluemarble import make_blue_marble
from bluemarble.composite import GEO_ALT_KM, SUPPORTED_PROJECTIONS
from bluemarble.timeutil import to_hst

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
IMG_DIR = DOCS / "img"


def save_crop(comp, lon: float, lat: float, half_km: float, path: Path, out_px: int = 900, quality: int = 90):
    arr = comp.crop(lon=lon, lat=lat, half_width_km=half_km)
    u8 = (np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8)
    img = Image.fromarray(u8)
    if img.width != out_px or img.height != out_px:
        img = img.resize((out_px, out_px), Image.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, quality=quality, optimize=True)


def main():
    p = argparse.ArgumentParser(description="Build event images and metadata for docs/")
    p.add_argument("--config", default=str(ROOT / "events.yaml"))
    p.add_argument("--work-size", type=int, default=3072, help="Internal render size before downsampling")
    p.add_argument("--out-size", type=int, default=2048, help="Exported full-disk JPEG size")
    p.add_argument("--proj", choices=list(SUPPORTED_PROJECTIONS), default="nsper", help="Target projection (default nsper)")
    p.add_argument("--altitude-km", type=float, default=GEO_ALT_KM, help="Camera altitude (km) for --proj nsper")
    p.add_argument("--only", nargs="*", help="Optional event IDs to render")
    p.add_argument("--force", action="store_true", help="Re-render even if output JPEG already exists")
    args = p.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text())
    IMG_DIR.mkdir(parents=True, exist_ok=True)

    meta_path = DOCS / "events.json"
    existing = {}
    if meta_path.exists():
        for ev in json.loads(meta_path.read_text()).get("events", []):
            for fr in ev.get("frames", []):
                existing[(ev["id"], fr["id"])] = fr

    out_events = []
    for ev in cfg["events"]:
        ev_id = ev["id"]
        frames_out = []
        for fr in ev["frames"]:
            fr_id = fr["id"]
            full_rel = f"img/{ev_id}_{fr_id}.jpg"
            crop_rel = f"img/{ev_id}_{fr_id}_crop.jpg"
            full_path = DOCS / full_rel
            crop_path = DOCS / crop_rel

            need_render = args.force or not (full_path.exists() and crop_path.exists())
            if args.only and ev_id not in args.only:
                need_render = False

            if need_render:
                print(f"\n=== Rendering {ev_id} / {fr_id} ({fr['when']}) ===", flush=True)
                comp = make_blue_marble(
                    fr["when"],
                    tz=fr.get("tz", "Pacific/Honolulu"),
                    size=args.work_size,
                    projection=args.proj,
                    altitude_km=args.altitude_km,
                    verbose=True,
                )
                comp.save(full_path, size=args.out_size, quality=90)
                save_crop(
                    comp,
                    lon=ev["crop_lon"],
                    lat=ev["crop_lat"],
                    half_km=ev["crop_half_km"],
                    path=crop_path,
                    out_px=900,
                    quality=90,
                )
                h_t = comp.himawari_time
                g_t = comp.goes_time
                rec = {
                    **fr,
                    "full_img": full_rel,
                    "crop_img": crop_rel,
                    "utc": h_t.strftime("%Y-%m-%d %H:%M UTC"),
                    "hst": to_hst(h_t).strftime("%b %-d, %Y · %-I:%M %p HST"),
                    "himawari_scan": h_t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "goes_scan": g_t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "projection": args.proj,
                    "altitude_km": round(args.altitude_km, 1) if args.proj == "nsper" else None,
                }
            else:
                prev = existing.get((ev_id, fr_id), {})
                if not prev.get("himawari_scan") or not prev.get("goes_scan"):
                    from bluemarble.sources import find_goes, find_himawari
                    from bluemarble.timeutil import parse_when

                    t = parse_when(fr["when"], fr.get("tz", "Pacific/Honolulu"))
                    h_t = find_himawari(t).scan_time
                    g_t = find_goes(t).scan_time
                    prev = {
                        "utc": h_t.strftime("%Y-%m-%d %H:%M UTC"),
                        "hst": to_hst(h_t).strftime("%b %-d, %Y · %-I:%M %p HST"),
                        "himawari_scan": h_t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "goes_scan": g_t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                rec = {
                    **prev,
                    **fr,
                    "full_img": full_rel,
                    "crop_img": crop_rel,
                }
            frames_out.append(rec)

        out_events.append({**ev, "frames": frames_out})

    meta_path.write_text(json.dumps({"events": out_events}, indent=2) + "\n")
    print(f"\nWrote {meta_path} ({len(out_events)} events)")


if __name__ == "__main__":
    main()
