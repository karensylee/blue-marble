"""Command line interface: ``bluemarble "2025-07-29 14:43" -o out.png``."""

from __future__ import annotations

import argparse
import logging

from .composite import GEO_ALT_KM, SUPPORTED_PROJECTIONS
from .timeutil import DEFAULT_CENTER_LON, DEFAULT_TZ


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bluemarble",
        description="Pacific 'Blue Marble' (Water Hemisphere) from Himawari-9 + GOES-18 full disks.",
    )
    p.add_argument("when", help="Date or date-time, e.g. 2026-03-22, '2025-07-29 14:40', 2025-07-30T00:40Z")
    p.add_argument("--tz", default=DEFAULT_TZ, help=f"Time zone for naive times (default {DEFAULT_TZ})")
    p.add_argument("--res", type=float, default=4.0, help="Pixel size in km at disk centre (default 4)")
    p.add_argument("--size", type=int, default=None, help="Output size in px (overrides --res)")
    p.add_argument("--center-lon", type=float, default=DEFAULT_CENTER_LON)
    p.add_argument("--center-lat", type=float, default=0.0)
    p.add_argument(
        "--proj",
        choices=list(SUPPORTED_PROJECTIONS),
        default="ortho",
        help="Projection: 'ortho' (orthographic) or 'nsper' (near-sided perspective, default ortho)",
    )
    p.add_argument(
        "--altitude-km",
        type=float,
        default=GEO_ALT_KM,
        help="Camera altitude in km for --proj nsper (default 35786.023 GEO; e.g. 29400 for Apollo 17)",
    )
    p.add_argument("--night", choices=["ir", "black", "none"], default="ir")
    p.add_argument("--no-match", action="store_true", help="Skip GOES->Himawari color matching")
    p.add_argument("--no-glow", action="store_true", help="Skip limb glow")
    p.add_argument("--no-hawaii-outline", action="store_true", help="Omit thin yellow Hawaiian Islands outline")
    p.add_argument("--search", type=int, default=30, help="Minutes to search either side for scans")
    p.add_argument("-o", "--out", default=None, help="Output image (default bluemarble_<UTC>.png)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)

    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING)
    from .composite import make_blue_marble

    comp = make_blue_marble(
        a.when,
        tz=a.tz,
        resolution_km=a.res,
        size=a.size,
        center_lon=a.center_lon,
        center_lat=a.center_lat,
        projection=a.proj,
        altitude_km=a.altitude_km,
        night=a.night,
        match_colors=not a.no_match,
        glow=not a.no_glow,
        outline_hawaii=not a.no_hawaii_outline,
        search_minutes=a.search,
    )
    out = a.out or f"bluemarble_{comp.himawari_time:%Y%m%dT%H%MZ}.png"
    comp.save(out)
    print(out)


if __name__ == "__main__":
    main()
