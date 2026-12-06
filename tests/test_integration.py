"""Slow integration test that fetches a real low-resolution Himawari-9 + GOES-18 slot."""

import numpy as np
import pytest

from bluemarble import make_blue_marble


@pytest.mark.slow
def test_real_lowres_composite(tmp_path):
    out = tmp_path / "marble.png"
    comp = make_blue_marble("2025-07-29 14:40", size=400, out=out, verbose=False)
    assert out.exists() and out.stat().st_size > 10_000
    assert comp.rgb.shape == (400, 400, 3)
    assert np.isfinite(comp.rgb).all()
    assert 0.0 <= comp.rgb.min() <= comp.rgb.max() <= 1.0
    # Center of disk should be sunlit Earth, not black space
    assert comp.rgb[200, 200].mean() > 0.05
    # Corners are outside the Earth limb (space)
    assert comp.rgb[0, 0].mean() < 0.05
