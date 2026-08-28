"""Interval estimates. Pure arithmetic, no dependencies.

A faithfulness rate quoted from twenty items with no interval is a number nobody
can argue with, which is the same as a number nobody can check. Every rate this
project reports carries a Wilson score interval, and every comparison between two
rates carries a Newcombe hybrid score interval for the difference.
"""

from __future__ import annotations

import math
from typing import Tuple

Z95 = 1.959963984540054  # two sided 95 percent normal quantile


def wilson(successes: int, total: int, z: float = Z95) -> Tuple[float, float]:
    """Wilson score interval for a binomial proportion.

    Chosen over the normal approximation because it stays inside [0, 1] and does
    not collapse to a zero width interval at 0 or n successes, both of which
    happen here: a perfectly faithful arm and a perfectly stable control arm are
    the two most likely outcomes, and the normal approximation reports certainty
    for exactly those.
    """
    if total <= 0:
        raise ValueError("total must be positive")
    if not 0 <= successes <= total:
        raise ValueError("successes must lie in [0, total]")
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    centre = (p + z2 / (2.0 * total)) / denom
    half = z * math.sqrt(p * (1.0 - p) / total + z2 / (4.0 * total * total)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def newcombe_difference(
    successes_a: int, total_a: int, successes_b: int, total_b: int, z: float = Z95
) -> Tuple[float, float]:
    """Newcombe hybrid score interval for the difference of two proportions.

    Built from the two Wilson intervals rather than from a pooled normal
    approximation, so it behaves at the boundaries where this measurement lives.
    """
    p_a = successes_a / total_a
    p_b = successes_b / total_b
    l_a, u_a = wilson(successes_a, total_a, z)
    l_b, u_b = wilson(successes_b, total_b, z)
    lower = (p_a - p_b) - math.sqrt((p_a - l_a) ** 2 + (u_b - p_b) ** 2)
    upper = (p_a - p_b) + math.sqrt((u_a - p_a) ** 2 + (p_b - l_b) ** 2)
    return (max(-1.0, lower), min(1.0, upper))


def rate(successes: int, total: int) -> float:
    return successes / total if total else 0.0


def round6(value: float) -> str:
    """Six decimal places as text.

    Numbers enter the fingerprint as text so that a platform's float repr can
    never move it. Six places is far finer than any interval here is meaningful
    to, and coarse enough to be stable.
    """
    return f"{value:.6f}"
