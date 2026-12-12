"""A refused render must fail, never masquerade as a finished try-on.

CatVTON ships a safety checker that swaps a placeholder card into the output and
still returns success, so the Studio showed "Try-on complete" next to an image
reading "NSFW". A real run reproduced it on an entirely benign shirt try-on: the
raw latent decode cleared the decision boundary by 0.003, while the composited
image the user sees scored comfortably inside it.

Two properties are pinned here: the engine decides on the composited image, and
the placeholder path cannot come back.
"""
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from edgeai.engine import safety_rejected

ROOT = Path(__file__).resolve().parents[1]


def picture():
    return Image.new("RGB", (8, 8), (120, 120, 120))


def pipeline(flags, activate=None):
    return SimpleNamespace(
        safety_checker=object(),
        placement=None if activate is None else SimpleNamespace(activate=activate),
        run_safety_checker=lambda image: (image, flags),
    )


def test_no_checker_means_no_rejection():
    assert safety_rejected(SimpleNamespace(safety_checker=None), picture()) is False


def test_a_flagged_render_is_rejected():
    assert safety_rejected(pipeline([True]), picture()) is True


def test_a_clean_render_passes():
    assert safety_rejected(pipeline([False]), picture()) is False


def test_a_checker_that_reports_nothing_does_not_block():
    """The vendored checker returns None when it is disabled."""
    assert safety_rejected(pipeline(None), picture()) is False


def test_the_safety_stage_is_activated_before_scoring():
    """The checker is offloaded between stages; it must be resident to run."""
    seen = []
    rejected = safety_rejected(pipeline([False], activate=seen.append), picture())
    assert rejected is False
    assert seen == ["safety"]


def test_the_composited_image_is_what_gets_scored():
    """Scoring the raw letterboxed decode is where the false positives came from."""
    scored = {}

    def run(image):
        scored["array"] = np.asarray(image[0])
        return image, [False]

    safety_rejected(SimpleNamespace(safety_checker=object(), placement=None,
                                   run_safety_checker=run), picture())
    assert scored["array"].shape == (8, 8, 3)


def test_the_placeholder_image_cannot_be_reintroduced():
    """A blocked render must raise; substituting NSFW.jpg hid the failure."""
    source = (ROOT / "edgeai" / "vendor" / "catvton" / "model" / "pipeline.py").read_text(
        encoding="utf-8")
    assert "NSFW.jpg" not in source, \
        "the placeholder substitution let a rejected render be reported as success"
    assert "safety filter rejected this render" in source, \
        "the pipeline must report a rejected render instead of returning an image"