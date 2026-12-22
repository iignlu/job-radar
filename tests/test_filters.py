#!/usr/bin/env python3
"""Filter tests — run with `python tests/test_filters.py`.

No pytest: the project is standard-library-only, and that has to include its
own test run or CI would need a pip install.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobradar.filters import evaluate, min_years_required  # noqa: E402
from jobradar.sources.base import Job  # noqa: E402

_results: list[tuple[bool, str, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    _results.append((bool(condition), name, detail))


def job(title, description="", **kwargs) -> Job:
    kwargs.setdefault("company", "Acme")
    kwargs.setdefault("url", "https://example.com/job")
    kwargs.setdefault("source", "jsearch")
    return Job(title=title, description=description, **kwargs)


# 1 — accepts a graduate role
verdict = evaluate(job(
    "Graduate Software Engineer",
    "Join our 2026 graduate programme. You will work in Python and SQL.",
))
check("accepts graduate role", verdict.accepted, verdict.reason)

# 2 — accepts a junior analyst
verdict = evaluate(job(
    "Junior Data Analyst",
    "Entry level position building dashboards in Power BI for our Riyadh team.",
))
check("accepts junior analyst", verdict.accepted, verdict.reason)

# 3 — accepts an Arabic posting
verdict = evaluate(job(
    "مطور برمجيات حديث التخرج",
    "نبحث عن خريج جديد للانضمام إلى فريق التطوير لدينا في الرياض.",
))
check("accepts Arabic posting", verdict.accepted, verdict.reason)

# 4 — rejects Senior by title (layer 1)
verdict = evaluate(job(
    "Senior Software Engineer",
    "We are looking for a software engineer to join a graduate-friendly team.",
))
check(
    "rejects 'Senior ...' by title",
    not verdict.accepted and "senior" in verdict.reason,
    verdict.reason,
)

# 5 — rejects Lead by title (layer 1)
verdict = evaluate(job(
    "Lead Backend Developer",
    "Junior-friendly environment, Python and React.",
))
check(
    "rejects 'Lead ...' by title",
    not verdict.accepted and "lead" in verdict.reason,
    verdict.reason,
)

# 6 — rejects an explicit multi-year demand (layer 4)
verdict = evaluate(job(
    "Software Engineer",
    "Minimum 5 years of experience in backend development is required.",
))
check(
    "rejects 'minimum 5 years'",
    not verdict.accepted and "5 years" in verdict.reason,
    verdict.reason,
)

# 7 — rejects an unrelated field (layer 3)
verdict = evaluate(job(
    "Marketing Specialist",
    "Own our social media calendar and campaign reporting.",
))
check(
    "rejects unrelated field (marketing)",
    not verdict.accepted and "role in the title" in verdict.reason,
    verdict.reason,
)

# 7b — the real corpus. Every title below came from a live ATS run. Employer
# boards repeat company boilerplate on every posting, so a description-based
# match accepted Sales Executive and Customer Care Advisor; these lock in that
# the role must come from the title while تمهير/graduate only enrich it.
_BOILERPLATE = ("Join our graduate programme. We hire fresh grads and interns. "
                "Our stack includes Python and SQL. Associate level, rotational.")
_CORPUS = [
    ("Database Administrator - Tamheer Program", True),
    ("Graduate Development Program Engineer", True),
    ("Junior Data Engineer: Build Scalable Data Pipelines", True),
    ("Systems Engineer | KSA", True),
    ("Full Stack Engineer (Fresh Graduate - Saudi)", True),
    # تمهير runs across every major, so it must not qualify a posting alone.
    ("Marketing Specialist ( Tamheer ) x 3", False),
    ("E-Commerce Talent Curator ( Tamheer program )", False),
    ("Financial Planning & Analysis Junior (Tamheer Program)", False),
    ("Sales Executive", False),
    ("Customer Care Advisor (Voice)", False),
    ("Fraud Investigator", False),
    ("Compliance Associate - Builders Program", False),
    ("Junior eDiscovery Project Coordinator | Data-Driven Tech", False),
    ("Entry-Level Engineer: Hands-On Site & Design", False),
]
for _title, _want in _CORPUS:
    _v = evaluate(job(_title, _BOILERPLATE))
    check(f"corpus: {'keep' if _want else 'drop'} {_title[:44]}",
          _v.accepted == _want, _v.reason)

# 8 — year-parsing table
YEAR_CASES = [
    ("5+ years of experience", 5),
    ("3-5 years of experience", 3),          # range -> floor
    ("2 yrs in a similar role", 2),
    ("at least 5 years", 5),
    ("خبرة 3 سنوات في التطوير", 3),
    ("no experience needed", 0),
    ("Founded 30 years ago", 0),             # implausible -> ignored
    ("1 year contract, 2+ years experience", 1),  # minimum wins
]
for text, expected in YEAR_CASES:
    got = min_years_required(text)
    check(f"years: {text!r} -> {expected}", got == expected, f"got {got}")

# 9 — key stability across case
a = job("Software Engineer", company="Acme", city="Riyadh")
b = job("SOFTWARE ENGINEER", company="ACME", city="RIYADH")
check("key stable across case", a.key == b.key, f"{a.key} vs {b.key}")

# 10 — native_id takes precedence over the content hash
with_id = job("Software Engineer", native_id="abc123", city="Riyadh")
check(
    "native_id precedence",
    with_id.key == "jsearch:abc123" and not a.key.startswith("jsearch:"),
    f"{with_id.key} / {a.key}",
)


# 11 — JSearch job_ids carry a per-request suffix that must not reach the key.
# These two ids are real, captured from consecutive live runs: same posting,
# different suffix. Before the fix they produced different keys and the job was
# alerted twice.
from jobradar.sources.jsearch import JSearchSource  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import base64  # noqa: E402

_src = JSearchSource("key", ["q"])


def _fake_id(identity: str, context: str) -> str:
    """Build an id the way JSearch does: base64("<identity>:<context>")."""
    return base64.b64encode(f"{identity}:{context}".encode()).decode()


_run1 = _fake_id("RBa7oJ_YUE5VPcBSAAAAAA==", "EswBCowBQUppVDR0SjRrbmcz")
_run2 = _fake_id("RBa7oJ_YUE5VPcBSAAAAAA==", "EssBCowBQUppVDR0S0duRTA5")

check(
    "request context stripped from job_id",
    _src._stable_id(_run1) == _src._stable_id(_run2) == "RBa7oJ_YUE5VPcBSAAAAAA==",
    f"{_src._stable_id(_run1)} vs {_src._stable_id(_run2)}",
)

_a = _src._to_job({"job_id": _run1, "job_title": "Grad Engineer", "employer_name": "X"})
_b = _src._to_job({"job_id": _run2, "job_title": "Grad Engineer", "employer_name": "X"})
check("same posting across runs -> same key", _a.key == _b.key, f"{_a.key} vs {_b.key}")

check(
    "distinct postings keep distinct keys",
    _src._stable_id(_fake_id("AAA==", "ctx")) != _src._stable_id(_fake_id("BBB==", "ctx")),
)

# Real id captured from a live run — the exact value that caused a duplicate.
_REAL = ("UkJhN29KX1lVRTVWUGNCU0FBQUFBQT09OkVzd0JDb3dCUVVwcFZEUjBTalJyYm1jelJqQnlZbmRx"
         "TFZGNVlWSjRXRFp6Ym1GRUxUaFViVXhpVFRreFlXUXpWRzVYY0RNMmNqaEJRMlpaUjBGVlNVRnE")
check("real captured id reduces to its identity half",
      _src._stable_id(_REAL) == "RBa7oJ_YUE5VPcBSAAAAAA==", _src._stable_id(_REAL))

check("non-base64 id passes through unchanged", _src._stable_id("plain-id-123") == "plain-id-123")
check("missing job_id -> None, falls back to content hash",
      _src._stable_id(None) is None and _src._stable_id("") is None)


# 12 — signature footer
from jobradar import config as _config  # noqa: E402
from jobradar.notify import MAX_BODY, with_signature  # noqa: E402

_signed = with_signature("body")
check("signature appended", _signed.endswith("<i>— Abdullah Alshehri's Job Radar</i>"), _signed)
check("apostrophe stays literal, not &#x27;", "&#x27;" not in _signed, _signed)

_original = _config.SIGNATURE
try:
    _config.SIGNATURE = ""
    check("empty signature appends nothing", with_signature("body") == "body")

    _config.SIGNATURE = "A & B <script>"
    check("signature is HTML-escaped",
          "A &amp; B &lt;script&gt;" in with_signature("x"), with_signature("x"))

    # Telegram rejects >4096 outright, so the footer must fit inside the cap.
    _config.SIGNATURE = _original
    check("oversized body still fits the cap", len(with_signature("x" * 9000)) <= MAX_BODY)
finally:
    _config.SIGNATURE = _original


# 13 — apply routing: prefer the employer's own link over aggregators
_gated = {"publisher": "LinkedIn", "url": "https://li/1", "is_direct": False}
_direct = {"publisher": "Acme Careers", "url": "https://acme.sa/1", "is_direct": True}

_j = job("Graduate Engineer", url="https://li/1", apply_options=[_gated, _direct])
check("direct_url finds the employer link", _j.direct_url == "https://acme.sa/1", _j.direct_url)
check("best_url prefers direct over aggregator", _j.best_url == "https://acme.sa/1", _j.best_url)
check("alternates exclude the chosen link",
      [o["url"] for o in _j.alternate_options] == ["https://li/1"])

_only_gated = job("Graduate Engineer", url="https://li/2", apply_options=[_gated])
check("no direct route -> falls back to the aggregator link",
      _only_gated.direct_url is None and _only_gated.best_url == "https://li/2")

_bare = job("Graduate Engineer", url="https://x/3")
check("no apply_options at all -> still returns a link", _bare.best_url == "https://x/3")

# The source must fold the top-level link in, and read its own direct flag.
_parsed = _src._to_job({
    "job_id": "abc", "job_title": "Grad Engineer", "employer_name": "Acme",
    "job_apply_link": "https://acme.sa/x", "job_apply_is_direct": True,
    "apply_options": [{"publisher": "Indeed", "apply_link": "https://in/x", "is_direct": False}],
})
check("source marks top-level link direct when flagged",
      _parsed.best_url == "https://acme.sa/x", _parsed.best_url)
check("source keeps the aggregator as an alternate",
      [o["publisher"] for o in _parsed.alternate_options] == ["Indeed"],
      _parsed.alternate_options)
check("malformed apply_options ignored, not fatal",
      _src._to_job({"job_id": "z", "job_title": "T", "employer_name": "E",
                    "job_apply_link": "https://z", "apply_options": "nonsense"}).best_url
      == "https://z")


# 14 — ATS sources: every link must be direct, and HTML must not reach filters
from jobradar.sources.ats import ATSSource, PROVIDERS, _plain  # noqa: E402

check("ATS costs no API quota", ATSSource([]).request_cost == 0)
check("all confirmed providers have an adapter",
      all(p in PROVIDERS for _c, p, _s in _config.ATS_BOARDS),
      [p for _c, p, _s in _config.ATS_BOARDS if p not in PROVIDERS])

check("HTML is stripped before filtering",
      _plain("<p>Join our <b>graduate</b> team</p>") == "Join our graduate team",
      _plain("<p>Join our <b>graduate</b> team</p>"))
check("HTML entities are unescaped",
      _plain("Python &amp; SQL") == "Python & SQL", _plain("Python &amp; SQL"))

_ats = ATSSource([("Tamara", "greenhouse", "tamara")])
_, _, _gh_map = PROVIDERS["greenhouse"]
_gh = _ats._to_job("Tamara", "greenhouse", "tamara", _gh_map, {
    "id": 4567, "title": "Graduate Software Engineer",
    "absolute_url": "https://boards.greenhouse.io/tamara/jobs/4567",
    "content": "<p>Join our <b>graduate</b> programme. Python and SQL.</p>",
    "location": {"name": "Riyadh"},
    # Relative, not a fixed date. This was "2026-08-01T10:00:00Z", which sailed
    # through in August and then started failing the freshness layer as the
    # calendar moved past MAX_AGE_DAYS — a test that rots on a timer tells you
    # nothing about the code. Two days old is fresh under any sane setting.
    "updated_at": (
        datetime.now(timezone.utc) - timedelta(days=2)
    ).strftime("%Y-%m-%dT%H:%M:%SZ"),
})
check("greenhouse posting maps to a Job", _gh.title == "Graduate Software Engineer", _gh.title)
check("ATS link is marked direct", _gh.direct_url == _gh.url and _gh.best_url == _gh.url,
      f"{_gh.direct_url} / {_gh.url}")
check("ATS description reaches filters as plain text",
      "graduate" in _gh.haystack and "<b>" not in _gh.haystack)
check("ATS job passes the filters", evaluate(_gh).accepted, evaluate(_gh).reason)
check("ATS key is namespaced by source", _gh.key.startswith("ats:greenhouse:"), _gh.key)

# Nested location objects must not blow up or leak dicts into the message.
_, _, _sr_map = PROVIDERS["smartrecruiters"]
_sr = _ats._to_job("Almosafer", "smartrecruiters", "almosafer", _sr_map, {
    "id": "abc", "name": "Junior Data Analyst",
    "location": {"city": "Riyadh", "country": "sa", "remote": True},
    "releasedDate": "2026-08-01T09:00:00Z",
})
check("smartrecruiters builds an apply URL",
      _sr.url == "https://jobs.smartrecruiters.com/almosafer/abc", _sr.url)
check("nested location is flattened", _sr.city == "Riyadh" and _sr.is_remote is True)

check("a posting with no URL yields no fake apply route",
      _ats._to_job("X", "greenhouse", "x", _gh_map, {"id": 1, "title": "T"}).apply_options == [])


# 15 — freshness (layer 2)
from datetime import datetime, timedelta, timezone  # noqa: E402


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


_FRESH_DESC = "Graduate role. Python and SQL."
check("age_days is None without a timestamp",
      job("Data Analyst", _FRESH_DESC).age_days is None)
check("age_days reads an ISO timestamp",
      abs(job("Data Analyst", _FRESH_DESC, posted_at=_ago(5)).age_days - 5) < 0.01)
check("age_days handles a Z suffix",
      job("Data Analyst", _FRESH_DESC, posted_at="2026-08-01T00:00:00Z").age_days is not None)
check("a future-dated posting is treated as brand new",
      job("Data Analyst", _FRESH_DESC, posted_at=_ago(-2)).age_days == 0.0)
check("an unparseable date does not crash",
      job("Data Analyst", _FRESH_DESC, posted_at="last Tuesday").age_days is None)

check("a 3-day-old posting is kept",
      evaluate(job("Data Analyst", _FRESH_DESC, posted_at=_ago(3))).accepted)
check("a 13-day-old posting is kept (inside the 14-day window)",
      evaluate(job("Data Analyst", _FRESH_DESC, posted_at=_ago(13))).accepted)
_stale = evaluate(job("Data Analyst", _FRESH_DESC, posted_at=_ago(40)))
check("a 40-day-old posting is dropped",
      not _stale.accepted and "days ago" in _stale.reason, _stale.reason)
check("a posting with no date is kept, not assumed stale",
      evaluate(job("Data Analyst", _FRESH_DESC)).accepted)

_original_age = _config.MAX_AGE_DAYS
try:
    _config.MAX_AGE_DAYS = 0
    check("MAX_AGE_DAYS=0 disables the check",
          evaluate(job("Data Analyst", _FRESH_DESC, posted_at=_ago(400))).accepted)
finally:
    _config.MAX_AGE_DAYS = _original_age


# 16 — LinkedIn alert-email parsing
from jobradar.sources.linkedin_email import LinkedInEmailSource  # noqa: E402

_li = LinkedInEmailSource("h", "u", "p")

# Real structure, captured from a live alert: each job appears TWICE — first
# wrapping the company logo in a 48px cell (an <img>, no text), then wrapping
# the title. Keeping the first occurrence per id yielded untitled postings.
_MAIL = """
<td class="pr-2 w-6" width="48">
<a href="https://www.linkedin.com/comm/jobs/view/4444591579?alertAction=markasviewed&amp;trk=eml-x">
<img src="https://media.licdn.com/logo.png" width="48"/></a></td>
<td><a href="https://www.linkedin.com/comm/jobs/view/4444591579?alertAction=markasviewed&amp;trk=eml-y">
<strong>Graduate Software Engineer</strong></a><br/>Tamara &middot; Riyadh</td>
<td class="pr-2 w-6" width="48">
<a href="https://www.linkedin.com/comm/jobs/view/4445838382?trk=eml-z"><img src="l.png"/></a></td>
<td><a href="https://www.linkedin.com/comm/jobs/view/4445838382?trk=eml-w">Junior Data Analyst</a></td>
"""
_found = _li._postings(_MAIL)
check("extracts every distinct job", len(_found) == 2, list(_found))
check("logo link does not win over the title link",
      _found["4444591579"]["title"] == "Graduate Software Engineer", _found["4444591579"])
check("nested markup is stripped from the title",
      "<strong>" not in _found["4444591579"]["title"])
check("second job titled too",
      _found["4445838382"]["title"] == "Junior Data Analyst", _found["4445838382"])
check("HTML entities in the URL are decoded",
      "&amp;" not in _found["4444591579"]["url"], _found["4444591579"]["url"])
check("a mail with no job links yields nothing, without raising",
      _li._postings("<p>Your job alert is ready</p>") == {})

# Card structure from a real alert (screenshot-verified): title anchor, then a
# byline "COMPANY · City, Country", then badges. Arabic company names and
# HTML-escaped ampersands both occur in practice.
_CARD = """
<td class="pr-2 w-6" width="48"><a href="https://www.linkedin.com/comm/jobs/view/4444830047?trk=a"><img src="l.png"/></a></td>
<td><a href="https://www.linkedin.com/comm/jobs/view/4444830047?trk=b"><strong>App support-Fresh graduate</strong></a>
<p>TAWANTECH &middot; Riyadh, Riyadh, Saudi Arabia</p><p>Easy Apply</p></td>
<td class="pr-2 w-6" width="48"><a href="https://www.linkedin.com/comm/jobs/view/4445838382?trk=c"><img src="l.png"/></a></td>
<td><a href="https://www.linkedin.com/comm/jobs/view/4445838382?trk=d">Full Stack Engineer</a>
<p>Kafaa Capital - \u0643\u0641\u0627\u0621\u0629 \u0627\u0644\u0645\u0627\u0644\u064a\u0629 &middot; Riyadh, Saudi Arabia</p>
<p>1 company alum</p></td>
"""
_cards = _li._postings(_CARD)
check("byline yields the company", _cards["4444830047"]["company"] == "TAWANTECH",
      _cards["4444830047"]["company"])
check("byline yields the location",
      "Riyadh" in _cards["4444830047"]["location"], _cards["4444830047"]["location"])
check("Easy Apply is detected", _cards["4444830047"]["easy_apply"] is True)
check("absent Easy Apply is not invented", _cards["4445838382"]["easy_apply"] is False)
check("Arabic company names survive",
      "\u0643\u0641\u0627\u0621\u0629" in _cards["4445838382"]["company"], _cards["4445838382"]["company"])
check("alum badge stripped from the company",
      "alum" not in _cards["4445838382"]["company"].lower(), _cards["4445838382"]["company"])
check("one card does not bleed into the next",
      "Full Stack" not in _cards["4444830047"]["company"], _cards["4444830047"])

# LinkedIn alerts skip our filters: the saved search already did that job.
check("linkedin-email is declared pre-filtered",
      "linkedin-email" in _config.PRE_FILTERED_SOURCES)

check("linkedin-email costs no API quota", _li.request_cost == 0)

# Not configured -> source is simply absent, rather than a crash at build time.
import os as _os  # noqa: E402
_saved = (_os.environ.pop("IMAP_USER", None), _os.environ.pop("IMAP_PASSWORD", None))
try:
    from jobradar.sources.linkedin_email import from_config as _from_config  # noqa: E402
    check("no IMAP credentials -> source is skipped, not fatal", _from_config() is None)
finally:
    if _saved[0]: _os.environ["IMAP_USER"] = _saved[0]
    if _saved[1]: _os.environ["IMAP_PASSWORD"] = _saved[1]


# 17 — working arrangement: on-site, full-time
_ONSITE = "Graduate role in Riyadh. Python and SQL."

check("remote flag is rejected",
      not evaluate(job("Data Analyst", _ONSITE, is_remote=True)).accepted)
_r = evaluate(job("Data Analyst - Remote", _ONSITE))
check("'remote' in the title is rejected", not _r.accepted and "remote" in _r.reason, _r.reason)
_h = evaluate(job("Software Engineer (Hybrid)", _ONSITE))
check("'hybrid' in the title is rejected", not _h.accepted and "hybrid" in _h.reason, _h.reason)
check("Arabic remote marker is rejected",
      not evaluate(job("مطور برمجيات عن بعد", "فريق التطوير")).accepted)
check("an on-site role still passes", evaluate(job("Data Analyst", _ONSITE)).accepted)

check("part-time is rejected",
      not evaluate(job("Data Analyst", _ONSITE, employment_type="PARTTIME")).accepted)
check("contract is rejected",
      not evaluate(job("Data Analyst", _ONSITE, employment_type="CONTRACTOR")).accepted)
check("full-time passes",
      evaluate(job("Data Analyst", _ONSITE, employment_type="FULLTIME")).accepted)
check("FULL_TIME spelling passes",
      evaluate(job("Data Analyst", _ONSITE, employment_type="Full-time")).accepted)
# تمهير and graduate schemes are routinely tagged INTERN despite full-time
# hours; rejecting those would drop the roles this bot exists to find.
check("INTERN passes, so Tamheer is not lost",
      evaluate(job("Database Administrator - Tamheer Program", _ONSITE,
                   employment_type="INTERN")).accepted)
check("an unstated employment type is not assumed part-time",
      evaluate(job("Data Analyst", _ONSITE)).accepted)

# 18 — trust_source skips ONLY the keyword layer
# No excluded term and no role keyword — isolates the keyword layer.
_li_job = job("Business Operations Specialist", "", source="linkedin-email")
check("trusted source skips the role-keyword layer",
      evaluate(_li_job, trust_source=True).accepted)
check("untrusted source still needs a role keyword",
      not evaluate(_li_job).accepted)
_li_remote = job("Business Operations Specialist - Remote", "", source="linkedin-email")
check("trusted source is STILL rejected when remote",
      not evaluate(_li_remote, trust_source=True).accepted,
      evaluate(_li_remote, trust_source=True).reason)
_li_senior = job("Senior Business Operations Specialist", "", source="linkedin-email")
check("trusted source is STILL rejected when senior",
      not evaluate(_li_senior, trust_source=True).accepted)


# 19 — links must survive copy-paste into WhatsApp
from jobradar.notify import format_job, shareable_url  # noqa: E402

_LI = ("https://www.linkedin.com/comm/jobs/view/4444591579?alertAction=markasviewed"
       "&savedSearchId=5466482073&trackingId=nULZ7Qf&refId=qnmQZ&lipi=urn%3Ali"
       "&midToken=AQGPH&midSig=3QZmM&trk=eml-email_job_alert")
check("tracking parameters are stripped",
      len(shareable_url(_LI)) < 80, f"{len(shareable_url(_LI))} chars")
check("the path is preserved", "/jobs/view/4444591579" in shareable_url(_LI))
check("a clean url is left alone",
      shareable_url("https://elm.sa/careers/12") == "https://elm.sa/careers/12")
check("a malformed url does not crash", shareable_url("not a url") == "not a url")
check("empty url stays empty", shareable_url("") == "")

# The whole point: the address must appear as text, not hidden in an anchor,
# or copying the message to forward it yields "Apply" and no link.
_msg = format_job(job("Data Analyst", "x", url="https://elm.sa/careers/12"), "reason")
check("the URL appears as plain text in the body",
      "https://elm.sa/careers/12" in _msg, _msg)
check("the primary link is not wrapped in an anchor",
      '<a href="https://elm.sa/careers/12"' not in _msg, _msg)

# --- whole-word seniority -------------------------------------------------
# Real titles that reached the group despite the "nothing senior" rule, and
# the ones a substring version of the same terms would have wrongly dropped.
for _title in ("Practice Head(AI/Data)", "Co-founder & CTO", "Sr Analyst I ERP",
               "Technology Innovation Mgr.", "Cluster IT supervisor"):
    check(f"senior title is dropped: {_title}",
          not evaluate(job(_title, source="linkedin-email"), trust_source=True).accepted)
for _title in ("Data Center Engineer (Contractor)", "Talend Developer - SSRS & Power BI"):
    _v = evaluate(job(_title, source="linkedin-email"), trust_source=True)
    check(f"'cto'/'sr' inside a word is not senior: {_title}", _v.accepted, _v.reason)

# --- picks ----------------------------------------------------------------
from jobradar.filters import pick_reason  # noqa: E402

for _title in ("Full Stack Developer", "Dot Net Back End Developer", "AI/ML Engineer",
               ".Net Technical Consultant", "ASP.NET Developer", "C# Developer",
               "Forward Deployed Engineer - AI", "Fraud Analyst (Data Analyst)",
               "AI-First Developer (Internal Tools & Automation)",
               "مطور حلول الذكاء الاصطناعي", "𝗙𝗨𝗟𝗟 𝗦𝗧𝗔𝗖𝗞 𝗗𝗘𝗩𝗘𝗟𝗢𝗣𝗘𝗥"):
    check(f"is a pick: {_title}", pick_reason(job(_title)))
for _title in ("IT Support Specialist", "Network Engineer", "AI Engineer - Tamheer",
               "Software Engineering Graduate", "AI Product Trainee",
               "Oracle PL/SQL Developer", "AI Software Testing Engineer",
               "Maintenance Planner", "SAP Junior Consultant"):
    check(f"is not a pick: {_title}", pick_reason(job(_title)) is None,
          str(pick_reason(job(_title))))

# A pick is an extra private copy. The group must get every job either way, and
# with no separate admin chat there must be no second copy at all.
from jobradar import http as _http  # noqa: E402
from jobradar.notify import Telegram  # noqa: E402

_posts = []
_real_post = _http.post_json
_http.post_json = lambda url, payload, **kw: _posts.append(payload) or {}
try:
    _split = Telegram("tok", "@group", admin_chat_id="42", pause=0)
    _split.send_job(job("Full Stack Developer"), "why")
    _split.send_pick(job("Full Stack Developer"), "why")
finally:
    _http.post_json = _real_post
check("the group copy goes to the group", _posts[0]["chat_id"] == "@group")
check("the pick goes to the admin chat only", _posts[1]["chat_id"] == "42")
check("the group copy does not mention the profile",
      "profile" not in _posts[0]["text"], _posts[0]["text"])
check("a separate admin chat enables picks", _split.has_private_lane)
check("no admin chat means no picks", not Telegram("tok", "@group").has_private_lane)


if __name__ == "__main__":
    passed = sum(1 for ok, _, _ in _results if ok)
    total = len(_results)
    for ok, name, detail in _results:
        flag = "PASS" if ok else "FAIL"
        suffix = f"  ({detail})" if detail and not ok else ""
        print(f"[{flag}] {name}{suffix}")
    print(f"\n{passed}/{total} tests passed")
    sys.exit(0 if passed == total else 1)
