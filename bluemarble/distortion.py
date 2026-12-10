"""Viewing-geometry distortion of geostationary imager pixels.

Both imagers (Himawari-9 AHI and GOES-18 ABI) step a fixed *angle* per pixel
(e.g. 56 µrad for a 2 km band). On the ground that angle covers more and more
distance the further a pixel lies from the sub-satellite point (nadir):

* **Slant range** ``D`` grows from 35,786 km at nadir to ~42,000 km at the limb,
  enlarging the footprint in every direction by ``D / h``.
* **Earth curvature** tilts the surface away from the line of sight, stretching
  the footprint along the direction pointing back to nadir by ``1 / cos(VZA)``.

So a pixel's ground footprint is ``(D/h)·s0`` across and ``(D/h)·s0/cos(VZA)``
along the radial direction (``s0`` is its nadir size), and its area grows by
``(D/h)² / cos(VZA)``. Angular navigation error grows the same way, and an
elevated cloud top is displaced away from nadir by parallax.

All geometry here uses a spherical Earth (R = 6371 km). Pixel areas agree with
an exact WGS84 fixed-grid (``+proj=geos``) calculation to within 1% out to
VZA 78°. The scan grid's E-W and N-S pixel sizes never exceed the radial size.
"""

from __future__ import annotations

import numpy as np

from .composite import EARTH_R_KM, GEO_ALT_KM, GEO_RADIUS_KM, blend_weights, satellite_zenith
from .sources import GOES18_SUBLON, HIMAWARI_SUBLON

#: Published nadir resolutions and navigation accuracy of the two imagers.
#: AHI: JMA Himawari-8/9 AHI band list; navigation from JMA validation reports
#:   (landmark-based ~0.3 km typical, < 1 km bound at the sub-satellite point).
#: ABI: GOES-R band list; navigation requirement 1.0 km (3σ, 28 µrad) at the SSP.
INSTRUMENTS = {
    "himawari": {
        "satellite": "Himawari-9",
        "instrument": "AHI",
        "sublon": HIMAWARI_SUBLON,
        "bands": {"B03 red 0.64 µm": 0.5, "B01/B02/B04 blue, green, NIR": 1.0, "B05–B16 IR (B13 10.4 µm)": 2.0},
        "navigation_km": 1.0,
        "navigation_typical_km": 0.3,
        "used_km": 1.0,
        "used_note": "L1b HSD: B01/B02 at 1 km, B03 at 0.5 km, B13 at 2 km",
    },
    "goes": {
        "satellite": "GOES-18",
        "instrument": "ABI",
        "sublon": GOES18_SUBLON,
        "bands": {"C02 red 0.64 µm": 0.5, "C01/C03/C05 blue, veggie, snow/ice": 1.0, "C04, C06–C16 IR (C13 10.3 µm)": 2.0},
        "navigation_km": 1.0,
        "navigation_typical_km": None,
        "used_km": 2.0,
        "used_note": "L2 MCMIP: all 16 bands remapped to the 2 km grid",
    },
}


def ifov_urad(nadir_km: float) -> float:
    """Angular sampling (µrad) that gives ``nadir_km`` at the sub-satellite point."""
    return nadir_km / GEO_ALT_KM * 1e6


def central_angle(lon, lat, sublon: float):
    """Great-circle angle (deg) between ground points and the sub-satellite point."""
    lam = np.deg2rad(np.asarray(lon, dtype=np.float64) - sublon)
    phi = np.deg2rad(np.asarray(lat, dtype=np.float64))
    return np.degrees(np.arccos(np.clip(np.cos(phi) * np.cos(lam), -1.0, 1.0)))


def geometry_from_central_angle(gamma_deg):
    """Return ``(vza_deg, slant_km)`` for ground points ``gamma_deg`` from nadir; NaN past the horizon."""
    g = np.deg2rad(np.asarray(gamma_deg, dtype=np.float64))
    r, R = GEO_RADIUS_KM, EARTH_R_KM
    slant = np.sqrt(r * r + R * R - 2.0 * r * R * np.cos(g))
    vza = np.degrees(np.arctan2(r * np.sin(g), r * np.cos(g) - R))
    visible = r * np.cos(g) > R
    return np.where(visible, vza, np.nan), np.where(visible, slant, np.nan)


def footprint_factors(gamma_deg):
    """Footprint growth relative to nadir: ``(tangential, radial, area)`` multipliers.

    ``tangential`` is the size across the line to nadir, ``radial`` along it.
    """
    vza, slant = geometry_from_central_angle(gamma_deg)
    tang = slant / (GEO_RADIUS_KM - EARTH_R_KM)
    radial = tang / np.cos(np.deg2rad(vza))
    return tang, radial, tang * radial


def pixel_footprint(lon, lat, sublon: float, nadir_km: float = 2.0):
    """Ground footprint ``(tangential_km, radial_km, area_factor, vza_deg)`` of a pixel at ``(lon, lat)``."""
    gamma = central_angle(lon, lat, sublon)
    tang, radial, area = footprint_factors(gamma)
    vza, _ = geometry_from_central_angle(gamma)
    return tang * nadir_km, radial * nadir_km, area, vza


def parallax_shift_km(gamma_deg, height_km: float = 10.0):
    """Horizontal displacement (km, away from nadir) of a feature ``height_km`` above the surface.

    Exact on a sphere: the line of sight to the elevated point is followed down
    to where it meets the surface. ≈ ``height_km · tan(VZA)`` for small heights.
    """
    g = np.deg2rad(np.asarray(gamma_deg, dtype=np.float64))
    r, R = GEO_RADIUS_KM, EARTH_R_KM
    Rh = R + height_km
    alpha = np.arctan2(Rh * np.sin(g), r - Rh * np.cos(g))
    s = r * np.sin(alpha) / R
    hits = (s <= 1.0) & (r * np.cos(g) > R)
    g_surf = np.arcsin(np.clip(s, -1.0, 1.0)) - alpha
    return np.where(hits, R * (g_surf - g), np.nan)


def _finite(x, ndigits: int):
    x = float(x)
    return round(x, ndigits) if np.isfinite(x) else None


def location_report(lon: float, lat: float, height_km: float = 10.0) -> dict:
    """Viewing geometry and error budget of ``(lon, lat)`` from both satellites, plus the blend weight."""
    out = {}
    vzas = {}
    for key, inst in INSTRUMENTS.items():
        gamma = float(central_angle(lon, lat, inst["sublon"]))
        vza, slant = geometry_from_central_angle(gamma)
        tang, radial, area = footprint_factors(gamma)
        vza = float(vza)
        vzas[key] = vza
        if not np.isfinite(vza):
            out[key] = {"visible": False}
            continue
        out[key] = {
            "visible": True,
            "vza_deg": round(vza, 1),
            "slant_km": round(float(slant)),
            "area_factor": round(float(area), 2),
            "radial_factor": round(float(radial), 2),
            "footprint_km": {
                band: [round(float(tang) * km, 2), round(float(radial) * km, 2)]
                for band, km in inst["bands"].items()
            },
            "navigation_km": round(float(radial) * inst["navigation_km"], 2),
            "parallax_km": _finite(parallax_shift_km(gamma, height_km), 1),
        }
    w_h, _ = blend_weights(np.array([vzas["himawari"]]), np.array([vzas["goes"]]))
    out["weight_himawari"] = None if not np.isfinite(w_h[0]) else round(float(w_h[0]), 3)
    return out


def composite_distortion(lon, lat, nadir_km: dict | None = None, height_km: float = 10.0, width_deg: float = 8.0):
    """Distortion of a Himawari-9 + GOES-18 blend on any ``(lon, lat)`` grid.

    Returns a dict of arrays: ``vza_*``, ``area_*`` (area factor of each
    satellite), ``w_himawari`` (bluemarble's zenith-angle blend weight),
    ``area_blend`` (weight-averaged area factor of what the composite shows),
    ``footprint_blend_km`` (weight-averaged radial footprint of the bands used)
    and ``parallax_gap_km`` (separation between the two satellites' images of a
    ``height_km`` cloud top; only meaningful where both see it).
    """
    nadir_km = nadir_km or {k: v["used_km"] for k, v in INSTRUMENTS.items()}
    out = {}
    vecs = {}
    for key, inst in INSTRUMENTS.items():
        gamma = central_angle(lon, lat, inst["sublon"])
        _, radial, area = footprint_factors(gamma)
        out[f"vza_{key}"] = satellite_zenith(lon, lat, inst["sublon"])
        out[f"area_{key}"] = area
        out[f"radial_{key}"] = radial
        vecs[key] = _parallax_vector(lon, lat, inst["sublon"], parallax_shift_km(gamma, height_km))
    w_h, w_g = blend_weights(out["vza_himawari"], out["vza_goes"], width_deg=width_deg)
    out["w_himawari"] = w_h

    def mix(a, b):
        return np.nan_to_num(a) * np.nan_to_num(w_h) + np.nan_to_num(b) * np.nan_to_num(w_g)

    seen = np.isfinite(w_h)
    out["area_blend"] = np.where(seen, mix(out["area_himawari"], out["area_goes"]), np.nan)
    out["footprint_blend_km"] = np.where(
        seen,
        mix(out["radial_himawari"] * nadir_km["himawari"], out["radial_goes"] * nadir_km["goes"]),
        np.nan,
    )
    both = np.isfinite(out["vza_himawari"]) & np.isfinite(out["vza_goes"])
    gap = np.hypot(vecs["himawari"][0] - vecs["goes"][0], vecs["himawari"][1] - vecs["goes"][1])
    out["parallax_gap_km"] = np.where(both, gap, np.nan)
    return out


def _parallax_vector(lon, lat, sublon: float, shift_km):
    """East/north components (km) of a parallax shift pointing away from the sub-satellite point."""
    phi = np.deg2rad(np.asarray(lat, dtype=np.float64))
    dlam = np.deg2rad(sublon - np.asarray(lon, dtype=np.float64))
    # Initial bearing from the ground point toward nadir; parallax points the opposite way
    y = np.sin(dlam)
    x = -np.sin(phi) * np.cos(dlam)
    bearing = np.arctan2(y, x)
    return -shift_km * np.sin(bearing), -shift_km * np.cos(bearing)


def central_angle_for_vza(vza_deg):
    """Central angle (deg) from nadir at which the satellite zenith angle equals ``vza_deg``."""
    v = np.deg2rad(np.asarray(vza_deg, dtype=np.float64))
    return np.degrees(v - np.arcsin(EARTH_R_KM / GEO_RADIUS_KM * np.sin(v)))
