"""
Human Kinematics & Behavioral Biometrics Engine for Padrio
Emulates biological human motion and typing dynamics to neutralize statistical anti-bot heuristics.
"""

import math
import random
import time
from typing import List, Tuple, Dict, Any


def ease_in_out_quad(t: float) -> float:
    """Quadratic easing in/out for natural muscular acceleration/deceleration."""
    if t < 0.5:
        return 2.0 * t * t
    return -1.0 + (4.0 - 2.0 * t) * t


def cubic_bezier(
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    p3: Tuple[float, float],
    t: float
) -> Tuple[float, float]:
    """Calculates point (x, y) on a cubic Bézier curve at parameter t in [0, 1]."""
    u = 1.0 - t
    tt = t * t
    uu = u * u
    uuu = uu * u
    ttt = tt * t

    x = uuu * p0[0] + 3 * uu * t * p1[0] + 3 * u * tt * p2[0] + ttt * p3[0]
    y = uuu * p0[1] + 3 * uu * t * p1[1] + 3 * u * tt * p2[1] + ttt * p3[1]
    return (x, y)


def generate_bezier_mouse_path(
    total_dx: int,
    total_dy: int,
    steps: int = 20,
    deviation: float = 0.25,
    jitter: float = 0.5
) -> List[Tuple[int, int]]:
    """
    Generates a sequence of relative (dx, dy) HID mouse steps following a biological Bézier curve.

    Parameters:
    - total_dx: Total horizontal displacement.
    - total_dy: Total vertical displacement.
    - steps: Number of intermediate sample points (default: 20).
    - deviation: Factor for random control point curvature perpendicular to line of motion.
    - jitter: Standard deviation of Gaussian hand tremor noise.

    Returns:
    - List of relative (step_dx, step_dy) tuples clamped to [-127, 127].
    """
    if total_dx == 0 and total_dy == 0:
        return []

    distance = math.hypot(total_dx, total_dy)
    if distance < 5:
        return [(max(-127, min(127, total_dx)), max(-127, min(127, total_dy)))]

    # Compute perpendicular vector for curvature
    nx = -total_dy / distance
    ny = total_dx / distance

    dev_mag = distance * deviation
    side1 = random.choice([-1.0, 1.0])
    side2 = side1 if random.random() < 0.7 else -side1

    p0 = (0.0, 0.0)
    p1 = (
        total_dx * 0.25 + nx * dev_mag * side1 * random.uniform(0.5, 1.2),
        total_dy * 0.25 + ny * dev_mag * side1 * random.uniform(0.5, 1.2)
    )
    p2 = (
        total_dx * 0.75 + nx * dev_mag * side2 * random.uniform(0.5, 1.2),
        total_dy * 0.75 + ny * dev_mag * side2 * random.uniform(0.5, 1.2)
    )
    p3 = (float(total_dx), float(total_dy))

    path: List[Tuple[int, int]] = []
    last_x, last_y = 0.0, 0.0

    actual_steps = max(3, steps)
    for i in range(1, actual_steps + 1):
        linear_t = i / actual_steps
        t = ease_in_out_quad(linear_t)
        curr_x, curr_y = cubic_bezier(p0, p1, p2, p3, t)

        # Add subtle biological hand tremor noise on intermediate points
        if i < actual_steps:
            curr_x += random.gauss(0.0, jitter)
            curr_y += random.gauss(0.0, jitter)
        else:
            curr_x, curr_y = float(total_dx), float(total_dy)

        step_dx = int(round(curr_x - last_x))
        step_dy = int(round(curr_y - last_y))

        # Clamp to HID single-step report limits [-127, 127]
        clamped_dx = max(-127, min(127, step_dx))
        clamped_dy = max(-127, min(127, step_dy))

        if clamped_dx != 0 or clamped_dy != 0:
            path.append((clamped_dx, clamped_dy))
            last_x += clamped_dx
            last_y += clamped_dy

    # Final correction if rounding left residual displacement
    residual_x = total_dx - int(last_x)
    residual_y = total_dy - int(last_y)
    if residual_x != 0 or residual_y != 0:
        path.append((max(-127, min(127, residual_x)), max(-127, min(127, residual_y))))

    return path


def get_human_keystroke_cadence(
    text: str,
    target_wpm: float = 60.0,
    variation: float = 0.25
) -> List[Tuple[str, int, int]]:
    """
    Calculates biological hold duration and inter-key delays for each character.
    Follows a log-normal latency distribution with elongated pauses on punctuation and spaces.

    Parameters:
    - text: The input string.
    - target_wpm: Desired average typing speed in Words Per Minute (default: 60.0).
    - variation: Coefficient of variation for Gaussian timing noise.

    Returns:
    - List of tuples: (character, hold_duration_ms, post_delay_ms).
    """
    # Standard formula: 1 WPM ≈ 5 characters per minute ≈ 12,000 / WPM ms per char
    mean_flight_ms = 12000.0 / max(15.0, min(120.0, target_wpm))
    results: List[Tuple[str, int, int]] = []

    for char in text:
        # Base hold duration (dwell time): mean ~75ms, standard deviation ~15ms
        hold_ms = int(max(30.0, random.gauss(75.0, 15.0)))

        # Flight time (inter-key delay) with log-normal distribution
        # LogNormal: exp(mu + sigma * Z)
        sigma = variation
        mu = math.log(mean_flight_ms) - 0.5 * sigma * sigma
        delay_ms = int(random.lognormvariate(mu, sigma))

        # Phrasing pauses on spaces and sentence breaks
        if char == " ":
            delay_ms = int(delay_ms * random.uniform(1.6, 2.2))
        elif char in (".", ",", "!", "?", "\n"):
            delay_ms = int(delay_ms * random.uniform(2.0, 3.2))

        # Clamp delay to reasonable bounds [10ms, 800ms]
        clamped_delay = max(10, min(800, delay_ms))

        results.append((char, hold_ms, clamped_delay))

    return results


def get_human_click_params(click_count: int = 1) -> List[Tuple[int, int]]:
    """
    Returns (hold_duration_ms, inter_click_delay_ms) for single, double, or triple clicks.
    """
    params = []
    for _ in range(click_count):
        hold_ms = int(random.gauss(85.0, 18.0))
        post_delay_ms = int(random.gauss(60.0, 12.0))
        params.append((max(40, hold_ms), max(20, post_delay_ms)))
    return params
