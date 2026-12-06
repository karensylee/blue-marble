#!/usr/bin/env python3
"""Precompute full-disk Blue Marble images, Hawaiʻi crops, and animated GIFs for docs/.

Reads ``events.yaml``, renders every frame onto a 3072x3072 near-sided perspective
(``nsper``, 35,786 km geostationary altitude) disk with a thin yellow Hawaiian
Islands outline, exports:
  * ``docs/img/<event>_<frame>.jpg``      — 2048x2048 full-disk Blue Marble
  * ``docs/img/<event>_<frame>_crop.jpg`` — 900x900 regional zoom crop
  * ``docs/img/<event>.gif``              — 720x720 animated full-disk GIF
  * ``docs/img/<event>_crop.gif``         — 560x560 animated regional zoom GIF
and writes ``docs/events.json`` with timeline entries and exact satellite scan times.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from bluemarble import make_blue_marble, save_gif, save_mp4
from bluemarble.composite import GEO_ALT_KM, SUPPORTED_PROJECTIONS
from bluemarble.timeutil import to_hst

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
IMG_DIR = DOCS / "img"


def build_event_animations(
    ev: dict, frames_out: list[dict], *, force: bool = False
) -> dict[str, str]:
    """Assemble full-disk + crop animated GIFs (and optional H.264 MP4s) for an event."""
    ids = ev.get("gif_frames") or [f["id"] for f in frames_out]
    by_id = {f["id"]: f for f in frames_out}
    seq = [by_id[i] for i in ids if i in by_id]
    if len(seq) < 2:
        return {}

    ev_id = ev["id"]
    full_imgs = [DOCS / f["full_img"] for f in seq]
    crop_imgs = [DOCS / f["crop_img"] for f in seq]
    if not all(p.exists() for p in full_imgs + crop_imgs):
        return {}

    labels = [f"{f.get('hst', f['label'])}  ({f.get('utc', '')})" for f in seq]
    dur = int(ev.get("gif_duration_ms", 950))
    # Keep longer 10+ frame GIFs compact for fast GitHub Pages loading
    gif_full_px = 640 if len(seq) >= 8 else 720
    gif_crop_px = 500 if len(seq) >= 8 else 560

    out: dict[str, str] = {}
    full_gif_rel = f"img/{ev_id}.gif"
    crop_gif_rel = f"img/{ev_id}_crop.gif"
    full_gif_path = DOCS / full_gif_rel
    crop_gif_path = DOCS / crop_gif_rel

    if force or not full_gif_path.exists():
        save_gif(full_imgs, full_gif_path, labels=labels, size=gif_full_px, duration_ms=dur, pause_last_ms=dur + 700)
        print(f"  Wrote {full_gif_path.name} ({full_gif_path.stat().st_size / 1e6:.2f} MB)")
    if force or not crop_gif_path.exists():
        save_gif(crop_imgs, crop_gif_path, labels=labels, size=gif_crop_px, duration_ms=dur, pause_last_ms=dur + 700)
        print(f"  Wrote {crop_gif_path.name} ({crop_gif_path.stat().st_size / 1e6:.2f} MB)")
    out["gif"] = full_gif_rel
    out["crop_gif"] = crop_gif_rel

    if ev.get("mp4"):
        full_mp4_rel = f"img/{ev_id}.mp4"
        crop_mp4_rel = f"img/{ev_id}_crop.mp4"
        full_mp4_path = DOCS / full_mp4_rel
        crop_mp4_path = DOCS / crop_mp4_rel
        if force or not full_mp4_path.exists():
            save_mp4(full_imgs, full_mp4_path, labels=labels, size=960, hold_s=0.68, fade_s=0.22, pause_last_s=1.5)
            print(f"  Wrote {full_mp4_path.name} ({full_mp4_path.stat().st_size / 1e6:.2f} MB)")
        if force or not crop_mp4_path.exists():
            save_mp4(crop_imgs, crop_mp4_path, labels=labels, size=900, hold_s=0.68, fade_s=0.22, pause_last_s=1.5)
            print(f"  Wrote {crop_mp4_path.name} ({crop_mp4_path.stat().st_size / 1e6:.2f} MB)")
        out["mp4"] = full_mp4_rel
        out["crop_mp4"] = crop_mp4_rel

    return out


def main():
    p = argparse.ArgumentParser(description="Build event images, animated GIFs, and metadata for docs/")
    p.add_argument("--config", default=str(ROOT / "events.yaml"))
    p.add_argument("--work-size", type=int, default=3072, help="Internal render size before downsampling")
    p.add_argument("--out-size", type=int, default=2048, help="Exported full-disk JPEG size")
    p.add_argument("--proj", choices=list(SUPPORTED_PROJECTIONS), default="nsper", help="Target projection")
    p.add_argument("--altitude-km", type=float, default=GEO_ALT_KM, help="Camera altitude (km) for --proj nsper")
    p.add_argument("--no-hawaii-outline", action="store_true", help="Omit thin yellow Hawaiian Islands outline")
    p.add_argument("--only", nargs="*", help="Optional event IDs to render")
    p.add_argument("--frames", nargs="*", help="Optional frame IDs to render")
    p.add_argument("--force", action="store_true", help="Re-render even if output JPEG already exists")
    p.add_argument("--force-gifs", action="store_true", help="Rebuild animated GIFs even if they already exist")
    args = p.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text())
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    outline = not args.no_hawaii_outline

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
        rendered_any = False
        for fr in ev["frames"]:
            fr_id = fr["id"]
            full_rel = f"img/{ev_id}_{fr_id}.jpg"
            crop_rel = f"img/{ev_id}_{fr_id}_crop.jpg"
            full_path = DOCS / full_rel
            crop_path = DOCS / crop_rel

            need_render = args.force or not (full_path.exists() and crop_path.exists())
            if args.only and ev_id not in args.only:
                need_render = False
            if args.frames and fr_id not in args.frames:
                need_render = False

            if need_render:
                rendered_any = True
                print(f"\n=== Rendering {ev_id} / {fr_id} ({fr['when']}) ===", flush=True)
                comp = make_blue_marble(
                    fr["when"],
                    tz=fr.get("tz", "Pacific/Honolulu"),
                    size=args.work_size,
                    projection=args.proj,
                    altitude_km=args.altitude_km,
                    outline_hawaii=outline,
                    verbose=True,
                )
                comp.save(full_path, size=args.out_size, quality=90, outline_hawaii=outline)
                crop_img = comp.crop_image(
                    lon=ev["crop_lon"],
                    lat=ev["crop_lat"],
                    half_width_km=ev["crop_half_km"],
                    size=900,
                    outline_hawaii=outline,
                )
                crop_img.save(crop_path, quality=90, optimize=True)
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
                    "hawaii_outline": outline,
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
                        "projection": args.proj,
                        "altitude_km": round(args.altitude_km, 1) if args.proj == "nsper" else None,
                        "hawaii_outline": outline,
                    }
                rec = {
                    **prev,
                    **fr,
                    "full_img": full_rel,
                    "crop_img": crop_rel,
                }
            frames_out.append(rec)

        anims = build_event_animations(ev, frames_out, force=(rendered_any or args.force_gifs))
        ev_out = {**ev, "frames": frames_out, **anims}
        out_events.append(ev_out)

    meta_path.write_text(
        json.dumps({"timeline": cfg.get("timeline", []), "events": out_events}, indent=2) + "\n"
    )
    print(f"\nWrote {meta_path} ({len(out_events)} events, {len(cfg.get('timeline', []))} timeline items)")


if __name__ == "__main__":
    main()
