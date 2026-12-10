"""Pacific Blue Marble: Himawari-9 + GOES-18 full-disk true-color composites."""

from .composite import Composite, blend, make_blue_marble, make_single_satellite, native_area, target_area
from .distortion import composite_distortion, location_report, pixel_footprint
from .gif import save_gif, save_mp4
from .hawaii import draw_hawaii_outline
from .timeutil import parse_when, round_to_slot

__all__ = [
    "Composite",
    "blend",
    "composite_distortion",
    "draw_hawaii_outline",
    "location_report",
    "make_blue_marble",
    "make_single_satellite",
    "native_area",
    "parse_when",
    "pixel_footprint",
    "round_to_slot",
    "save_gif",
    "save_mp4",
    "target_area",
]
__version__ = "0.1.0"
