"""Pacific Blue Marble: Himawari-9 + GOES-18 full-disk true-color composites."""

from .composite import Composite, blend, make_blue_marble, target_area
from .gif import save_gif, save_mp4
from .hawaii import draw_hawaii_outline
from .timeutil import parse_when, round_to_slot

__all__ = [
    "Composite",
    "blend",
    "draw_hawaii_outline",
    "make_blue_marble",
    "parse_when",
    "round_to_slot",
    "save_gif",
    "save_mp4",
    "target_area",
]
__version__ = "0.1.0"
