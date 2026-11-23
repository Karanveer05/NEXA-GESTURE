"""
gesture_classifier.py - pure hand-pose helpers (no camera, no OS calls).

Everything here takes landmark data and returns numbers / booleans, so it can
be unit-tested without hardware.
"""

import math

from . import gesture_config as cfg
def l2(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def nd(a, b):
    """Normalised 2-D distance between two MediaPipe landmarks."""
    return math.hypot(a.x - b.x, a.y - b.y)


def nd3(a, b):
    """Normalised 3-D distance between two MediaPipe landmarks."""
    return math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2)


def lm2px(lms, w, h):
    return [(int(lms[i].x * w), int(lms[i].y * h)) for i in range(21)]


def ctr(pts):
    """Palm centre (average of wrist + finger-base landmarks)."""
    idxs = [0, 5, 9, 13, 17]
    return (sum(pts[i][0] for i in idxs) / 5, sum(pts[i][1] for i in idxs) / 5)


def pinch_ratio(pts, a=4, b=8):
    """Distance between two landmarks relative to hand size (wrist→middle base)."""
    return l2(pts[a], pts[b]) / (l2(pts[0], pts[9]) + 1e-9)


def finger_up(pts, tip, pip):
    return pts[tip][1] < pts[pip][1] - cfg.UP_MGN


def finger_down(pts, tip, pip):
    return pts[tip][1] > pts[pip][1] + cfg.UP_MGN


def is_open(pts):
    return (finger_up(pts, 8, 6) and finger_up(pts, 12, 10)
            and finger_up(pts, 16, 14) and finger_up(pts, 20, 18))


def is_fist(pts):
    return (finger_down(pts, 8, 6) and finger_down(pts, 12, 10)
            and finger_down(pts, 16, 14) and finger_down(pts, 20, 18))


def is_index_only(pts):
    return (finger_up(pts, 8, 6) and finger_down(pts, 12, 10)
            and finger_down(pts, 16, 14) and finger_down(pts, 20, 18))


def finger_states(lms):
    """[thumb, index, middle, ring, pinky] extended? (MediaPipe landmarks)."""
    out = []
    for t in (4, 8, 12, 16, 20):
        if t == 4:
            out.append(abs(lms[4].x - lms[2].x) > 0.02)
        else:
            out.append(lms[t].y < lms[t - 2].y)
    return out
