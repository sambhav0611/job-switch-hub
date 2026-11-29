from pathlib import Path

from worker.jobhub import linkedin as li

FX = Path(__file__).parent / "fixtures"


def test_search_params_with_companies():
    p = li.build_search_params("sde", "1", 3600, ["1", "2"])
    assert p["f_C"] == "1,2" and p["f_TPR"] == "r3600"


def test_parse_search_results():
    jobs = li.parse_search_results((FX / "search.html").read_text())
    assert len(jobs) >= 5
    assert all(j.job_id.isdigit() and j.title and j.url.endswith(j.job_id) for j in jobs)


def test_parse_posting_description():
    d = li.parse_posting((FX / "posting.html").read_text())
    assert len(d["description"]) > 200


def test_challenge_detection():
    assert li.is_challenge('<html><head><meta http-equiv="refresh" content="1;url=x" /></head>')
    assert not li.is_challenge((FX / "posting.html").read_text())
