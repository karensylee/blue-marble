"""Blend Himawari-9 and GOES-18 into one Pacific "Blue Marble" full disk.

Pipeline
--------
1. Load raw visible + IR bands from each satellite with ``satpy`` (``ahi_hsd``
   for Himawari-9, ``abi_l2_nc`` for GOES-18) and bilinearly sample them onto a
   shared orthographic projection centred between the two satellites (default
   178.25°W, 0°N — the Water Hemisphere).
2. Apply solar-zenith correction (with a terminator-safe limit) and atmospheric
   Rayleigh scattering correction via ``pyspectral`` directly on the target grid.
   * Himawari-9 AHI has a native green band (B02 at 0.51 µm), blended with 15%
     NIR (B04 at 0.86 µm) for natural vegetation ("hybrid green", Miller et al.
     2016).
   * GOES-18 ABI has no green band, so green is synthesised using the CIMSS
     formula (Bah et al. 2018): ``G = 0.45*C02 + 0.10*C03 + 0.45*C01``.
3. Color-match GOES-18 to Himawari-9 across their sunlit overlap so there is no
   radiometric step.
4. Feather-blend using satellite zenith angle: each pixel favours the satellite
   viewing it more directly, with a smooth crossover centred at equal zenith
   angle.
5. Apply a true-color contrast stretch, optional IR cloud rendering on the night
   side across a smooth twilight terminator, and a subtle atmospheric limb glow.
"""

from __future__ import annotations

import datetime as dt
import logging
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .hawaii import draw_hawaii_outline, draw_hawaii_outline_image
from .sources import GOES18_SUBLON, HIMAWARI_SUBLON, Granule, fetch_pair
from .timeutil import DEFAULT_CENTER_LON, DEFAULT_TZ, parse_when, to_hst

EARTH_A = 6378137.0
GEO_ALT_KM = 35786.023
GEO_RADIUS_KM = 42164.16
EARTH_R_KM = 6371.0
HAWAII = (-157.8, 20.8)

log = logging.getLogger(__name__)


SUPPORTED_PROJECTIONS = ("ortho", "nsper")


# --------------------------------------------------------------------------- geometry
def nsper_extent_radius(altitude_km: float) -> float:
    """Projected disk radius (m) for PROJ ``nsper`` at ``altitude_km`` above WGS84."""
    if altitude_km <= 0:
        raise ValueError(f"altitude_km must be positive, got {altitude_km}")
    h = altitude_km * 1000.0
    return float(EARTH_A * np.sqrt(h / (h + 2.0 * EARTH_A)))


def target_area(
    resolution_km: float = 4.0,
    center_lon: float = DEFAULT_CENTER_LON,
    center_lat: float = 0.0,
    size: int | None = None,
    projection: str = "ortho",
    altitude_km: float = GEO_ALT_KM,
):
    """Full-disk AreaDefinition seen from above ``(center_lon, center_lat)``.

    Parameters
    ----------
    projection : {"ortho", "nsper"}
        ``"ortho"`` (orthographic, infinite viewing distance) or ``"nsper"``
        (near-sided perspective from finite camera height ``altitude_km``).
    altitude_km : float
        Spacecraft altitude above Earth's surface in km when ``projection="nsper"``
        (default ``35786.023`` km, geostationary orbit; e.g. ``29400`` km for
        the 1972 Apollo 17 Blue Marble viewpoint).
    """
    from pyresample.geometry import AreaDefinition

    if projection not in SUPPORTED_PROJECTIONS:
        raise ValueError(f"Unknown projection {projection!r}; expected one of {SUPPORTED_PROJECTIONS}")

    if projection == "ortho":
        radius_m = EARTH_A
        proj = {"proj": "ortho", "lon_0": center_lon, "lat_0": center_lat, "ellps": "WGS84", "units": "m"}
    else:
        radius_m = nsper_extent_radius(altitude_km)
        proj = {
            "proj": "nsper",
            "h": altitude_km * 1000.0,
            "lon_0": center_lon,
            "lat_0": center_lat,
            "ellps": "WGS84",
            "units": "m",
        }

    if size is None:
        size = round(2.0 * radius_m / 1000.0 / resolution_km)
    extent = (-radius_m, -radius_m, radius_m, radius_m)
    return AreaDefinition("blue_marble", "Pacific Blue Marble", projection, proj, size, size, extent)


def satellite_zenith(lon, lat, sublon: float):
    """Satellite zenith angle (deg) of a geostationary satellite at ``sublon``; NaN where not visible."""
    lam = np.deg2rad(lon - sublon)
    phi = np.deg2rad(lat)
    cos_g = np.cos(phi) * np.cos(lam)
    sin_g = np.sqrt(np.clip(1 - cos_g**2, 0, 1))
    vza = np.degrees(np.arctan2(GEO_RADIUS_KM * sin_g, GEO_RADIUS_KM * cos_g - EARTH_R_KM))
    return np.where(GEO_RADIUS_KM * cos_g > EARTH_R_KM, vza, np.nan)


def satellite_look_angles(t: dt.datetime, lon, lat, sublon: float):
    """Return ``(sat_azimuth_deg, sat_zenith_deg)`` from ground pixels to the GEO satellite."""
    from pyorbital.orbital import get_observer_look

    t_naive = t.astimezone(dt.timezone.utc).replace(tzinfo=None)
    valid = np.isfinite(lon) & np.isfinite(lat)
    lon_s = np.where(valid, lon, 0.0)
    lat_s = np.where(valid, lat, 0.0)
    with np.errstate(all="ignore"):
        azi, elev = get_observer_look(sublon, 0.0, GEO_ALT_KM, t_naive, lon_s, lat_s, 0.0)
    vza = 90.0 - elev
    visible = valid & (elev > 0.0)
    return (
        np.where(visible, azi % 360.0, np.nan).astype(np.float32),
        np.where(visible, vza, np.nan).astype(np.float32),
    )


def solar_angles(t: dt.datetime, lon, lat):
    """Return ``(sun_azimuth_deg, sun_zenith_deg)`` at UTC time ``t``."""
    from pyorbital.astronomy import get_alt_az

    t_naive = t.astimezone(dt.timezone.utc).replace(tzinfo=None)
    valid = np.isfinite(lon) & np.isfinite(lat)
    lon_s = np.where(valid, lon, 0.0)
    lat_s = np.where(valid, lat, 0.0)
    with np.errstate(all="ignore"):
        alt_rad, azi_rad = get_alt_az(t_naive, lon_s, lat_s)
    sza = 90.0 - np.degrees(alt_rad)
    saz = np.degrees(azi_rad) % 360.0
    return (
        np.where(valid, saz, np.nan).astype(np.float32),
        np.where(valid, sza, np.nan).astype(np.float32),
    )


def relative_azimuth(sat_azi, sun_azi):
    """Relative azimuth angle in [0, 180] deg (0 = backscatter, 180 = forward scatter)."""
    diff = np.abs(sat_azi - sun_azi) % 360.0
    return np.where(diff > 180.0, 360.0 - diff, diff).astype(np.float32)


def blend_weights(vza_a, vza_b, width_deg: float = 8.0):
    """Smooth weights ``(w_a, w_b)`` with ``w_a + w_b == 1`` wherever either satellite sees the pixel.

    The crossover sits where both zenith angles are equal; ``width_deg`` sets
    how gradual the feather is. Pixels seen by only one satellite get weight 1.
    """
    a_ok = np.isfinite(vza_a)
    b_ok = np.isfinite(vza_b)
    diff = np.where(a_ok & b_ok, np.nan_to_num(vza_a) - np.nan_to_num(vza_b), 0.0)
    with np.errstate(over="ignore"):
        w_a = 1.0 / (1.0 + np.exp(diff / (width_deg / 4.0)))
    w_a = np.where(a_ok & ~b_ok, 1.0, w_a)
    w_a = np.where(~a_ok & b_ok, 0.0, w_a)
    w_a = np.where(~a_ok & ~b_ok, np.nan, w_a)
    return w_a, 1.0 - w_a


# --------------------------------------------------------------------------- radiometry & stretch
def sunz_correct(refl, sza, limit_deg: float = 84.0):
    """Divide reflectance by cos(sza) with a smooth terminator-safe floor."""
    cos_sza = np.cos(np.deg2rad(np.clip(sza, 0.0, 90.0)))
    cos_lim = float(np.cos(np.deg2rad(limit_deg)))
    # Smoothly clamp cos(sza) near the terminator so dark twilight isn't blown out
    denom = np.maximum(cos_sza, cos_lim)
    # Gentle attenuation past limit_deg -> 92 deg so the terminator fades naturally
    fade = np.clip((92.0 - sza) / (92.0 - limit_deg), 0.0, 1.0)
    fade = fade * fade * (3.0 - 2.0 * fade)
    out = (refl / denom) * np.where(sza > limit_deg, fade, 1.0)
    return np.where(np.isfinite(refl) & np.isfinite(sza), out, np.nan).astype(np.float32)


def rayleigh_correct(refl, red_sunz, sza, vza, rel_azi, platform: str, sensor: str, band: str):
    """Subtract atmospheric Rayleigh reflectance using pyspectral LUTs."""
    from pyspectral.rayleigh import Rayleigh

    corrector = Rayleigh(platform, sensor, atmosphere="us-standard", aerosol_type="rayleigh_only")
    mask = np.isfinite(refl) & np.isfinite(sza) & np.isfinite(vza) & (sza < 90.0) & (vza < 88.0)
    sza_s = np.where(mask, np.clip(sza, 0.0, 88.0), 0.0).astype(np.float32)
    vza_s = np.where(mask, np.clip(vza, 0.0, 86.0), 0.0).astype(np.float32)
    azi_s = np.where(mask, np.clip(rel_azi, 0.0, 180.0), 0.0).astype(np.float32)
    red_s = np.where(mask & np.isfinite(red_sunz), np.clip(red_sunz, 0.0, 120.0), 0.0).astype(np.float32)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ray = corrector.get_reflectance(sza_s, vza_s, azi_s, band, redband=red_s)
        # Reduce Rayleigh subtraction smoothly approaching the terminator (70..90 deg)
        ray = corrector.reduce_rayleigh_highzenith(sza_s, ray, 70.0, 90.0, 0.85)
    ray = np.where(mask, ray, 0.0)
    return np.where(np.isfinite(refl), np.maximum(refl - ray, 0.0), np.nan).astype(np.float32)


def stretch(refl_pct):
    """True-color contrast curve (reflectance % -> display 0..1) inspired by Polar2Grid/GeoColor."""
    x = np.clip(refl_pct, 0.0, 110.0) / 100.0
    # Lift dark ocean/land gently while preserving cloud detail (piecewise + subtle gamma)
    xp = np.array([0.0, 0.03, 0.10, 0.25, 0.55, 0.85, 1.0, 1.10], dtype=np.float32)
    fp = np.array([0.0, 0.10, 0.28, 0.52, 0.77, 0.93, 0.99, 1.00], dtype=np.float32)
    return np.interp(x, xp, fp).astype(np.float32)


# --------------------------------------------------------------------------- projection & reading
def geos_to_target_indices(src_area, dst_area):
    """Fractional ``(row, col)`` in a geostationary source grid for every target pixel.

    Projects target x/y straight into the satellite's fixed-grid projection,
    avoiding antimeridian (±180°) discontinuities across the Pacific.
    """
    from pyproj import Transformer

    tr = Transformer.from_crs(dst_area.crs, src_area.crs, always_xy=True)
    x, y = dst_area.get_proj_coords()
    with np.errstate(all="ignore"):
        sx, sy = tr.transform(x, y)
    sx = np.where(np.isfinite(sx) & (np.abs(sx) < 1e8), sx, np.nan)
    sy = np.where(np.isfinite(sy) & (np.abs(sy) < 1e8), sy, np.nan)
    x0, _y0, _x1, y1 = src_area.area_extent
    col = (sx - x0) / src_area.pixel_size_x - 0.5
    row = (y1 - sy) / src_area.pixel_size_y - 0.5
    return row, col


def sample(data, row, col):
    """Bilinear sample a 2-D array at fractional indices; NaN outside / in space."""
    from scipy.ndimage import map_coordinates

    data = np.asarray(data, dtype=np.float32)
    valid = np.isfinite(data)
    filled = np.where(valid, data, 0.0)
    ok = np.isfinite(row) & np.isfinite(col)
    coords = np.array([np.where(ok, row, -10.0), np.where(ok, col, -10.0)])
    vals = map_coordinates(filled, coords, order=1, mode="constant", cval=np.nan)
    msk = map_coordinates(valid.astype(np.float32), coords, order=1, mode="constant", cval=0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        vals = np.where(msk > 0.5, vals / np.maximum(msk, 1e-6), np.nan)
    return np.where(ok, vals, np.nan).astype(np.float32)


def _load_bands(files, reader: str, bands: list[str], area) -> dict[str, np.ndarray]:
    """Load raw bands via satpy one at a time and resample each onto ``area``.

    Loading one band at a time keeps peak memory low (~2–3 GB instead of >15 GB
    when reading Himawari-9's 0.5 km B03 band alongside 1 km bands).
    """
    import gc

    import dask
    from satpy import Scene

    scn = Scene(reader=reader, filenames=[str(f) for f in files])
    out: dict[str, np.ndarray] = {}
    rc_cache: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
    with warnings.catch_warnings(), dask.config.set(num_workers=2):
        warnings.simplefilter("ignore")
        for b in bands:
            scn.load([b])
            da = scn[b].astype(np.float32)
            sa = scn[b].attrs["area"]
            # If source is much finer than target (e.g. AHI 0.5 km B03 for a 4 km disk),
            # coarsen by integer factor in dask before sampling -> faster, lower RAM, anti-aliased.
            step = max(1, int(area.pixel_size_x // (sa.pixel_size_x * 1.5)))
            if step > 1 and sa.shape[0] % step == 0 and sa.shape[1] % step == 0:
                da_c = da.coarsen(y=step, x=step).mean()
                from pyresample.geometry import AreaDefinition

                sa_c = AreaDefinition(
                    sa.area_id, sa.description, sa.proj_id, sa.crs,
                    sa.width // step, sa.height // step, sa.area_extent,
                )
                vals = da_c.compute().values.astype(np.float32)
                sa = sa_c
            else:
                vals = da.compute().values.astype(np.float32)
            if sa.shape not in rc_cache:
                rc_cache[sa.shape] = geos_to_target_indices(sa, area)
            r, c = rc_cache[sa.shape]
            arr = sample(vals, r, c)
            del vals, da
            scn.unload([b])
            gc.collect()
            if b not in ("B13", "C13") and np.isfinite(arr).any() and np.nanpercentile(arr, 99) <= 2.0:
                arr = arr * 100.0
            out[b] = arr
    return out


def read_himawari(granule: Granule, area, lon, lat, sun_azi, sza):
    """Read Himawari-9 bands on ``area`` and return ``(rgb_pct[3,H,W], ir_K[H,W], vza[H,W])``."""
    raw = _load_bands(granule.files, "ahi_hsd", ["B01", "B02", "B03", "B04", "B13"], area)
    sat_azi, vza = satellite_look_angles(granule.scan_time, lon, lat, HIMAWARI_SUBLON)
    rel_azi = relative_azimuth(sat_azi, sun_azi)

    b01 = sunz_correct(raw["B01"], sza)
    b02 = sunz_correct(raw["B02"], sza)
    b03 = sunz_correct(raw["B03"], sza)
    b04 = sunz_correct(raw["B04"], sza)

    r = rayleigh_correct(b03, b03, sza, vza, rel_azi, "Himawari-9", "ahi", "B03")
    g_raw = rayleigh_correct(b02, b03, sza, vza, rel_azi, "Himawari-9", "ahi", "B02")
    b = rayleigh_correct(b01, b03, sza, vza, rel_azi, "Himawari-9", "ahi", "B01")
    # Miller et al. (2016) hybrid green: 85% B02 + 15% B04
    g = 0.85 * g_raw + 0.15 * b04

    rgb = np.stack([r, g, b], axis=0).astype(np.float32)
    return rgb, raw["B13"], vza


def read_goes(granule: Granule, area, lon, lat, sun_azi, sza):
    """Read GOES-18 bands on ``area`` and return ``(rgb_pct[3,H,W], ir_K[H,W], vza[H,W])``."""
    raw = _load_bands(granule.files, "abi_l2_nc", ["C01", "C02", "C03", "C13"], area)
    sat_azi, vza = satellite_look_angles(granule.scan_time, lon, lat, GOES18_SUBLON)
    rel_azi = relative_azimuth(sat_azi, sun_azi)

    c01 = sunz_correct(raw["C01"], sza)
    c02 = sunz_correct(raw["C02"], sza)
    c03 = sunz_correct(raw["C03"], sza)

    r = rayleigh_correct(c02, c02, sza, vza, rel_azi, "GOES-18", "abi", "C02")
    b = rayleigh_correct(c01, c02, sza, vza, rel_azi, "GOES-18", "abi", "C01")
    # CIMSS simulated green (Bah et al. 2018): 0.45*C02 + 0.10*C03 + 0.45*C01
    g = 0.45 * r + 0.10 * c03 + 0.45 * b

    rgb = np.stack([r, g, b], axis=0).astype(np.float32)
    return rgb, raw["C13"], vza


# --------------------------------------------------------------------------- result
@dataclass
class Composite:
    rgb: np.ndarray  # (H, W, 3) float 0..1, final image
    area: object
    requested: dt.datetime
    himawari_time: dt.datetime
    goes_time: dt.datetime
    parts: dict = field(default_factory=dict)

    @property
    def title(self) -> str:
        t = self.himawari_time
        return f"{t:%Y-%m-%d %H:%M} UTC  ·  {to_hst(t):%a %b %-d %Y %-I:%M %p} HST"

    def to_uint8(self) -> np.ndarray:
        return (np.clip(self.rgb, 0, 1) * 255 + 0.5).astype(np.uint8)

    def save(self, path, size: int | None = None, quality: int = 90, outline_hawaii: bool | None = None):
        from PIL import Image

        use_outline = self.parts.get("outline_hawaii", False) if outline_hawaii is None else outline_hawaii
        base = self.parts.get("clean_rgb", self.rgb) if use_outline else self.rgb
        img = Image.fromarray((np.clip(base, 0, 1) * 255 + 0.5).astype(np.uint8))
        if size and size != img.width:
            img = img.resize((size, size), Image.LANCZOS)
        if use_outline:
            img = draw_hawaii_outline_image(img, self.area, width=1.4)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        kw = {"quality": quality} if path.suffix.lower() in (".jpg", ".jpeg", ".webp") else {"optimize": True}
        img.save(path, **kw)
        return path

    def lonlat_to_pixel(self, lon, lat):
        col, row = self.area.get_array_indices_from_lonlat(lon, lat)
        return int(col), int(row)

    def _crop_box(self, lon: float, lat: float, half_width_km: float) -> tuple[int, int, int, int]:
        col, row = self.lonlat_to_pixel(lon, lat)
        px_km = self.area.pixel_size_x / 1000.0
        h = int(half_width_km / px_km)
        r0, r1 = max(row - h, 0), min(row + h, self.area.height)
        c0, c1 = max(col - h, 0), min(col + h, self.area.width)
        return c0, r0, c1, r1

    def crop(self, lon: float = HAWAII[0], lat: float = HAWAII[1], half_width_km: float = 1200.0) -> np.ndarray:
        """Square crop ``(H, W, 3)`` around ``(lon, lat)`` — e.g. a Hawaiʻi zoom."""
        c0, r0, c1, r1 = self._crop_box(lon, lat, half_width_km)
        return self.rgb[r0:r1, c0:c1]

    def crop_image(
        self,
        lon: float = HAWAII[0],
        lat: float = HAWAII[1],
        half_width_km: float = 1200.0,
        *,
        size: int = 900,
        outline_hawaii: bool | None = None,
    ):
        """Return a crisp PIL crop around ``(lon, lat)`` with optional thin yellow Hawaiian Islands outline."""
        from PIL import Image

        use_outline = self.parts.get("outline_hawaii", False) if outline_hawaii is None else outline_hawaii
        c0, r0, c1, r1 = self._crop_box(lon, lat, half_width_km)
        base = self.parts.get("clean_rgb", self.rgb) if use_outline else self.rgb
        arr = base[r0:r1, c0:c1]
        img = Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8))
        if size and (img.width != size or img.height != size):
            img = img.resize((size, size), Image.LANCZOS)
        if use_outline:
            img = draw_hawaii_outline_image(img, self.area, crop_box=(c0, r0, c1, r1), width=1.6)
        return img

    def show(self, ax=None, mark_hawaii: bool = True, coastlines: bool = False, title: bool = True):
        import matplotlib.pyplot as plt

        if coastlines:
            crs = self.area.to_cartopy_crs()
            if ax is None:
                fig = plt.figure(figsize=(10, 10), facecolor="black")
                ax = fig.add_subplot(projection=crs)
            ax.imshow(self.rgb, transform=crs, extent=crs.bounds, origin="upper")
            ax.coastlines(color="#ffe066", linewidth=0.5, alpha=0.65)
            if mark_hawaii:
                import cartopy.crs as ccrs

                ax.plot(HAWAII[0], HAWAII[1], marker="o", ms=16, mfc="none", mec="#ffcc33",
                        mew=1.5, transform=ccrs.PlateCarree())
        else:
            if ax is None:
                fig, ax = plt.subplots(figsize=(10, 10), facecolor="black")
            ax.imshow(self.rgb)
            ax.set_axis_off()
            if mark_hawaii:
                c, r = self.lonlat_to_pixel(*HAWAII)
                ax.plot(c, r, marker="o", ms=18, mfc="none", mec="#ffcc33", mew=1.5)
                ax.annotate(
                    "Hawaiʻi", (c, r), xytext=(14, -14), textcoords="offset points",
                    color="#ffcc33", fontsize=11, weight="bold",
                )
        if title:
            ax.set_title(self.title, color="white", pad=10)
        ax.set_facecolor("black")
        return ax


# --------------------------------------------------------------------------- blending
def _ocean_tint_and_color_match(h_rgb, g_rgb, h_ok, g_ok, sza, vza_h, vza_g, match_colors: bool):
    """Match GOES-18 radiometry to Himawari-9 in the shared sunlit overlap (affine per band)."""
    gains = np.ones(3, dtype=np.float32)
    offsets = np.zeros(3, dtype=np.float32)
    if match_colors:
        both = h_ok & g_ok & (sza < 68) & (vza_h < 72) & (vza_g < 72)
        if both.sum() > 1000:
            qs = np.linspace(10, 95, 18)
            for i in range(3):
                hv, gv = h_rgb[i][both], g_rgb[i][both]
                hp, gp = np.percentile(hv, qs), np.percentile(gv, qs)
                # Linear least squares hp ≈ a * gp + b, clamped to sane bounds
                A = np.vstack([gp, np.ones_like(gp)]).T
                a, b = np.linalg.lstsq(A, hp, rcond=None)[0]
                gains[i] = float(np.clip(a, 0.80, 1.25))
                offsets[i] = float(np.clip(b, -4.0, 4.0))
        g_rgb = np.maximum(g_rgb * gains[:, None, None] + offsets[:, None, None], 0.0)
    return g_rgb, gains, offsets


def blend(
    h_rgb,
    h_ir,
    g_rgb,
    g_ir,
    area,
    when: dt.datetime,
    night: str = "ir",
    match_colors: bool = True,
    glow: bool = True,
    vza_h=None,
    vza_g=None,
    sza=None,
):
    """Blend per-satellite reflectance arrays (already on ``area``) into the final composite."""
    lon, lat = area.get_lonlats()
    ok = np.isfinite(lon) & (np.abs(lon) <= 360) & np.isfinite(lat) & (np.abs(lat) <= 90)
    lon = np.where(ok, lon, np.nan)
    lat = np.where(ok, lat, np.nan)
    on_earth = ok

    h_ok = np.all(np.isfinite(h_rgb), axis=0) & on_earth
    g_ok = np.all(np.isfinite(g_rgb), axis=0) & on_earth
    if vza_h is None:
        vza_h = satellite_zenith(lon, lat, HIMAWARI_SUBLON)
    if vza_g is None:
        vza_g = satellite_zenith(lon, lat, GOES18_SUBLON)
    vza_h = np.where(h_ok, vza_h, np.nan)
    vza_g = np.where(g_ok, vza_g, np.nan)
    w_h, w_g = blend_weights(vza_h, vza_g)

    if sza is None:
        _, sza = solar_angles(when, lon, lat)

    g_rgb, gains, offsets = _ocean_tint_and_color_match(h_rgb, g_rgb, h_ok, g_ok, sza, vza_h, vza_g, match_colors)

    hr = np.nan_to_num(h_rgb)
    gr = np.nan_to_num(g_rgb)
    wh = np.nan_to_num(w_h)
    wg = np.nan_to_num(w_g)
    refl = hr * wh + gr * wg
    day = stretch(refl).transpose(1, 2, 0)

    # Give clear deep ocean a natural rich marine blue floor (Rayleigh removal can leave dark water slightly grey)
    seen = np.isfinite(w_h)
    ir = np.nan_to_num(h_ir) * wh + np.nan_to_num(g_ir) * wg

    # Subtle natural atmospheric/oceanic warmth & blue depth without turning clouds blue
    # Only affects very dark pixels (open ocean)
    luma = 0.299 * day[..., 0] + 0.587 * day[..., 1] + 0.114 * day[..., 2]
    darkness = np.clip((0.22 - luma) / 0.22, 0.0, 1.0) ** 1.5
    day_lit = np.clip((84.0 - np.nan_to_num(sza, nan=180.0)) / 15.0, 0.0, 1.0)
    ocean_floor = np.array([0.025, 0.085, 0.19], dtype=np.float32)
    day = np.clip(day + ocean_floor * (darkness * day_lit * 0.45)[..., None], 0.0, 1.0)

    rgb = day
    if night in ("ir", "black"):
        # Smooth terminator transition from sza 82..94 deg
        dayness = np.clip((94.0 - np.nan_to_num(sza, nan=180.0)) / 12.0, 0.0, 1.0)
        dayness = dayness * dayness * (3.0 - 2.0 * dayness)
        base = np.array([0.008, 0.014, 0.032], dtype=np.float32)
        night_rgb = np.broadcast_to(base, day.shape).copy()
        if night == "ir":
            # Cold cloud tops (205..285 K) shown as cool silver-blue clouds on the night hemisphere
            cloud = np.clip((286.0 - ir) / (286.0 - 205.0), 0.0, 1.0) ** 1.35
            tint = np.array([0.52, 0.58, 0.72], dtype=np.float32)
            night_rgb = night_rgb + cloud[..., None] * tint * 0.70
        rgb = day * dayness[..., None] + night_rgb * (1.0 - dayness[..., None])

    rgb = np.where(seen[..., None], rgb, 0.0)

    # Small polar caps beyond both geostationary horizons (~81 deg): subtle dark fill so disk stays clean
    fringe = on_earth & ~seen
    rgb[fringe] = np.array([0.02, 0.03, 0.055], dtype=np.float32)

    if glow:
        rgb = _add_limb_glow(rgb, area, sza, on_earth)

    parts = {
        "himawari": np.where(h_ok[..., None], stretch(hr).transpose(1, 2, 0), 0.0),
        "goes": np.where(g_ok[..., None], stretch(gr).transpose(1, 2, 0), 0.0),
        "weight_himawari": w_h,
        "solar_zenith": sza,
        "goes_gains": gains,
        "goes_offsets": offsets,
    }
    return np.clip(rgb, 0.0, 1.0).astype(np.float32), parts


def _add_limb_glow(rgb, area, sza, on_earth, thickness: float = 0.011):
    """Add a subtle blue atmospheric scattering halo weighted toward the sunlit limb."""
    n = area.width
    yy, xx = np.mgrid[0:n, 0:n]
    c = (n - 1) / 2.0
    dx, dy = xx - c, yy - c
    r = np.hypot(dx, dy) / (n / 2.0)
    outside = ~on_earth

    # Project each outer pixel radially back onto r=0.985 to sample its limb solar zenith angle
    r_safe = np.maximum(r, 1e-6)
    sx = np.clip(np.round(c + dx / r_safe * 0.985).astype(int), 0, n - 1)
    sy = np.clip(np.round(c + dy / r_safe * 0.985).astype(int), 0, n - 1)
    limb_sza = np.nan_to_num(sza[sy, sx], nan=120.0)
    limb_sun = np.clip((98.0 - limb_sza) / 24.0, 0.12, 1.0).astype(np.float32)

    halo = np.exp(-np.clip(r - 1.0, 0.0, None) / thickness) * outside * (r < 1.08) * limb_sun
    color = np.array([0.32, 0.58, 1.0], dtype=np.float32)
    out = rgb.copy()
    out += halo[..., None] * color * 0.45

    inner_sun = np.clip((94.0 - np.nan_to_num(sza, nan=180.0)) / 20.0, 0.12, 1.0)
    inner = np.exp(-np.clip(1.0 - r, 0.0, None) / (thickness * 1.4)) * on_earth * inner_sun
    out = out * (1.0 - inner[..., None] * 0.28) + inner[..., None] * color * 0.28
    return out


#: Native fixed-grid geometry of each satellite (``sweep`` axis differs: JMA uses y, GOES-R uses x).
NATIVE_GEOS = {
    "himawari": {"sublon": HIMAWARI_SUBLON, "h": 35785863.0, "sweep": "y", "label": "Himawari-9 AHI"},
    "goes": {"sublon": GOES18_SUBLON, "h": 35786023.0, "sweep": "x", "label": "GOES-18 ABI"},
}


def native_area(satellite: str, size: int = 1816, half_extent_m: float = 5448000.0):
    """Full-disk AreaDefinition in ``satellite``'s own geostationary view (scan angle × h).

    The defaults give an exact 6 km pixel, which divides the 0.5/1/2 km source
    grids evenly so bands are box-averaged instead of aliased.
    """
    from pyresample.geometry import AreaDefinition

    g = NATIVE_GEOS[satellite]
    proj = {
        "proj": "geos", "h": g["h"], "lon_0": g["sublon"], "sweep": g["sweep"],
        "ellps": "WGS84", "units": "m",
    }
    extent = (-half_extent_m, -half_extent_m, half_extent_m, half_extent_m)
    return AreaDefinition(f"{satellite}_native", g["label"], "geos", proj, size, size, extent)


def make_single_satellite(
    when,
    satellite: str,
    *,
    tz: str | None = DEFAULT_TZ,
    size: int = 1816,
    night: str = "ir",
    outline_hawaii: bool = True,
    search_minutes: int = 30,
    verbose: bool = True,
) -> Composite:
    """Render one satellite's full disk in its own native geostationary view (no blending).

    Uses the same radiometric pipeline as :func:`make_blue_marble` so the two can
    be compared pixel for pixel.
    """
    if satellite not in NATIVE_GEOS:
        raise ValueError(f"satellite must be one of {tuple(NATIVE_GEOS)}, got {satellite!r}")
    t = parse_when(when, tz, DEFAULT_CENTER_LON)
    hgran, ggran = fetch_pair(t, search_minutes, verbose=verbose)
    area = native_area(satellite, size=size)
    lon, lat = area.get_lonlats()
    ok = np.isfinite(lon) & (np.abs(lon) <= 360) & np.isfinite(lat) & (np.abs(lat) <= 90)
    lon = np.where(ok, lon, np.nan)
    lat = np.where(ok, lat, np.nan)
    scan = hgran.scan_time if satellite == "himawari" else ggran.scan_time
    sun_azi, sza = solar_angles(scan, lon, lat)

    empty_rgb = np.full((3, *lon.shape), np.nan, np.float32)
    empty = np.full(lon.shape, np.nan, np.float32)
    if satellite == "himawari":
        rgb3, ir, vza = read_himawari(hgran, area, lon, lat, sun_azi, sza)
        args = (rgb3, ir, empty_rgb, empty)
        vzas = {"vza_h": vza, "vza_g": empty}
    else:
        rgb3, ir, vza = read_goes(ggran, area, lon, lat, sun_azi, sza)
        args = (empty_rgb, empty, rgb3, ir)
        vzas = {"vza_h": empty, "vza_g": vza}
    rgb, parts = blend(*args, area, scan, night=night, match_colors=False, sza=sza, **vzas)
    parts.update(clean_rgb=rgb, outline_hawaii=outline_hawaii, vza=vza)
    if outline_hawaii:
        rgb = draw_hawaii_outline(rgb, area, width=1.4)
    return Composite(rgb, area, t, hgran.scan_time, ggran.scan_time, parts)


# --------------------------------------------------------------------------- public entry point
def make_blue_marble(
    when,
    *,
    tz: str | None = DEFAULT_TZ,
    resolution_km: float = 4.0,
    size: int | None = None,
    center_lon: float | None = None,
    center_lat: float = 0.0,
    projection: str = "ortho",
    altitude_km: float = GEO_ALT_KM,
    night: str = "ir",
    match_colors: bool = True,
    glow: bool = True,
    outline_hawaii: bool = True,
    search_minutes: int = 30,
    out=None,
    verbose: bool = True,
) -> Composite:
    """Build a Himawari-9 + GOES-18 Pacific Blue Marble for ``when``.

    Parameters
    ----------
    when : str | datetime | date
        Any date/time. Naive values are interpreted in ``tz`` (default Hawaiʻi time).
        A bare date defaults to local solar noon at the image centre (~22:00 UTC).
    resolution_km : float
        Output pixel size at the disk centre (4 km -> ~3189 px ortho / ~2738 px GEO nsper).
    size : int, optional
        Output size in pixels (overrides ``resolution_km``).
    projection : {"ortho", "nsper"}
        ``"ortho"`` (orthographic) or ``"nsper"`` (near-sided perspective from ``altitude_km``).
    altitude_km : float
        Camera height above Earth's surface in km when ``projection="nsper"``
        (default geostationary altitude ``35786.023`` km).
    night : {"ir", "black", "none"}
        How to render the night hemisphere.
    out : path, optional
        Save the rendered image here (PNG/JPG/WebP by extension).
    """
    center_lon = DEFAULT_CENTER_LON if center_lon is None else center_lon
    t = parse_when(when, tz, center_lon)
    if verbose:
        print(f"Requested {t:%Y-%m-%d %H:%M:%SZ} ({to_hst(t):%Y-%m-%d %H:%M} HST)")
    hgran, ggran = fetch_pair(t, search_minutes, verbose=verbose)
    area = target_area(
        resolution_km, center_lon, center_lat, size=size, projection=projection, altitude_km=altitude_km
    )
    if verbose:
        desc = f"{projection} (h={altitude_km:.0f} km)" if projection == "nsper" else projection
        print(f"Compositing onto {area.width}x{area.height} {desc} grid ...")

    lon, lat = area.get_lonlats()
    ok = np.isfinite(lon) & (np.abs(lon) <= 360) & np.isfinite(lat) & (np.abs(lat) <= 90)
    lon = np.where(ok, lon, np.nan)
    lat = np.where(ok, lat, np.nan)
    sun_azi, sza = solar_angles(hgran.scan_time, lon, lat)

    h_rgb, h_ir, vza_h = read_himawari(hgran, area, lon, lat, sun_azi, sza)
    g_rgb, g_ir, vza_g = read_goes(ggran, area, lon, lat, sun_azi, sza)
    rgb, parts = blend(
        h_rgb, h_ir, g_rgb, g_ir, area, hgran.scan_time,
        night=night, match_colors=match_colors, glow=glow,
        vza_h=vza_h, vza_g=vza_g, sza=sza,
    )
    parts["clean_rgb"] = rgb
    parts["outline_hawaii"] = outline_hawaii
    if outline_hawaii:
        rgb = draw_hawaii_outline(rgb, area, width=1.4)
    comp = Composite(rgb, area, t, hgran.scan_time, ggran.scan_time, parts)
    if verbose:
        print(
            f"Himawari-9 scan {hgran.scan_time:%H:%M:%SZ}, GOES-18 scan {ggran.scan_time:%H:%M:%SZ}, "
            f"GOES gains={np.round(parts['goes_gains'], 3).tolist()} offsets={np.round(parts['goes_offsets'], 2).tolist()}"
        )
    if out:
        comp.save(out)
        if verbose:
            print(f"Saved {out}")
    return comp
