"""Dim cameras and OpenCV text: the image must be usable, the on-screen text must not turn into '???'."""
import cv2
import numpy as np

from gesture_suite import camera


def _frame(level):
    return np.full((480, 640, 3), level, np.uint8)


def test_a_dim_frame_is_lifted_to_a_normal_brightness():
    out = camera.brighten(_frame(25))
    assert 100 <= out.mean() <= 125 and out.shape == (480, 640, 3) and out.dtype == np.uint8


def test_normal_and_bright_frames_are_returned_untouched():
    for level in (100, 128, 255):
        f = _frame(level)
        assert camera.brighten(f) is f


def test_a_covered_lens_is_not_amplified_into_noise():
    f = _frame(0)
    assert camera.brighten(f) is f


def test_brightening_keeps_contrast_instead_of_washing_out():
    f = np.dstack([np.tile(np.linspace(5, 60, 640, dtype=np.uint8), (480, 1))] * 3)
    out = camera.brighten(f)
    assert int(out.max()) - int(out.min()) > 1.5 * (int(f.max()) - int(f.min()))     # a gamma lift would shrink it
    assert (np.diff(out[0, :, 0].astype(int)) >= 0).all()


def test_stretch_contrast_expands_a_flat_image_and_survives_junk():
    flat = np.random.default_rng(1).integers(90, 130, (112, 112, 3), dtype=np.uint8)
    out = camera.stretch_contrast(flat)
    assert out.shape == flat.shape and int(out.max()) - int(out.min()) > 200
    assert camera.stretch_contrast(np.zeros((4, 4, 3), np.uint8)).shape == (4, 4, 3)


def test_garbage_input_never_raises():
    assert camera.brighten(None) is None
    assert camera.brighten(np.zeros((0, 0, 3), np.uint8)) is not None


def test_ascii_text_removes_what_opencv_cannot_draw():
    t = camera.ascii_text("Show your face… — a–b · café")
    assert t.isascii() and "?" not in t.replace("caf?", "")      # only the accented letter may degrade
    assert camera.ascii_text("Locking 2/5…") == "Locking 2/5..."


def test_the_hud_draws_the_ellipsis_text_without_question_marks(monkeypatch):
    from gesture_suite import gesture_engine as ge
    seen = []
    monkeypatch.setattr(ge.cv2, "putText", lambda f, txt, *a, **k: seen.append(txt))
    ge._hud(_frame(0), "DRAG 0.3s…", 70)
    assert seen == ["DRAG 0.3s..."]
