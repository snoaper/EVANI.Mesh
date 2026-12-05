"""The character check's shape test (rig.standing_shape), with the boxes measured in the December 2026
capability test (docs/capability-eval.md): X width, Y depth (front to back), Z up, from rig_render's front.json."""
from emesh.rig import standing_shape


def box(w, d, h):
    return {"bbox_min": [0, 0, 0], "bbox_max": [w, d, h]}


PEOPLE = {"knight": box(0.503, 0.343, 1.003), "robot": box(0.599, 0.257, 1.004),
          "villager": box(0.493, 0.271, 1.003), "owner's robot": box(1.002, 0.294, 0.971)}
ANIMALS = {"horse": box(0.331, 1.003, 0.952), "dog": box(0.555, 1.003, 0.822), "parrot": box(0.586, 1.004, 0.783)}


def test_people_found_by_the_pose_finder_stand():
    for name, b in PEOPLE.items():
        assert standing_shape(b, "pose"), name


def test_animals_are_refused_even_when_the_pose_finder_sees_a_body():
    # The horse scored 0.32 on the pose finder and was rigged as a person before this check.
    for name, b in ANIMALS.items():
        assert not standing_shape(b, "pose"), name


def test_without_a_pose_the_outline_rule_still_applies():
    assert standing_shape(box(0.4, 0.3, 1.0), "template")
    assert not standing_shape(box(1.0, 0.3, 1.0), "template")  # arms-out T-pose without a pose: as before
    assert not standing_shape(ANIMALS["horse"], "template")
