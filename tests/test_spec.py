from worker.jobhub import gemini, init_sheets, spec
from worker.jobhub.store import MemoryStore


def test_titles_to_keywords():
    assert spec.titles_to_keywords("Software engineer, SDE II") == '"Software engineer" OR "SDE II"'
    assert spec.titles_to_keywords('"a" OR "b"') == '"a" OR "b"'


def test_parse_profile_values():
    sp = spec.parse_profile({"profile": "X", "location": "India", "title": "SDE, Backend Engineer",
                             "jobType": "Full time, Contract", "postedWithin": "Past week", "minExp": "2",
                             "maxExp": "", "minScore": "70", "maxScore": ""})
    assert sp.job_types == ["C", "F"] and sp.posted_seconds == 604800
    assert sp.phrases == ["SDE", "Backend Engineer"] and sp.max_exp is None and sp.max_score == 100
    assert not sp.errors


def test_parse_profile_errors():
    sp = spec.parse_profile({"profile": "X", "title": "", "location": "", "jobType": "weekends", "postedWithin": "last decade"})
    assert len(sp.errors) == 4


def test_company_ids_reference_sheet_format():
    ids, names = spec.company_ids([{"Company": "Akamai", "CompanyID": 3925, "Bucket": 1, "Active": "True"},
                                   {"Company": "Amazon", "CompanyID": 1586, "Active": "False"}])
    assert ids == ["3925"] and names == {"akamai", "amazon"}


def test_prompt_placeholders_and_forced_json_rules():
    class J:
        job_id, title, company, location, description = "7", "t", "c", "l", "d"
    out = gemini.build_prompt("Resume: {{resume}} band {{minExp}}-{{maxExp}}", [J()], resume="R", minExp=3, maxExp=8)
    assert "Resume: R band 3-8" in out and "---JOB [id: 7]---" in out and "JSON array" in out


def test_init_sheets_seeds_once():
    s = MemoryStore()
    r = init_sheets.setup(s)
    assert "SearchProfiles" in r["created"] and len(s.read("SearchProfiles")) == 2
    init_sheets.setup(s)
    assert len(s.read("SearchProfiles")) == 2  # re-run does not duplicate seeds
