"""What the sign of each driver means, and a check that wording agrees with it.

A driver's figure says how much it moved the result, not which way the driver
itself moved: a positive trade-discount effect means a lower discount.
"""
from __future__ import annotations

import re

from app.contracts import Effect

# driver: (how it reads in a sentence, its name in text, whether a rise in it raises the result)
_DRIVERS: dict[str, tuple[str, str, bool]] = {
    "list_price": ("list prices", r"(?:list |selling )?prices?", True),
    "sales_volume_and_mix": ("sales volume and mix", r"(?:sales )?volumes?", True),
    "net_revenue": ("net revenue", r"(?:net )?revenue", True),
    "unit_cost": ("unit costs", r"unit[- ]costs?", False),
    "net_cogs": ("cost of goods sold", r"(?:cost of goods sold|cogs)", False),
    "freight": ("freight cost", r"freight(?: costs?)?", False),
    "trade_discount": ("trade discount", r"trade[- ]discount(?:s|ing)?", False),
    "promotion": ("promotion discount", r"promotion(?:al|s)?(?: discount(?:s|ing)?)?", False),
    "damaged_returns": ("damaged returns", r"damaged[- ](?:goods |product )?returns?", False),
    "refunds": ("refunds", r"refunds?", False),
}
_MORE = r"(?:higher|increased|increase in|rise in|rising|more|greater|larger|growth in|additional)"
_LESS = r"(?:lower|reduced|reduction in|decrease in|decreased|fall in|falling|fewer|less|smaller|decline in|drop in)"


def meaning(effect: Effect) -> str:
    """What the figure says about its driver, in words."""
    value = effect.figure.value
    if not value:
        return "no effect"
    helped = value > 0
    if effect.driver not in _DRIVERS:
        name = effect.driver.replace("_", " ")
        return f"{'more' if helped else 'less'} favourable {name}"
    name, _, raises = _DRIVERS[effect.driver]
    return f"{'higher' if helped == raises else 'lower'} {name}, which {'raised' if helped else 'reduced'} the result"


def wrong_directions(text: str, effects: tuple[Effect, ...]) -> list[str]:
    """Places where the text says a driver rose when it fell, or the reverse."""
    # A note's claim may be quoted in order to contradict it.
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if not re.search(r"\b(?:note|manager)", s, re.IGNORECASE)]
    out = []
    for effect in effects:
        if effect.driver not in _DRIVERS or not effect.figure.value:
            continue
        name, pattern, raises = _DRIVERS[effect.driver]
        rose = (effect.figure.value > 0) == raises
        wrong = rf"\b{_LESS if rose else _MORE}\s+(?:the\s+|in\s+)?{pattern}\b"
        if any(re.search(wrong, s, re.IGNORECASE) for s in sentences):
            out.append(f"The cause is described the wrong way round. The figure means: {meaning(effect)}.")
    return out
