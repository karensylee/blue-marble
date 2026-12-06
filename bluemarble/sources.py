"""Locate and download Himawari-9 and GOES-18 full-disk granules.

Both archives are public NOAA Open Data Dissemination (NODD) buckets on AWS
and are read anonymously – no credentials or API keys are needed.

* Himawari-9 AHI L1b HSD:  s3://noaa-himawari9/AHI-L1b-FLDK/YYYY/MM/DD/HHMM/
* GOES-18 ABI L2 MCMIP:    s3://noaa-goes18/ABI-L2-MCMIPF/YYYY/DOY/HH/
"""

from __future__ import annotations

import datetime as dt
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .timeutil import UTC, candidate_slots

CACHE_DIR = Path(os.environ.get("BLUEMARBLE_CACHE", Path.home() / ".cache" / "bluemarble"))

HIMAWARI_BUCKET = "noaa-himawari9"
GOES_BUCKET = "noaa-goes18"

#: AHI bands needed: blue, green, red, NIR (hybrid green) and 10.4 um IR (night side).
AHI_BANDS = {"B01": 10, "B02": 10, "B03": 5, "B04": 10, "B13": 20}

HIMAWARI_SUBLON = 140.7
GOES18_SUBLON = -137.2


@dataclass
class Granule:
    satellite: str
    scan_time: dt.datetime
    keys: list[str]
    files: list[Path] = field(default_factory=list)


def _fs():
    import s3fs

    return s3fs.S3FileSystem(anon=True)


# --------------------------------------------------------------------------- keys
def himawari_prefix(slot: dt.datetime) -> str:
    slot = slot.astimezone(UTC)
    return f"{HIMAWARI_BUCKET}/AHI-L1b-FLDK/{slot:%Y/%m/%d/%H%M}/"


def himawari_key(slot: dt.datetime, band: str, segment: int, total: int = 10) -> str:
    slot = slot.astimezone(UTC)
    res = AHI_BANDS[band]
    name = f"HS_H09_{slot:%Y%m%d_%H%M}_{band}_FLDK_R{res:02d}_S{segment:02d}{total:02d}.DAT.bz2"
    return himawari_prefix(slot) + name


def goes_prefix(slot: dt.datetime, product: str = "ABI-L2-MCMIPF") -> str:
    slot = slot.astimezone(UTC)
    return f"{GOES_BUCKET}/{product}/{slot:%Y/%j/%H}/"


_GOES_START = re.compile(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})\d_")


def goes_start_time(key: str) -> dt.datetime:
    m = _GOES_START.search(key)
    if not m:
        raise ValueError(f"No start time in {key}")
    y, doy, hh, mm, ss = (int(g) for g in m.groups())
    return dt.datetime(y, 1, 1, hh, mm, ss, tzinfo=UTC) + dt.timedelta(days=doy - 1)


def pick_goes_key(keys: list[str], slot: dt.datetime, tolerance_s: int = 120) -> str | None:
    """Pick the G18 file whose scan start is within ``tolerance_s`` of ``slot``."""
    best, best_dt = None, None
    for k in keys:
        if "_G18_" not in k:
            continue
        d = abs((goes_start_time(k) - slot).total_seconds())
        if d <= tolerance_s and (best_dt is None or d < best_dt):
            best, best_dt = k, d
    return best


# --------------------------------------------------------------------------- find
def find_himawari(t: dt.datetime, search_minutes: int = 30, fs=None) -> Granule:
    fs = fs or _fs()
    for slot in candidate_slots(t, search_minutes):
        try:
            listing = set(fs.ls(himawari_prefix(slot)))
        except FileNotFoundError:
            continue
        keys = [himawari_key(slot, b, s) for b in AHI_BANDS for s in range(1, 11)]
        if all(k in listing for k in keys):
            return Granule("himawari9", slot, keys)
    raise FileNotFoundError(f"No complete Himawari-9 full disk within ±{search_minutes} min of {t:%Y-%m-%d %H:%MZ}")


def find_goes(t: dt.datetime, search_minutes: int = 30, fs=None) -> Granule:
    fs = fs or _fs()
    listings: dict[str, list[str]] = {}
    for slot in candidate_slots(t, search_minutes):
        prefix = goes_prefix(slot)
        if prefix not in listings:
            try:
                listings[prefix] = fs.ls(prefix)
            except FileNotFoundError:
                listings[prefix] = []
        key = pick_goes_key(listings[prefix], slot)
        if key:
            return Granule("goes18", goes_start_time(key), [key])
    raise FileNotFoundError(f"No GOES-18 full disk within ±{search_minutes} min of {t:%Y-%m-%d %H:%MZ}")


# --------------------------------------------------------------------------- download
def download(granule: Granule, cache_dir: Path = CACHE_DIR, workers: int = 12, fs=None, verbose=True) -> Granule:
    fs = fs or _fs()

    def _one(key: str) -> Path:
        local = cache_dir / key
        if local.exists() and local.stat().st_size > 0:
            return local
        local.parent.mkdir(parents=True, exist_ok=True)
        tmp = local.with_suffix(local.suffix + ".part")
        fs.get(key, str(tmp))
        tmp.rename(local)
        return local

    if verbose:
        print(f"[{granule.satellite}] {len(granule.keys)} file(s) for scan {granule.scan_time:%Y-%m-%d %H:%M:%SZ}")
    with ThreadPoolExecutor(workers) as ex:
        granule.files = list(ex.map(_one, granule.keys))
    return granule


def fetch_pair(t: dt.datetime, search_minutes: int = 30, cache_dir: Path = CACHE_DIR, verbose=True):
    """Find and download the Himawari-9 + GOES-18 full disks nearest ``t``."""
    fs = _fs()
    h = download(find_himawari(t, search_minutes, fs), cache_dir, fs=fs, verbose=verbose)
    g = download(find_goes(t, search_minutes, fs), cache_dir, fs=fs, verbose=verbose)
    return h, g
