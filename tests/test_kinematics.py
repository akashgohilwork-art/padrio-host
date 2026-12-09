"""
Unit tests for Human Kinematics and Anti-Detection modeling
"""

from padrio.kinematics import (
    generate_bezier_mouse_path,
    get_human_keystroke_cadence,
    get_human_click_params,
)


def test_bezier_endpoints_and_sum():
    dx, dy = 150, -80
    path = generate_bezier_mouse_path(dx, dy, steps=15)
    assert len(path) > 0

    total_x = sum(step[0] for step in path)
    total_y = sum(step[1] for step in path)

    assert total_x == dx
    assert total_y == dy


def test_bezier_hid_bounds():
    dx, dy = 500, -350
    path = generate_bezier_mouse_path(dx, dy, steps=30)
    for step_x, step_y in path:
        assert -127 <= step_x <= 127
        assert -127 <= step_y <= 127


def test_zero_displacement():
    assert generate_bezier_mouse_path(0, 0) == []


def test_human_keystroke_cadence():
    text = "Hello World! Test."
    cadence = get_human_keystroke_cadence(text, target_wpm=60.0)
    assert len(cadence) == len(text)

    for char, hold_ms, delay_ms in cadence:
        assert hold_ms > 0
        assert delay_ms > 0
        # Biological bounds
        assert 20 <= hold_ms <= 300
        assert 10 <= delay_ms <= 1000


def test_human_click_params():
    params = get_human_click_params(click_count=2)
    assert len(params) == 2
    for hold_ms, post_delay_ms in params:
        assert 30 <= hold_ms <= 200
        assert 10 <= post_delay_ms <= 200
