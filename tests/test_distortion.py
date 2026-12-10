import numpy as np
import pytest

from bluemarble.composite import GEO_ALT_KM, native_area, target_area
from bluemarble.distortion import (
    INSTRUMENTS,
    central_angle,
    central_angle_for_vza,
    composite_distortion,
    footprint_factors,
    geometry_from_central_angle,
    ifov_urad,
    location_report,
    parallax_shift_km,
    pixel_footprint,
)
from bluemarble.sources import GOES18_SUBLON, HIMAWARI_SUBLON

HONOLULU = (-157.86, 21.31)


def test_nadir_is_undistorted():
    tang, radial, area = footprint_factors(0.0)
    assert tang == pytest.approx(1.0)
    assert radial == pytest.approx(1.0)
    assert area == pytest.approx(1.0)
    vza, slant = geometry_from_central_angle(0.0)
    assert vza == pytest.approx(0.0)
    assert slant == pytest.approx(GEO_ALT_KM, rel=1e-3)


def test_footprint_grows_monotonically_and_radial_dominates():
    gamma = np.linspace(0, 75, 50)
    tang, radial, area = footprint_factors(gamma)
    assert np.all(np.diff(area) > 0)
    assert np.all(radial >= tang)
    np.testing.assert_allclose(area, tang * radial)


def test_beyond_horizon_is_nan():
    vza, slant = geometry_from_central_angle(85.0)
    assert np.isnan(vza) and np.isnan(slant)
    assert np.isnan(footprint_factors(85.0)[2])
    assert np.isnan(parallax_shift_km(85.0))


def test_known_values_at_60_deg_vza():
    gamma = central_angle_for_vza(60.0)
    vza, _ = geometry_from_central_angle(gamma)
    assert vza == pytest.approx(60.0, abs=1e-6)
    _, radial, area = footprint_factors(gamma)
    assert radial == pytest.approx(2.16, abs=0.01)
    assert area == pytest.approx(2.33, abs=0.01)


def test_parallax_matches_flat_approximation_for_low_clouds():
    for vza in (10, 30, 50, 65):
        g = central_angle_for_vza(vza)
        assert parallax_shift_km(g, 10.0) == pytest.approx(10.0 * np.tan(np.deg2rad(vza)), rel=0.03)


def test_ifov_matches_published_sampling():
    assert ifov_urad(2.0) == pytest.approx(55.9, abs=0.1)
    assert ifov_urad(1.0) == pytest.approx(27.9, abs=0.1)
    assert ifov_urad(0.5) == pytest.approx(14.0, abs=0.1)


def test_honolulu_is_far_more_oblique_from_himawari():
    _, rad_h, area_h, vza_h = pixel_footprint(*HONOLULU, HIMAWARI_SUBLON, nadir_km=1.0)
    _, _, area_g, vza_g = pixel_footprint(*HONOLULU, GOES18_SUBLON, nadir_km=2.0)
    assert float(vza_h) == pytest.approx(71.8, abs=0.2)
    assert float(vza_g) == pytest.approx(34.2, abs=0.2)
    assert float(area_h) > 3 * float(area_g)
    assert float(rad_h) == pytest.approx(3.56, abs=0.02)


def test_location_report_structure_and_blend_choice():
    rep = location_report(*HONOLULU)
    assert rep["weight_himawari"] == pytest.approx(0.0, abs=1e-3)
    for key in INSTRUMENTS:
        assert rep[key]["visible"]
        assert rep[key]["navigation_km"] == pytest.approx(rep[key]["radial_factor"] * INSTRUMENTS[key]["navigation_km"])
    tokyo = location_report(139.69, 35.68)
    assert tokyo["goes"] == {"visible": False}
    assert tokyo["weight_himawari"] == 1.0
    guam = location_report(144.79, 13.44)
    assert guam["goes"]["parallax_km"] is None


def test_seam_is_symmetric():
    rep = location_report(-178.25, 0.0)
    assert rep["himawari"]["vza_deg"] == pytest.approx(rep["goes"]["vza_deg"], abs=0.05)
    assert rep["weight_himawari"] == pytest.approx(0.5, abs=0.01)


def test_composite_blend_beats_either_satellite():
    area = target_area(size=160, projection="nsper")
    lon, lat = area.get_lonlats()
    ok = np.isfinite(lon) & (np.abs(lon) <= 360)
    d = composite_distortion(np.where(ok, lon, np.nan), np.where(ok, lat, np.nan))
    disk = ok.sum()
    frac = {k: (np.where(ok, d[k], np.nan) < 2).sum() / disk for k in ("area_himawari", "area_goes", "area_blend")}
    assert frac["area_blend"] > 0.8
    assert frac["area_blend"] > frac["area_himawari"] + 0.3
    assert frac["area_blend"] > frac["area_goes"] + 0.3
    seam = ok & (np.abs(d["w_himawari"] - 0.5) < 0.2) & (np.abs(np.where(ok, lat, 90)) < 5)
    assert np.nanmedian(d["parallax_gap_km"][seam]) == pytest.approx(2 * 10.9, abs=1.0)


@pytest.mark.parametrize("satellite", ["himawari", "goes"])
def test_native_area_is_centred_on_nadir(satellite):
    area = native_area(satellite, size=181)
    lon, lat = area.get_lonlats()
    sublon = INSTRUMENTS[satellite]["sublon"]
    assert lon[90, 90] == pytest.approx(sublon, abs=0.1)
    assert lat[90, 90] == pytest.approx(0.0, abs=0.1)
    assert float(central_angle(lon[90, 90], lat[90, 90], sublon)) < 0.1
