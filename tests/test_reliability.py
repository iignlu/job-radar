#!/usr/bin/env python3
"""What happens when something breaks — run with `python tests/test_reliability.py`.

Whole runs through cli.main() against a fake mailbox and a fake Telegram, plus
the shell steps of jobs.yml executed for real. Each case is a way the bot could
fail while looking healthy, or repeat itself after being interrupted.
"""

import imaplib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobradar import cli, config, http, notify  # noqa: E402
from jobradar.liveness import RIYADH, is_night, working_silence_hours  # noqa: E402
from jobradar.sources import linkedin_email as li  # noqa: E402
from jobradar.sources.base import Job, Source, SourceError  # noqa: E402
from jobradar.state import SeenStore  # noqa: E402
from tools import watchdog  # noqa: E402

_results: list[tuple[bool, str, str]] = []


def check(name: str, condition, detail: str = "") -> None:
    _results.append((bool(condition), name, str(detail)))


# --------------------------------------------------------------------------
# A mailbox that misbehaves on request
# --------------------------------------------------------------------------

ALERT = (b"From: jobalerts-noreply@linkedin.com\r\nSubject: alert\r\n"
         b"Date: Tue, 22 Dec 2026 08:00:00 +0000\r\n"
         b"Content-Type: text/html; charset=utf-8\r\n\r\n")
GOOD_MAIL = ALERT + (b'<a href="https://www.linkedin.com/jobs/view/123/?t=1">'
                     b'Software Engineer</a> Acme \xc2\xb7 Riyadh')
EMPTY_MAIL = ALERT + b"<p>a new layout with no job links</p>"


class FakeIMAP:
    """Stands in for imaplib.IMAP4_SSL. `script` is consumed one per login."""

    script: list = []
    mails: list = []
    select_status = "OK"
    logins = 0

    def __init__(self, host, timeout=None):
        self.timeout = timeout

    def login(self, user, password):
        FakeIMAP.logins += 1
        step = FakeIMAP.script.pop(0) if FakeIMAP.script else None
        if step:
            raise step

    def select(self, mailbox, readonly=False):
        return FakeIMAP.select_status, [b""]

    def search(self, charset, query):
        ids = b" ".join(str(i).encode() for i in range(len(FakeIMAP.mails)))
        return "OK", [ids]

    def fetch(self, message_id, what):
        mail = FakeIMAP.mails[int(message_id)]
        return ("OK", [(b"", mail)]) if mail else ("NO", [None])

    def logout(self):
        pass


def mailbox(script=(), mails=(), select_status="OK"):
    """Fetch once from a mailbox in the given state: (jobs, error)."""
    FakeIMAP.script, FakeIMAP.mails = list(script), list(mails)
    FakeIMAP.select_status, FakeIMAP.logins = select_status, 0
    try:
        return li.LinkedInEmailSource("h", "me@example.com", "pw").fetch(), None
    except SourceError as exc:
        return None, exc


_real_imap, imaplib.IMAP4_SSL = imaplib.IMAP4_SSL, FakeIMAP
li.IMAP_RETRY_PAUSE_SECONDS = 0
_bad_login = imaplib.IMAP4.error(
    b"[AUTHENTICATIONFAILED] Invalid credentials for me@example.com (Failure)")

jobs, error = mailbox(mails=[])
check("an empty mailbox is not an error", error is None and jobs == [], error)

jobs, error = mailbox(mails=[GOOD_MAIL])
check("a normal alert yields its job", jobs and jobs[0].title == "Software Engineer", error)

jobs, error = mailbox(script=[_bad_login])
check("a refused login is an error, not an empty result", error is not None)
check("the refusal names the App Password", "App Password" in getattr(error, "advice", ""))
check("the refusal does not leak the address", "me@example.com" not in str(error), error)
check("the refusal reads as text, not bytes", "b'" not in str(error), error)
check("a wrong password is not retried", FakeIMAP.logins == 1, FakeIMAP.logins)

jobs, error = mailbox(script=[TimeoutError("timed out")], mails=[GOOD_MAIL])
check("one dropped connection is retried quietly", error is None and len(jobs) == 1, error)
jobs, error = mailbox(script=[imaplib.IMAP4.abort("socket closed")], mails=[GOOD_MAIL])
check("a connection lost during login is not called a bad password",
      error is None and len(jobs) == 1, error)
jobs, error = mailbox(script=[TimeoutError("timed out")] * 2)
check("two in a row is an error", error is not None and "timed out" in str(error), error)
check("a timeout is not blamed on the password",
      "App Password" not in getattr(error, "advice", ""), getattr(error, "advice", ""))

jobs, error = mailbox(script=[imaplib.IMAP4.error(b"[UNAVAILABLE] Temporary System Error")],
                      mails=[GOOD_MAIL])
check("a temporary refusal is retried", error is None and len(jobs) == 1, error)

jobs, error = mailbox(select_status="NO")
check("a mailbox that will not open is an error", error is not None)
jobs, error = mailbox(mails=[None, None])
check("mail that cannot be fetched is an error", error is not None)
jobs, error = mailbox(mails=[None, GOOD_MAIL])
check("one unreadable mail does not fail the rest", error is None and len(jobs) == 1, error)
jobs, error = mailbox(mails=[EMPTY_MAIL])
check("alerts with no jobs in them mean the layout changed",
      error is not None and "layout" in error.advice, error)

imaplib.IMAP4_SSL = _real_imap


# --------------------------------------------------------------------------
# Whole runs
# --------------------------------------------------------------------------

class Killed(BaseException):
    """Stands in for the runner killing the process: nothing may catch it."""


class Stub(Source):
    request_cost = 0

    def __init__(self, name, jobs=(), error=None):
        self.name, self._jobs, self._error = name, list(jobs), error

    def fetch(self):
        if self._error:
            raise self._error
        return self._jobs


def make_jobs(count):
    return [Job(title=f"Software Engineer {i}", company="Acme", url=f"https://x/{i}",
                source="stub", native_id=str(i)) for i in range(count)]


_tmp = Path(tempfile.mkdtemp())
_saved_env = dict(os.environ)
_saved = (cli.build_sources, http.post_json, notify.time.sleep, config.STATE_PATH)
notify.time.sleep = lambda seconds: None
config.STATE_PATH = _tmp / "seen.json"
os.environ.update(TELEGRAM_TOKEN="t", TELEGRAM_CHAT_ID="-100", TELEGRAM_ADMIN_CHAT_ID="42")
os.environ.pop("GITHUB_ACTIONS", None)


def run(sources, args=(), hours_ago=1.0, kill_on=None, refuse=(), fresh=True):
    """One real run. Returns (exit code or 'killed', group texts, admin texts)."""
    if fresh:
        config.STATE_PATH.write_text(json.dumps({
            "updated": (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(),
            "keys": ["old"], "chat_id": "-100"}))
    group, admin = [], []

    def post(url, payload, **kwargs):
        target = group if payload["chat_id"] == "-100" else admin
        if payload["chat_id"] in refuse:
            raise http.HttpError(400, "refused")
        if kill_on is not None and target is group and len(group) == kill_on:
            raise Killed()
        target.append(payload["text"])
        return {}

    http.post_json = post
    cli.build_sources = lambda _args: sources
    try:
        code = cli.main(list(args))
    except Killed:
        code = "killed"
    return code, group, admin


def titles(texts):
    return [m.group(0) for t in texts if (m := re.search(r"Software Engineer \d+", t))]


down = SourceError("the mail server refused the login: <no>", "Create a new App Password.")

code, group, admin = run([Stub("ats", make_jobs(2)), Stub("linkedin-email")])
check("a source with nothing new leaves the run green", code == 0, code)
check("and raises no alarm", not any("🔴" in t for t in admin), admin)

code, group, admin = run([Stub("ats", make_jobs(2)), Stub("linkedin-email", error=down)])
alarms = [t for t in admin if "🔴" in t]
check("a failed source makes the run fail", code == cli.EXIT_SOURCE_FAILED, code)
check("the admin is told once", len(alarms) == 1, admin)
check("with the source, the reason and the fix",
      all(s in alarms[0] for s in ("linkedin-email", "refused the login", "App Password")), alarms)
check("the reason is escaped for Telegram", "&lt;no&gt;" in alarms[0], alarms)
check("the group never sees it", not any("🔴" in t for t in group), group)
check("the other source is still delivered", len(titles(group)) == 2, group)
check("and what was delivered is recorded", len(SeenStore(config.STATE_PATH)) == 3)

code, _, _ = run([Stub("linkedin-email", error=down)], refuse=("42",))
check("if the admin cannot be reached, the workflow alarm takes over", code == 1, code)
code, _, admin = run([Stub("linkedin-email", error=down)], args=["--explain"])
check("--explain fails too, and still sends nothing", code == 1 and not admin, (code, admin))

# Interrupted halfway through ten jobs, then run again.
batch = make_jobs(10)
code, first, _ = run([Stub("ats", batch)], kill_on=4)
check("the interrupted run delivered four", code == "killed" and len(titles(first)) == 4, first)
check("all four were on disk when it died", len(SeenStore(config.STATE_PATH)) == 5)
code, second, _ = run([Stub("ats", batch)], fresh=False)
check("the next run sends exactly the other six", len(titles(second)) == 6, second)
check("nothing was sent twice", not set(titles(first)) & set(titles(second)))
check("nothing was lost", len(set(titles(first)) | set(titles(second))) == 10)

# The pause between messages must come before a send. After one, the process
# would spend almost all its time with a message sent but not yet recorded.
order = []
_clock = [100.0]
_real_monotonic = notify.time.monotonic
notify.time.monotonic = lambda: _clock[0]
notify.time.sleep = lambda s: (order.append(f"wait {s:.1f}"), _clock.__setitem__(0, _clock[0] + s))
http.post_json = lambda url, payload, **kw: order.append("send") or {}
_bot = notify.Telegram("t", "-100", pause=3.2)
_bot.send_raw("a"), order.append("recorded"), _bot.send_raw("b")
notify.time.monotonic = _real_monotonic
notify.time.sleep = lambda seconds: None
check("a delivery is recorded before the pause, and the pace is unchanged",
      order == ["send", "recorded", "wait 3.2", "send"], order)

# A write that dies midway must leave the previous state readable. A corrupt
# file reads as a first run, which would mark every posting seen unsent.
store = SeenStore(config.STATE_PATH)
_before = config.STATE_PATH.read_text()
_real_replace, os.replace = os.replace, lambda *a: (_ for _ in ()).throw(Killed())
try:
    store.add("half"), store.save()
except Killed:
    pass
os.replace = _real_replace
check("an interrupted save keeps the old file intact", config.STATE_PATH.read_text() == _before)

# --------------------------------------------------------------------------
# Silence
# --------------------------------------------------------------------------


def at(day, hour):  # December 2026; the 24th is a Thursday
    return datetime(2026, 12, day, hour, tzinfo=RIYADH)


check("weekday hours all count", working_silence_hours(at(21, 9), at(22, 9)) == 24)
check("Friday and Saturday do not",
      working_silence_hours(at(24, 20), at(27, 9)) == 13,
      working_silence_hours(at(24, 20), at(27, 9)))
check("a whole weekend is no silence", working_silence_hours(at(25, 1), at(26, 23)) == 0)
check("a clock running backwards is no silence", working_silence_hours(at(22, 9), at(21, 9)) == 0)
check("night is 21:00 to 07:00", [is_night(at(21, h)) for h in (6, 7, 20, 21)]
      == [True, False, False, True])

# Ten days ago always spans a full working week, whatever today is.
code, group, admin = run([Stub("ats")], hours_ago=240)
check("a run that ends a long silence reports it", any("was quiet for" in t for t in admin), admin)
check("only to the admin", not group, group)
check("a silence is not a failure", code == 0, code)
_, _, admin = run([Stub("ats")], fresh=False)
check("it is reported once", not admin, admin)
_, _, admin = run([Stub("ats")], hours_ago=3)
check("an ordinary gap is not reported", not admin, admin)
_, _, admin = run([Stub("ats")], hours_ago=240, args=["--dry-run"])
check("a dry run does not report one", not admin, admin)

_sent = []
http.post_json = lambda url, payload, **kw: _sent.append(payload) or {}
for hours, expected in ((1, 0), (240, 1)):
    config.STATE_PATH.write_text(json.dumps({
        "updated": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(), "keys": []}))
    check(f"the watchdog exits {expected} after {hours}h", watchdog.main([]) == expected)
check("the watchdog alarm goes to the admin", [p["chat_id"] for p in _sent] == ["42"], _sent)
check("and is silent only at night",
      _sent[0]["disable_notification"] == is_night(datetime.now(timezone.utc)), _sent)

# --------------------------------------------------------------------------
# Email contents must not reach public logs
# --------------------------------------------------------------------------

_opened = []
cli.linkedin_from_config = lambda dump=False: _opened.append(dump)
os.environ["GITHUB_ACTIONS"] = "true"
check("--dump-linkedin is refused on GitHub Actions",
      cli.main(["--dump-linkedin"]) == 2 and not _opened, _opened)
os.environ.pop("GITHUB_ACTIONS")
cli.main(["--dump-linkedin"])
check("and still works elsewhere", _opened == [True], _opened)
cli.linkedin_from_config = li.from_config

cli.build_sources, http.post_json, notify.time.sleep, config.STATE_PATH = _saved
os.environ.clear()
os.environ.update(_saved_env)

# --------------------------------------------------------------------------
# The workflow's own shell, run for real with a fake curl and a local remote
# --------------------------------------------------------------------------

WORKFLOW = (ROOT / ".github/workflows/jobs.yml").read_text(encoding="utf-8")


def step(name):
    """The `run:` script of one step, without needing a YAML parser."""
    body = WORKFLOW.split(f"- name: {name}\n", 1)[1].split("        run: |\n", 1)[1]
    lines = []
    for line in body.splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines)


def shell(script, cwd, **env):
    return subprocess.run(["bash", "-e", "-c", script], cwd=cwd, text=True, capture_output=True,
                          env={**os.environ, **env})


if shutil.which("bash") and shutil.which("git"):
    fake = _tmp / "bin"
    fake.mkdir()
    (fake / "curl").write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$CURL_LOG"\nexit ${CURL_EXIT:-0}\n')
    (fake / "python").write_text('#!/bin/bash\nexit ${PYTHON_EXIT:-0}\n')
    (fake / "sleep").write_text("#!/bin/bash\n")
    for tool in fake.iterdir():
        tool.chmod(0o755)
    base = {"PATH": f"{fake}:{os.environ['PATH']}", "CURL_LOG": str(_tmp / "curl.log"),
            "TELEGRAM_TOKEN": "t", "TELEGRAM_CHAT_ID": "-100",
            "TELEGRAM_ADMIN_CHAT_ID": "42", "RUN_URL": "https://run"}

    def report(run_outcome, run_code, save_outcome, **env):
        (_tmp / "curl.log").unlink(missing_ok=True)
        result = shell(step("Report failure to Telegram"), _tmp, **{
            **base, "RUN_OUTCOME": run_outcome, "RUN_CODE": run_code,
            "SAVE_OUTCOME": save_outcome, **env})
        log = _tmp / "curl.log"
        return (log.read_text() if log.exists() else ""), result.stdout

    sent, _ = report("failure", "1", "success")
    check("a failed run is reported, to the admin", "run FAILED" in sent and "chat_id=42" in sent, sent)
    sent, _ = report("failure", "", "success")
    check("a run stopped by the time limit is reported as stopped", "STOPPED" in sent, sent)
    sent, _ = report("cancelled", "", "success")
    check("so is a cancelled one", "STOPPED" in sent, sent)
    sent, _ = report("success", "0", "failure")
    check("failing to save the state is reported", "could not save" in sent, sent)
    sent, _ = report("failure", "3", "success")
    check("a source failure the bot reported is not reported twice", sent == "", sent)
    sent, _ = report("failure", "3", "failure")
    check("unless saving failed as well", "could not save" in sent, sent)
    sent, _ = report("skipped", "", "skipped")
    check("a failure before the bot started is reported", "run FAILED" in sent, sent)
    _, out = report("failure", "1", "success", CURL_EXIT="22")
    check("an alarm that did not go out does not claim it did",
          "could not report" in out and "failure reported" not in out, out)

    for exit_code in ("0", "1", "3"):
        output = _tmp / f"output{exit_code}"
        result = shell(step("Run job-radar"), _tmp, **{
            **base, "PYTHON_EXIT": exit_code, "GITHUB_OUTPUT": str(output)})
        check(f"exit code {exit_code} reaches the later steps",
              result.returncode == int(exit_code) and output.read_text().strip() == f"code={exit_code}",
              (result.returncode, result.stderr))

    git_env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    setup = shell("""
        git init -q --bare -b main remote.git
        git clone -q remote.git work 2>/dev/null; cd work; git checkout -q -b main
        echo 1 > seen.json; echo a > other; git add .; git commit -qm one; git push -q -u origin main
        cd ..; git clone -q remote.git rival; cd rival
        echo b > other; git commit -qam rival; git push -q
        cd ../work; echo 2 > seen.json
    """, _tmp, **git_env)
    saved = shell(step("Commit seen.json"), _tmp / "work", **{**base, **git_env})
    remote = shell("git -C remote.git show main:seen.json; git -C remote.git show main:other", _tmp)
    check("the state is pushed even if main moved meanwhile",
          saved.returncode == 0 and remote.stdout.split() == ["2", "b"],
          (setup.stderr, saved.stdout, saved.stderr, remote.stdout))
    shell("echo 3 > seen.json; git remote set-url origin /nonexistent", _tmp / "work")
    saved = shell(step("Commit seen.json"), _tmp / "work", **{**base, **git_env})
    check("a push that keeps failing fails the step", saved.returncode == 1, saved.stdout)

check("saving comes before the failure report",
      WORKFLOW.index("- name: Commit seen.json") < WORKFLOW.index("- name: Report failure"))
_limits = [int(n) for n in re.findall(r"timeout-minutes: (\d+)", WORKFLOW)]
check("the step limits fit inside the job limit", sum(_limits[1:]) < _limits[0], _limits)

shutil.rmtree(_tmp, ignore_errors=True)


if __name__ == "__main__":
    passed = sum(1 for ok, _, _ in _results if ok)
    total = len(_results)
    for ok, name, detail in _results:
        flag = "PASS" if ok else "FAIL"
        suffix = f"  ({detail})" if detail and not ok else ""
        print(f"[{flag}] {name}{suffix}")
    print(f"\n{passed}/{total} tests passed")
    sys.exit(0 if passed == total else 1)
