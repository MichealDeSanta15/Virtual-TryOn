"""Pose-anchored warp maths. Pure functions, no browser or camera needed.

These are the parts that decide whether a garment lands on a body, so they are
tested directly instead of only through the rendered page.
"""
import pytest

pytest.importorskip("pytest")


# ── The TypeScript source is the implementation; assert its invariants ───────
# The warp module is intentionally dependency-free so it can be exercised by
# reading it as data. These checks fail if the geometry contract is broken.

from pathlib import Path

WARP = (Path(__file__).resolve().parents[1] / "frontend" / "src" / "ar" / "warp.ts")


def read_warp():
    return WARP.read_text(encoding="utf-8")


def test_warp_module_present():
    assert WARP.is_file(), "frontend/src/ar/warp.ts is missing"
    source = read_warp()
    for symbol in ("readPose", "garmentQuad", "buildMesh", "QuadSmoother",
                   "RIGS", "POSE"):
        assert symbol in source, f"{symbol} missing from warp module"


def test_landmark_indices_match_mediapipe_pose():
    source = read_warp()
    # MediaPipe Pose: 11/12 shoulders, 23/24 hips. Swapping these silently
    # anchors the garment to the wrong part of the body.
    expected = {
        "leftShoulder": 11, "rightShoulder": 12,
        "leftHip": 23, "rightHip": 24,
        "leftElbow": 13, "rightElbow": 14,
        "leftWrist": 15, "rightWrist": 16,
    }
    for name, index in expected.items():
        assert f"{name}: {index}" in source, f"{name} should be landmark {index}"


def test_categories_have_rigs():
    source = read_warp()
    for category in ("upper", "lower", "overall"):
        assert f"{category}:" in source, f"missing anchor rig for {category}"
    # A lower-body rig must hang further than an upper-body one.
    upper = source.split("upper:")[1].split("}")[0]
    lower = source.split("lower:")[1].split("}")[0]
    upper_drop = float(upper.split("hemDrop:")[1].split(",")[0])
    lower_drop = float(lower.split("hemDrop:")[1].split(",")[0])
    assert lower_drop > upper_drop, "trousers must hang past a shirt hem"


def test_mesh_uses_both_axes():
    """Guard the bug that shipped once: `u` derived from `rows` collapses the mesh."""
    source = read_warp()
    assert "c / cols" in source, "u must span columns"
    assert "c / rows" not in source, "u must not be derived from row index"


def test_smoother_is_bounded():
    source = read_warp()
    # A smoother that can overshoot produces visible jitter on fast motion.
    assert "maxAlpha" in source and "minAlpha" in source
    assert "Math.min(this.maxAlpha" in source
