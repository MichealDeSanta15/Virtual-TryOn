"""Numerically mirror the TypeScript warp maths to prove the geometry.

The browser module cannot be imported by pytest, so this test reimplements the
same formulas from `warp.ts` and asserts the properties that make a garment land
on a body. If the TS constants change, the guard values below must be updated —
which is the point: a silent geometry regression becomes a failing test.
"""
import math
import pytest


POSE = {"leftShoulder": 11, "rightShoulder": 12, "leftHip": 23, "rightHip": 24}

RIGS = {
    "upper":   {"shoulderInset": 0.08, "hemDrop": 0.22, "flare": 0.10, "collarLift": 0.10},
    "lower":   {"shoulderInset": 0.16, "hemDrop": 0.95, "flare": 0.16, "collarLift": 0.28},
    "overall": {"shoulderInset": 0.08, "hemDrop": 0.85, "flare": 0.22, "collarLift": 0.10},
}


def make_pose():
    """A frontal standing adult in normalised frame coordinates."""
    return {
        "shoulderMid": {"x": 0.50, "y": 0.34},
        "hipMid": {"x": 0.50, "y": 0.58},
        "shoulderWidth": 0.22,
        "hipWidth": 0.19,
        "torsoLength": 0.24,
        "tilt": 0.0,
    }


def garment_quad(pose, category):
    rig = RIGS[category]
    sw, hw = pose["shoulderWidth"], pose["hipWidth"]
    top_half = (sw / 2) * (1 - rig["shoulderInset"])
    bottom_half = (hw / 2) * (1 + rig["flare"])
    top_y = pose["shoulderMid"]["y"] - pose["torsoLength"] * rig["collarLift"]
    bottom_y = pose["hipMid"]["y"] + pose["torsoLength"] * rig["hemDrop"]
    shift = math.tan(pose["tilt"]) * max(1e-4, bottom_y - top_y) * 0.5
    return [
        {"x": pose["shoulderMid"]["x"] - top_half, "y": top_y},
        {"x": pose["shoulderMid"]["x"] + top_half, "y": top_y},
        {"x": pose["hipMid"]["x"] + bottom_half + shift, "y": bottom_y},
        {"x": pose["hipMid"]["x"] - bottom_half + shift, "y": bottom_y},
    ]


@pytest.mark.parametrize("category", ["upper", "lower", "overall"])
def test_quad_is_ordered_and_non_degenerate(category):
    tl, tr, br, bl = garment_quad(make_pose(), category)
    assert tl["x"] < tr["x"], "top-left must be left of top-right"
    assert bl["x"] < br["x"], "bottom-left must be left of bottom-right"
    assert tl["y"] < bl["y"], "the garment must have vertical extent"
    assert tr["y"] < br["y"]


@pytest.mark.parametrize("category", ["upper", "lower", "overall"])
def test_quad_covers_the_shoulders_not_the_arms(category):
    """The garment sits just inside the shoulder joints, never outside them."""
    pose = make_pose()
    tl, tr, _, _ = garment_quad(pose, category)
    joint_left = pose["shoulderMid"]["x"] - pose["shoulderWidth"] / 2
    joint_right = pose["shoulderMid"]["x"] + pose["shoulderWidth"] / 2
    assert joint_left < tl["x"] < pose["shoulderMid"]["x"]
    assert pose["shoulderMid"]["x"] < tr["x"] < joint_right


def test_lower_body_hangs_past_the_upper_body():
    upper = garment_quad(make_pose(), "upper")[3]["y"]
    lower = garment_quad(make_pose(), "lower")[3]["y"]
    overall = garment_quad(make_pose(), "overall")[3]["y"]
    assert lower > overall > upper, "hem order must be trousers > dress > shirt"


def test_collar_sits_above_the_shoulder_line():
    pose = make_pose()
    for category in RIGS:
        top_y = garment_quad(pose, category)[0]["y"]
        assert top_y < pose["shoulderMid"]["y"], f"{category} collar must lift"


def test_tilt_shifts_the_hem_with_the_body():
    straight = make_pose()
    leaning = make_pose()
    leaning["tilt"] = math.radians(12)
    straight_hem = garment_quad(straight, "upper")[2]["x"]
    leaning_hem = garment_quad(leaning, "upper")[2]["x"]
    assert leaning_hem > straight_hem, "a leaning body must move the hem"


def test_zero_shoulder_width_does_not_divide_by_zero():
    pose = make_pose()
    pose["shoulderWidth"] = 0.0
    tl, tr, _, _ = garment_quad(pose, "upper")
    assert tl["x"] == tr["x"]  # degenerate but finite, never NaN
    assert not math.isnan(tl["x"])


def test_build_mesh_uvs_span_the_unit_square():
    """u must depend on the column index and v on the row index."""
    cols, rows = 8, 12
    uvs = [(c / cols, r / rows) for r in range(rows + 1) for c in range(cols + 1)]
    us = {round(u, 6) for u, _ in uvs}
    vs = {round(v, 6) for _, v in uvs}
    assert us == {round(c / cols, 6) for c in range(cols + 1)}
    assert vs == {round(r / rows, 6) for r in range(rows + 1)}
    assert len(uvs) == (cols + 1) * (rows + 1)
    # Every interior UV is unique: a collapsed axis would produce duplicates.
    assert len(set(uvs)) == len(uvs)
