from hirelens.config import Params
from hirelens.extraction import JobInfo, Requirement, ResumeInfo, ResumeSkill, is_grounded, _norm
from hirelens.matching import match_skills


def test_semantic_match_group_requirement(semantic_embedder):
    job = JobInfo("ML", "mid", 3, [Requirement("deep learning frameworks", "deep learning framework", "must", "x"), Requirement("cloud platforms", "cloud platform", "must", "x"), Requirement("Photoshop", "image editing", "nice", "x")], [])
    resume = ResumeInfo([ResumeSkill("PyTorch", "deep learning framework", "Built models in PyTorch"), ResumeSkill("AWS", "cloud platform", "Deployed on AWS")], [])
    got = {x.requirement: x for x in match_skills(job, resume, semantic_embedder, Params())}
    assert got["deep learning frameworks"].match_type == "semantic" and got["deep learning frameworks"].resume_skill == "PyTorch"
    assert got["deep learning frameworks"].credit == 1.0
    assert got["cloud platforms"].resume_skill == "AWS" and got["cloud platforms"].credit > 0
    assert got["Photoshop"].match_type == "missing"


def test_exact_match_uses_canonical_names(engine):
    job = JobInfo("x", "mid", None, [Requirement("Kubernetes", "container orchestration", "must", "x")], [])
    resume = ResumeInfo([ResumeSkill("Kubernetes", "container orchestration", "ran k8s")], [])
    assert match_skills(job, resume, engine.embedder, Params())[0].match_type == "exact"


def test_grounding_rejects_invented_evidence():
    text = _norm("Built dashboards in Tableau from SQL queries.\nCleaned data in Excel.")
    assert is_grounded("Built dashboards in Tableau", text)
    assert is_grounded("built dashboards in tableau from sql queries", text)
    assert not is_grounded("10 years of Kubernetes in production", text)
