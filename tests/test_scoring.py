from hirelens.config import Params
from hirelens.experience import years_of_experience
from hirelens.schemas import SkillMatch
from hirelens.scoring import compute_score

from .conftest import TODAY


def m(req, imp, credit):
    kind = "exact" if credit == 1 else "missing" if credit == 0 else "related"
    return SkillMatch(requirement=req, importance=imp, resume_skill=req if credit else None, match_type=kind, similarity=credit, credit=credit, evidence=None)


def test_years_from_dated_roles_only():
    text = """# Experience
Engineer, A - Jan 2020 - Dec 2021
Engineer, B - Jun 2021 - Present
I have 20 years of experience with everything.
# Education
BSc, 2010 - 2014
"""
    # Jan 2020 .. Dec 2026 merged (overlap), education ignored, the "20 years" claim ignored
    assert years_of_experience(text, TODAY) == 7.0


def test_score_is_deterministic_and_weights_renormalise():
    p = Params()
    matches = [m("Python", "must", 1), m("SQL", "must", 0), m("Docker", "nice", 0.5)]
    a = compute_score(matches, 4, 3, "mid", None, "no domain", p)
    b = compute_score(matches, 4, 3, "mid", None, "no domain", p)
    assert a == b
    weights = {c.key: c.weight for c in a.components}
    assert weights["domain"] == 0 and abs(sum(weights.values()) - 1) < 1e-6
    # must 0.5*0.5/0.85 + nice 0.5*0.15/0.85 + exp 1*0.2/0.85
    assert a.overall == round(100 * (0.25 + 0.075 + 0.2) / 0.85)


def test_bands_follow_params():
    p = Params(band_strong=70, band_medium=40)
    assert compute_score([m("x", "must", 1)], 10, 1, "mid", 1.0, "", p).band == "strong"
    assert compute_score([m("x", "must", 0)], 0, 5, "mid", 0.0, "", p).band == "weak"
