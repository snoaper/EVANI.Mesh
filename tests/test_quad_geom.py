"""Four-legged animals: the shape check, joint placement and gait timing (backend/emesh/blender/quad_geom.py),
in plain numpy, no Blender.

tests/data/quadruped_shapes.npz holds decimated copies (about 6,000 triangles) of models from the December 2026
capability test: a horse, a dog, an armchair and a knight (vertices *_low_V, triangles *_low_F)."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "emesh" / "blender"))
import quad_geom as G  # noqa: E402

DATA = Path(__file__).parent / "data" / "quadruped_shapes.npz"


# ---------------------------------------------------------------- synthetic shapes (dense point clouds)
def _tube(a, b, r, n=1500, rng=None):
    rng = rng or np.random.default_rng(0)
    a, b = np.asarray(a, float), np.asarray(b, float)
    t = rng.random(n)
    ang = rng.random(n) * 2 * math.pi
    axis = (b - a) / np.linalg.norm(b - a)
    u = np.cross(axis, [1, 0, 0] if abs(axis[0]) < 0.9 else [0, 1, 0])
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    return a + t[:, None] * (b - a) + r * (np.cos(ang)[:, None] * u + np.sin(ang)[:, None] * v)


def _ellipsoid(c, rx, ry, rz, n=12000, rng=None):
    rng = rng or np.random.default_rng(1)
    p = rng.normal(size=(n, 3))
    p /= np.linalg.norm(p, axis=1)[:, None]
    return np.asarray(c) + p * [rx, ry, rz]


def make_animal():
    """A stick horse facing -Y, ground at z=0: hind legs zig-zag (stifle forward, hock back)."""
    rng = np.random.default_rng(3)
    parts = [_ellipsoid((0, 0, 0.62), 0.13, 0.36, 0.14, rng=rng)]
    for x in (0.08, -0.08):
        # front leg: shoulder 0.62, elbow 0.5, knee 0.28, fetlock 0.06, hoof
        parts += [_tube((x, -0.24, 0.5), (x, -0.25, 0.28), 0.03, rng=rng), _tube((x, -0.25, 0.28), (x, -0.25, 0.07), 0.025, rng=rng),
                  _tube((x, -0.25, 0.07), (x, -0.27, 0.0), 0.028, 600, rng)]
        # hind leg: stifle 0.5 forward, hock 0.3 back, fetlock 0.07
        parts += [_tube((x, 0.22, 0.5), (x, 0.29, 0.3), 0.03, rng=rng), _tube((x, 0.29, 0.3), (x, 0.26, 0.07), 0.025, rng=rng),
                  _tube((x, 0.26, 0.07), (x, 0.24, 0.0), 0.028, 600, rng)]
    parts += [_tube((0, -0.3, 0.7), (0, -0.45, 0.95), 0.06, 3000, rng), _ellipsoid((0, -0.52, 0.95), 0.05, 0.11, 0.06, 3000, rng)]
    parts += [_tube((0, 0.36, 0.66), (0, 0.46, 0.35), 0.02, 1500, rng)]  # tail, hanging
    return np.concatenate(parts)


def make_table():
    rng = np.random.default_rng(4)
    top = np.column_stack([rng.uniform(-0.3, 0.3, 20000), rng.uniform(-0.5, 0.5, 20000), rng.uniform(0.68, 0.72, 20000)])
    legs = [_tube((x, y, 0.0), (x, y, 0.68), 0.025, rng=rng) for x in (-0.27, 0.27) for y in (-0.47, 0.47)]
    return np.concatenate([top] + legs)


def test_a_stick_horse_is_four_legged_and_its_legs_zig_zag():
    V = make_animal()
    p = G.quadruped_probe(V)
    assert p["quadruped"], p
    feet = G.find_feet(V)
    assert feet["LF"][0] > 0 > feet["RF"][0] and feet["LH"][0] > 0 > feet["RH"][0]  # left on +X
    assert feet["LF"][1] < 0 < feet["LH"][1]  # front toward -Y
    legs = G.trace_legs(V, feet)
    H = float(np.ptp(V[:, 2]))
    for k in G.LEGS:  # each leg joins the body near its belly line (z 0.48-0.5 of a 1.0 tall model)
        assert 0.35 * H < legs[k]["top"] < 0.6 * H, (k, legs[k]["top"])
    J = G.leg_joints(V, legs, H)
    assert G.bends_ok(J, H) == []
    for k in ("LH", "RH"):  # the hock is found behind the stifle and the fetlock
        assert J[k]["hock"][1] > J[k]["stifle"][1] and J[k]["hock"][1] > J[k]["fetlock"][1]
    owner = G.leg_owner(V, legs, H)
    low = V[:, 2] < 0.2
    assert (owner[low] >= 0).mean() > 0.95  # the lower legs belong to legs (the tail ends higher up)
    tail = G.tail_region(V, owner >= 0, H, float(np.mean([J[k]["hip"][1] for k in ("LH", "RH")])))
    assert len(tail) > 300 and V[tail][:, 1].min() > 0.3


def test_a_table_on_four_corner_legs_is_not_an_animal():
    p = G.quadruped_probe(make_table())
    assert not p["quadruped"] and "corners" in p["reason"]


def test_facing_turn_puts_the_head_toward_minus_y():
    V = make_animal()
    assert G.facing_turn(V) == 0
    assert G.facing_turn(G.turn_points(V, 180)) == 180
    assert G.facing_turn(G.turn_points(V, 90)) in (90, 270)
    back = G.turn_points(G.turn_points(V, 90), G.facing_turn(G.turn_points(V, 90)))
    assert G.quadruped_probe(back)["quadruped"]


# ---------------------------------------------------------------- real models (decimated)
@pytest.mark.parametrize("name,expected", [("horse", True), ("dog", True), ("armchair", False), ("knight", False)])
def test_capability_models(name, expected):
    z = np.load(DATA)
    V, F = z[f"{name}_low_V"].astype(np.float64), z[f"{name}_low_F"]
    p = G.quadruped_probe(V, F)
    assert p["quadruped"] is expected, p


def test_surface_points_fill_a_low_poly_mesh():
    z = np.load(DATA)
    V, F = z["horse_low_V"].astype(np.float64), z["horse_low_F"]
    P = G.surface_points(V, F, n=60000)
    assert len(P) == 60000 and np.allclose(P.min(0), V.min(0), atol=1e-3) and np.allclose(P.max(0), V.max(0), atol=1e-3)


# ---------------------------------------------------------------- gaits
def test_footfall_orders():
    assert G.footfall_order("Walk") == [["LH"], ["LF"], ["RH"], ["RF"]]  # four even beats
    assert G.footfall_order("Trot") == [["LH", "RF"], ["LF", "RH"]]  # diagonal pairs
    assert G.footfall_order("Canter") == [["LH"], ["LF", "RH"], ["RF"]]  # three beats, right lead
    assert len(G.footfall_order("Gallop")) == 4


def test_walk_always_has_two_feet_down_and_faster_gaits_fly():
    g = G.GAITS["Walk"]
    for i in range(200):
        t = i / 200
        assert sum(G.foot_phase(t, g["phase"][k], g["duty"])[0] for k in G.LEGS) >= 2
    assert G.flight_share("Walk") == 0
    assert G.flight_share("Canter") > 0
    assert G.flight_share("Gallop") > G.flight_share("Canter")


def test_stride_and_cycle_scale_with_leg_length():
    assert G.stride_length("Trot", 1.0) == pytest.approx(2 * G.stride_length("Trot", 0.5))
    a, b = G.cycle_frames("Walk", G.REF_LEG), G.cycle_frames("Walk", 4 * G.REF_LEG)
    assert b == pytest.approx(2 * a, abs=1)  # four times the leg: twice the time (same Froude number)
    assert G.cycle_frames("Gallop", G.REF_LEG) < G.cycle_frames("Trot", G.REF_LEG) < G.cycle_frames("Walk", G.REF_LEG)


def test_foot_phase_runs_stance_then_swing():
    on, u = G.foot_phase(0.1, 0.0, 0.5)
    assert on and u == pytest.approx(0.2)
    on, u = G.foot_phase(0.75, 0.0, 0.5)
    assert not on and u == pytest.approx(0.5)
    on, _ = G.foot_phase(0.05, 0.9, 0.3)  # wraps round the cycle
    assert on
