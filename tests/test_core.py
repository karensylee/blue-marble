import datetime as dt

import numpy as np
import pytest

from bluemarble.cli import build_parser
from bluemarble.composite import (
    EARTH_A,
    GEO_ALT_KM,
    blend_weights,
    nsper_extent_radius,
    satellite_zenith,
    stretch,
    target_area,
)
from bluemarble.gif import save_gif, save_mp4
from bluemarble.hawaii import HAWAII_COASTLINES, draw_hawaii_outline, project_hawaii_polylines
from bluemarble.sources import (
    GOES18_SUBLON,
    HIMAWARI_SUBLON,
    goes_prefix,
    goes_start_time,
    himawari_key,
    pick_goes_key,
)
from bluemarble.timeutil import UTC, candidate_slots, local_solar_noon_utc, parse_when, round_to_slot


# ----------------------------------------------------------------- time parsing
def test_naive_time_is_hawaii():
    t = parse_when("2025-07-29 14:43")
    assert t == dt.datetime(2025, 7, 30, 0, 43, tzinfo=UTC)


def test_explicit_utc_and_offsets():
    assert parse_when("2025-07-30T00:43Z") == dt.datetime(2025, 7, 30, 0, 43, tzinfo=UTC)
    assert parse_when("2025-07-29T14:43-10:00") == dt.datetime(2025, 7, 30, 0, 43, tzinfo=UTC)
    assert parse_when("2025-07-30 09:43", tz="Asia/Tokyo") == dt.datetime(2025, 7, 30, 0, 43, tzinfo=UTC)


def test_datetime_inputs():
    aware = dt.datetime(2026, 3, 23, 1, 0, tzinfo=UTC)
    assert parse_when(aware) == aware
    naive = dt.datetime(2026, 3, 22, 15, 0)
    assert parse_when(naive) == dt.datetime(2026, 3, 23, 1, 0, tzinfo=UTC)
    assert parse_when(naive, tz=None) == dt.datetime(2026, 3, 22, 15, 0, tzinfo=UTC)


def test_date_only_is_solar_noon_at_centre():
    t = parse_when("2026-09-02")
    # 178.25 W -> noon is 11.88 h after 12 UTC -> 23:53 UTC
    assert t.date() == dt.date(2026, 9, 2)
    assert 23 <= t.hour <= 24
    assert parse_when(dt.date(2026, 9, 2)) == t
    assert local_solar_noon_utc(dt.date(2026, 1, 1), 0.0) == dt.datetime(2026, 1, 1, 12, tzinfo=UTC)


def test_bad_input():
    with pytest.raises(TypeError):
        parse_when(12345)


@pytest.mark.parametrize(
    "given, expected",
    [
        ("2025-07-30T00:44:59Z", "2025-07-30T00:40:00+00:00"),
        ("2025-07-30T00:45:00Z", "2025-07-30T00:50:00+00:00"),
        ("2025-07-30T00:40:00Z", "2025-07-30T00:40:00+00:00"),
        ("2025-12-31T23:56:00Z", "2026-01-01T00:00:00+00:00"),  # year rollover
        ("2026-03-22 13:57", "2026-03-23T00:00:00+00:00"),  # HST -> next UTC day
    ],
)
def test_round_to_slot(given, expected):
    assert round_to_slot(parse_when(given)).isoformat() == expected


def test_round_needs_aware():
    with pytest.raises(ValueError):
        round_to_slot(dt.datetime(2025, 1, 1))


def test_candidate_slots_order():
    t = dt.datetime(2025, 7, 30, 0, 41, tzinfo=UTC)
    slots = [s.strftime("%H%M") for s in candidate_slots(t, 20)]
    assert slots == ["0040", "0050", "0030", "0100", "0020"]


# ----------------------------------------------------------------- S3 keys
def test_himawari_key():
    t = dt.datetime(2026, 3, 22, 22, 0, tzinfo=UTC)
    assert himawari_key(t, "B03", 1) == (
        "noaa-himawari9/AHI-L1b-FLDK/2026/03/22/2200/HS_H09_20260322_2200_B03_FLDK_R05_S0110.DAT.bz2"
    )
    assert himawari_key(t, "B13", 10).endswith("_B13_FLDK_R20_S1010.DAT.bz2")


def test_goes_prefix_uses_day_of_year():
    t = dt.datetime(2025, 7, 30, 0, 40, tzinfo=UTC)
    assert goes_prefix(t) == "noaa-goes18/ABI-L2-MCMIPF/2025/211/00/"


def test_goes_start_time_and_pick():
    keys = [
        "noaa-goes18/ABI-L2-MCMIPF/2025/211/00/OR_ABI-L2-MCMIPF-M6_G18_s20252110030218_e20252110039538_c1.nc",
        "noaa-goes18/ABI-L2-MCMIPF/2025/211/00/OR_ABI-L2-MCMIPF-M6_G18_s20252110040218_e20252110049538_c1.nc",
    ]
    assert goes_start_time(keys[1]) == dt.datetime(2025, 7, 30, 0, 40, 21, tzinfo=UTC)
    assert pick_goes_key(keys, dt.datetime(2025, 7, 30, 0, 40, tzinfo=UTC)) == keys[1]
    assert pick_goes_key(keys, dt.datetime(2025, 7, 30, 0, 50, tzinfo=UTC)) is None


# ----------------------------------------------------------------- geometry / blending
def test_satellite_zenith():
    assert satellite_zenith(np.array([HIMAWARI_SUBLON]), np.array([0.0]), HIMAWARI_SUBLON)[0] == pytest.approx(0)
    assert np.isnan(satellite_zenith(np.array([HIMAWARI_SUBLON + 100]), np.array([0.0]), HIMAWARI_SUBLON)[0])
    v = satellite_zenith(np.array([-157.8]), np.array([20.8]), GOES18_SUBLON)[0]
    assert 25 < v < 35  # Hawaii from GOES-West


def test_blend_weights_sum_to_one():
    rng = np.random.default_rng(0)
    a = rng.uniform(0, 80, (50, 50))
    b = rng.uniform(0, 80, (50, 50))
    a[0, :10] = np.nan
    b[1, :10] = np.nan
    a[2, :5] = b[2, :5] = np.nan
    wa, wb = blend_weights(a, b)
    seen = np.isfinite(a) | np.isfinite(b)
    np.testing.assert_allclose((wa + wb)[seen], 1.0)
    assert np.all(wa[0, :10] == 0) and np.all(wb[1, :10] == 0)
    assert np.all(np.isnan(wa[2, :5]))
    # the satellite seeing the pixel more directly gets more weight
    assert np.all(wa[np.isfinite(a) & np.isfinite(b) & (a < b)] > 0.5)


def test_blend_crossover_at_midpoint():
    lons = np.linspace(170, 200, 301)
    lons = np.where(lons > 180, lons - 360, lons)
    lat = np.zeros_like(lons)
    wh, _ = blend_weights(satellite_zenith(lons, lat, HIMAWARI_SUBLON), satellite_zenith(lons, lat, GOES18_SUBLON))
    mid = lons[np.argmin(np.abs(wh - 0.5))]
    assert mid == pytest.approx(-178.25, abs=0.2)


def test_stretch_range_and_monotonic():
    x = np.linspace(-10, 150, 200)
    y = stretch(x)
    assert y.min() == 0 and y.max() == pytest.approx(1)
    assert np.all(np.diff(y) >= 0)


# ----------------------------------------------------------------- projections (ortho & nsper)
def test_target_area_ortho_and_nsper():
    a_ortho = target_area(resolution_km=10.0, projection="ortho")
    a_geo = target_area(resolution_km=10.0, projection="nsper", altitude_km=GEO_ALT_KM)
    a_low = target_area(resolution_km=10.0, projection="nsper", altitude_km=10_000.0)

    assert a_ortho.proj_dict["proj"] == "ortho"
    assert a_geo.proj_dict["proj"] == "nsper"
    assert a_geo.proj_dict["h"] == pytest.approx(GEO_ALT_KM * 1000.0)
    # Finite perspective sees less than a full hemisphere, shrinking with lower altitude
    assert a_low.area_extent[2] < a_geo.area_extent[2] < a_ortho.area_extent[2] == pytest.approx(EARTH_A)
    assert a_geo.pixel_size_x / 1000.0 == pytest.approx(10.0, rel=1e-2)

    # Center maps back to (center_lon, center_lat), corners are outside the Earth limb
    lon, lat = a_geo.get_lonlats()
    mid = a_geo.width // 2
    assert lon[mid, mid] == pytest.approx(-178.25, abs=0.2)
    assert lat[mid, mid] == pytest.approx(0.0, abs=0.2)
    assert not (np.isfinite(lon[0, 0]) and abs(lon[0, 0]) <= 360)


def test_nsper_validation():
    with pytest.raises(ValueError):
        target_area(projection="mercator")
    with pytest.raises(ValueError):
        nsper_extent_radius(0)
    with pytest.raises(ValueError):
        nsper_extent_radius(-500)


def test_cli_nsper_args():
    args = build_parser().parse_args(
        ["2026-09-04 12:00", "--proj", "nsper", "--altitude-km", "29400", "--size", "1024", "--no-hawaii-outline"]
    )
    assert args.proj == "nsper"
    assert args.altitude_km == pytest.approx(29400.0)
    assert args.size == 1024
    assert args.no_hawaii_outline is True


def test_hawaii_outline_draws_yellow_pixels():
    assert len(HAWAII_COASTLINES) == 8
    area = target_area(size=600, projection="nsper")
    polys = project_hawaii_polylines(area)
    assert len(polys) == 8
    black = np.zeros((600, 600, 3), dtype=np.float32)
    out = draw_hawaii_outline(black, area, width=1.4)
    assert out.shape == black.shape
    yellow = (out[..., 0] > 0.3) & (out[..., 1] > 0.25) & (out[..., 0] > out[..., 2] * 2)
    assert yellow.sum() > 20


def test_save_gif_creates_multiframe_gif(tmp_path):
    from PIL import Image

    imgs = [
        Image.fromarray(np.full((120, 120, 3), 20, dtype=np.uint8)),
        Image.fromarray(np.full((120, 120, 3), 180, dtype=np.uint8)),
    ]
    out = save_gif(imgs, tmp_path / "anim.gif", labels=["Frame 1", "Frame 2"], size=100, duration_ms=500)
    assert out.exists() and out.stat().st_size > 1000
    with Image.open(out) as im:
        assert im.is_animated
        assert im.n_frames == 2
        assert im.size == (100, 100)


def test_save_mp4_creates_playable_video(tmp_path):
    import shutil

    from PIL import Image

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    imgs = [
        Image.fromarray(np.full((128, 128, 3), 30, dtype=np.uint8)),
        Image.fromarray(np.full((128, 128, 3), 160, dtype=np.uint8)),
        Image.fromarray(np.full((128, 128, 3), 90, dtype=np.uint8)),
    ]
    out = save_mp4(imgs, tmp_path / "anim.mp4", labels=["F1", "F2", "F3"], size=128, hold_s=0.4, fade_s=0.15, fps=15)
    assert out.exists() and out.stat().st_size > 1000
    assert out.read_bytes()[4:8] == b"ftyp"
