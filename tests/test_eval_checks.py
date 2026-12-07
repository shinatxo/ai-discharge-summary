"""infra/eval/setup-check.sh, setup-check-c2.sh and infra/eval/checks/ - the set-up check
scripts (WS7 slice 3, pull request B; docs/WS7-RUNBOOK.md, section 5).

Three layers, each tested where it runs:

- `checks/launch.py`, the launchers' helper, as a module and under every python3 this
  machine has (the scripts call `python3` by name);
- the two launchers, in bash, against the stubs of `tests/test_eval_scripts.py`: NO TEST
  HERE CAN REACH A REAL aws;
- the inline check scripts (`checks/b0.py` … `r.py`), whose text is sent to the task,
  run here in-process against fakes. They cannot reach AWS either: invented
  credentials, sockets only to 127.0.0.1 (`offline_aws`), and a `before-send` hook on
  every client that fails any request not addressed to 127.0.0.1.

Nothing here is deployed and no AWS call is made. Every account, ARN, digest, address
and reply is invented.

This file is not one of the image's nine WS7 test files: it reads `infra/`.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT / "evals"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import test_eval_scripts as scripts  # noqa: E402  (the bench and its stubs)
import ws7_entry  # noqa: E402
import ws7_fakes as fakes  # noqa: E402
import ws7_ledger as wl  # noqa: E402
import ws7_publish as publish  # noqa: E402
import ws7_reserve as reserve  # noqa: E402
import ws7_store as store  # noqa: E402
import ws7_stub as stubs  # noqa: E402
from test_eval_scripts import ACCOUNT, ANY, IMAGE, REGION, TOPIC, Bench, rule  # noqa: E402
from ws7_stub import offline_aws  # noqa: E402,F401  (a fixture)

CHECKS = ROOT / "infra" / "eval" / "checks"
_spec = importlib.util.spec_from_file_location("ws7_setup_launch", CHECKS / "launch.py")
launch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launch)

TARGET = "v1"
TD = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/discharge-eval-ws7:1"
SUBNET, GROUP = "subnet-0123456789abcdef0", "sg-0123456789abcdef0"
BUCKET = f"discharge-eval-{ACCOUNT}-{REGION}"
KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/11111111-2222-3333-4444-555555555555"
TASK = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task/discharge-eval/" + "a" * 32
TASK_2 = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task/discharge-eval/" + "b" * 32
COMMIT = "c" * 40
RUN_ID = "2026-11-30T1400-v1"

# A log that passes, for each check: what its task prints when everything is right.
PASSING = {
    "b0": ["ws7-setup b0 role=discharge-eval-task-role", "ws7-setup b0 uid=10001", "ws7-setup b0 tmp=writable",
           "ws7-setup b0 app=read_only", "ws7-setup b0 arch=aarch64", f"ws7-setup b0 commit={COMMIT}",
           f"ws7-setup b0 digest={IMAGE}", "ws7-setup b0 hashseed=0", "ws7-setup b0 result=ok"],
    "b1": ["ws7-setup b1 create=written", "ws7-setup b1 again=exists", "ws7-setup b1 body=first",
           "ws7-setup b1 if_match=written", "ws7-setup b1 stale=changed",
           "ws7-setup b1 missing=ws7_store_object_missing", "ws7-setup b1 raw_missing=404",
           "ws7-setup b1 md=written", "ws7-setup b1 listed=2", "ws7-setup b1 result=ok"],
    "b2": ["ws7-setup b2 b1_object=there", "ws7-setup b2 delete=denied", "ws7-setup b2 put_outside=denied",
           "ws7-setup b2 list_retained=denied", "ws7-setup b2 list_root=denied",
           "ws7-setup b2 wrong_owner_list=ws7_store_list_failed",
           "ws7-setup b2 wrong_owner_put=ws7_store_put_refused", "ws7-setup b2 ssm_put=denied",
           "ws7-setup b2 ssm_other=denied", "ws7-setup b2 sns_other=denied", "ws7-setup b2 cw_other=denied",
           "ws7-setup b2 kms_direct=denied", "ws7-setup b2 result=ok"],
    "b3.created": ["ws7-setup b3 start=on_time", "ws7-setup b3 outcome=created", "ws7-setup b3 holder=mine",
                   "ws7-setup b3 result=ok"],
    "b3.taken": ["ws7-setup b3 start=on_time", "ws7-setup b3 outcome=taken", "ws7-setup b3 holder=other",
                 "ws7-setup b3 result=ok"],
    "b4": ["ws7-setup b4 type_pipeline=String", "ws7-setup b4 type_v1=String", "ws7-setup b4 match=ok",
           "ws7-setup b4 put=denied", "ws7-setup b4 result=ok"],
    "b5": ["ws7-setup b5 published=41", "ws7-setup b5 at_one=23", "ws7-setup b5 run_ok=not_published",
           "ws7-setup b5 other_namespace=AccessDenied", "ws7-setup b5 old_datapoint=InvalidParameterValue",
           "ws7-setup b5 result=ok"],
    "b6": ["ws7-setup b6 alert=sent", "ws7-setup b6 result=ok"],
    "c1": [f"ws7 entry mode=check target={TARGET} stage=checked findings=1",
           f"ws7 entry mode=check target={TARGET} stage=alert_sent"],
    "c3": ["ws7-setup c3 seed=created", "ws7-setup c3 listed=yes", "ws7-setup c3 claim=valid",
           "ws7-setup c3 second=duplicate", "ws7-setup c3 age=in_time",
           f"ws7 entry mode=scheduled target={TARGET} stage=precheck scenarios=18",
           f"ws7 entry mode=scheduled target={TARGET} stage=match",
           f"ws7 stop code=ws7_duplicate ids={RUN_ID} duplicates=1", "ws7-setup c3 exit=0",
           "ws7-setup c3 result=ok"],
    "r": ["ws7-setup r list=ws7_store_wrong_region", "ws7-setup r put=ws7_store_wrong_region",
          "ws7-setup r raw_status=301", "ws7-setup r raw_code=PermanentRedirect", "ws7-setup r result=ok"],
}
PASSING["c2"] = PASSING["c4"] = PASSING["c1"]
VALUES = {"target": TARGET, "digest": IMAGE}


END = "f/00000000000000000000000000000000000000000000000000000001/s"      # an invented token


def events(lines, token: str | None = END) -> str:
    """One page of get-log-events. Its nextForwardToken is `token`; None leaves it out."""
    page = {"events": [{"message": line} for line in lines]}
    if token is not None:
        page["nextForwardToken"] = token
    return json.dumps(page)


def write(tmp_path: Path, name: str, value) -> str:
    path = tmp_path / name
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    return str(path)


# ==================================================================== launch.py ==

def test_every_check_has_its_script_or_command_and_its_pass_lines():
    inline = sorted(p.stem for p in CHECKS.glob("*.py") if p.name != "launch.py")
    assert inline == sorted(launch.INLINE) and launch.ENTRY == ("c1", "c4")
    expect = sorted(p.name[:-len(".expect")] for p in CHECKS.glob("*.expect"))
    assert expect == sorted(PASSING) == sorted([*(set(launch.CHECKS) - {"b3"}), "b3.created", "b3.taken", "c2"])
    for name, lines in PASSING.items():                              # each passing log IS a pass
        status, shown = launch.judge(str(CHECKS / f"{name}.expect"), "", VALUES) \
            if False else _judge(name, lines)
        assert status == 0 and all(line.startswith("  ok ") for line in shown), (name, shown)


def _judge(name: str, lines: list, tmp: list = []) -> tuple:
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        handle.write(events(lines))
    try:
        return launch.judge(str(CHECKS / f"{name}.expect"), handle.name, VALUES)
    finally:
        os.unlink(handle.name)


@pytest.mark.parametrize("name", sorted(PASSING))
def test_a_log_passes_only_if_every_line_is_its_pass_line_in_order_and_there_is_no_other(name):
    """The class: a verdict read from part of the log. EVERY line the task printed is
    held to its own pass line, in order. One line changed, one line more, one line
    less, two lines swapped: none is a PASS. A log that is a correct beginning is
    "not all here yet" (2), never a pass."""
    good = PASSING[name]
    assert _judge(name, good)[0] == 0
    for at in range(len(good)):
        changed = good[:at] + [good[at] + "x"] + good[at + 1:]
        assert _judge(name, changed)[0] == 1, (name, at)
        assert _judge(name, good[:at] + good[at + 1:])[0] in ((1, 2) if at < len(good) - 1 else (2,)), (name, at)
        assert _judge(name, good[:at])[0] == 2, (name, at)            # a correct beginning
    assert _judge(name, good + ["Traceback (most recent call last):"])[0] == 1
    assert _judge(name, good + [good[-1]])[0] == 1
    if len(good) > 2 and good[0] != good[1]:
        assert _judge(name, [good[1], good[0]] + good[2:])[0] == 1
    # A line that is not plain text is never printed back.
    status, shown = _judge(name, [good[0] + " \x1b[31m é"])
    assert status == 1 and "\x1b" not in "".join(shown) and shown[0] == "  line 1: not_plain_text"


MARKER = "MARKER-" + "5" * 20                 # invented, printable, and in no pass line


@pytest.mark.parametrize("name", sorted(PASSING))
def test_a_line_that_is_not_its_pass_line_is_never_printed_only_its_number_and_a_fixed_reason(name):
    """Codex's round 1, finding 1 (hold (c)). The class: anything the launchers print that
    is not a fixed label or a value that matched a pattern. What judge() prints is
    recorded in a pull request, so a line of the log is printed ONLY when it is its
    pass line, word for word. Any other line, plain text or not, in any position, is
    named by its number and one of four fixed reasons. The control: a pass line IS
    printed, so the search for the marker would find it."""
    good = PASSING[name]
    assert _judge(name, good)[1] == ["  ok        " + line for line in good]      # the control: printed
    reasons = {}
    for at in range(len(good)):
        for label, log in (("not_its_pass_line", good[:at] + [good[at] + " " + MARKER] + good[at + 1:]),
                           ("not_its_pass_line", good[:at] + [MARKER] + good[at + 1:]),
                           ("not_plain_text", good[:at] + [MARKER + " \x07"] + good[at + 1:])):
            status, shown = _judge(name, log)
            assert status == 1 and MARKER not in "\n".join(shown), (name, at, shown)
            assert shown[at] == f"  line {at + 1}: {label}", (name, at, shown)
            assert [line for i, line in enumerate(shown) if i != at] == \
                ["  ok        " + line for i, line in enumerate(good) if i != at]
            reasons[label] = True
    status, shown = _judge(name, good + [MARKER, "another " + MARKER])
    assert status == 1 and shown[len(good):] == [f"  line {len(good) + 1}: extra_line",
                                                 f"  line {len(good) + 2}: extra_line"]
    status, shown = _judge(name, good[:-1])
    assert status == 2 and shown[-1] == f"  line {len(good)}: missing"
    # Every line judge() can print is one of exactly these shapes.
    shape = re.compile(r"  ok        .*|  line [0-9]+: (not_its_pass_line|not_plain_text|extra_line|missing)")
    for log in (good, [MARKER] * 3, good + [MARKER], good[:1], []):
        assert all(shape.fullmatch(line) and MARKER not in line for line in _judge(name, log)[1])
    assert reasons == {"not_its_pass_line": True, "not_plain_text": True}


def test_the_aws_clis_error_text_gives_a_code_and_never_its_message(tmp_path):
    """Finding 1, Cowork's addition. The CLI's own error line can hold an ARN and the
    caller's name. Only the code inside its brackets is ever returned, and only when
    it has a code's shape; anything else is `none`."""
    said = (f"\nAn error occurred (AccessDenied) when calling the DescribeStacks operation: User: "
            f"arn:aws:iam::{ACCOUNT}:user/{MARKER} is not authorized to perform: cloudformation:DescribeStacks\n")
    assert launch.code(write(tmp_path, "e.txt", said)) == "AccessDenied"
    for text, code in ((f"An error occurred (ResourceNotFoundException) when calling the GetSchedule operation: "
                        f"Schedule {MARKER} does not exist.", "ResourceNotFoundException"),
                       ("An error occurred (404) when calling the HeadObject operation: Not Found", "404"),
                       (f"An error occurred (Throttling) when calling the ListTasks operation (reached max "
                        f"retries: 2): {MARKER}", "Throttling"),
                       (f"An error occurred ({MARKER} x) when calling the X operation: y", "none"),
                       (f"An error occurred ({'A' * 65}) when calling the X operation: y", "none"),
                       (f"Unable to locate credentials for {MARKER}", "none"),
                       (f"Waiter TasksStopped failed: {MARKER}", "none"), ("", "none")):
        got = launch.code(write(tmp_path, "e.txt", text))
        assert got == code and MARKER not in got
    assert launch.code(str(tmp_path / "no-such-file")) == "none"
    assert launch.main(["code", write(tmp_path, "e.txt", said)]) == 0


def test_the_helper_never_prints_a_traceback(tmp_path, capsys):
    """The same class, in the helper itself: an error it did not foresee is one fixed
    label, never a traceback, whose last line can quote a reply."""
    capsys.readouterr()
    # A reply of a shape no branch names: `Stacks` holds a row that is not a mapping of text.
    odd = {"Stacks": [{"Parameters": [{"ParameterKey": "Target", "ParameterValue": [MARKER]}], "Outputs": []}]}
    assert launch.main(["stack", write(tmp_path, "s.json", odd), "Target"]) == 3
    assert launch.main(["quiet", write(tmp_path, "a.json", {"MetricAlarms": [{"AlarmName": [MARKER]}]}), "x"]) == 3
    assert launch.main(["started", write(tmp_path, "t.json", {"tasks": [{"startedAt": {MARKER: 1}}]})]) == 3
    out = capsys.readouterr()
    assert MARKER not in out.out + out.err and "Traceback" not in out.err
    assert set(out.err.splitlines()) <= {"refused: stack_Target_malformed", "refused: alarms_unreadable",
                                         "refused: time_unreadable", "refused: unexpected"}
    source = (CHECKS / "launch.py").read_text()
    assert "    except Exception:" in source and 'print("refused: unexpected", file=sys.stderr)' in source


class Odd(BaseException):
    """Not an Exception: what `except Exception` does not catch."""


@pytest.mark.parametrize("raised", [KeyboardInterrupt, Odd, GeneratorExit, MemoryError, RecursionError])
def test_no_way_out_of_the_helper_prints_a_traceback_an_interrupt_included(tmp_path, capsys, monkeypatch, raised):
    """Codex's re-check 1 of PR #13 (round-1 finding 1, still hold (c)). The class: anything
    launch.py prints that is not a fixed label or a value that matched a pattern, ON
    ANY PATH, interrupts included. `except Exception` let KeyboardInterrupt through,
    and Python then printed a traceback. Every BaseException but SystemExit, raised
    anywhere under the top level, is one fixed line and status 3. (The control is the
    next test: the same interrupt, delivered as a signal to the program as it runs.)"""
    def boom(*_args, **_kwargs):
        raise raised(MARKER)
    monkeypatch.setattr(launch, "load", boom)
    capsys.readouterr()
    try:
        status = launch.run(["empty", write(tmp_path, "l.json", {"KeyCount": 0, "IsTruncated": False})])
    except BaseException as escaped:           # caught HERE, so that an escape fails this test and
        pytest.fail(f"{type(escaped).__name__} escaped the helper's top level")   # does not stop pytest
    assert status == 3
    out = capsys.readouterr()
    wanted = "refused: unexpected\n" if issubclass(raised, Exception) else "refused: interrupted\n"
    assert out.out == "" and out.err == wanted and MARKER not in out.err
    # SystemExit alone is let through: it is the program's own exit.
    monkeypatch.setattr(launch, "load", lambda *_a: sys.exit(7))
    with pytest.raises(SystemExit):
        launch.run(["empty", "x"])


def test_a_sigint_delivered_to_the_helper_while_it_runs_prints_no_traceback(tmp_path):
    """The same, as it happens: Ctrl-C at the launcher reaches python3 too. The helper is
    started, as a program, under each python3 here, reading a reply from a named pipe
    whose name holds the marker. THE TEST WAITS UNTIL THE HELPER HAS OPENED THE PIPE
    (so it is inside its own code, blocked on the read), then sends SIGINT. One fixed
    line, status 3, and no traceback, path or marker. The control: the same signal to
    a python3 that is reading the same way with no handler prints a traceback that
    names the path."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("no named pipes here")

    def interrupted(argv: list, pipe: Path):
        if pipe.exists():
            pipe.unlink()
        os.mkfifo(pipe)
        child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        writer = None
        try:
            for _ in range(400):                                      # until the child has the pipe open to read
                try:
                    writer = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
                    break
                except OSError:
                    assert child.poll() is None, child.stderr.read()
                    subprocess.run(["/bin/sleep", "0.05"])
            assert writer is not None, "the helper never opened the pipe"
            subprocess.run(["/bin/sleep", "0.2"])                     # it is blocked in the read now
            child.send_signal(signal.SIGINT)
            out, err = child.communicate(timeout=30)
        finally:
            if writer is not None:
                os.close(writer)
            if child.poll() is None:
                child.kill()
        return child.returncode, out, err
    pipe = tmp_path / f"reply-{MARKER}.json"
    for path, version in pythons():
        status, out, err = interrupted([path, str(CHECKS / "launch.py"), "empty", str(pipe)], pipe)
        assert (status, out, err) == (3, "", "refused: interrupted\n"), (version, status, err)
        status, out, err = interrupted([path, str(CHECKS / "launch.py"), "judge", str(CHECKS / "b0.expect"),
                                        str(pipe), f"target={TARGET}", f"digest={IMAGE}"], pipe)
        assert (status, out, err) == (3, "", "refused: interrupted\n"), (version, status, err)
        # The control: no handler, the same read, the same signal.
        bare = "import sys\nfrom pathlib import Path\nPath(sys.argv[1]).read_text()\n"
        status, out, err = interrupted([path, "-c", bare, str(pipe)], pipe)
        assert status != 0 and "Traceback" in err and "KeyboardInterrupt" in err, (version, err)


def test_the_pass_lines_take_only_the_values_the_launcher_has():
    with pytest.raises(launch.Refused):
        launch.patterns(str(CHECKS / "b0.expect"), {"target": TARGET})   # no digest given
    assert any(IMAGE.replace(":", r"\:") in line or re.escape(IMAGE) in line
               for line in launch.patterns(str(CHECKS / "b0.expect"), VALUES))
    # A value is matched as text, never as a pattern.
    assert _judge("c1", [line.replace("v1", "vX") for line in PASSING["c1"]])[0] == 1


@pytest.mark.parametrize("reply, empty, holds", [
    # S3 LEAVES `Contents` OUT WHEN NOTHING IS LISTED (the author's correction, 30 Nov 2026).
    ({"KeyCount": 0, "IsTruncated": False, "Name": "b", "Prefix": "ws7/ledger/"}, True, False),
    ({"KeyCount": 0, "IsTruncated": False, "Contents": []}, True, False),
    ({"KeyCount": 1, "IsTruncated": False, "Contents": [{"Key": "ws7/ledger/2026-11.json"}]}, False, True),
    ({"KeyCount": 2, "IsTruncated": True, "Contents": [{"Key": "a"}, {"Key": "b"}]}, None, None),
    ({"IsTruncated": False}, None, None),                             # no KeyCount: not "empty"
    ({"IsTruncated": False, "Contents": []}, None, None),
    ({"KeyCount": 0}, None, None),                                    # no IsTruncated
    ({"KeyCount": 0, "IsTruncated": True}, None, None),
    ({"KeyCount": 1, "IsTruncated": False}, None, None),              # a count with no list
    ({"KeyCount": 0, "IsTruncated": False, "Contents": [{"Key": "x"}]}, None, None),
    ({"KeyCount": "0", "IsTruncated": False}, None, None),
    (None, None, None), ([], None, None), ("", None, None)])
def test_a_listing_is_empty_only_by_its_key_count_and_never_by_a_missing_list(tmp_path, reply, empty, holds):
    """Correction 10, as corrected. The class: an absent field read as an answer. A query
    for `Contents` prints null for exactly the empty ledger, so the WHOLE reply is
    judged: KeyCount 0 with IsTruncated false is empty; no KeyCount, a KeyCount above
    0, or a truncated reply is not, and what cannot be judged is refused (status 3)."""
    path = write(tmp_path, "list.json", reply if reply != "" else "")
    key = "ws7/ledger/2026-11.json"
    if empty is None:
        with pytest.raises(launch.Refused):
            launch.listing(path)
        assert launch.main(["empty", path]) == 3 and launch.main(["holds", path, key]) == 3
        return
    assert (launch.main(["empty", path]) == 0) is empty
    assert (launch.main(["holds", path, key]) == 0) is holds
    assert launch.main(["holds", path, key + "x"]) == 1


def test_c3s_time_is_made_a_fixed_margin_before_now_and_never_on_a_wednesday():
    """Correction 9, as corrected. The claim is judged by the task's clock, a minute or
    more after this string is made. So it is 60 seconds BEFORE the launcher's now: a
    Mac whose clock runs up to a minute fast still gives a time that is in the past
    by AWS's clock. That leaves 3,540 of the job's 3,600 seconds for the task to start.
    A Wednesday, in UTC or in London, is refused: the claim would be the real run's."""
    cfg = reserve.load_config()
    assert cfg.max_start_delay_s == 3600
    script = (ROOT / "infra" / "eval" / "setup-check.sh").read_text()
    assert "MARGIN_S=60\n" in script and 'WHEN=$(py when "$MARGIN_S" 3600); then' in script
    assert script.count('py when "$MARGIN_S" 3600)') == 1               # C3's, with no any-day
    monday = datetime(2026, 11, 30, 14, 0, 30, 999000, tzinfo=timezone.utc)
    made = launch.when("60", "3600", False, now=monday)
    assert made == "2026-11-30T13:59:30Z"
    moment = wl.parse_scheduled_time(made)                            # the job's own parser takes it
    assert (monday - moment).total_seconds() == pytest.approx(60.999) and moment < monday
    # By a clock that is a whole margin behind this one, it is still not in the future.
    assert moment <= monday - timedelta(seconds=60)
    assert cfg.max_start_delay_s - 60 == 3540
    for wednesday in (datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc),
                      datetime(2026, 12, 2, 0, 0, 30, tzinfo=timezone.utc),      # 23:59:30 Tuesday... refused below
                      datetime(2027, 6, 1, 23, 30, tzinfo=timezone.utc)):       # Wednesday 00:30 in London (BST)
        if wednesday == datetime(2026, 12, 2, 0, 0, 30, tzinfo=timezone.utc):
            assert launch.when("60", "3600", False, now=wednesday) == "2026-12-01T23:59:30Z"   # still Tuesday
            continue
        with pytest.raises(launch.Refused, match="wednesday"):
            launch.when("60", "3600", False, now=wednesday)
        assert launch.when("60", "3600", True, now=wednesday)          # C1 and C4 may run any day
    for margin, limit in (("0", "3600"), ("3600", "3600"), ("-5", "3600"), ("4000", "3600")):
        with pytest.raises(launch.Refused):
            launch.when(margin, limit, True, now=monday)
    assert launch.later("2026-11-30T13:59:30Z", "1", "10:00") == "2026-12-01T10:00:00Z"
    assert launch.later("2026-12-01T00:00:10Z", "-1", "00:00") == "2026-11-30T00:00:00Z"


@pytest.mark.parametrize("made, now, refused", [
    # The same UTC day, not a Wednesday, a minute old: C3 may start.
    ("2026-11-30T13:59:30Z", "2026-11-30T14:00:30", None),
    ("2026-11-30T13:59:30Z", "2026-11-30T14:58:30", None),            # 3,540 seconds old: the last second
    ("2026-11-30T13:59:30Z", "2026-11-30T14:58:31", "too_old"),
    ("2026-11-30T13:59:30Z", "2026-11-30T23:59:59", "too_old"),
    # A WAIT AT THE PROMPT THAT CROSSES MIDNIGHT. Made on Monday; typed on Tuesday: C4 would look
    # for the claim under today's date and not find it.
    ("2026-11-30T23:58:30Z", "2026-12-01T00:00:10", "the_utc_day_changed"),
    # Made late on Tuesday (not a Wednesday, as `when` checked); typed on Wednesday.
    ("2026-12-01T23:58:30Z", "2026-12-02T00:00:10", "wednesday"),
    # Wednesday in London and still Tuesday in UTC (summer): made at 22:59 UTC, typed at 23:00.
    ("2027-06-01T22:59:30Z", "2027-06-01T23:00:10", "wednesday"),
    ("2027-06-01T22:58:00Z", "2027-06-01T22:59:59", None)])
def test_c3s_time_is_looked_at_again_after_the_wait_at_the_prompt(made, now, refused):
    """Codex's round 1, finding 5. The class: a time checked once and used after a wait.
    `when` checks the BACK-DATED time, before the prompt; the author may then take any
    time to type. So after the typed words the launcher asks again, about NOW: not a
    Wednesday in UTC or in London, the same UTC date as the time (C4's same-day rule),
    and not older than the start delay less the margin. The string is never remade."""
    at = datetime.strptime(now, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    if refused is None:
        assert launch.still(made, "3600", "60", now=at) is None
    else:
        with pytest.raises(launch.Refused, match=refused):
            launch.still(made, "3600", "60", now=at)
    # `when` itself took each of these times: the fault is only visible after the wait.
    back = datetime.strptime(made, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) + timedelta(seconds=60)
    assert launch.when("60", "3600", False, now=back) == made
    for bad in ("2026-11-30T13:59:30", "now", ""):
        with pytest.raises(launch.Refused):
            launch.still(bad, "3600", "60", now=at)
    with pytest.raises(launch.Refused):
        launch.still(made, "3600", "3600", now=at)
    script = (ROOT / "infra" / "eval" / "setup-check.sh").read_text()
    typed, again, run = (script.index('[ "$answer" = C3-MAY-SPEND ]'), script.index('py still "$WHEN" 3600 "$MARGIN_S"'),
                         script.index("aws ecs run-task"))
    assert typed < again < run and script.count('py still "$WHEN" 3600 "$MARGIN_S"') == 1


def pages_of(tmp_path, *pages) -> str:
    folder = tmp_path / "log"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir()
    for number, page in enumerate(pages, 1):
        (folder / f"page-{number}.json").write_text(page)
    return str(folder)


@pytest.mark.parametrize("name", sorted(PASSING))
def test_a_log_is_judged_on_every_page_of_it_and_never_on_its_first(tmp_path, name):
    """Codex's round 1, finding 7. The class: a reply judged on its first page. Every page
    the launcher was given is read, in order, and ALL the lines are judged together.
    The pass lines on page 1 and one more line on page 2 is a FAIL."""
    good, expect = PASSING[name], str(CHECKS / f"{name}.expect")

    def judged(*pages):
        return launch.judge(expect, pages_of(tmp_path, *pages), VALUES)
    assert judged(events(good))[0] == 0
    assert judged(events(good, "f/1"), events([]))[0] == 0                 # an empty last page
    assert judged(events(good[:1], "f/1"), events(good[1:], "f/2"), events([]))[0] == 0
    status, shown = judged(events(good, "f/1"), events(["Traceback (most recent call last):"]))
    assert status == 1 and shown[-1] == f"  line {len(good) + 1}: extra_line"
    assert launch.judge(expect, write(tmp_path, "first.json", events(good, "f/1")), VALUES)[0] == 0   # the control:
    # the first page alone IS a pass, which is what the launchers used to judge.
    assert judged(events(good[:1], "f/1"), events([MARKER], "f/2"), events(good[2:]))[0] == 1
    assert judged(events(good[:-1], "f/1"), events([]))[0] == 2            # a correct beginning, over two pages
    # Pages are read in their numbers' order, and a gap or another name is refused.
    folder = Path(pages_of(tmp_path, *[events([line], "f/x") for line in (good * 11)[:11]]))
    assert launch.messages(str(folder)) == (good * 11)[:11]                # page-10 after page-9, not after page-1
    (folder / "page-5.json").unlink()
    with pytest.raises(launch.Refused):
        launch.messages(str(folder))
    with pytest.raises(launch.Refused):
        launch.messages(pages_of(tmp_path))


def test_a_trailing_blank_line_of_the_log_is_a_line_and_is_judged(tmp_path):
    """Finding 7's second half. Exactly ONE newline at a message's end is its own. Any
    more are lines the task printed, and each is held to a pass line like any other."""
    good = PASSING["b6"]
    for message, lines in (("a", ["a"]), ("a\n", ["a"]), ("a\n\n", ["a", ""]), ("a\n\n\n", ["a", "", ""]),
                           ("\n", [""]), ("", [""]), ("a\nb\n", ["a", "b"]), ("a \n", ["a "])):
        path = write(tmp_path, "one.json", json.dumps({"events": [{"message": message}]}))
        assert launch.messages(path) == lines, message
    assert _judge("b6", good)[0] == 0
    assert _judge("b6", [good[0], good[1] + "\n"])[0] == 0
    status, shown = _judge("b6", [good[0], good[1] + "\n\n"])
    assert status == 1 and shown[-1] == "  line 3: extra_line"
    assert _judge("b6", [good[0] + "\n\n", good[1]])[0] == 1


def test_a_page_with_no_token_cannot_be_shown_to_be_the_last(tmp_path):
    """The launcher asks again until nextForwardToken repeats. A page without one, or
    with one that is not a token's shape, is refused: the log is then not judged."""
    assert launch.token(write(tmp_path, "p.json", events(["a"]))) == END
    for page in (events(["a"], None), events(["a"], "a token with spaces"), events(["a"], ""), "{}", "null",
                 json.dumps({"nextForwardToken": END}), json.dumps({"events": None, "nextForwardToken": END})):
        with pytest.raises(launch.Refused):
            launch.token(write(tmp_path, "p.json", page))
        assert launch.main(["token", write(tmp_path, "p.json", page)]) == 3


LONGEST = {"b0": [], "b1": ["20261130T140000Z-b1"], "b2": ["20261130T140000Z-b1", "pipeline", KEY],
           "b3": ["20261130T140000Z-b3", "1796047200"], "b4": ["pipeline"], "b5": ["pipeline"],
           "b6": ["pipeline"], "c3": ["pipeline", "2026-11-30T13:59:30Z"],
           "r": [f"discharge-eval-setup-r-{ACCOUNT}-eu-west-1"],
           "c1": ["pipeline", "2026-11-30T13:59:30Z"], "c4": ["pipeline", "2026-12-01T10:00:00Z"]}


@pytest.mark.parametrize("check", sorted(LONGEST))
def test_each_checks_overrides_fit_the_limit_with_room_and_hold_the_files_own_text(check):
    """A task's overrides may hold 8,192 characters, JSON formatting included (ECS, RunTask).
    How ECS counts is unchecked, so each check is held to 6,000 of our own compact JSON,
    with its longest arguments. The text is plain ASCII, and a script is sent as it is
    in the file: not shortened, not compressed, so it can be read back from ECS."""
    text = launch.overrides(check, LONGEST[check])
    assert len(text) <= launch.OVERRIDES_BUDGET == 6000 < launch.OVERRIDES_LIMIT == 8192
    assert text.isascii() and len(text) == len(text.encode())
    sent = json.loads(text)
    assert list(sent) == ["containerOverrides"] and len(sent["containerOverrides"]) == 1
    assert list(sent["containerOverrides"][0]) == ["name", "command"] and sent["containerOverrides"][0]["name"] == "ws7"
    ran = sent["containerOverrides"][0]["command"]
    if check in launch.INLINE:
        assert ran == ["python", "-c", (CHECKS / f"{check}.py").read_text(), *LONGEST[check]]
    else:
        assert ran == ["python", "evals/ws7_entry.py", "check", "--target", "pipeline", "--scheduled-time",
                       LONGEST[check][1]]


def test_overrides_over_the_limit_or_not_ascii_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "HERE", tmp_path)
    (tmp_path / "b0.py").write_text("x = 1\n" + "#" * 8200)
    with pytest.raises(launch.Refused, match="over_the_limit"):
        launch.overrides("b0", [])
    (tmp_path / "b0.py").write_text("x = 1\n" + "#" * 8100)
    assert len(launch.overrides("b0", [])) <= 8192                       # the partner
    (tmp_path / "b0.py").write_text("x = 'é'\n")
    with pytest.raises(launch.Refused, match="not_ascii"):
        launch.overrides("b0", [])
    for check, args in (("c1", ["v1", "now"]), ("c1", ["main", "2026-11-30T13:59:30Z"]), ("c1", ["v1"]),
                        ("c2", ["v1", "2026-11-30T13:59:30Z"]), ("scheduled", [])):
        with pytest.raises(launch.Refused):
            launch.overrides(check, args)


def stack_reply(**change) -> dict:
    parameters = {"ImageDigest": IMAGE, "Target": TARGET, "ScheduleState": "DISABLED", "AlertEmail": "x"}
    outputs = {"TaskDefinitionArn": TD, "SubnetId": SUBNET, "SecurityGroupId": GROUP, "BucketName": BUCKET,
               "KeyArn": KEY, "AlertsTopicArn": TOPIC}
    for name, value in change.items():
        (parameters if name in parameters else outputs)[name] = value
    return {"Stacks": [{
        "Parameters": [{"ParameterKey": k, "ParameterValue": v} for k, v in parameters.items() if v is not None],
        "Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in outputs.items() if v is not None]}]}


def test_the_stacks_values_are_read_by_name_and_held_to_their_shapes(tmp_path):
    """Correction 12. The task definition is the REVISION the stack pins, by its ARN: a
    family name, or an ARN with no revision, is refused. So is anything else that is
    not the shape it should be, or is missing, or is there twice."""
    path = write(tmp_path, "stack.json", stack_reply())
    for name, value in (("ImageDigest", IMAGE), ("Target", TARGET), ("TaskDefinitionArn", TD),
                        ("SubnetId", SUBNET), ("SecurityGroupId", GROUP), ("BucketName", BUCKET),
                        ("KeyArn", KEY), ("AlertsTopicArn", TOPIC), ("ScheduleState", "DISABLED")):
        assert launch.stack(path, name) == value
    for name, bad in (("TaskDefinitionArn", "discharge-eval-ws7"),
                      ("TaskDefinitionArn", TD.rsplit(":", 1)[0]),
                      ("TaskDefinitionArn", TD.replace("discharge-eval-ws7", "discharge-audit-x")),
                      ("TaskDefinitionArn", None), ("ImageDigest", ""), ("ImageDigest", "latest"),
                      ("Target", "main"), ("SubnetId", "subnet-1 subnet-2"), ("BucketName", "discharge-audit-x"),
                      ("AlertsTopicArn", TOPIC + "-other")):
        with pytest.raises(launch.Refused):
            launch.stack(write(tmp_path, "bad.json", stack_reply(**{name: bad})), name)
    twice = stack_reply()
    twice["Stacks"][0]["Outputs"].append({"OutputKey": "SubnetId", "OutputValue": SUBNET})
    for reply in (twice, {"Stacks": []}, {"Stacks": [stack_reply()["Stacks"][0]] * 2}, None, "not json"):
        with pytest.raises(launch.Refused):
            launch.stack(write(tmp_path, "bad.json", reply), "SubnetId")


def stopped_reply(*tasks) -> dict:
    return {"tasks": [dict({"taskArn": TASK, "lastStatus": "STOPPED", "stopCode": "EssentialContainerExited",
                            "containers": [dict({"exitCode": 0, "imageDigest": IMAGE}, **t.pop("container", {}))]},
                           **t) for t in tasks]}


@pytest.mark.parametrize("change, label", [
    ({}, None),
    ({"lastStatus": "RUNNING"}, "not_stopped"),
    ({"stopCode": "TaskFailedToStart"}, "stop_code_is_not_EssentialContainerExited"),
    ({"container": {"exitCode": 1}}, "exit_code_is_not_0"),
    ({"container": {"exitCode": None}}, "exit_code_is_not_0"),
    ({"container": {"exitCode": False}}, "exit_code_is_not_0"),
    ({"container": {"imageDigest": "sha256:" + "cd" * 32}}, "image_digest_is_not_the_stacks"),
    ({"container": {"imageDigest": None}}, "image_digest_is_not_the_stacks"),
    ({"containers": []}, "containers_unreadable")])
def test_a_task_counts_only_if_it_stopped_cleanly_on_the_stacks_digest(tmp_path, change, label):
    wrong = launch.stopped(write(tmp_path, "t.json", stopped_reply(dict(change))), IMAGE, "1")
    assert wrong == ([label] if label else [])
    assert launch.stopped(write(tmp_path, "t.json", stopped_reply({}, {})), IMAGE, "1") == ["tasks_unreadable"]
    assert launch.stopped(write(tmp_path, "t.json", stopped_reply({}, {})), IMAGE, "2") == []


def test_run_task_must_have_started_exactly_the_tasks_asked_for(tmp_path):
    good = {"tasks": [{"taskArn": TASK}], "failures": []}
    assert launch.tasks(write(tmp_path, "r.json", good), "1") == [TASK]
    assert launch.tasks(write(tmp_path, "r.json", {"tasks": [{"taskArn": TASK}, {"taskArn": TASK_2}]}), "2") \
        == [TASK, TASK_2]
    for reply, count in ((good, "2"), ({"tasks": [], "failures": [{"reason": "x"}]}, "1"),
                         ({"tasks": [{"taskArn": "not an arn"}]}, "1"), ({"tasks": [{}]}, "1"), ({}, "1"),
                         ({"tasks": [{"taskArn": TASK}], "failures": [{"reason": "x"}]}, "1")):
        with pytest.raises(launch.Refused):
            launch.tasks(write(tmp_path, "r.json", reply), count)


SINCE = "2026-11-30T14:00:00Z"


def history(*items) -> dict:
    return {"AlarmHistoryItems": [{"Timestamp": at, "HistoryItemType": kind, "HistorySummary": summary}
                                  for at, kind, summary in items]}


WENT = ("2026-11-30T14:02:10.123000+00:00", "StateUpdate", "Alarm updated from OK to ALARM")
ACTED = ("2026-11-30T14:02:10.456000+00:00", "Action", "Successfully executed action " + TOPIC)


@pytest.mark.parametrize("items, missing", [
    ([WENT, ACTED], []),
    ([WENT], ["no_action_carried_out"]),
    ([ACTED], ["no_change_to_ALARM", "no_action_carried_out"]),      # an action that follows no change
    ([], ["no_change_to_ALARM", "no_action_carried_out"]),
    # Before the task: A3's forced state on 28 Nov does not count for B5.
    ([("2026-11-28T08:28:59+00:00",) + WENT[1:], ("2026-11-28T08:28:59+00:00",) + ACTED[1:]],
     ["no_change_to_ALARM", "no_action_carried_out"]),
    ([WENT, (ACTED[0], "Action", "Failed to execute action " + TOPIC)], ["no_action_carried_out"]),
    ([WENT, (ACTED[0], "Action", "Successfully executed action " + TOPIC + "-other")], ["no_action_carried_out"]),
    ([(WENT[0], "StateUpdate", "Alarm updated from ALARM to OK"), ACTED],
     ["no_change_to_ALARM", "no_action_carried_out"]),
    # Round 1, finding 10. AN ACTION COUNTS ONLY AFTER THE CHANGE TO ALARM IT FOLLOWS. An earlier
    # attempt's action, inside the window but before this attempt's change, is not this one's.
    ([("2026-11-30T14:00:30+00:00",) + ACTED[1:], WENT], ["no_action_carried_out"]),
    ([("2026-11-30T14:02:10.122000+00:00",) + ACTED[1:], WENT], ["no_action_carried_out"]),
    ([WENT, (WENT[0],) + ACTED[1:]], []),                             # the same instant follows it
    # As AWS lists them, newest first, with an earlier attempt's pair before the window.
    ([ACTED, WENT, ("2026-11-30T13:40:00+00:00",) + ACTED[1:], ("2026-11-30T13:39:59+00:00",) + WENT[1:]], []),
    # The earlier attempt's change is before the window and its action inside it: neither counts.
    ([("2026-11-30T14:00:01+00:00",) + ACTED[1:], ("2026-11-30T13:59:59+00:00",) + WENT[1:]],
     ["no_change_to_ALARM", "no_action_carried_out"])])
def test_an_alarm_saw_its_datapoint_only_if_it_went_to_alarm_and_acted_since_the_task(tmp_path, items, missing):
    assert launch.alarm(write(tmp_path, "h.json", history(*items)), TOPIC, SINCE) == missing
    for reply in ({}, {"AlarmHistoryItems": None}, {"AlarmHistoryItems": [{}]},
                  {"AlarmHistoryItems": [{"Timestamp": "yesterday"}]}):
        with pytest.raises(launch.Refused):
            launch.alarm(write(tmp_path, "h.json", reply), TOPIC, SINCE)


B5_ALARMS = sorted(n for n in scripts.ALARM_NAMES if "Breach" in n or n.endswith(("-NoBaseline", "-SpendGuardTrips")))


def alarms_reply(state: str = "OK", **change) -> dict:
    return {"MetricAlarms": [{"AlarmName": name, "StateValue": change.get(name, state)} for name in B5_ALARMS],
            "CompositeAlarms": []}


def test_b5_is_started_only_when_each_of_its_23_alarms_is_listed_and_in_ok(tmp_path):
    """Finding 10, Cowork's addition. An alarm still in ALARM from an earlier attempt makes
    no change for this attempt to see. So before the task: exactly the 23 names, each
    in OK. One in ALARM or with no data is "not quiet"; a list that is not those 23,
    or that says there is more, cannot be judged and is refused."""
    assert len(B5_ALARMS) == 23
    assert launch.quiet(write(tmp_path, "a.json", alarms_reply()), B5_ALARMS) is True
    for state in ("ALARM", "INSUFFICIENT_DATA", None, "ok"):
        reply = alarms_reply(**{B5_ALARMS[7]: state})
        assert launch.quiet(write(tmp_path, "a.json", reply), B5_ALARMS) is False
        assert launch.main(["quiet", write(tmp_path, "a.json", reply), *B5_ALARMS]) == 1
    assert launch.main(["quiet", write(tmp_path, "a.json", alarms_reply()), *B5_ALARMS]) == 0
    short = alarms_reply()
    short["MetricAlarms"].pop()
    more = dict(alarms_reply(), NextToken="x")
    twice = alarms_reply()
    twice["MetricAlarms"].append(twice["MetricAlarms"][0])
    for reply in (short, more, twice, {}, {"MetricAlarms": None}, None,
                  dict(alarms_reply(), CompositeAlarms=[{"AlarmName": "x"}])):
        with pytest.raises(launch.Refused):
            launch.quiet(write(tmp_path, "a.json", reply), B5_ALARMS)
    with pytest.raises(launch.Refused):
        launch.quiet(write(tmp_path, "a.json", alarms_reply()), B5_ALARMS[:-1])
    with pytest.raises(launch.Refused):
        launch.quiet(write(tmp_path, "a.json", {"MetricAlarms": []}), [])


def test_b5s_window_starts_at_the_tasks_own_start_as_ecs_reports_it(tmp_path):
    """Finding 10. The lower bound of B5's evidence is the task's `startedAt`, by ECS's
    clock, with its fraction dropped (earlier, never later, than the start). It is
    read whichever way the CLI writes a time; a task with no start time is refused."""
    for given, text in (("2026-11-30T14:03:02.250000+00:00", "2026-11-30T14:03:02Z"),
                        ("2026-11-30T15:03:02.999999+01:00", "2026-11-30T14:03:02Z"),
                        ("2026-11-30T14:03:02Z", "2026-11-30T14:03:02Z"), (1796047382.75, "2026-11-30T14:03:02Z")):
        reply = {"tasks": [{"taskArn": TASK, "startedAt": given}]}
        assert launch.started(write(tmp_path, "t.json", reply)) == text
    for reply in ({"tasks": [{"taskArn": TASK}]}, {"tasks": [{"startedAt": "soon"}]}, {"tasks": []},
                  {"tasks": [{"startedAt": SINCE}, {"startedAt": SINCE}]}, {"tasks": [{"startedAt": None}]}, {}):
        with pytest.raises(launch.Refused):
            launch.started(write(tmp_path, "t.json", reply))


# ------------------------------------------------------------------------ C2

CHECK_COMMAND = ["python", "evals/ws7_entry.py", "check", "--target", TARGET, "--scheduled-time",
                 "<aws.scheduler.scheduled-time>"]


def live_check(command=None, **change) -> dict:
    """The live check schedule as `get-schedule` gives it (invented values)."""
    target = {"Arn": f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/discharge-eval",
              "RoleArn": f"arn:aws:iam::{ACCOUNT}:role/discharge-eval-scheduler-role",
              "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 3600},
              "EcsParameters": {"TaskDefinitionArn": TD, "LaunchType": "FARGATE", "PlatformVersion": "LATEST",
                                "TaskCount": 1, "NetworkConfiguration": {"awsvpcConfiguration": {
                                    "AssignPublicIp": "ENABLED", "Subnets": [SUBNET], "SecurityGroups": [GROUP]}}},
              "Input": json.dumps({"containerOverrides": [{"name": "ws7", "command": command or CHECK_COMMAND}]},
                                  separators=(",", ":"))}
    return dict({"Arn": f"arn:aws:scheduler:{REGION}:{ACCOUNT}:schedule/discharge-eval/discharge-eval-ws7-check",
                 "Name": "discharge-eval-ws7-check", "GroupName": "discharge-eval", "State": "DISABLED",
                 "Description": "WS7 Thursday check (ADR-011 D9). No Bedrock call.",
                 "ScheduleExpression": "cron(0 10 ? * THU *)", "ScheduleExpressionTimezone": "Europe/London",
                 "FlexibleTimeWindow": {"Mode": "OFF"}, "ActionAfterCompletion": "NONE",
                 "CreationDate": "2026-11-28T08:09:00+00:00", "LastModificationDate": "2026-11-28T08:09:00+00:00",
                 "Target": target}, **change)


C2_NAME = "discharge-eval-ws7-setup-c2-20261130T140000Z-0123456789abcdef"


def c2_made(tmp_path, live, name=C2_NAME, minutes="3", target=TARGET, definition=TD, now=None):
    return launch.c2_schedule(write(tmp_path, "live.json", live), name, minutes, target, definition, now=now)


def test_c2s_one_off_schedule_is_the_live_check_schedules_own_target_and_five_fields_of_its_own(tmp_path):
    """Correction 13 and the pins of hold (g), as Codex's round 1 (finding 4) left them. The
    one-off schedule is built from EVERY FIELD get-schedule returned: its Target is
    the live check schedule's, byte for byte (the role, the pinned revision, the
    network, the input), and so are its group, its description and its window. Only
    the name, the at() expression, the time zone, ActionAfterCompletion and State are
    its own, and the three read-only fields are left out. It fires at the first whole
    minute MORE than three minutes ahead, in a zone that is not at UTC in winter, and
    deletes itself."""
    live = live_check()
    now = datetime(2026, 11, 30, 14, 0, 40, tzinfo=timezone.utc)
    made, instant = c2_made(tmp_path, live, now=now)
    assert made["Target"] == live["Target"] and json.dumps(made["Target"]) == json.dumps(live["Target"])
    assert {k: v for k, v in made.items() if k != "Target"} == {
        "Name": C2_NAME, "GroupName": "discharge-eval", "ScheduleExpression": "at(2026-11-30T15:04:00)",
        "Description": live["Description"],
        "ScheduleExpressionTimezone": "Europe/Paris", "FlexibleTimeWindow": {"Mode": "OFF"},
        "ActionAfterCompletion": "DELETE", "State": "ENABLED"}
    assert instant == "2026-11-30T14:04:00Z"                          # 15:04 in Paris is 14:04 UTC
    assert made["Name"] not in ("discharge-eval-ws7-run", "discharge-eval-ws7-check")
    # Every field of the reply, less the three read-only ones; and nothing the reply did not hold.
    assert set(made) == set(live) - {"Arn", "CreationDate", "LastModificationDate"}
    assert launch.C2_READ_ONLY == ("Arn", "CreationDate", "LastModificationDate")
    own = {k for k in made if made[k] != live[k]}
    assert own == set(launch.C2_OWN) == {"Name", "ScheduleExpression", "ScheduleExpressionTimezone",
                                         "ActionAfterCompletion", "State"}
    # A field the stack's schedule could carry is copied, not dropped: a key, or no description.
    keyed = live_check(KmsKeyArn=KEY)
    assert c2_made(tmp_path, keyed, now=now)[0]["KmsKeyArn"] == KEY
    bare = live_check()
    del bare["Description"]
    assert "Description" not in c2_made(tmp_path, bare, now=now)[0]


@pytest.mark.parametrize("now, instant", [
    ("14:00:00", "14:04:00"), ("14:00:01", "14:04:00"), ("14:00:40", "14:04:00"), ("14:00:59", "14:04:00"),
    ("23:58:30", "00:02:00")])
def test_c2s_instant_is_never_less_than_its_minutes_ahead_of_the_moment_it_is_made(tmp_path, now, instant):
    """Finding 3 (Cowork's note at the push). Rounded DOWN to the minute and then three
    minutes on, the instant could be two minutes and a second ahead, and less after any
    wait. It is the first whole minute MORE than three minutes ahead: three to four."""
    at = datetime.strptime("2026-11-30T" + now, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    got = launch.parsed(c2_made(tmp_path, live_check(), now=at)[1])
    assert got.strftime("%H:%M:%S") == instant and got.second == 0
    assert timedelta(minutes=3) < got - at <= timedelta(minutes=4)
    text = got.strftime("%Y-%m-%dT%H:%M:%SZ")
    # "At least two minutes ahead", just before the create: true now, and not after a wait.
    assert launch.ahead(text, "120", now=at) is True
    assert launch.ahead(text, "120", now=got - timedelta(seconds=120)) is True
    assert launch.ahead(text, "120", now=got - timedelta(seconds=119, microseconds=999999)) is False
    assert launch.ahead(text, "120", now=got + timedelta(seconds=1)) is False       # already past
    for bad in ("2026-11-30T14:04:00", "soon", ""):
        with pytest.raises(launch.Refused):
            launch.ahead(bad, "120", now=at)


def ecs(**change) -> dict:
    live = live_check()
    live["Target"]["EcsParameters"].update(change)
    for name, value in change.items():
        if value is None:
            del live["Target"]["EcsParameters"][name]
    return live


def with_input(given) -> dict:
    live = live_check()
    live["Target"]["Input"] = given if isinstance(given, str) else json.dumps(given, separators=(",", ":"))
    return live


TD_2 = TD.rsplit(":", 1)[0] + ":2"
OVERRIDE = {"name": "ws7", "command": CHECK_COMMAND}
NOT_THE_STACKS = {
    # THE INPUT MUST RUN `check`, AND NEVER `scheduled`: a schedule that fires must not start a run.
    "runs scheduled": live_check(["python", "evals/ws7_entry.py", "scheduled", "--target", TARGET,
                                  "--scheduled-time", "<aws.scheduler.scheduled-time>"]),
    "scheduled inside": live_check(CHECK_COMMAND[:3] + ["scheduled"] + CHECK_COMMAND[3:]),
    "an inline script": live_check(["python", "-c", "import os"]),
    "a fixed time": live_check(CHECK_COMMAND[:-1] + ["2026-12-03T10:00:00Z"]),
    # Round 1, finding 4: THE WHOLE COMMAND, not its two ends. Each of these has the right ends.
    "another target": live_check(CHECK_COMMAND[:4] + ["pipeline"] + CHECK_COMMAND[5:]),
    "an argument more": live_check(CHECK_COMMAND[:5] + ["--force"] + CHECK_COMMAND[5:]),
    "a word between": live_check(CHECK_COMMAND[:3] + ["--target", TARGET, "--scheduled-time", "x"]
                                 + CHECK_COMMAND[3:]),
    "a command that is not a list": with_input({"containerOverrides": [{"name": "ws7", "command": "check"}]}),
    # One container override, named ws7, and nothing else in it or beside it.
    "two overrides": with_input({"containerOverrides": [OVERRIDE, OVERRIDE]}),
    "no override": with_input({"containerOverrides": []}),
    "another container": with_input({"containerOverrides": [dict(OVERRIDE, name="other")]}),
    "an environment too": with_input({"containerOverrides": [dict(OVERRIDE, environment=[
        {"name": "WS7_BUCKET", "value": "x"}])]}),
    "a task role too": with_input({"containerOverrides": [OVERRIDE], "taskRoleArn": "x"}),
    "an input that is not json": with_input("check"),
    # The task definition the stack pins, by its ARN; one task.
    "another revision": ecs(TaskDefinitionArn=TD_2),
    "the family name": ecs(TaskDefinitionArn="discharge-eval-ws7"),
    "no task definition": ecs(TaskDefinitionArn=None),
    "two tasks": ecs(TaskCount=2), "no tasks": ecs(TaskCount=0), "a count that is text": ecs(TaskCount="1"),
    "a count that is true": ecs(TaskCount=True),
    # Its window OFF, and no start or end date: both are copied, so both are held.
    "a flexible window": live_check(FlexibleTimeWindow={"Mode": "FLEXIBLE", "MaximumWindowInMinutes": 15}),
    "no window": live_check(FlexibleTimeWindow=None),
    "a start date": live_check(StartDate="2026-12-01T00:00:00+00:00"),
    "an end date": live_check(EndDate="2026-12-01T00:00:00+00:00"),
    "an end date of nothing": live_check(EndDate=None),
    "a field this does not know": live_check(SomethingNew="x"),
    # And it is the live check schedule, whole.
    "the run schedule": live_check(Name="discharge-eval-ws7-run"), "another group": live_check(GroupName="default"),
    "a target with no input": live_check(Target={"Arn": "x"}), "no target": live_check(Target=None),
    "empty": {}, "nothing": None}


@pytest.mark.parametrize("case", list(NOT_THE_STACKS))
def test_c2_makes_nothing_unless_the_live_target_is_the_stacks_own_check_target(tmp_path, case):
    """Correction 13, as Codex's round 1 (finding 4) found it. The class: a copied target
    enabled without being checked against what the stack pins. Before anything is
    built the live schedule must be the stack's own: ONE container override, named
    ws7, whose command is EXACTLY the check's for the stack's Target with the
    schedule's own time; the task-definition revision the stack pins, by its ARN; a
    task count of 1; a window that is OFF; no start or end date; no unknown field.
    Each broken in turn: refused, by both subcommands, and no file is written."""
    live = NOT_THE_STACKS[case]
    with pytest.raises(launch.Refused) as refused:
        launch.c2_live(write(tmp_path, "live.json", live), TARGET, TD)
    # Each rule refuses by its OWN label: a date is not let past by the unknown-field rule, nor
    # the other way about (a mutation that switched the date rule off was first caught only so).
    label = {"a start date": "live_check_schedule_has_a_start_or_an_end_date",
             "an end date": "live_check_schedule_has_a_start_or_an_end_date",
             "an end date of nothing": "live_check_schedule_has_a_start_or_an_end_date",
             "a field this does not know": "live_check_schedule_has_a_field_this_does_not_know",
             "a flexible window": "live_check_schedule_window_is_not_OFF",
             "no window": "live_check_schedule_window_is_not_OFF",
             "another revision": "live_check_schedule_is_not_on_the_pinned_revision",
             "two tasks": "live_check_schedule_task_count_is_not_1",
             "another target": "live_check_schedule_does_not_run_check",
             "an environment too": "live_check_schedule_does_not_run_check"}.get(case)
    assert label is None or str(refused.value) == label, (case, str(refused.value))
    with pytest.raises(launch.Refused):
        c2_made(tmp_path, live)
    out = tmp_path / "once.json"
    path = write(tmp_path, "live.json", live)
    assert launch.main(["c2-live", path, TARGET, TD]) == 3
    assert launch.main(["c2-schedule", path, str(out), C2_NAME, "3", TARGET, TD]) == 3
    assert not out.exists()                                           # nothing to hand to create-schedule


def test_c2_takes_the_live_target_only_for_the_stacks_own_target_and_revision(tmp_path):
    """The partners. The same live schedule passes for the stack's Target and pinned
    revision, and is refused for the other target or another revision; a task count
    that is not given is 1."""
    path = write(tmp_path, "live.json", live_check())
    assert launch.c2_live(path, TARGET, TD)["Name"] == "discharge-eval-ws7-check"
    assert launch.main(["c2-live", path, TARGET, TD]) == 0
    for target, definition in (("pipeline", TD), (TARGET, TD_2), ("main", TD), (TARGET, "discharge-eval-ws7")):
        with pytest.raises(launch.Refused):
            launch.c2_live(path, target, definition)
    pipeline = live_check(CHECK_COMMAND[:4] + ["pipeline"] + CHECK_COMMAND[5:])
    assert launch.c2_live(write(tmp_path, "p.json", pipeline), "pipeline", TD)
    assert launch.c2_live(write(tmp_path, "n.json", ecs(TaskCount=None)), TARGET, TD)
    assert launch.c2_live(write(tmp_path, "r.json", ecs(TaskDefinitionArn=TD_2)), TARGET, TD_2)


def test_c2s_name_and_delay_are_its_own_and_nothing_else(tmp_path):
    for name, minutes in (("discharge-eval-ws7-run", "3"), ("discharge-eval-ws7-check", "3"),
                          ("discharge-eval-ws7-setup-c2-", "3"), (C2_NAME + "x", "3"), (C2_NAME, "0"),
                          (C2_NAME, "60"), ("other-" + C2_NAME, "3"),
                          # A name with the second only, as it was at e3dba62: not unique to an invocation.
                          (C2_NAME[:-17], "3"), (C2_NAME[:-1], "3"), (C2_NAME[:-1] + "G", "3"),
                          (C2_NAME + "0000", "3")):
        with pytest.raises(launch.Refused):
            c2_made(tmp_path, live_check(), name, minutes)
    assert c2_made(tmp_path, live_check())[0]["State"] == "ENABLED"
    assert len(C2_NAME) == 61 <= 64                                    # Scheduler's limit for a name
    made = {launch.nonce() for _ in range(200)}
    assert len(made) == 200 and all(re.fullmatch(r"[0-9a-f]{16}", one) for one in made)


INSTANT = "2026-11-30T14:03:00Z"


def started(literal: str, created: str = "2026-11-30T14:03:02.250000+00:00", arn: str = TASK, **change) -> dict:
    command = CHECK_COMMAND[:-1] + [literal]
    return dict({"taskArn": arn, "createdAt": created,
                 "overrides": {"containerOverrides": [{"name": "ws7", "command": command}]}}, **change)


def c2_found(tmp_path, tasks, instant=INSTANT, **more):
    reply = dict({"tasks": tasks}, **more)
    return launch.c2_task(write(tmp_path, "t.json", reply), instant, str(len(tasks) if tasks is not None else 0))


@pytest.mark.parametrize("literal, wrong", [
    # THE SAME INSTANT, HOWEVER IT IS WRITTEN (the author's ruling 4): Z or an offset both pass.
    ("2026-11-30T14:03:00Z", []),
    ("2026-11-30T15:03:00+01:00", []),
    ("2026-11-30T14:03:00+00:00", []),
    # The task's start time, to the second, and not the schedule's instant.
    ("2026-11-30T14:03:02Z", ["scheduled_time_is_not_the_schedules_instant", "scheduled_time_is_the_tasks_start"]),
    ("2026-11-30T15:03:00Z", ["scheduled_time_is_not_the_schedules_instant"]),     # local time called UTC
    ("2026-11-30T15:03:00", ["scheduled_time_has_no_zone_or_is_not_a_time"]),      # the job would refuse this
    ("<aws.scheduler.scheduled-time>", ["scheduled_time_has_no_zone_or_is_not_a_time"]),   # not substituted
    ("2026-11-30T14:03:00.000Z", ["scheduled_time_has_no_zone_or_is_not_a_time"]),
    ("2026-13-45T14:03:00Z", ["scheduled_time_has_no_zone_or_is_not_a_time"])])
def test_c2_compares_the_time_the_job_was_given_with_the_schedules_instant_as_instants(tmp_path, literal, wrong):
    """The proof C2 exists for. `check` never prints its scheduled time, so it is read
    from the started task's own command. It must be the schedule's instant to the
    second, and it passes whether it carries Z or +01:00. The literal is returned to be
    recorded. The job's own parser agrees about what is a time."""
    arn, got, found = c2_found(tmp_path, [started(literal)])
    assert arn == TASK and found == wrong
    if not wrong:
        assert got == literal and wl.parse_scheduled_time(literal) == wl.parse_scheduled_time(INSTANT)
    if wrong == ["scheduled_time_has_no_zone_or_is_not_a_time"]:
        with pytest.raises(store.Stop):
            wl.parse_scheduled_time(literal)


@pytest.mark.parametrize("created", ["2026-11-30T14:03:00+00:00", "2026-11-30T14:03:00.425000+00:00",
                                     "2026-11-30T14:03:00.999999+00:00", "2026-11-30T14:03:59+00:00"])
def test_c2_passes_a_task_given_the_instant_however_soon_after_it_the_task_was_made(tmp_path, created):
    """Round 1, finding 8. A task created 425 ms after the instant, carrying exactly the
    schedule's time, failed: its creation time, with the fraction dropped, is the
    instant too, and that was read as "the task's start". WHEN THE TIME GIVEN IS THE
    INSTANT IT IS A PASS; "the task's start" is said only of a time that is not."""
    assert c2_found(tmp_path, [started(INSTANT, created)]) == (TASK, INSTANT, [])
    # The partner: the same task given its own creation second instead is still caught.
    late = "2026-11-30T14:03:07.425000+00:00"
    assert c2_found(tmp_path, [started("2026-11-30T14:03:07Z", late)])[2] == [
        "scheduled_time_is_not_the_schedules_instant", "scheduled_time_is_the_tasks_start"]


def test_c2_takes_exactly_one_task_made_by_the_schedule_and_no_other(tmp_path):
    ours = started("2026-11-30T14:03:00Z")
    earlier = started("2026-11-30T13:00:00Z", "2026-11-30T13:00:03+00:00", TASK_2)      # an older check task
    other = dict(started("x", arn=TASK_2), overrides={"containerOverrides": [{"command": ["python", "-c", "x"]}]})
    bare = {"taskArn": TASK_2, "createdAt": "2026-11-30T14:03:05+00:00", "overrides": {"containerOverrides": [{}]}}
    for found in ([ours], [ours, earlier], [earlier, other, ours, bare]):
        assert c2_found(tmp_path, found)[0] == TASK
    for found in ([], [earlier], [other], [ours, started("2026-11-30T14:03:00Z", arn=TASK_2)], None):
        with pytest.raises(launch.Refused):
            c2_found(tmp_path, found)


def test_c2_takes_no_task_made_before_the_instant_and_none_from_a_reply_that_is_not_whole(tmp_path):
    """Round 1, finding 8. A candidate made BEFORE the instant is not the schedule's: there
    is no allowance (it was five seconds). And every task asked about must be in the
    reply, with no failure: a choice is never made from part of a list."""
    for created in ("2026-11-30T14:02:59.999999+00:00", "2026-11-30T14:02:55+00:00", "2026-11-30T14:02:59Z"):
        with pytest.raises(launch.Refused, match="not_exactly_one_task_from_the_schedule"):
            c2_found(tmp_path, [started(INSTANT, created)])
    # ...so a check task started by hand a second before the instant does not make it "two".
    by_hand = started(INSTANT, "2026-11-30T14:02:59+00:00", TASK_2)
    assert c2_found(tmp_path, [by_hand, started(INSTANT)])[0] == TASK
    whole = write(tmp_path, "t.json", {"tasks": [started(INSTANT)], "failures": []})
    assert launch.c2_task(whole, INSTANT, "1")[0] == TASK
    with pytest.raises(launch.Refused, match="tasks_unreadable"):                  # two asked about, one described
        launch.c2_task(whole, INSTANT, "2")
    missing = {"tasks": [started(INSTANT)], "failures": [{"arn": TASK_2, "reason": "MISSING"}]}
    with pytest.raises(launch.Refused, match="tasks_unreadable"):
        launch.c2_task(write(tmp_path, "t.json", missing), INSTANT, "1")
    assert launch.main(["c2-task", write(tmp_path, "t.json", missing), INSTANT, "1"]) == 3


def lists(*arns, **more) -> dict:
    return dict({"taskArns": list(arns)}, **more)


def test_c2_reads_both_task_lists_whole_or_the_poll_counts_for_nothing(tmp_path):
    """Round 1, finding 8 (the re-check's changed 4, as its class). A list-tasks reply that
    is null, has no list, holds something that is not a task ARN, or says there is
    more, is refused: C2 never chooses from half the list. Both lists together, each
    ARN once."""
    def read(running, stopped):
        return launch.listed(write(tmp_path, "r.json", running), write(tmp_path, "s.json", stopped))
    assert read(lists(TASK), lists()) == [TASK] and read(lists(), lists()) == []
    assert read(lists(TASK), lists(TASK_2, TASK)) == [TASK, TASK_2]
    for bad in (None, {}, {"taskArns": None}, "null", [], lists("not an arn"), lists(TASK, None),
                lists(TASK, nextToken="more"), lists(TASK + " " + TASK_2)):
        for running, stopped in ((bad, lists(TASK)), (lists(TASK), bad)):
            with pytest.raises(launch.Refused):
                read(running, stopped)
            assert launch.main(["listed", write(tmp_path, "r.json", running), write(tmp_path, "s.json", stopped)]) == 3


# ---------------------------------------------------------- whichever python3

def pythons() -> list:
    found = {}
    for path in (sys.executable, "/usr/bin/python3", shutil.which("python3")):
        if path and os.path.exists(path):
            done = subprocess.run([path, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                                  capture_output=True, text=True)
            if done.returncode == 0:
                found[os.path.realpath(path)] = (path, done.stdout.strip())
    return list(found.values())


def test_the_helper_runs_under_every_python3_this_machine_has(tmp_path):
    """The class: code run by whichever `python3` the operator's PATH finds first. The
    launchers call it by name; on the author's Mac that may be the system's 3.9 or a
    newer one, and the tests run on 3.13. So the helper is RUN, as a program, under
    each python3 here (on the Mac that includes /usr/bin/python3, 3.9), on every
    subcommand a launcher uses. It refuses anything older than 3.9."""
    found = pythons()
    assert found and all(tuple(map(int, v.split("."))) >= (3, 9) for _path, v in found), found
    empty = write(tmp_path, "empty.json", {"KeyCount": 0, "IsTruncated": False})
    stack = write(tmp_path, "stack.json", stack_reply())
    log = write(tmp_path, "log.json", events(PASSING["b0"]))
    tasks = write(tmp_path, "tasks.json", stopped_reply({}))
    hist = write(tmp_path, "hist.json", history(WENT, ACTED))
    live = write(tmp_path, "live.json", live_check())
    c2 = write(tmp_path, "c2.json", {"tasks": [started("2026-11-30T15:03:00+01:00")]})
    c2s = write(tmp_path, "c2s.json", {"tasks": [{"startedAt": "2026-11-30T14:03:02.250000+00:00"}]})
    folder = tmp_path / "pages"
    folder.mkdir()
    (folder / "page-1.json").write_text(events(PASSING["b0"][:4], "f/1"))
    (folder / "page-2.json").write_text(events(PASSING["b0"][4:]))
    refused = write(tmp_path, "err.txt", "An error occurred (AccessDenied) when calling the X operation: no")
    quiet = write(tmp_path, "quiet.json", alarms_reply())
    both = write(tmp_path, "both.json", lists(TASK))
    for path, version in found:
        def run(*args):
            return subprocess.run([path, str(CHECKS / "launch.py"), *args], capture_output=True, text=True)
        assert run("empty", empty).returncode == 0, (version, run("empty", empty).stderr)
        assert run("stack", stack, "TaskDefinitionArn").stdout.strip() == TD
        assert WHEN_RE.fullmatch(run("when", "60", "3600", "any-day").stdout.strip()), version
        assert run("later", "2026-11-30T13:59:30Z", "1", "10:00").stdout.strip() == "2026-12-01T10:00:00Z"
        for check in sorted(LONGEST):
            done = run("overrides", check, str(tmp_path / "o.json"), *LONGEST[check])
            assert done.returncode == 0 and int(done.stdout) <= 6000, (version, check, done.stderr)
            assert (tmp_path / "o.json").read_text() == launch.overrides(check, LONGEST[check])
        assert run("stopped", tasks, IMAGE, "1").returncode == 0
        assert run("judge", str(CHECKS / "b0.expect"), log, f"target={TARGET}", f"digest={IMAGE}").returncode == 0
        assert run("alarm", hist, TOPIC, SINCE).returncode == 0
        assert run("c2-live", live, TARGET, TD).returncode == 0
        done = run("c2-schedule", live, str(tmp_path / "once.json"), C2_NAME, "3", TARGET, TD)
        assert done.returncode == 0 and WHEN_RE.fullmatch(done.stdout.strip()), (version, done.stderr)
        assert json.loads((tmp_path / "once.json").read_text())["Target"] == live_check()["Target"]
        done = run("c2-task", c2, INSTANT, "1")
        assert done.returncode == 0 and done.stdout.splitlines() == [
            TASK, "2026-11-30T15:03:00+01:00", "the_schedules_own_instant"], (version, done.stderr)
        # The subcommands round 1's fixes added, each as a program.
        made = run("when", "60", "3600", "any-day").stdout.strip()
        assert run("still", made, "3600", "60").returncode in (0, 3)             # 3 on a Wednesday
        assert run("still", "2020-01-06T10:00:00Z", "3600", "60").returncode == 3
        assert run("ahead", "2999-01-01T00:00:00Z", "120").returncode == 0
        assert run("ahead", "2020-01-01T00:00:00Z", "120").returncode == 1
        assert run("started", c2s).stdout.strip() == "2026-11-30T14:03:02Z"
        assert run("token", log).stdout.strip() == END and run("token", empty).returncode == 3
        assert run("judge", str(CHECKS / "b0.expect"), str(folder), f"target={TARGET}", f"digest={IMAGE}"
                   ).returncode == 0
        assert run("code", refused).stdout.strip() == "AccessDenied"
        assert run("quiet", quiet, *B5_ALARMS).returncode == 0 and run("quiet", quiet, "x").returncode == 3
        assert run("listed", both, both).stdout.strip() == TASK
        assert run("nonsense").returncode == 3 and run().returncode == 3
    source = (CHECKS / "launch.py").read_text()
    assert "if sys.version_info < (3, 9):" in source and "match " not in source
    # On the author's Mac the system's own python3 is 3.9: it is one of those run above.
    if sys.platform == "darwin" and os.path.exists("/usr/bin/python3"):
        assert "/usr/bin/python3" in [path for path, _v in found]


WHEN_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


# ================================================================ the launchers ==

@pytest.fixture
def bench(tmp_path):
    """The bench of tests/test_eval_scripts.py (stubs first on PATH, an environment built
    from nothing), with the checks folder copied beside the scripts and a `sleep` that
    does not wait."""
    assert scripts.REAL_GIT
    made = Bench(tmp_path)
    shutil.copytree(CHECKS, made.repo / "infra" / "eval" / "checks")
    nap = made.bin / "sleep"
    nap.write_text("#!/bin/sh\nexit 0\n")
    nap.chmod(0o755)
    # EVERY run of the C2 launcher on this bench goes through the one check of the script
    # against its own record (Codex re-check 4, findings 2 and 3), run_c2's and any other.
    #
    # AND EVERY ONE STARTS WELL INSIDE A MINUTE (the CSO's follow-on ruling of 6 Dec 2026). The
    # check fails a run it cannot bracket: one in which a minute begins between the two
    # stand-in calls on either side of the script's reading of its clock. So no run of the
    # launcher begins within C2_MARGIN seconds of a minute's end; a run already well inside a
    # minute does not wait. run_c2 has waited already, BEFORE it made its plan, and says so
    # (`planned_inside`): the wait here must never fall between a plan and its run, or the
    # plan would be a minute old when the script read its clock.
    plain = made.run
    made.planned_inside = False
    made.refusing = {}

    def run(script, argv, rules, **more):
        if script == "setup-check-c2.sh":
            if not made.planned_inside:
                well_inside_a_minute()
            made.planned_inside = False
            c2_refusals(made).unlink(missing_ok=True)     # what refusing() refused, in THIS run only
        made.last = plain(script, argv, rules, **more)
        if script == "setup-check-c2.sh":
            c2_keeps_to_its_own_record(made, made.last)
        return made.last

    made.run = run
    return made


C2_NOTHING_MADE = "Nothing was made."
C2_GUARD = "no longer at least two minutes ahead"


def c2_says(done, words: str) -> bool:
    """Whether the run printed `words`: stdout and stderr each read on its own, with every run of
    spaces, tabs or newlines as one space (the CSO's ruling 1 on Codex re-check 7)."""
    return any(words in " ".join(stream.split()) for stream in (done.stdout, done.stderr))


def c2_refusals(bench) -> Path:
    return bench.tmp / "refused.txt"


def c2_refused(bench) -> list:
    """The subcommands of launch.py that refusing() refused in this run, one line each."""
    return c2_refusals(bench).read_text().split() if c2_refusals(bench).exists() else []


# The two kinds of line in which the C2 launcher states its instant. Each is read as 3ef9369's
# helper read "the schedule's instant is": every line that HOLDS the prefix (the announcing line
# follows the prompt, which ends with no newline, so it does not start its line), and the value
# is the last whitespace-separated field, whatever whitespace comes before it (the CSO's ruling 2
# on Codex re-check 5). The clean-up's report, which holds the second prefix and states no
# instant, is not a line of either kind.
C2_INSTANT_IS = "check c2: the schedule's instant is"
C2_ONE_OFF = "check c2: the one-off schedule"
C2_GONE = "check c2: the one-off schedule is gone (it deleted itself)"


def c2_stated(stdout: str) -> tuple:
    """([(name, instant)] of the announcing lines, [instant] of "the schedule's instant is")."""
    said, also = [], []
    for line in stdout.splitlines():
        if C2_INSTANT_IS in line:
            also.append(line.split()[-1])
        if C2_ONE_OFF in line and line[line.index(C2_ONE_OFF):] != C2_GONE:
            rest = line[line.index(C2_ONE_OFF) + len(C2_ONE_OFF):].split()
            said.append((rest[0] if rest else "", line.split()[-1]))
    return said, also
C2_NAMED = re.compile(r"discharge-eval-ws7-setup-c2-([0-9]{8}T[0-9]{6}Z)-[0-9a-f]{16}")


def c2_keeps_to_its_own_record(bench, done) -> None:
    """THE SCRIPT AGAINST ITS OWN RECORD (the CSO's ruling 2 on Codex re-check 4). A test's
    plan is the test's own guess at the instant, and a guess can be wrong the same way the
    script is: a pause across a minute made a script that asked for two minutes agree with
    a plan made a minute earlier. So a run is held to what the SCRIPT printed, asked
    Scheduler for, and when, and to nothing the test made. A run that never printed
    "..., once, at <instant>" made no instant and no schedule: there is nothing to check.

    1. THE INSTANT FOLLOWS THE SCRIPT'S OWN RULE (finding 2): the first whole minute MORE
       than three minutes after the script read its clock, so that minute plus four,
       exactly. The minute it read its clock in is bracketed by the bench's own record of
       the two stand-in calls on either side of it: the last one before the instant is
       made (the read of the live schedule) and the first one after (the claims listing).
       If the two are not in one minute the run CANNOT BE CHECKED and fails: a false
       failure, never a false pass. The time stamp in the schedule's name, which the
       script takes just before it reads the clock, is held to the same bracket, wherever
       the bench's `date` is the machine's (one older test fixes `date` to a single second
       on purpose, so the stamp cannot be the bound itself).
    2. EVERY INSTANT THE SCRIPT PRINTS IS THE ONE IT ASKED FOR (finding 3): "..., once, at
       <instant>", "the schedule's instant is <instant>", and the at() expression of the
       create-schedule request the stand-in captured, under the same name.
    3. EACH LINE IS READ AS THE BASE READ IT (Codex re-check 5, finding 4): every line of either
       kind, its value the last field whatever the whitespace; a second line of a kind, or a
       value that does not parse, fails the run.
    4. THE REQUEST IS COMPARED AS A STRING (re-check 5, finding 3): the verified instant, in the
       request's own time zone, written as at(...), is the request's ScheduleExpression. Read
       back from local time instead, a time that does not exist (the spring change) named an
       instant, and one that exists twice (the autumn change) named the wrong one.
    5. A RUN THAT SAYS "NOTHING WAS MADE." MADE NOTHING (re-check 6, finding 1): it asked for no
       schedule. All twelve of the script's messages that say so come before its create. 3ef9369's
       helper caught the two-minute stop said after a create by making the run again until it raised.
    6. THE TWO-MINUTE MESSAGE COMES ONLY FROM THE GUARD (re-check 7, finding 1): a run that prints
       the guard's words is one in which the bench made the guard refuse (refusing(bench, "ahead"),
       which records each refusal it makes), and it asked for no schedule. With real timing the
       guard never refuses: the instant is three to four minutes ahead, and the guard, just before
       the create, asks for two. 3ef9369's helper made a run again on those words, four times, then
       raised. Both messages are read on each stream, with any run of spaces, tabs or newlines as
       one space (the CSO's ruling 1 on re-check 7), so a line break cannot hide them."""
    said, also = c2_stated(done.stdout)
    creates = bench.did("aws", "scheduler", "create-schedule")
    assert len(said) <= 1, f"the script printed more than one line announcing a schedule: {said}"
    assert len(also) <= 1, f'the script printed more than one line "the schedule\'s instant is": {also}'
    assert len(creates) <= 1, f"the script asked for more than one schedule: {len(creates)}"
    if c2_says(done, C2_NOTHING_MADE):
        assert not creates, "the script said that nothing was made, and it had asked Scheduler for a schedule"
    if c2_says(done, C2_GUARD):
        assert "ahead" in c2_refused(bench) and "ahead" in bench.refusing, (
            "the script printed the two-minute guard's message, and the guard did not refuse in this run")
        assert not creates, "the script printed the two-minute guard's message, and it had asked Scheduler for a schedule"
    for stated in [value for _name, value in said] + also:
        try:
            launch.parsed(stated)
        except launch.Refused:
            raise AssertionError(f"an instant the script printed does not parse: {stated!r}") from None
    if not said:
        assert not also and not creates, "the script printed an instant, or made a schedule, before it said what it would make"
        return
    name, instant = said[0]
    named = C2_NAMED.fullmatch(name)
    assert named, f"the schedule's name is not the script's own: {name}"
    claims = [i for i, call in enumerate(bench.calls) if call.get("rule") == "claim"]
    assert claims and claims[0] > 0, "the script printed its instant without having listed the claims"
    below = datetime.fromtimestamp(bench.calls[claims[0] - 1]["at"], timezone.utc)
    above = datetime.fromtimestamp(bench.calls[claims[0]]["at"], timezone.utc)
    minute = below.replace(second=0, microsecond=0)
    assert minute == above.replace(second=0, microsecond=0), (
        f"this run cannot be checked: the stand-in calls on either side of the script's reading of its clock were at "
        f"{below:%H:%M:%S} and {above:%H:%M:%S}, in different minutes, so the minute it read its clock in is not known. "
        f"Run the test again.")
    if not (bench.bin / "date").exists():                             # the script's `date` is the machine's
        stamp = datetime.strptime(named.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        assert below.replace(microsecond=0) <= stamp <= above, (
            f"the time stamp in the schedule's name ({stamp:%H:%M:%S}) is not from the moment the instant was made "
            f"(between {below:%H:%M:%S} and {above:%H:%M:%S})")
    rule = (minute + timedelta(minutes=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert instant == rule, (
        f"the script's instant {instant} is not four minutes after the minute it read its clock in "
        f"({minute:%H:%M}): its own rule gives {rule}")
    for line in also:
        assert line == instant, f'the instant the script printed as "the schedule\'s instant is" ({line}) is not the instant it asked for ({instant})'
    for call in creates:
        asked = call["input"]
        assert asked["Name"] == name, (asked["Name"], name)
        want = "at(" + launch.parsed(instant).astimezone(ZoneInfo(asked["ScheduleExpressionTimezone"])).strftime(
            "%Y-%m-%dT%H:%M:%S") + ")"
        assert asked["ScheduleExpression"] == want, (
            f"the instant the script printed ({instant}) is not the instant it asked for ({asked['ScheduleExpression']} "
            f"{asked['ScheduleExpressionTimezone']}; that instant there is {want})")


def refusing(bench, subcommand: str, status: int = 3, once: bool = False) -> None:
    """Put a `python3` first on the bench's PATH that is the real one for everything but
    ONE subcommand of launch.py, which it refuses (with `once`, the first time only). The
    helper's own answer about the clock (`still`, `ahead`) is tested as a function, with a
    clock given to it; this shows what the LAUNCHER does when the helper says no. Nothing
    else is changed. It records on the bench what it refuses, and writes a line to the
    bench's record each time it does (the CSO's ruling 1 on Codex re-check 7): the check
    holds the guard's message to a refusal in that run."""
    real = shutil.which("python3", path="/usr/bin:/bin") or sys.executable
    shim = bench.bin / "python3"
    first = ' && [ ! -e "$0.said" ]' if once else ""
    said = ' : > "$0.said";' if once else ""
    shim.write_text(f'#!/bin/sh\nif [ "$2" = {subcommand} ]{first}; then{said} echo {subcommand} >> "{c2_refusals(bench)}"; '
                    f'exit {status}; fi\nexec {real} "$@"\n')
    shim.chmod(0o755)
    bench.refusing[subcommand] = status


NETWORK = f"awsvpcConfiguration={{subnets=[{SUBNET}],securityGroups=[{GROUP}],assignPublicIp=ENABLED}}"
LEDGER_EMPTY = {"KeyCount": 0, "IsTruncated": False, "Name": BUCKET, "Prefix": "ws7/ledger/"}


def listing(prefix) -> list:
    return ["s3api", "list-objects-v2", "--region", REGION, "--bucket", BUCKET, "--expected-bucket-owner",
            ACCOUNT, "--prefix", prefix, "--max-keys", "2", "--no-paginate", "--output", "json"]


def stream(task: str, token: str | None = None) -> list:
    """get-log-events on that task's own stream: its first page, or the page after `token`."""
    return ["logs", "get-log-events", "--region", REGION, "--log-group-name", "/discharge-eval/ws7",
            "--log-stream-name", "ws7/ws7/" + task.rsplit("/", 1)[1], "--start-from-head",
            *(["--next-token", token] if token else []), "--output", "json"]


STARTED_AT = "2026-11-30T14:03:02.250000+00:00"       # the stand-in task's own start, by ECS's clock
STARTED = "2026-11-30T14:03:02Z"
PARAMETER = "/discharge-eval/ws7/expected/" + TARGET
NO_TOPIC = ("\nAn error occurred (NotFound) when calling the GetTopicAttributes operation: "
            "Topic does not exist\n")


def check_rules(check: str, /, **change) -> list:
    """Every call a passing run of `check` makes, by name."""
    count = "2" if check == "b3" else "1"
    tasks = [TASK, TASK_2] if check == "b3" else [TASK]
    name = {"b3": "b3.created"}.get(check, check)
    rules = [dict(r) for r in scripts.GUARD_RULES] + [
        rule("stack", "aws", ["cloudformation", "describe-stacks", "--region", REGION, "--stack-name",
                              "discharge-eval", "--output", "json"], json.dumps(stack_reply())),
        rule("task_definition", "aws", ["ecs", "describe-task-definition", "--region", REGION,
                                        "--task-definition", TD, "--query",
                                        "taskDefinition.containerDefinitions[0].image", "--output", "text"],
             f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/discharge-eval@{IMAGE}"),
        rule("ledger", "aws", listing("ws7/ledger/"), json.dumps(LEDGER_EMPTY)),
        rule("claim", "aws", listing(ANY), json.dumps(
            {"KeyCount": 1, "IsTruncated": False, "Contents": [{"Key": "ws7/claims/v1/" + today()}]}
            if check == "c4" else {"KeyCount": 0, "IsTruncated": False})),
        rule("other_where", "aws", ["s3api", "get-bucket-location", "--region", "eu-west-1", "--bucket",
                                    f"discharge-eval-setup-r-{ACCOUNT}-eu-west-1", "--expected-bucket-owner",
                                    ACCOUNT, "--query", "LocationConstraint", "--output", "text"], "eu-west-1"),
        rule("other_empty", "aws", ["s3api", "list-objects-v2", "--region", "eu-west-1", "--bucket",
                                    f"discharge-eval-setup-r-{ACCOUNT}-eu-west-1", "--expected-bucket-owner",
                                    ACCOUNT, "--max-keys", "2", "--no-paginate", "--output", "json"],
             json.dumps({"KeyCount": 0, "IsTruncated": False})),
        rule("run", "aws", ["ecs", "run-task", "--region", REGION, "--cluster", "discharge-eval",
                            "--task-definition", TD, "--launch-type", "FARGATE", "--count", count,
                            "--network-configuration", NETWORK, "--overrides", ANY, "--output", "json"],
             json.dumps({"tasks": [{"taskArn": t} for t in tasks], "failures": []}), do="input"),
        rule("wait", "aws", ["ecs", "wait", "tasks-stopped", "--region", REGION, "--cluster", "discharge-eval",
                             "--tasks", *tasks]),
        rule("describe", "aws", ["ecs", "describe-tasks", "--region", REGION, "--cluster", "discharge-eval",
                                 "--tasks", *tasks, "--output", "json"],
             json.dumps(stopped_reply(*[{"taskArn": t, "startedAt": STARTED_AT} for t in tasks]))),
        rule("log", "aws", stream(TASK), events(PASSING[name])),
        rule("log_end", "aws", stream(TASK, END), events([])),        # the token comes back: the last page
        rule("log_2", "aws", stream(TASK_2), events(PASSING["b3.taken"])),
        rule("log_2_end", "aws", stream(TASK_2, END), events([])),
        rule("parameter", "aws", ["ssm", "get-parameter", "--region", REGION, "--name", PARAMETER, "--query",
                                  "Parameter.Name", "--output", "text"], PARAMETER),
        rule("no_topic", "aws", ["sns", "get-topic-attributes", "--region", REGION, "--topic-arn",
                                 TOPIC + "-setup-no-such", "--output", "json"], "", 254, err=NO_TOPIC),
        rule("alarms", "aws", ["cloudwatch", "describe-alarms", "--region", REGION, "--alarm-names", *B5_ALARMS_AS_LISTED,
                               "--output", "json"], json.dumps(alarms_reply())),
        rule("head", "aws", ["s3api", "head-object", "--region", REGION, "--bucket", BUCKET,
                             "--expected-bucket-owner", ACCOUNT, "--key", ANY, "--query", "ContentType",
                             "--output", "text"], "text/markdown; charset=utf-8"),
        # THE WINDOW IS THE TASK'S OWN START: any other --start-date is a call no test planned.
        rule("history", "aws", ["cloudwatch", "describe-alarm-history", "--region", REGION, "--alarm-name", ANY,
                                "--start-date", STARTED, "--output", "json"], json.dumps(history(
                                    ("2026-11-30T14:05:10.100000+00:00", WENT[1], WENT[2]),
                                    ("2026-11-30T14:05:10.400000+00:00", ACTED[1], ACTED[2])))),
    ]
    assert set(change) <= {r["name"] for r in rules}, change
    for r in rules:
        r.update(change.get(r["name"], {}))
    return rules


# The 23, in the guard's own order: the order the launcher names them in.
B5_ALARMS_AS_LISTED = [n for n in (ROOT / "infra" / "eval" / "guard.sh").read_text().split(
    'WS7_ALARM_NAMES="')[1].split('"')[0].split() if "Breach" in n or n.endswith(("-NoBaseline", "-SpendGuardTrips"))]


def today() -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=60)).strftime("%Y-%m-%d")


def now_text(ahead: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=ahead)).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def args_for(check: str) -> list:
    return ["--account", ACCOUNT, check] + (["--b1", "20261130T140000Z-b1"] if check == "b2" else [])


BEFORE_THE_TASK = ["sts_account", "sts_arn", "stack", "task_definition"]
EXTRA_READS = {"c1": ["ledger", "claim"], "c4": ["ledger", "claim"], "r": ["other_where", "other_empty"],
               "b2": ["parameter", "no_topic"], "b5": ["alarms"]}
LOG = ["log", "log_end"]                              # every page: the first, and the one whose token repeats
AFTER = {"b1": ["head"], "b5": ["history"] * 23, "r": ["other_empty"]}


def is_wednesday() -> bool:
    """Would C3 refuse to start just now? On a Wednesday (its own rule), and in the minute
    after midnight UTC, when its back-dated time is yesterday's (its own rule too)."""
    try:
        launch.still(launch.when("60", "3600", False), "3600", "60")
    except launch.Refused:
        return True
    return False


@pytest.mark.parametrize("check", ["b0", "b1", "b2", "b3", "b4", "b5", "b6", "c1", "c3", "c4", "r"])
def test_each_check_runs_behind_the_guard_on_the_pinned_revision_and_passes_on_its_pass_lines(bench, check):
    """The whole of a passing run, by its calls, in order: the guard first; the stack; the
    revision the stack pins, by its ARN, and its image; what the check needs first; one
    run-task on that ARN with the stack's subnet and security group; the wait; the
    task; ITS OWN log stream; and what the author's credentials add. The overrides sent
    are the file's own text. No call writes to the stack, a schedule, a parameter or a
    bucket."""
    if check == "c3" and is_wednesday():
        pytest.skip("C3 refuses to start on a Wednesday (its own rule); the refusal is tested by itself")
    done = bench.run("setup-check.sh", args_for(check), check_rules(check),
                     stdin="C3-MAY-SPEND\n" if check == "c3" else "")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.splitlines()[-1] == f"PASS: check {check}. Cost: one task, under one penny."
    logs = LOG + AFTER.get(check, [])
    if check == "b3":                                                 # the first task held it; the second did not
        logs = LOG + ["log_2", "log_2_end"] * 2
    assert bench.names() == BEFORE_THE_TASK + EXTRA_READS.get(check, []) + ["run", "wait", "describe"] + logs
    sent = bench.did("aws", "ecs", "run-task")[0]["input"]
    ran = sent["containerOverrides"][0]["command"]
    if check in launch.INLINE:
        assert ran[:3] == ["python", "-c", (CHECKS / f"{check}.py").read_text()]
    else:
        assert ran[:5] == ["python", "evals/ws7_entry.py", "check", "--target", TARGET] and "scheduled" not in ran
    for call in bench.did("aws"):
        verb = " ".join(call["args"][:2])
        assert verb in ("sts get-caller-identity", "cloudformation describe-stacks", "ecs describe-task-definition",
                        "s3api list-objects-v2", "s3api get-bucket-location", "s3api head-object", "ecs run-task",
                        "ecs wait", "ecs describe-tasks", "logs get-log-events",
                        "cloudwatch describe-alarm-history", "cloudwatch describe-alarms", "ssm get-parameter",
                        "sns get-topic-attributes"), verb
        assert call["ignores_endpoints"] == "true"                    # every call, behind the guard's setting
    assert scripts.ADDRESS not in done.stdout + done.stderr


@pytest.mark.parametrize("change, says", [
    ({"stack": {"out": json.dumps(stack_reply(ScheduleState="ENABLED"))}}, "ScheduleState is ENABLED"),
    ({"stack": {"out": json.dumps(stack_reply(TaskDefinitionArn="discharge-eval-ws7"))}},
     "the stack's TaskDefinitionArn could not be read"),
    ({"stack": {"out": json.dumps(stack_reply(ImageDigest=""))}}, "the stack's ImageDigest could not be read"),
    ({"stack": {"out": json.dumps(stack_reply(TaskDefinitionArn=None))}}, "TaskDefinitionArn could not be read"),
    ({"stack": {"status": 255, "out": ""}}, "the stack could not be read"),
    ({"stack": {"out": json.dumps(stack_reply(BucketName=f"discharge-eval-111111111111-{REGION}"))}},
     "not the eval bucket of this account"),
    # THE PINNED REVISION MUST RUN THE STACK'S DIGEST (correction 12).
    ({"task_definition": {"out": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/discharge-eval@sha256:" + "cd" * 32}},
     "does not run the stack's image digest"),
    ({"task_definition": {"out": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/discharge-eval:latest"}},
     "does not run the stack's image digest"),
    ({"task_definition": {"status": 255, "out": ""}}, "the task definition the stack pins could not be read"),
    ({"sts_account": {"out": "999999999999\n"}}, "the identity and region check failed")])
def test_no_task_is_started_unless_the_stack_and_its_pinned_revision_are_as_they_should_be(bench, change, says):
    done = bench.run("setup-check.sh", args_for("b0"), check_rules("b0", **change))
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", "ecs", "run-task")


@pytest.mark.parametrize("argv, says", [
    (["--account", ACCOUNT], "usage: setup-check.sh"),
    (["--account", ACCOUNT, "c2"], "usage: setup-check.sh"),
    (["--account", ACCOUNT, "scheduled"], "usage: setup-check.sh"),
    (["--account", ACCOUNT, "b0", "b1"], "give one check"),
    (["--account", ACCOUNT, "b2"], "b2 needs --b1"),
    (["--account", ACCOUNT, "b2", "--b1", "../x"], "b2 needs --b1"),
    (["--account", ACCOUNT, "b0", "--b1", "x"], "--b1 is for b2 only"),
    (["--account", "12345", "b0"], "the identity and region check failed")])
def test_the_launcher_refuses_any_other_command_line_before_any_call(bench, argv, says):
    done = bench.run("setup-check.sh", argv, check_rules("b0"))
    assert done.returncode == 1 and says in done.stderr and not bench.did("aws", "ecs")


@pytest.mark.parametrize("check", ["c1", "c4"])
@pytest.mark.parametrize("ledger, why", [
    ({"KeyCount": 1, "IsTruncated": False, "Contents": [{"Key": "ws7/ledger/2026-11.json"}]}, "one key"),
    ({"IsTruncated": False}, "no KeyCount"),
    ({"KeyCount": 2, "IsTruncated": True, "Contents": [{"Key": "a"}, {"Key": "b"}]}, "truncated"),
    ("null", "the text a query for Contents prints"),
    ({"status": 255}, "the listing failed")])
def test_the_jobs_check_is_never_run_unless_the_ledger_prefix_is_shown_to_be_empty(bench, check, ledger, why):
    """Correction 10. `check` calls ledger.expire(), which writes a ledger object when an
    open entry is past its expiry. So "never a ledger object" is HELD: the launcher
    lists ws7/ledger/ and starts nothing unless the whole reply says it is empty. The
    partner, KeyCount 0 with no Contents at all, is the passing run above."""
    change = ledger if "status" in ledger else {"out": ledger if isinstance(ledger, str) else json.dumps(ledger)}
    done = bench.run("setup-check.sh", args_for(check), check_rules(check, ledger=dict({"out": ""}, **change)))
    assert done.returncode == 1, why
    assert "ws7/ledger/ is not empty" in done.stderr or "could not be listed" in done.stderr
    assert "Nothing was started." in done.stderr and not bench.did("aws", "ecs", "run-task")
    script = (ROOT / "infra" / "eval" / "setup-check.sh").read_text()
    assert "THAT WRITES A LEDGER OBJECT WHEN AN OPEN ENTRY IS PAST ITS EXPIRY" in script


def test_c1_needs_a_day_with_no_claim_and_c4_needs_c3s(bench):
    held = json.dumps({"KeyCount": 1, "IsTruncated": False, "Contents": [{"Key": "ws7/claims/v1/2026-11-29"}]})
    done = bench.run("setup-check.sh", args_for("c1"), check_rules("c1", claim={"out": held}))
    assert done.returncode == 1 and "C1 needs a day with no claim" in done.stderr
    assert not bench.did("aws", "ecs", "run-task")
    none = json.dumps({"KeyCount": 0, "IsTruncated": False})
    done = bench.run("setup-check.sh", args_for("c4"), check_rules("c4", claim={"out": none}))
    assert done.returncode == 1 and "C4 follows C3 on the same UTC day" in done.stderr
    assert not bench.did("aws", "ecs", "run-task")
    # C4's `check` is for TOMORROW, 10:00 UTC: the day after the claim it looks for.
    done = bench.run("setup-check.sh", args_for("c4"), check_rules("c4"))
    assert done.returncode == 0, done.stderr
    ran = bench.did("aws", "ecs", "run-task")[0]["input"]["containerOverrides"][0]["command"]
    tomorrow = (datetime.strptime(today(), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    assert ran[-2:] == ["--scheduled-time", tomorrow + "T10:00:00Z"]
    claims = [c for c in bench.did("aws", "s3api", "list-objects-v2") if "ws7/claims/" in " ".join(c["args"])]
    assert claims[0]["args"][claims[0]["args"].index("--prefix") + 1] == "ws7/claims/v1/" + today()


@pytest.mark.parametrize("typed", ["", "\n", "yes\n", "c3-may-spend\n", "C3\n", "C3-MAY-SPEND \n"])
def test_c3_starts_nothing_unless_its_own_words_are_typed(bench, typed):
    """C3 is the one check that can spend (hold (a)). It needs the author's yes at the
    time: a typed phrase, after the script has said what a miss would cost."""
    if is_wednesday():
        pytest.skip("C3 refuses to start on a Wednesday (its own rule)")
    done = bench.run("setup-check.sh", args_for("c3"), check_rules("c3"), stdin=typed)
    assert done.returncode == 1 and "not confirmed. Nothing was started." in done.stderr
    assert not bench.did("aws", "ecs", "run-task")
    assert "IF IT DOES NOT, IT RUNS" in done.stdout and "1.96 pounds" in done.stdout
    assert done.stdout.index("1.96 pounds") < done.stdout.index("Type C3-MAY-SPEND")


def test_c3_hands_the_task_one_time_made_once_a_margin_before_now(bench):
    """Correction 9, through the launcher: the task's command carries ONE scheduled-time
    string, 60 seconds or a little more before the moment it was started, and c3.py's
    own text, which passes that one argument to all three calls (below)."""
    if is_wednesday():
        pytest.skip("C3 refuses to start on a Wednesday (its own rule)")
    before = datetime.now(timezone.utc)
    done = bench.run("setup-check.sh", args_for("c3"), check_rules("c3"), stdin="C3-MAY-SPEND\n")
    after = datetime.now(timezone.utc)
    assert done.returncode == 0, done.stderr
    ran = bench.did("aws", "ecs", "run-task")[0]["input"]["containerOverrides"][0]["command"]
    assert ran[:3] == ["python", "-c", (CHECKS / "c3.py").read_text()] and ran[3] == TARGET and len(ran) == 5
    when = wl.parse_scheduled_time(ran[4])
    # At least the whole margin before any moment the launcher could have read its clock, and
    # no more than the margin and a second (it drops the fraction) before the test began.
    assert (after - when).total_seconds() >= 60 and (before - when).total_seconds() <= 61
    assert "T" in ran[4] and ran[4].endswith("Z")
    assert f"for target {TARGET} at {ran[4]}" in done.stdout          # what the author was shown is what was sent


@pytest.mark.parametrize("check, change, says", [
    ("b0", {"describe": {"out": json.dumps(stopped_reply({"taskArn": TASK, "container": {"exitCode": 1}}))}},
     "exit_code_is_not_0"),
    ("b0", {"describe": {"out": json.dumps(stopped_reply(
        {"taskArn": TASK, "container": {"imageDigest": "sha256:" + "cd" * 32}}))}}, "image_digest_is_not_the_stacks"),
    ("b0", {"describe": {"out": json.dumps(stopped_reply({"taskArn": TASK, "stopCode": "TaskFailedToStart"}))}},
     "stop_code_is_not_EssentialContainerExited"),
    ("b0", {"log": {"out": events(PASSING["b0"][:-1] + ["ws7-setup b0 result=failed_at_who"])}},
     "the task's log is not the pass lines"),
    ("b0", {"log": {"out": events(PASSING["b0"][:3])}}, "the task's log is not the pass lines"),      # never completes
    ("b0", {"log": {"out": events(PASSING["b0"] + ["Traceback (most recent call last):"])}},
     "the task's log is not the pass lines"),
    ("b0", {"log": {"status": 255, "out": ""}}, "the task's log is not the pass lines"),
    ("b2", {"log": {"out": events([l.replace("kms_direct=denied", "kms_direct=ALLOWED") for l in PASSING["b2"]])}},
     "the task's log is not the pass lines"),
    ("c3", {"log": {"out": events(PASSING["c3"][:7] + [
        f"ws7 entry mode=scheduled target={TARGET} stage=claim run={RUN_ID}"])}}, "the task's log is not the pass"),
    ("b1", {"head": {"out": "application/json\n"}}, "the .md object is not stored as Markdown"),
    ("b1", {"head": {"status": 255, "out": ""}}, "the .md object could not be read back"),
    ("r", {"other_empty": {"seq": [{"out": json.dumps({"KeyCount": 0, "IsTruncated": False})},
                                   {"out": json.dumps({"KeyCount": 1, "IsTruncated": False,
                                                       "Contents": [{"Key": "ws7/setup/r-probe.json"}]})}]}},
     "the throwaway bucket is not empty afterwards"),
    ("b3", {"log_2": {"out": events(PASSING["b3.created"])}}, "not exactly one holder"),
    ("b3", {"log": {"out": events(PASSING["b3.taken"])}}, "not exactly one holder"),
    ("b5", {"history": {"out": json.dumps(history(("2026-11-30T14:05:10+00:00", WENT[1], WENT[2])))}},
     "these alarms did not go to ALARM and act on the eval topic: discharge-eval-NoBaseline"),
    # Round 1, finding 10: an action BEFORE the change to ALARM is an earlier attempt's.
    ("b5", {"history": {"out": json.dumps(history(("2026-11-30T14:05:10+00:00", WENT[1], WENT[2]),
                                                  ("2026-11-30T14:04:00+00:00", ACTED[1], ACTED[2])))}},
     "these alarms did not go to ALARM and act on the eval topic: discharge-eval-NoBaseline"),
    # ...and a pair from before the task's own start, though inside any window this Mac's clock gave.
    ("b5", {"history": {"out": json.dumps(history(("2026-11-30T14:03:01+00:00", WENT[1], WENT[2]),
                                                  ("2026-11-30T14:03:01.900000+00:00", ACTED[1], ACTED[2])))}},
     "these alarms did not go to ALARM and act on the eval topic: discharge-eval-NoBaseline"),
    ("b5", {"describe": {"out": json.dumps(stopped_reply({"taskArn": TASK}))}},
     "the task's own start time could not be read"),
    # Round 1, finding 7: the pass lines on page 1, and one more line on page 2.
    ("b0", {"log_end": {"out": events(["Traceback (most recent call last):"])}}, "the task's log is not the pass lines"),
    ("b0", {"log": {"out": events(PASSING["b0"], None)}}, "the task's log is not the pass lines"),   # no token
    ("b0", {"log_end": {"status": 255, "out": ""}}, "the task's log is not the pass lines")])
def test_a_check_fails_on_anything_but_a_clean_stop_and_its_pass_lines(bench, check, change, says):
    """PASS needs all of it. A task that did not exit 0, or ran another image; a log with
    one line wrong, one missing or one more; a probe that came back ALLOWED; a run that
    went past its claim; an alarm with no change or no action: each is FAIL, exit 1."""
    if check == "c3" and is_wednesday():
        pytest.skip("C3 refuses to start on a Wednesday (its own rule)")
    done = bench.run("setup-check.sh", args_for(check), check_rules(check, **change),
                     stdin="C3-MAY-SPEND\n" if check == "c3" else "")
    assert done.returncode == 1 and says in done.stdout, done.stdout + done.stderr
    assert "PASS: check" not in done.stdout and done.stdout.splitlines()[-1].startswith(f"FAIL: check {check}.")


def test_b5_looks_at_each_of_the_23_alarms_by_name_and_never_at_run_ok(bench):
    done = bench.run("setup-check.sh", args_for("b5"), check_rules("b5"))
    assert done.returncode == 0, done.stderr
    looked = [c["args"][c["args"].index("--alarm-name") + 1]
              for c in bench.did("aws", "cloudwatch", "describe-alarm-history")]
    assert len(looked) == 23 == len(set(looked)) and "discharge-eval-RunOk" not in looked
    assert sorted(looked) == sorted(n for n in scripts.ALARM_NAMES if "Breach" in n or n.endswith(
        ("-NoBaseline", "-SpendGuardTrips")))
    assert "23 alarm emails are expected" in done.stdout
    # Round 1, finding 10: every history is read FROM THE TASK'S OWN START, as ECS reported it,
    # and all 23 were seen in OK, by name, before the task.
    since = {c["args"][c["args"].index("--start-date") + 1] for c in bench.did("aws", "cloudwatch", "describe-alarm-history")}
    assert since == {STARTED} and f"read from the task's own start, {STARTED}" in done.stdout
    first = bench.did("aws", "cloudwatch", "describe-alarms")
    assert len(first) == 1 and sorted(first[0]["args"][5:28]) == sorted(looked)
    names = bench.names()
    assert names.index("alarms") < names.index("run") < names.index("history")
    assert "wait until all 23 are back in OK" in done.stdout


def test_r_runs_only_against_the_authors_empty_throwaway_bucket_in_another_region(bench):
    for change, says in (({"other_where": {"out": "eu-west-2\n"}}, "is not in eu-west-1"),
                         ({"other_where": {"out": "None\n"}}, "is not in eu-west-1"),
                         ({"other_where": {"status": 255, "out": ""}}, "could not be read. Make it first"),
                         ({"other_empty": {"out": json.dumps({"KeyCount": 1, "IsTruncated": False,
                                                              "Contents": [{"Key": "x"}]})}},
                          "the throwaway bucket is not empty. Nothing was started."),
                         ({"other_empty": {"out": "{}"}}, "the throwaway bucket is not empty")):
        done = bench.run("setup-check.sh", args_for("r"), check_rules("r", **change))
        assert done.returncode == 1 and says in done.stderr, done.stderr
        assert not bench.did("aws", "ecs", "run-task")


def test_the_new_scripts_stop_at_once_when_locale_sh_or_guard_sh_cannot_be_read(bench):
    """Round 1's follow-up 9, not added to by the new scripts: the `.` itself is checked,
    as well as the call. With an exported function of the same name in the caller's
    environment, a missing locale.sh is still a STOP."""
    for name in ("setup-check.sh", "setup-check-c2.sh"):
        text = (ROOT / "infra" / "eval" / name).read_text()
        assert text.count('. "$HERE/locale.sh" 2>/dev/null || {') == 1
        assert text.count('. "$HERE/guard.sh" 2>/dev/null || {') == 1
    exported = {"BASH_FUNC_ws7_locale_selftest%%": "() { return 0\n}",
                "BASH_FUNC_ws7_locale_selftest()": "() { return 0\n}"}
    for missing in ("locale.sh", "guard.sh"):
        kept = (bench.repo / "infra" / "eval" / missing).read_text()
        (bench.repo / "infra" / "eval" / missing).unlink()
        for script, argv in (("setup-check.sh", args_for("b0")), ("setup-check-c2.sh", ["--account", ACCOUNT])):
            done = bench.run(script, argv, [], env=exported, allow_unplanned=True)
            assert done.returncode == 1 and f"infra/eval/{missing} could not be read" in done.stderr
            assert bench.calls == []
        (bench.repo / "infra" / "eval" / missing).write_text(kept)


def test_the_launchers_make_no_write_but_the_task_and_c2s_one_schedule():
    """Hold (g), and the limits of the task: setup-check.sh writes nothing but run-task.
    It never names a schedule, the stack's parameters, an alarm's state or a parameter
    store value. setup-check-c2.sh adds one create-schedule and the delete of what it
    made. Neither names a discharge-audit or discharge-web resource."""
    writes = re.compile(r"\baws\s+(?:--\S+\s+\S+\s+)*([a-z0-9-]+)\s+((?:create|update|delete|put|set|run|execute|"
                        r"enable|disable|publish|start|stop|register|deregister|tag|untag|unsubscribe|subscribe|"
                        r"confirm)[a-z0-9-]*)")
    found = {}
    for name in ("setup-check.sh", "setup-check-c2.sh"):
        text = (ROOT / "infra" / "eval" / name).read_text()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        found[name] = sorted(set(writes.findall(code)))
        assert "discharge-audit" not in code and "discharge-web" not in code
        assert "update-schedule" not in code and "ScheduleState,ParameterValue" not in code
        assert "discharge-eval-ws7-run" not in code
    assert found["setup-check.sh"] == [("ecs", "run-task")]
    assert found["setup-check-c2.sh"] == [("scheduler", "create-schedule"), ("scheduler", "delete-schedule")]
    c2 = (ROOT / "infra" / "eval" / "setup-check-c2.sh").read_text()
    assert 'NAME="discharge-eval-ws7-setup-c2-$STAMP-$UNIQUE"' in c2 and "LIVE=discharge-eval-ws7-check\n" in c2
    assert c2.count("--name \"$NAME\"") == 2 and "run-task" not in c2      # it reads and deletes only its own
    assert c2.count('--name "$LIVE"') == 1 and c2.count("--name ") == 4      # (and prints its own, once)


# ------------------------------------------------ Codex's round 1, in the launchers

CLI_SAID = (f"\nAn error occurred (AccessDenied) when calling the Invented operation: User: "
            f"arn:aws:iam::{ACCOUNT}:user/{MARKER} is not authorized to perform: it on resource: "
            f"arn:aws:invented:{REGION}:{ACCOUNT}:thing/{MARKER}\n")
# Every stand-in call of setup-check.sh, and a check that makes it.
MADE_BY = {"sts_account": "b0", "sts_arn": "b0", "stack": "b0", "task_definition": "b0", "ledger": "c1",
           "claim": "c1", "other_where": "r", "other_empty": "r", "run": "b0", "wait": "b0", "describe": "b0",
           "log": "b0", "log_end": "b0", "log_2": "b3", "log_2_end": "b3", "head": "b1", "history": "b5",
           "parameter": "b2", "no_topic": "b2", "alarms": "b5"}
SAYS_ITS_CODE = {"stack", "task_definition", "ledger", "claim", "other_where", "other_empty", "run", "describe",
                 "head", "parameter", "no_topic", "alarms"}


def commands(text: str) -> list:
    """A script's commands, each on one line: no comment lines, no trailing comment, and
    a line that ends in a backslash joined to the next."""
    code = [re.sub(r"\s{2,}# .*$", "", line) for line in text.splitlines() if not line.lstrip().startswith("#")]
    return [line.strip() for line in re.sub(r"\\\n\s*", " ", "\n".join(code)).splitlines() if line.strip()]


CALLS_AWS = re.compile(r"(?:^|[\s(!])aws [a-z]")


def test_every_aws_call_of_the_launchers_sends_its_stderr_to_a_file_in_the_work_folder():
    """Codex's round 1, finding 1, Cowork's addition (hold (c)). The class: anything the
    launchers print that is not a fixed label or a value that matched a pattern. The
    AWS CLI's own error text can hold an ARN and the caller's name, and what the
    scripts print is recorded in a pull request. Static: EVERY `aws` call in both
    launchers sends its stderr to a file in $WORK. The guard's own calls are in
    guard.sh, so the guard is called with both its streams kept from the terminal."""
    assert CALLS_AWS.search("if ! aws sts get-caller-identity; then") and CALLS_AWS.search("X=$(aws s3api x)")
    assert not CALLS_AWS.search('why() { py code "$ERR"; }')             # the controls for the detector
    assert not CALLS_AWS.search('stop "the laws of the stack could not be read"')
    for name, calls in (("setup-check.sh", 16), ("setup-check-c2.sh", 13)):
        text = (ROOT / "infra" / "eval" / name).read_text()
        found = [line for line in commands(text) if CALLS_AWS.search(line)]
        printed = [line for line in found if line.startswith("echo ")]
        made = [line for line in found if line not in printed]
        assert len(made) == calls, (name, len(made))
        for line in made:
            assert re.search(r'2>"\$(ERR|WORK/[a-z]+\.txt)"', line), (name, line)
            assert "2>&1" not in line and "2>/dev/null" not in line, (name, line)
        assert text.count('ERR="$WORK/aws-stderr.txt"\n') == 1
        assert 'if ! ws7_guard "$ACCOUNT" >/dev/null; then' in text      # (its stderr: descriptor 2, nowhere)
        assert text.count("ws7_guard \"$ACCOUNT\"") == 1
        # Those files are never shown: the helper reads a code out of one. No line of the
        # guard's output is shown at all (Codex's re-check 1).
        shows = re.compile(r"(?:^|[\s|;(])(?:cat|tail|head|sed|awk|more|less) ")
        assert shows.search('cat "$WORK/judged.txt"') and not shows.search("--start-from-head --output json")
        for line in commands(text):
            if "$ERR" in line or "gone.txt" in line or "delete.txt" in line:
                assert not shows.search(line), (name, line)
        assert "guard.txt" not in text and "grep" not in "\n".join(commands(text))
        assert 'why() {' in text and 'py code "$ERR"' in text


@pytest.mark.parametrize("name", sorted(MADE_BY))
def test_no_text_of_the_aws_clis_reaches_the_terminal_from_any_call_of_a_check(bench, name):
    """Finding 1, run. Each call of setup-check.sh in turn fails, saying an ARN and a
    name (an invented marker) on its stderr; and then succeeds while saying the same
    (a warning). The marker is in nothing the script prints. Where the script names
    the reason for a STOP it gives the error's CODE, which has a code's shape."""
    check = MADE_BY[name]
    if check == "c3" and is_wednesday():
        pytest.skip("C3 refuses to start on a Wednesday (its own rule)")
    assert set(MADE_BY) == {r["name"] for r in check_rules("b0")}
    done = bench.run("setup-check.sh", args_for(check),
                     check_rules(check, **{name: {"status": 254, "out": "", "err": CLI_SAID}}))
    said = done.stdout + done.stderr
    assert done.returncode == 1 and MARKER not in said and "An error occurred" not in said, said
    assert "PASS: check" not in said and "is not authorized" not in said
    assert ("[error code: AccessDenied]" in said) is (name in SAYS_ITS_CODE), (name, said)
    done = bench.run("setup-check.sh", args_for(check), check_rules(check, **{name: {"err": CLI_SAID}}))
    said = done.stdout + done.stderr
    assert MARKER not in said and "An error occurred" not in said, said
    assert done.returncode == (1 if name == "no_topic" else 0), said      # (that one is judged by its code)


GUARD_FAILED = ("STOP: the identity and region check failed. Nothing was done. This script does not print the "
                "guard's reason: the check day's first block (infra/eval/schedules.sh --account ... status) runs "
                "the same check and says it.\n")


def test_no_line_of_the_guards_output_is_printed_by_a_check(bench):
    """Round-1 finding 1, as Codex's re-check 1 left it (hold (c)). The guard's last line
    ends in the caller's ARN, which holds the IAM user's name; and ITS STOP SENTENCES
    CAN CARRY A VALUE: the region it found in the shell. At e3dba62 the launchers
    showed a STOP line of the guard's when it matched a pattern, and a marker that is
    letters, digits and hyphens matched. Now no line of the guard's output is shown,
    on its success or on its failure: a failure is the launcher's one fixed sentence.
    THE CONTROLS: the guard, run by itself against the same stand-ins, prints the
    marker both ways."""
    named = {"sts_arn": {"out": f"arn:aws:iam::{ACCOUNT}:user/{MARKER}\n"}}
    region = {"AWS_REGION": MARKER}
    show = bench.repo / "infra" / "eval" / "show-guard.sh"
    show.write_text('. "$(dirname "$0")/guard.sh"\nws7_guard "$1"\n')
    done = bench.run("show-guard.sh", [ACCOUNT], check_rules("b0", **named))
    assert done.returncode == 0 and f"user/{MARKER}" in done.stdout              # the control: its success
    done = bench.run("show-guard.sh", [ACCOUNT], check_rules("b0"), env=region)
    assert f"STOP: this shell is set for region {MARKER}." in done.stderr        # the control: its STOP
    for script, argv, rules in (("setup-check.sh", args_for("b0"), check_rules("b0", **named)),
                                ("setup-check-c2.sh", C2, c2_rules(**named))):
        done = bench.run(script, argv, rules, stdin="no\n")
        assert MARKER not in done.stdout + done.stderr
        assert done.stdout.splitlines()[0] == f"guard: account {ACCOUNT}, region {REGION}"
    done = bench.run("setup-check.sh", args_for("b0"), check_rules("b0", **named))
    assert done.returncode == 0 and MARKER not in done.stdout + done.stderr
    # EVERY WAY THE GUARD FAILS: the one fixed sentence, and nothing else on either stream.
    failures = [({"env": region}, {}), ({"env": {"AWS_DEFAULT_REGION": MARKER + " $(x)"}}, {}),
                ({"env": {"AWS_ENDPOINT_URL_STS": "http://" + MARKER}}, {}),
                ({}, {"sts_account": {"out": "999999999999\n"}}),
                ({}, {"sts_account": {"status": 254, "out": "", "err": CLI_SAID}}),
                ({}, {"sts_arn": {"status": 254, "out": MARKER + "\n", "err": CLI_SAID}})]
    for more, change in failures:
        for script, argv, rules in (("setup-check.sh", args_for("b0"), check_rules("b0", **change)),
                                    ("setup-check-c2.sh", C2, c2_rules(**change))):
            done = bench.run(script, argv, rules, stdin="C2\n", **more)
            assert done.returncode == 1 and (done.stdout, done.stderr) == ("", GUARD_FAILED), (more, change, done.stderr)
            assert not bench.did("aws", "cloudformation") and not bench.did("aws", "ecs")
    done = bench.run("setup-check.sh", ["--account", "12345", "b0"], check_rules("b0"))
    assert (done.stdout, done.stderr) == ("", GUARD_FAILED) and bench.calls == []


def a_tool(bench, name: str, body: str) -> None:
    """Put a stand-in for one utility first on the bench's PATH."""
    tool = bench.bin / name
    tool.write_text("#!/bin/sh\n" + body)
    tool.chmod(0o755)


def real(name: str) -> str:
    return shutil.which(name, path="/usr/bin:/bin")


@pytest.mark.parametrize("script, argv, typed", [("setup-check.sh", ["--account", ACCOUNT, "b0"], ""),
                                                 ("setup-check-c2.sh", ["--account", ACCOUNT], "C2\n")])
def test_no_utilitys_own_error_message_reaches_the_terminal_from_a_launcher(bench, script, argv, typed):
    """Re-check 1, the third member of the class: every utility a launcher runs whose own
    error message can carry a path or a value. mktemp first: it names the path it
    could not make. Then, by a sweep of both launchers: rm, mkdir, cat, date, sleep,
    python3 (its interpreter's own messages, and a traceback), and bash itself. The fix
    is one for the class: after its first lines a launcher sends descriptor 2 nowhere,
    for itself and for every program it runs, and writes its own lines through
    descriptor 3. THE CONTROL: the real mktemp, asked the same thing, prints the path."""
    rules = check_rules("b0") if script == "setup-check.sh" else c2_rules()
    nowhere = str(bench.tmp / f"no-such-{MARKER}")
    told = subprocess.run([real("mktemp"), "-d", nowhere + "/ws7-check.XXXXXXXX"], capture_output=True, text=True)
    assert told.returncode != 0 and MARKER in told.stderr                        # the control
    done = bench.run(script, argv, rules, stdin=typed, env={"TMPDIR": nowhere})
    assert done.returncode == 1 and (done.stdout, done.stderr) == ("", "STOP: no temporary folder could be made\n")
    assert bench.calls == []                                           # and nothing was asked of AWS
    # EVERY utility says the marker on its stderr, and then does its work: nothing of it is shown.
    for name in ("mktemp", "rm", "mkdir", "cat", "date", "dirname"):
        a_tool(bench, name, f'echo "{name}: {MARKER}: /a/path/{MARKER}" >&2\nexec {real(name)} "$@"\n')
    a_tool(bench, "sleep", f'echo "sleep: {MARKER}" >&2\nexit 0\n')
    a_tool(bench, "python3", f'echo "python3: error: couldn\'t create cache file \'/a/path/{MARKER}\'" >&2\n'
                             f'exec {real("python3") or sys.executable} "$@"\n')
    for stand_in in rules:                                             # and every aws call warns as well
        stand_in["err"] = stand_in.get("err", "") + "warning: " + MARKER + "\n"
    done = bench.run(script, argv, rules, stdin=typed) if script == "setup-check.sh" else run_c2(
        bench, typed, **{r["name"]: {"err": r["err"]} for r in rules})
    assert done.returncode == 0, done.stdout + done.stderr
    assert MARKER not in done.stdout + done.stderr and done.stderr == ""
    # A python3 that dies with a traceback (an interrupt before the helper's own code runs, say).
    a_tool(bench, "python3", f'echo "Traceback (most recent call last):" >&2\necho "  File {MARKER}" >&2\n'
                             f'echo "KeyboardInterrupt" >&2\nexit 130\n')
    done = bench.run(script, argv, rules, stdin=typed)
    assert done.returncode == 1 and MARKER not in done.stdout + done.stderr and "Traceback" not in done.stderr
    assert done.stderr.startswith("STOP: ") and done.stderr.count("\n") == 1
    # Static: one `exec` that sends descriptor 2 nowhere, and after it no line writes to descriptor 2.
    text = (ROOT / "infra" / "eval" / script).read_text()
    lines = commands(text)
    at = lines.index("exec 3>&2 2>/dev/null")
    assert lines.count("exec 3>&2 2>/dev/null") == 1 and not any(">&2" in line for line in lines[at + 1:])
    for line in lines[:at]:                                            # before it: its own STOPs, or silenced
        ran = re.match(r"(HERE=\$\(|\. |ws7_locale_selftest )", line)
        assert not ran or "2>/dev/null" in line or line.startswith("ws7_locale_selftest || {"), line
    assert lines.index("trap cleanup EXIT") > at and text.count(">&3") >= 2


def test_a_launcher_that_ends_without_saying_why_says_that_it_did(bench):
    """With descriptor 2 going nowhere, an end the script did not name would be silent. So
    its exit handler prints one fixed line for a non-zero end that no STOP or FAIL
    explained. A STOP or a FAIL of its own is not followed by it."""
    a_tool(bench, "date", "exit 1\n")
    done = bench.run("setup-check.sh", args_for("b0"), check_rules("b0"))
    assert done.returncode == 1 and done.stderr == "STOP: the time could not be read\n"
    rules = check_rules("b0", run={"do": "sigterm", "out": json.dumps({"tasks": [{"taskArn": TASK}], "failures": []})})
    (bench.bin / "date").unlink()
    done = bench.run("setup-check.sh", args_for("b0"), rules)
    assert done.returncode == 143 and done.stderr == (
        "STOP: this script ended early, with status 143, without a STOP or a FAIL of its own (130 and 143 are an "
        "interrupt). Nothing above is a PASS.\n")
    done = bench.run("setup-check.sh", args_for("b0"), check_rules("b0", stack={"out": json.dumps(
        stack_reply(ImageDigest=""))}))
    assert done.stderr.count("STOP: ") == 1 and "ended early" not in done.stderr     # a STOP inside $(...)
    done = bench.run("setup-check.sh", args_for("b0"), check_rules(
        "b0", log={"out": events(PASSING["b0"][:3])}))
    assert done.returncode == 1 and done.stderr == "" and done.stdout.splitlines()[-1].startswith("FAIL: check b0.")


def test_a_line_of_the_log_that_is_not_its_pass_line_is_not_printed_by_a_check(bench):
    """Finding 1, through the launcher: the marker a task printed is in nothing the script
    prints; the line is named by its number and a fixed reason; and the stream's name
    is printed once, to read it by in the console."""
    log = PASSING["b0"][:2] + [f"ws7-setup b0 tmp={MARKER}"] + PASSING["b0"][3:] + [f"Traceback {MARKER}"]
    done = bench.run("setup-check.sh", args_for("b0"), check_rules("b0", log={"out": events(log)}))
    said = done.stdout + done.stderr
    assert done.returncode == 1 and MARKER not in said
    assert "  line 3: not_its_pass_line\n" in done.stdout and "  line 10: extra_line\n" in done.stdout
    assert done.stdout.count("  ok        ") == len(PASSING["b0"]) - 1
    assert done.stdout.count(f"stream ws7/ws7/{'a' * 32} of log group /discharge-eval/ws7") == 1
    done = run_c2(bench, "C2\n", log={"out": events([PASSING["c2"][0], MARKER])})
    said = done.stdout + done.stderr
    assert done.returncode == 1 and MARKER not in said and "  line 2: not_its_pass_line\n" in done.stdout
    assert done.stdout.count(f"stream ws7/ws7/{'a' * 32} of log group /discharge-eval/ws7") == 1


C2_MADE_BY = ["stack", "ledger", "live", "claim", "create", "list_running", "list_stopped", "wait", "describe",
              "log", "log_end", "gone", "delete"]
THERE = {"status": 0, "out": "discharge-eval-ws7-setup-c2-x\n", "err": ""}


@pytest.mark.parametrize("name", C2_MADE_BY)
def test_no_text_of_the_aws_clis_reaches_the_terminal_from_any_call_of_c2(bench, name):
    assert set(C2_MADE_BY) | {"sts_account", "sts_arn"} == {r["name"] for r in c2_rules()}
    change = {name: {"status": 254, "out": "", "err": CLI_SAID}}
    if name == "delete":                                              # it is called only when the schedule is there
        change["gone"] = THERE
    done = run_c2(bench, "C2\n", **change)
    said = done.stdout + done.stderr
    assert done.returncode == 1 and MARKER not in said and "An error occurred" not in said, said
    assert "is not authorized" not in said and "PASS: check c2" not in said
    assert ("[error code: AccessDenied]" in said) is (name in ("stack", "ledger", "live", "claim", "create")), said
    if name != "gone":
        done = run_c2(bench, "C2\n", **{name: {"err": CLI_SAID}}, **({"gone": THERE} if name == "delete" else {}))
        assert MARKER not in done.stdout + done.stderr


def printed_commands(text: str) -> list:
    return [line for line in text.splitlines() if re.search(r"\baws [a-z]", line)]


BY_HAND = re.compile(r"  ws7_guard \$\{ACCOUNT\} && aws scheduler delete-schedule --region eu-west-2 "
                     r"--group-name discharge-eval --name discharge-eval-ws7-setup-c2-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{16}")


def test_every_aws_command_a_launcher_prints_for_the_author_starts_with_the_guard(bench, tmp_path):
    """Codex's round 1, finding 2 (hold (h)). The class: any AWS command the scripts print,
    or the runbook gives, for the author to run by hand without the guard first. C2
    prints its delete-schedule command in two places; both are the one guarded line,
    with `${ACCOUNT}` left as it stands, braced, as the runbook prints the unsubscribe.
    Static, over both launchers; then the lines as they are printed; then one of them
    at an interactive prompt, where it reaches the guard and not `aws`."""
    for name in ("setup-check.sh", "setup-check-c2.sh"):
        text = (ROOT / "infra" / "eval" / name).read_text()
        shown = [line for line in commands(text) if line.startswith(("echo ", "printf ")) and CALLS_AWS.search(line)]
        assert len(shown) == (1 if name == "setup-check-c2.sh" else 0), (name, shown)
        for line in shown:
            assert line.startswith('echo "  ws7_guard \\${ACCOUNT} && aws scheduler delete-schedule '), line
    done = run_c2(bench, "C2\n")
    assert done.returncode == 0
    lines = printed_commands(done.stdout + done.stderr)
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    assert len(lines) == 1 and BY_HAND.fullmatch(lines[0]) and lines[0].endswith("--name " + made), lines
    # The clean-up's own line, when its delete fails: the same guarded command, on stderr.
    done = run_c2(bench, "C2\n", gone=THERE, delete={"status": 254, "out": "", "err": CLI_SAID})
    assert done.returncode == 1
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    again = printed_commands(done.stderr)
    assert len(again) == 1 and BY_HAND.fullmatch(again[0]) and again[0].endswith("--name " + made), done.stderr
    assert f"the clean-up: THE ONE-OFF SCHEDULE {made} MAY STILL EXIST. Delete it:" in done.stderr
    prompt = scripts.Prompt(tmp_path)
    if prompt.zsh is None:
        pytest.skip("zsh is not installed here; the printed command is for the author's Mac")
    pasted = prompt.paste(lines[0] + "\n")
    assert "GUARD-CALLED 000000000000" in pasted.stdout and "TOOL-CALLED" not in pasted.stdout
    bare = prompt.paste(lines[0].replace("ws7_guard ${ACCOUNT} && ", "") + "\n")     # the control: as it was
    assert "TOOL-CALLED aws" in bare.stdout and "GUARD-CALLED" not in bare.stdout


@pytest.mark.parametrize("found, deleted, says", [
    # get-schedule says it is there: AWS made it, although the create reported an error.
    ({"gone": THERE}, True, "was deleted by this script"),
    # get-schedule could not say (any answer but ResourceNotFoundException): deleted all the same.
    ({"gone": {"status": 254, "out": "", "err": CLI_SAID}}, True, "was deleted by this script"),
    ({"gone": {"status": 255, "out": "", "err": ""}}, True, "was deleted by this script"),
    ({"gone": THERE, "delete": {"status": 254, "out": "", "err": (
        "\nAn error occurred (ResourceNotFoundException) when calling the DeleteSchedule operation: no\n")}},
     True, "is not there (DeleteSchedule answered ResourceNotFoundException)"),
    ({"gone": THERE, "delete": {"status": 254, "out": "", "err": CLI_SAID}}, True, "MAY STILL EXIST. Delete it:"),
    # The partner: get-schedule answers ResourceNotFoundException. Nothing to delete, and it says so.
    ({}, False, "is not there (GetSchedule answered ResourceNotFoundException)")])
def test_c2_looks_for_its_schedule_by_name_when_the_create_reported_an_error(bench, found, deleted, says):
    """Codex's round 1, finding 3 (holds (a) and (g): "deleted on any end"). The class: a
    create whose outcome is unknown, treated as not made. create-schedule can report
    an error after AWS made the schedule; it would then fire, run `check` and send an
    email. From just before the create the schedule is POSSIBLY MADE whatever the CLI
    returns: the clean-up looks for it by its own name, deletes it unless get-schedule
    answers ResourceNotFoundException, and says what it found."""
    done = run_c2(bench, "C2\n", create={"status": 254, "err": CLI_SAID}, **found)
    assert done.returncode == 1 and "PASS" not in done.stdout
    assert "STOP: the one-off schedule could not be made, as far as this script was told. IT MAY EXIST ALL THE SAME" \
        in done.stderr
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    looked = bench.did("aws", "scheduler", "get-schedule")[-1]["args"]
    assert looked[looked.index("--name") + 1] == made                  # by its own name
    gone = bench.did("aws", "scheduler", "delete-schedule")
    assert len(gone) == (1 if deleted else 0)
    if deleted:
        assert gone[0]["args"][gone[0]["args"].index("--name") + 1] == made
    assert f"the clean-up: the one-off schedule {made} {says}" in done.stderr \
        or f"the clean-up: THE ONE-OFF SCHEDULE {made} {says}" in done.stderr, done.stderr
    assert not bench.did("aws", "ecs") and MARKER not in done.stdout + done.stderr
    script = (ROOT / "infra" / "eval" / "setup-check-c2.sh").read_text()
    # MAYBE is set before the create, and set back in ONE place: after the schedule is seen gone.
    assert script.count("MAYBE=1\n") == 1 and script.count("MAYBE=0") == 2 and "MADE=" not in script
    assert script.index("MAYBE=1\n") < script.index("aws scheduler create-schedule") < script.index("  MAYBE=0\n")
    assert script.index("if gone; then\n  MAYBE=0\n") > script.index("aws scheduler create-schedule")


def refusal(code: str, operation: str) -> dict:
    """An aws call refused with that code WHILE CALLING THAT OPERATION, as the CLI words it."""
    return {"status": 254, "out": "", "err": f"\nAn error occurred ({code}) when calling the {operation} "
                                             f"operation: {MARKER}\n"}


def test_an_answer_counts_only_from_the_operation_that_was_called(tmp_path):
    """Codex's re-check 1 of PR #13, new finding 2. The CLI's line names the operation it
    was calling. ResourceNotFoundException from GetSchedule says the schedule is not
    there; the same code from a credential provider says the command never reached
    Scheduler. Both the code and the operation are read, and the file must hold that
    one refusal and no other."""
    def said(text):
        return write(tmp_path, "e.txt", text)
    rnf = "ResourceNotFoundException"
    assert launch.answered(said(refusal(rnf, "GetSchedule")["err"]), rnf, "GetSchedule") is True
    assert launch.answered(said(refusal(rnf, "DeleteSchedule")["err"]), rnf, "DeleteSchedule") is True
    for text in (refusal(rnf, "GetRoleCredentials")["err"], refusal(rnf, "AssumeRole")["err"],
                 refusal(rnf, "AssumeRoleWithWebIdentity")["err"], refusal(rnf, "DeleteSchedule")["err"],
                 refusal("AccessDeniedException", "GetSchedule")["err"],
                 refusal(rnf, "GetSchedule")["err"] + refusal(rnf, "GetRoleCredentials")["err"],
                 refusal(rnf, "GetSchedule")["err"] * 2, f"{rnf} GetSchedule", "", "Unable to locate credentials"):
        assert launch.answered(said(text), rnf, "GetSchedule") is False, text
        assert launch.main(["answered", said(text), rnf, "GetSchedule"]) == 1
    assert launch.answered(str(tmp_path / "no-such-file"), rnf, "GetSchedule") is False
    assert launch.main(["answered", said(refusal(rnf, "GetSchedule")["err"]), rnf, "GetSchedule"]) == 0
    # `code` alone cannot tell them apart, which is what the clean-up used at e3dba62 (the control).
    assert launch.code(said(refusal(rnf, "GetRoleCredentials")["err"])) == rnf


@pytest.mark.parametrize("found, deleted, says", [
    # ResourceNotFoundException FROM A CREDENTIAL PROVIDER, during the lookup: not Scheduler's answer.
    # The schedule is not called gone; the delete is tried.
    ({"gone": refusal("ResourceNotFoundException", "GetRoleCredentials")}, True, "was deleted by this script"),
    ({"gone": refusal("ResourceNotFoundException", "AssumeRole")}, True, "was deleted by this script"),
    # ...and during the delete: not "not there". It may still exist, and the command is printed.
    ({"gone": THERE, "delete": refusal("ResourceNotFoundException", "GetRoleCredentials")}, True,
     "MAY STILL EXIST. Delete it:"),
    ({"gone": refusal("ResourceNotFoundException", "GetRoleCredentials"),
      "delete": refusal("ResourceNotFoundException", "GetRoleCredentials")}, True, "MAY STILL EXIST. Delete it:"),
    ({"gone": THERE, "delete": refusal("ResourceNotFoundException", "GetSchedule")}, True,
     "MAY STILL EXIST. Delete it:"),
    # The partners: the operation that was called, answering for itself.
    ({"gone": refusal("ResourceNotFoundException", "GetSchedule")}, False,
     "is not there (GetSchedule answered ResourceNotFoundException)"),
    ({"gone": THERE, "delete": refusal("ResourceNotFoundException", "DeleteSchedule")}, True,
     "is not there (DeleteSchedule answered ResourceNotFoundException)")])
def test_c2s_clean_up_says_not_there_only_on_the_called_operations_own_answer(bench, found, deleted, says):
    """Re-check 1, new finding 2, through the script, after a create whose reply was lost.
    "Not there" is said only when the Scheduler operation that was called answered
    ResourceNotFoundException. The same code from anything else means "may still
    exist": the delete is tried, and if that cannot be confirmed either the guarded
    command is printed again."""
    done = run_c2(bench, "C2\n", create={"status": 254, "err": CLI_SAID}, **found)
    assert done.returncode == 1 and MARKER not in done.stdout + done.stderr
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    gone = bench.did("aws", "scheduler", "delete-schedule")
    assert len(gone) == (1 if deleted else 0)
    line = [text for text in done.stderr.splitlines() if text.startswith("the clean-up: ")]
    assert len(line) == 1 and line[0].endswith(says) and made in line[0], done.stderr
    again = printed_commands(done.stderr)
    assert len(again) == (1 if says.startswith("MAY STILL") else 0)
    if again:
        assert BY_HAND.fullmatch(again[0]) and again[0].endswith("--name " + made)


@pytest.mark.parametrize("sent, status", [("sigterm", 143), ("sigint", 130)])
def test_c2s_clean_up_finishes_when_a_signal_arrives_while_it_runs(bench, sent, status):
    """Re-check 1, new finding 1 ("deleted on any end", holds (a) and (g)). The create's
    reply is lost, so the script stops and its clean-up looks for the schedule. A TERM
    (or an INT) arrives DURING THAT LOOKUP. At e3dba62 the signal's `exit` ended the
    clean-up there, with the schedule found and not deleted: it would have fired. Now
    the signal is deferred while the clean-up runs: the delete is made, the line says
    so, and only then does the script end, with the status the signal asked for."""
    done = run_c2(bench, "C2\n", create={"status": 254, "err": CLI_SAID}, gone=dict(THERE, do=sent))
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    gone = bench.did("aws", "scheduler", "delete-schedule")
    assert len(gone) == 1 and gone[0]["args"][gone[0]["args"].index("--name") + 1] == made, done.stderr
    assert f"the clean-up: the one-off schedule {made} was deleted by this script" in done.stderr
    assert done.returncode == status
    assert bench.names()[-3:] == ["create", "gone", "delete"]
    assert list(bench.work.glob("ws7-check-c2.*")) == []               # and its work folder went too
    # The same signal during the DELETE itself: the delete's answer is still read and said.
    done = run_c2(bench, "C2\n", create={"status": 254, "err": CLI_SAID}, gone=THERE, delete={"do": sent})
    assert done.returncode == status and "was deleted by this script" in done.stderr
    # And before the clean-up, a signal still ends the script at once, through the clean-up.
    done = bench.run("setup-check-c2.sh", C2, c2_rules(list_running={"do": sent, "out": json.dumps({"taskArns": []})},
                                                       gone=THERE), stdin="C2\n")
    assert done.returncode == status and len(bench.did("aws", "scheduler", "delete-schedule")) == 1
    assert not bench.did("aws", "ecs", "describe-tasks")
    script = (ROOT / "infra" / "eval" / "setup-check-c2.sh").read_text()
    assert "trap 'on_signal 130' INT\ntrap 'on_signal 143' TERM\n" in script and "trap 'exit 1" not in script


def test_c2_prints_its_guarded_delete_command_before_the_create(bench):
    """Re-check 1: a kill the script cannot catch (SIGKILL, a closed terminal, power) leaves
    no clean-up. So the one command that deletes this attempt's schedule is on the
    screen BEFORE create-schedule is called, with what it is for; and again whenever
    the clean-up cannot confirm the schedule is gone."""
    done = run_c2(bench, "C2\n", create={"do": "input+sigkill"})
    assert done.returncode == -signal.SIGKILL                          # no clean-up ran: nothing could
    assert "the clean-up" not in done.stderr and not bench.did("aws", "scheduler", "delete-schedule")
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    shown = printed_commands(done.stdout)
    assert len(shown) == 1 and BY_HAND.fullmatch(shown[0]) and shown[0].endswith("--name " + made)
    assert ("check c2: IF THIS SCRIPT STOPS BEFORE A LINE STARTING 'the clean-up:' APPEARS, the schedule may "
            "exist. This deletes it:\n" + shown[0] + "\n") in done.stdout
    script = (ROOT / "infra" / "eval" / "setup-check-c2.sh").read_text()
    order = [script.index(mark) for mark in ('py ahead "$INSTANT" 120', "IF THIS SCRIPT STOPS BEFORE A LINE STARTING",
                                             "\nby_hand\n", "\nMAYBE=1\n", "aws scheduler create-schedule")]
    assert order == sorted(order) and script.count("\nby_hand\n") == 1
    # Not printed when nothing will be made.
    done = bench.run("setup-check-c2.sh", C2, c2_rules(), stdin="no\n")
    assert printed_commands(done.stdout + done.stderr) == []


def test_two_c2_runs_in_one_second_never_share_a_schedules_name(bench):
    """Re-check 1 (round-1 finding 3, changed). The name ended in a time stamp to the
    second, so two invocations in one second had ONE name: the second's create would
    conflict, and its clean-up would then have deleted the first's schedule. The name
    is now unique to each invocation, within Scheduler's 64 characters. Here `date`
    gives the same second every time (the control: the stamps ARE the same)."""
    a_tool(bench, "date", 'echo 20261201T120000Z\n')
    names = []
    for _ in range(3):
        done = run_c2(bench, "C2\n")
        assert done.returncode == 0, done.stderr
        names.append(bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"])
    assert len(set(names)) == 3 and len({name[:44] for name in names}) == 1          # one second, three names
    assert all(name.startswith("discharge-eval-ws7-setup-c2-20261201T120000Z-") for name in names)
    assert all(len(name) == 61 and re.fullmatch(launch.C2_NAME, name) for name in names)


# Every way this script's own create can end in an error, as far as the CLI tells it.
CREATE_OUTCOMES = {
    # THE CORRECTED CASE (the author's ruling, 1 Dec 2026): with a name unique to each invocation, a
    # conflict can only be this invocation's own create reaching Scheduler twice.
    "a conflict from CreateSchedule": (refusal("ConflictException", "CreateSchedule"), "ConflictException"),
    "a conflict from a credential provider": (refusal("ConflictException", "GetRoleCredentials"), "ConflictException"),
    "a quota": (refusal("ServiceQuotaExceededException", "CreateSchedule"), "ServiceQuotaExceededException"),
    "a validation error": (refusal("ValidationException", "CreateSchedule"), "ValidationException"),
    "a refusal": (refusal("AccessDeniedException", "CreateSchedule"), "AccessDeniedException"),
    "a throttle": (refusal("ThrottlingException", "CreateSchedule"), "ThrottlingException"),
    "the service's own error": (refusal("InternalServerException", "CreateSchedule"), "InternalServerException"),
    "a reply that was lost": ({"status": 255, "out": "", "err": "Read timeout on endpoint URL\n"}, "none"),
    "no word at all": ({"status": 254, "out": "", "err": ""}, "none")}
# The create's error handling as it was at a3fba6b, for the control below.
CONFLICT_BRANCH_AS_IT_WAS = (
    'if ! aws scheduler create-schedule --region "$WS7_REGION" --cli-input-json "file://$WORK/once.json" '
    '>/dev/null 2>"$ERR"; then\n'
    '  if py answered "$ERR" ConflictException CreateSchedule; then\n'
    '    MAYBE=2\n'
    '    stop "a schedule of this attempt\'s name already exists, and this script did not make it. Nothing was '
    'made, and nothing is deleted. Run C2 again."\n'
    '  fi\n'
    '  stop "the one-off schedule could not be made. [error code: $(why)]"\n'
    'fi\n')
CREATE_AS_IT_IS = ('aws scheduler create-schedule --region "$WS7_REGION" --cli-input-json "file://$WORK/once.json" '
                   '>/dev/null 2>"$ERR" \\\n')


@pytest.mark.parametrize("outcome", list(CREATE_OUTCOMES))
def test_every_outcome_of_c2s_own_create_is_may_exist_and_the_clean_up_looks(bench, outcome):
    """The author's ruling of 1 Dec 2026, correcting the earlier one on Codex's new finding 2
    (re-check 1). The class: the clean-up treats every outcome of its own create as "may
    exist". A ConflictException from this script's own CreateSchedule was read as "a
    schedule of that name was there already, not this attempt's", and the schedule was
    left alone to fire. Once the name became unique to each invocation, no other run can
    hold it: a conflict can only be this invocation's own create reaching Scheduler
    twice. So NO error code of the create is an answer. Each, with the schedule there:
    the clean-up finds it by name, deletes it and says so. With GetSchedule answering
    ResourceNotFoundException: it says it is not there, and deletes nothing.

    THE CONTROL: the script with the conflict branch it had at a3fba6b, against the same
    stand-ins, leaves the schedule there (and says nothing of a delete)."""
    answer, code = CREATE_OUTCOMES[outcome]
    done = run_c2(bench, "C2\n", create=answer, gone=THERE)
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    assert done.returncode == 1 and MARKER not in done.stdout + done.stderr
    assert ("STOP: the one-off schedule could not be made, as far as this script was told. IT MAY EXIST ALL THE "
            f"SAME: the clean-up below looks for it by its name and says what it found. [error code: {code}]"
            ) in done.stderr, done.stderr
    gone = bench.did("aws", "scheduler", "delete-schedule")
    assert len(gone) == 1 and gone[0]["args"][gone[0]["args"].index("--name") + 1] == made
    looked = bench.did("aws", "scheduler", "get-schedule")[-1]["args"]
    assert looked[looked.index("--name") + 1] == made
    assert f"the clean-up: the one-off schedule {made} was deleted by this script\n" in done.stderr
    assert not bench.did("aws", "ecs")
    # The partner: GetSchedule itself answers that it is not there. Nothing is deleted, and that is said.
    done = run_c2(bench, "C2\n", create=answer)
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    assert not bench.did("aws", "scheduler", "delete-schedule")
    assert (f"the clean-up: the one-off schedule {made} is not there (GetSchedule answered "
            "ResourceNotFoundException)") in done.stderr
    if outcome != "a conflict from CreateSchedule":
        return
    # THE CONTROL: the conflict branch put back as it was. The same stand-ins; the schedule is left.
    script = bench.repo / "infra" / "eval" / "setup-check-c2.sh"
    now = script.read_text()
    assert now.count(CREATE_AS_IT_IS) == 1
    script.write_text(now.replace(CREATE_AS_IT_IS, CONFLICT_BRANCH_AS_IT_WAS + "false \\\n").replace(
        'if [ "$MAYBE" -eq 1 ] && [ -n "$WORK" ] && [ -d "$WORK" ]; then',
        'if [ "$MAYBE" -eq 2 ]; then\n    echo "the clean-up: left alone" >&3\n'
        '  elif [ "$MAYBE" -eq 1 ] && [ -n "$WORK" ] && [ -d "$WORK" ]; then', 1))
    try:
        done = run_c2(bench, "C2\n", create=answer, gone=THERE)
    finally:
        script.write_text(now)
    assert done.returncode == 1 and "the clean-up: left alone" in done.stderr
    assert not bench.did("aws", "scheduler", "delete-schedule") and "gone" not in bench.names()   # never looked


def test_c2_reads_no_answer_from_its_own_creates_error():
    """The same class, held statically. After create-schedule the script reads nothing out
    of the create's error but the code it prints in its STOP: no branch on it. MAYBE is
    only ever 0 or 1, and the clean-up acts on 1."""
    text = (ROOT / "infra" / "eval" / "setup-check-c2.sh").read_text()
    lines = commands(text)
    create = [i for i, line in enumerate(lines) if "aws scheduler create-schedule" in line]
    assert len(create) == 1
    line = lines[create[0]]
    assert line.startswith("aws scheduler create-schedule ") and " || stop \"the one-off schedule could not be made, " \
        "as far as this script was told. IT MAY EXIST ALL THE SAME" in line
    assert "if !" not in line and "ConflictException" not in "\n".join(lines)
    assert sorted(set(re.findall(r"\bMAYBE=([0-9]+)", "\n".join(lines)))) == ["0", "1"]
    assert re.findall(r'"\$MAYBE" -eq ([0-9]+)', "\n".join(lines)) == ["1", "1"]
    assert lines.index("MAYBE=1") == create[0] - 1                     # set just before the create, nothing between


def test_c2_makes_its_instant_after_the_typed_word_and_nothing_unless_it_is_two_minutes_ahead(bench):
    """Finding 3, the second half (Cowork's note at the push, and Codex's gap). The class:
    a time checked once and used after a wait. The instant was made BEFORE the prompt,
    so a slow answer could leave it in the past when the schedule was made. Now it is
    made after the typed C2 (the claim-day listing, which needs it, comes after too);
    and just before create-schedule the script stops, with nothing made, unless the
    instant is still at least two minutes ahead."""
    script = (ROOT / "infra" / "eval" / "setup-check-c2.sh").read_text()
    order = [script.index(mark) for mark in ("IFS= read -r answer", 'INSTANT=$(py c2-schedule', 'DAY=$(py later "$INSTANT"',
                                             'py ahead "$INSTANT" 120', "MAYBE=1\n",
                                             "aws scheduler create-schedule")]
    assert order == sorted(order) and script.count("py c2-schedule") == 1 and script.count("date -u") == 1
    # Not typed: no instant was made, so nothing that needs one was asked.
    done = bench.run("setup-check-c2.sh", C2, c2_rules(), stdin="no\n")
    assert done.returncode == 1 and bench.names() == ["sts_account", "sts_arn", "stack", "ledger", "live"]
    assert "once, at " not in done.stdout and "between 3 and 4 minutes after you type C2" in done.stdout
    # Typed: the instant is three to four minutes after that moment.
    before = datetime.now(timezone.utc)
    done = run_c2(bench, "C2\n")
    assert done.returncode == 0, done.stderr
    instant = launch.parsed(scripts.one_line(done.stdout, "check c2: the schedule's instant is").split()[-1])
    assert timedelta(minutes=3) < instant - before <= timedelta(minutes=4, seconds=RUN_SECONDS)
    # THE CONTROL IS THE HELPER'S OWN ANSWER (tested with a clock, above); here it says no.
    refusing(bench, "ahead", 1)
    done = bench.run("setup-check-c2.sh", C2, c2_rules(), stdin="C2\n")
    assert done.returncode == 1
    assert "STOP: the schedule's instant is no longer at least two minutes ahead. Nothing was made." in done.stderr
    assert bench.names() == ["sts_account", "sts_arn", "stack", "ledger", "live", "claim"]      # no create, no clean-up
    assert "the clean-up" not in done.stderr


def test_c3_stops_after_the_typed_words_if_its_time_no_longer_holds(bench):
    """Codex's round 1, finding 5, through the launcher. After C3-MAY-SPEND is typed the
    helper is asked again about the one time (a function, tested with a clock, above).
    When it refuses, nothing is started. The partner is every passing C3 run."""
    if is_wednesday():
        pytest.skip("C3 refuses to start on a Wednesday (its own rule)")
    refusing(bench, "still")
    done = bench.run("setup-check.sh", args_for("c3"), check_rules("c3"), stdin="C3-MAY-SPEND\n")
    assert done.returncode == 1 and not bench.did("aws", "ecs", "run-task")
    assert "has become a Wednesday (in UTC or in London), or another UTC day, or the time has grown too old" \
        in done.stderr and "Nothing was started. Run C3 again." in done.stderr
    assert "Type C3-MAY-SPEND to start it: " in done.stdout               # it was asked, and answered, first


@pytest.mark.parametrize("change, says", [
    ({"parameter": {"status": 254, "out": "", "err": (
        "\nAn error occurred (ParameterNotFound) when calling the GetParameter operation: \n")}},
     "could not be shown to exist. The probe changes nothing only if it does. Nothing was started. "
     "[error code: ParameterNotFound]"),
    ({"parameter": {"out": "/discharge-eval/ws7/expected/pipeline\n"}}, "could not be shown to exist"),
    ({"parameter": {"out": "None\n"}}, "could not be shown to exist"),
    ({"parameter": {"out": ""}}, "could not be shown to exist"),
    # THE TOPIC MUST BE SHOWN NOT TO EXIST: by the one answer that says so.
    ({"no_topic": {"status": 0, "out": "{}\n", "err": ""}}, "the topic B2's publish probe is aimed at exists"),
    ({"no_topic": {"status": 254, "out": "", "err": (
        "\nAn error occurred (AuthorizationError) when calling the GetTopicAttributes operation: no\n")}},
     "could not be shown not to exist. Nothing was started. [error code: AuthorizationError]"),
    ({"no_topic": {"status": 255, "out": "", "err": "Could not connect to the endpoint URL\n"}},
     "could not be shown not to exist. Nothing was started. [error code: none]")])
def test_b2_is_not_started_unless_the_state_its_probes_rest_on_was_seen(bench, change, says):
    """Codex's round 1, finding 9 (the 26 Nov ruling: every "cannot" changes nothing if the
    permission wrongly exists). The class: a probe whose no-change rests on state
    nobody checked. The parameter write may not overwrite, so it changes nothing only
    if the parameter EXISTS; the publish goes to a topic that does not exist, so it
    changes nothing only if the topic DOES NOT. The launcher sees both, behind the
    guard, before the task, or starts nothing. The partner is the passing B2 run."""
    done = bench.run("setup-check.sh", args_for("b2"), check_rules("b2", **change))
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", "ecs", "run-task")
    assert bench.names()[:2] == ["sts_account", "sts_arn"]                # behind the guard


@pytest.mark.parametrize("alarms, says", [
    (alarms_reply(**{"discharge-eval-NoBaseline": "ALARM"}), "not every one of the 23 alarms B5 looks at is in OK"),
    (alarms_reply(**{"discharge-eval-BreachRunKind1": "INSUFFICIENT_DATA"}), "not every one of the 23 alarms"),
    ({"MetricAlarms": alarms_reply()["MetricAlarms"][:22]}, "or they could not be judged"),
    ({"status": 255}, "the 23 alarms could not be read. Nothing was started.")])
def test_b5_is_not_started_while_one_of_its_alarms_is_not_in_ok(bench, alarms, says):
    """Finding 10, Cowork's addition, through the launcher: before the task, all 23 in OK,
    or nothing is started. A retry of B5 waits for that."""
    change = alarms if "status" in alarms else {"out": json.dumps(alarms)}
    done = bench.run("setup-check.sh", args_for("b5"), check_rules("b5", alarms=dict({"out": ""}, **change)))
    assert done.returncode == 1 and says in done.stderr and "Nothing was started." in done.stderr
    assert not bench.did("aws", "ecs", "run-task") and not bench.did("aws", "cloudwatch", "describe-alarm-history")


# --------------------------------------------------------------------- C2, run

def c2_rules(**change) -> list:
    once = ["scheduler", "get-schedule", "--region", REGION, "--group-name", "discharge-eval", "--name", ANY,
            "--query", "Name", "--output", "text"]
    # As the script makes it: the first whole minute MORE than three minutes ahead.
    made_at = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=4)
    instant = made_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    task = started(instant, (made_at + timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%S+00:00"))
    rules = [dict(r) for r in scripts.GUARD_RULES] + [
        rule("stack", "aws", ["cloudformation", "describe-stacks", "--region", REGION, "--stack-name",
                              "discharge-eval", "--output", "json"], json.dumps(stack_reply())),
        rule("ledger", "aws", listing("ws7/ledger/"), json.dumps(LEDGER_EMPTY)),
        rule("live", "aws", ["scheduler", "get-schedule", "--region", REGION, "--group-name", "discharge-eval",
                             "--name", "discharge-eval-ws7-check", "--output", "json"], json.dumps(live_check())),
        rule("claim", "aws", listing(ANY), json.dumps({"KeyCount": 0, "IsTruncated": False})),
        rule("create", "aws", ["scheduler", "create-schedule", "--region", REGION, "--cli-input-json", ANY],
             do="input"),
        rule("list_running", "aws", ["ecs", "list-tasks", "--region", REGION, "--cluster", "discharge-eval",
                                     "--desired-status", "RUNNING", "--output", "json"],
             json.dumps({"taskArns": [TASK]})),
        rule("list_stopped", "aws", ["ecs", "list-tasks", "--region", REGION, "--cluster", "discharge-eval",
                                     "--desired-status", "STOPPED", "--output", "json"],
             json.dumps({"taskArns": []})),
        rule("wait", "aws", ["ecs", "wait", "tasks-stopped", "--region", REGION, "--cluster", "discharge-eval",
                             "--tasks", TASK]),
        rule("describe", "aws", ["ecs", "describe-tasks", "--region", REGION, "--cluster", "discharge-eval",
                                 "--tasks", TASK, "--output", "json"],
             json.dumps({"tasks": [dict(stopped_reply({"taskArn": TASK})["tasks"][0], **task)]})),
        rule("log", "aws", stream(TASK), events(PASSING["c2"])),
        rule("log_end", "aws", stream(TASK, END), events([])),
        rule("gone", "aws", once, "", 254, err="An error occurred (ResourceNotFoundException) when calling "
                                              "the GetSchedule operation: Schedule does not exist.\n"),
        rule("delete", "aws", ["scheduler", "delete-schedule", "--region", REGION, "--group-name",
                               "discharge-eval", "--name", ANY]),
    ]
    assert set(change) <= {r["name"] for r in rules}, change
    for r in rules:
        r.update(change.get(r["name"], {}))
    return rules


C2 = ["--account", ACCOUNT]
RUN_SECONDS = 60                                     # far more than a run against the stand-ins takes


# How far from the end of a minute a run of the C2 launcher starts, in seconds (run_c2's plan,
# and every run on the bench). THE RULE (the CSO's ruling 4 on Codex re-check 3, and the
# follow-on ruling of 6 Dec 2026): at least ten times the LONGER of two times measured across the
# C2 tests, and at least 10 seconds.
#
# 1. From run_c2's plan to the script's own reading of the clock. MEASURED on 6 Dec 2026, on the
#    author's Mac, over every run run_c2 makes in this file (90 runs, 87 of which reached the
#    script's reading; the clock was read as each plan was made and again inside the helper's
#    `c2-schedule`, in a scratch copy): shortest 0.883 s, middle 1.220 s, LONGEST 1.732 s, with
#    other test runs going on the same machine, which makes these longer and not shorter.
# 2. The bracket: between the two stand-in calls on either side of the script's reading of its
#    clock (the read of the live schedule, and the claims listing), which c2_keeps_to_its_own_record
#    needs in one minute. MEASURED on 6 Dec 2026, on the same Mac, over every run of the launcher
#    in this file that reached its claims listing (96 runs, run_c2's and the direct ones; the
#    file run alone, in a scratch copy): shortest 0.360 s, middle 0.384 s, LONGEST 0.709 s.
#
# The longer is 1.732 s; ten times it is 17.32 s.
C2_SLOWEST_MEASURED = 1.732
C2_WIDEST_BRACKET_MEASURED = 0.709
C2_MARGIN = 20


def a_pause(seconds: float) -> None:
    time.sleep(seconds)


def well_inside_a_minute(seconds: int = C2_MARGIN) -> None:
    """Wait, for at most `seconds`, until the clock is not within `seconds` of the end of a
    minute. A plan made then, and a script that reads its own clock within `seconds` of it,
    are in the same minute."""
    while datetime.now(timezone.utc).second >= 60 - seconds:
        a_pause(0.2)


def a_plan_made(monkeypatch, behind: timedelta) -> list:
    """The FIRST plan run_c2 makes is made from a clock `behind` behind (ahead, if negative);
    any later plan is made as usual. The script's clock is never moved: it reads the
    machine's. So the first run's instant is `behind` AFTER its plan's, which is all that
    run_c2, and the script's poll for its task, can see of a schedule made that much late.
    Returns the list of the moments, on the machine's clock, at which plans were made."""
    module = sys.modules[__name__]
    real_rules, real_datetime, plans = c2_rules, datetime, []

    class Moved(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime.now(tz) - behind

    def rules(**change):
        plans.append(real_datetime.now(timezone.utc))
        if len(plans) > 1:
            return real_rules(**change)
        monkeypatch.setattr(module, "datetime", Moved)
        try:
            return real_rules(**change)
        finally:
            monkeypatch.setattr(module, "datetime", real_datetime)

    monkeypatch.setattr(module, "c2_rules", rules)
    return plans


def run_c2(bench, stdin: str, how=None, **change):
    """Run the C2 script ONCE against a fresh plan, and return that run whatever it did.

    THE STAND-IN'S TASK CARRIES "now, to the minute, plus four", and so does the script,
    each from its own reading of the clock. If a minute began between the two readings the
    two would differ by a minute and the run would say nothing about the script. So the
    plan is made only when the clock is WELL INSIDE a minute: by C2_MARGIN seconds, which is
    at least ten times the longest time measured from the plan to the script's reading. A
    minute cannot then begin between the two unless the run is that slow.

    THERE IS NO SECOND RUN (the CSO's decision B on Codex re-check 3). Until then a run whose
    instant was not the plan's, or that the script stopped on its two-minute rule, was made
    again when this file's clock seemed to explain it; in two rounds Codex found a wrong
    script that passed that way. Two kinds of run now FAIL their test and say nothing about
    the script: a run slower than C2_MARGIN between the plan and the script's reading, and
    a run the script stops on its two-minute rule because the machine slept. Either is a
    false failure, never a false pass: run the file again.

    `how` makes the task's time wrong on purpose: "start" (the task's own start) or "naive"
    (no zone)."""
    well_inside_a_minute()
    bench.planned_inside = True                                       # the bench's own wait is not made again, after the plan
    rules = c2_rules(**change)
    described = next(r for r in rules if r["name"] == "describe")
    if how and described["out"].strip():                              # (a test may have made that read fail)
        task = json.loads(described["out"])["tasks"][0]
        command = task["overrides"]["containerOverrides"][0]["command"]
        if how == "start":
            command[-1] = task["createdAt"][:19] + "Z"
        elif how == "naive":
            command[-1] = command[-1][:-1]
        if "describe" not in change:
            described["out"] = json.dumps({"tasks": [task]}) + "\n"
    return bench.run("setup-check-c2.sh", C2, rules, stdin=stdin)


# ---- Codex re-check 3 (the CSO's ruling 4, decision B): run_c2 makes ONE run ---------------------

def test_run_c2_makes_one_run_and_never_another():
    """Decision B: in two rounds Codex found a way the helper's re-runs let a wrong script
    pass. There are none now. run_c2 waits until the clock is well inside a minute, makes
    its plan, makes its run, and returns it, whatever the script did."""
    code = "\n".join(line.split("#")[0] for line in inspect.getsource(run_c2).split('"""')[2].splitlines())
    assert code.count("bench.run(") == 1, "more than one place makes a run"
    assert "continue" not in code and "while " not in code and "range(" not in code
    assert not re.search(r"^\s*for ", code, flags=re.M), "a loop"
    assert "datetime.now" not in code, "run_c2 reads the clock: nothing a reading says may decide a run now"
    assert code.index("well_inside_a_minute()") < code.index("c2_rules(") < code.index("bench.run(")


def test_the_margin_is_ten_times_the_slowest_run_measured_and_at_least_ten_seconds():
    assert C2_MARGIN >= 10 and C2_MARGIN >= 10 * max(C2_SLOWEST_MEASURED, C2_WIDEST_BRACKET_MEASURED)
    assert inspect.signature(well_inside_a_minute).parameters["seconds"].default == C2_MARGIN


def test_run_c2_makes_its_plan_only_when_well_inside_a_minute(bench, monkeypatch):
    """What the straddle reproduction now is. THE CLASS: a plan made so late in a minute that
    the script reads its own clock in the next one. Here this file's clock is in the last
    second of a minute when run_c2 is called (a plan made then is a minute behind the
    script's, and the run stops with no task seen: the failure CI showed on 5 Dec 2026).
    run_c2 waits; the wait is this test's own stand-in, which lets the minute begin at once;
    the plan is made after it, and the run passes. The helper at 1877bf9 did not wait, made
    its plan in that last second, and returned the stopped run."""
    module = sys.modules[__name__]
    real_datetime, real_rules, plans = datetime, c2_rules, []
    well_inside_a_minute(C2_MARGIN + 5)                # the machine's clock begins no minute of its own meanwhile
    assert bench.planned_inside is False
    last_second = {"now": True}

    class LastSecond(real_datetime):
        @classmethod
        def now(cls, tz=None):
            real = real_datetime.now(tz)
            return real.replace(second=0, microsecond=0) - timedelta(seconds=1) if last_second["now"] else real

    def the_minute_begins(_seconds):
        last_second["now"] = False

    def rules(**change):
        plans.append(last_second["now"])
        return real_rules(**change)

    monkeypatch.setattr(module, "datetime", LastSecond)
    monkeypatch.setattr(module, "a_pause", the_minute_begins)
    monkeypatch.setattr(module, "c2_rules", rules)
    done = run_c2(bench, "C2\n")
    assert plans == [False], "a plan was made in the last second of a minute, or more than one plan was made"
    assert done.returncode == 0 and "PASS: check c2" in done.stdout, done.stdout + done.stderr


def a_clock_in_the_last_second(monkeypatch, until: str) -> list:
    """This file's clock reads the last second of the minute before, until `until`: "the
    wait" (the stand-in for the pause lets the minute begin at once, and from then on the
    clock reads ten seconds into the minute, so that no later wait depends on where the
    machine's clock is) or "the plan" (the clock is right until the first plan has been
    made, and in the last second after it). The machine's clock, which the script reads,
    is not moved. Returns the list of the moments at which the wait paused."""
    module = sys.modules[__name__]
    real_datetime, real_rules, paused = datetime, c2_rules, []
    last_second = {"now": until == "the wait", "inside": False}

    class LastSecond(real_datetime):
        @classmethod
        def now(cls, tz=None):
            real = real_datetime.now(tz)
            if last_second["now"]:
                return real.replace(second=0, microsecond=0) - timedelta(seconds=1)
            return real.replace(second=10, microsecond=0) if last_second["inside"] else real

    def the_minute_begins(_seconds):
        paused.append(time.time())
        last_second["now"] = False
        last_second["inside"] = until == "the wait"

    def rules(**change):
        made = real_rules(**change)
        if until == "the plan":
            last_second["now"] = True
        return made

    monkeypatch.setattr(module, "datetime", LastSecond)
    monkeypatch.setattr(module, "a_pause", the_minute_begins)
    monkeypatch.setattr(module, "c2_rules", rules)
    return paused


def test_a_direct_run_of_the_c2_script_starts_well_inside_a_minute(bench, monkeypatch):
    """The follow-on ruling of 6 Dec 2026. Not only run_c2: any run of the C2 launcher on
    this bench waits until the clock is well inside a minute before it starts, so that no
    minute can begin between the two stand-in calls the check brackets the script's
    reading with. Here this file's clock is in the last second of a minute when the
    script is run directly: the wait is made, and made BEFORE the script's first call. A
    second run, with the clock well inside a minute, does not wait."""
    well_inside_a_minute(C2_MARGIN + 5)
    plan = c2_rules()
    paused = a_clock_in_the_last_second(monkeypatch, "the wait")
    done = bench.run("setup-check-c2.sh", C2, plan, stdin="C2\n")
    assert done.returncode == 0 and "PASS: check c2" in done.stdout, done.stdout + done.stderr
    assert len(paused) == 1 and paused[0] <= bench.calls[0]["at"], "the run did not wait, or the script was started first"
    done = bench.run("setup-check-c2.sh", C2, plan, stdin="no\n")
    assert done.returncode == 1 and len(paused) == 1, "a run already well inside a minute waited"


def test_the_benchs_wait_never_falls_between_run_c2s_plan_and_its_run(bench, monkeypatch):
    """run_c2 waits BEFORE its plan. If the bench waited again after the plan, the plan
    would be a minute old when the script read its clock. Here this file's clock moves
    into the last second of a minute just after the plan is made: the bench does not wait
    (run_c2 has said its plan was made well inside a minute), and the run passes."""
    well_inside_a_minute(C2_MARGIN + 5)
    paused = a_clock_in_the_last_second(monkeypatch, "the plan")
    done = run_c2(bench, "C2\n")
    assert paused == [], "the bench waited between run_c2's plan and its run"
    assert done.returncode == 0 and "PASS: check c2" in done.stdout, done.stdout + done.stderr
    assert bench.planned_inside is False                              # said once, for one run


# THE CONTROLS: faults that must FAIL their run. Each is in the first run only, so a helper that
# makes a run again passes it and fails here.

@pytest.mark.parametrize("behind, says", [
    (timedelta(minutes=2), "no task from the one-off schedule was seen"),
    (timedelta(minutes=1), "no task from the one-off schedule was seen"),
    (timedelta(minutes=-1), "check c2: the schedule's instant is")],
    ids=["two minutes late", "one minute late", "one minute early"])
def test_a_schedule_made_in_the_wrong_minute_fails_its_run(bench, monkeypatch, behind, says):
    """Codex re-check 2 finding 7 and re-check 3 finding 4. The first schedule is made two
    minutes late, one minute late or one minute early (the plan is moved; the script's clock
    is the machine's). The one run fails. Early, the script finds the task, prints "the
    schedule's instant is" and fails the time it was given; late, it finds no task."""
    plans = a_plan_made(monkeypatch, behind)
    done = run_c2(bench, "C2\n")
    assert len(plans) == 1, "the run was made again"
    assert done.returncode == 1 and "PASS: check c2" not in done.stdout, done.stdout + done.stderr
    assert says in done.stdout + done.stderr


def test_a_two_minute_stop_fails_its_run(bench, monkeypatch):
    """The script says, on its first run only, that its instant is no longer two minutes
    ahead (the stand-in for the helper's `ahead` says no once). The one run fails. On a
    machine that really slept, this is a false failure and the file is run again; it is
    never a false pass."""
    refusing(bench, "ahead", 1, once=True)
    plans = a_plan_made(monkeypatch, timedelta(0))
    done = run_c2(bench, "C2\n")
    assert len(plans) == 1, "the run was made again"
    assert done.returncode == 1 and "no longer at least two minutes ahead" in done.stderr, done.stdout + done.stderr


def test_a_schedule_a_minute_late_fails_its_run_when_a_minute_begins_during_the_poll(bench, monkeypatch):
    """Codex re-check 3, finding 4, as Codex made it: the first schedule one minute late, and
    the machine's clock begins a minute while the script polls for its task. (The stand-in
    `sleep` really waits for the next minute, once, so this test takes up to a minute.) The
    helper at 94ab599 saw a minute begin and an instant one minute on, called it a straddle,
    made the run again and passed. The one run fails."""
    date, sleep = real("date"), real("sleep")
    a_tool(bench, "sleep", f'if [ ! -e "$0.waited" ]; then : > "$0.waited"; m=$({date} -u +%M)\n'
                           f'  while [ "$({date} -u +%M)" = "$m" ]; do {sleep} 0.2; done\nfi\nexit 0\n')
    plans = a_plan_made(monkeypatch, timedelta(minutes=1))
    done = run_c2(bench, "C2\n")
    after = datetime.now(timezone.utc)
    assert len(plans) == 1, "the run was made again"
    assert plans[0].replace(second=0, microsecond=0) != after.replace(second=0, microsecond=0), "no minute began during the run"
    assert done.returncode == 1 and "PASS: check c2" not in done.stdout, done.stdout + done.stderr
    assert "no task from the one-off schedule was seen" in done.stdout + done.stderr


# ---- Codex re-check 4 (the CSO's ruling 2): every run of the C2 script is checked against the
# ---- script's OWN record: what it printed, what it asked Scheduler for, and when.

def a_script_changed(bench, old: str, new: str, file: str = "setup-check-c2.sh") -> None:
    """Change the bench's own copy of the C2 launcher, or of its helper (never the
    repository's): a fault, made on purpose, in the script under test."""
    path = bench.repo / "infra" / "eval" / file
    text = path.read_text()
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new))


@pytest.mark.parametrize("how", ["start", "naive"])
def test_a_script_that_prints_the_tasks_time_as_the_schedules_fails_the_check(bench, how):
    """Codex re-check 4, finding 3. The script prints the time the TASK was given where it
    says "the schedule's instant is". With a task whose time is wrong (its own start, or no
    zone) the two lines then agree with each other, and the script still refuses the task,
    so no test of a refusal noticed. The helper at 3ef9369 did: it compared that line with
    its plan. Now the line is held to the instant the script asked Scheduler for."""
    a_script_changed(bench, 'echo "check c2: the schedule\'s instant is            $INSTANT"',
                     'echo "check c2: the schedule\'s instant is            $LITERAL"')
    # Read as the base read it (re-check 5), the "no zone" case's line ends "(not a time with a
    # zone)", whose last field does not parse: the run fails one step earlier, on that.
    with pytest.raises(AssertionError, match="is not the instant it asked for|does not parse"):
        run_c2(bench, "C2\n", how)
    assert bench.last.returncode == 1                                 # the script did refuse the task: that was never in doubt


def test_a_script_that_asks_for_two_minutes_fails_the_check_though_a_pause_hides_it_from_the_plan(bench, monkeypatch):
    """Codex re-check 4, finding 2. The script asks for two minutes where its rule is three,
    so its instant is a minute early. If a minute passes between the plan and the script's
    reading of its clock (Codex paused the run for 39 seconds across a boundary), the early
    instant IS the plan's, the task is found with the right time, and the script passes.
    The pause is made here by a plan that is a minute old. The run is held to the script's
    own rule, from the minute the script itself read its clock in: plus four, exactly."""
    a_script_changed(bench, "MINUTES=3\n", "MINUTES=2\n")
    plans = a_plan_made(monkeypatch, timedelta(minutes=1))
    with pytest.raises(AssertionError, match="is not four minutes after the minute"):
        run_c2(bench, "C2\n")
    assert len(plans) == 1
    assert bench.last.returncode == 0 and "PASS: check c2" in bench.last.stdout, "the script was meant to pass here: that is the fault"


def test_a_script_that_asks_scheduler_for_another_instant_than_it_prints_fails_the_check(bench):
    """The third member of finding 3's class: what the script PRINTS is right and what it
    ASKS FOR is a minute later (the fault is in the bench's copy of the helper that writes
    the request). The stand-in task comes at the printed instant, so the script passes.
    The request the stand-in captured is held to the printed instant."""
    a_script_changed(bench, '"ScheduleExpression": "at(" + local.strftime("%Y-%m-%dT%H:%M:%S") + ")"',
                     '"ScheduleExpression": "at(" + (local + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S") + ")"',
                     file="checks/launch.py")
    with pytest.raises(AssertionError, match="is not the instant it asked for"):
        run_c2(bench, "C2\n")
    assert bench.last.returncode == 0 and "PASS: check c2" in bench.last.stdout, "the script was meant to pass here: that is the fault"


# ---- Codex re-check 5 (the CSO's rulings 2 and 3 of 7 Dec 2026) ----------------------------------

@pytest.mark.parametrize("how", ["start", None], ids=["the task's own start", "the right time"])
def test_a_second_instant_line_after_a_tab_fails_the_check(bench, how):
    """Codex re-check 5, finding 4 (hold (g)): the script prints a time after a TAB where it
    says "the schedule's instant is", and then the right line. The check counted only lines
    with spaces before the value, so it read the second line alone. 3ef9369's helper read the
    value as the last field of every line that starts so, whatever the whitespace, and caught
    it. Now a second line of the kind fails the run, whatever it says."""
    a_script_changed(bench, 'echo "check c2: the schedule\'s instant is            $INSTANT"',
                     'echo "check c2: the schedule\'s instant is\t$LITERAL"\n'
                     'echo "check c2: the schedule\'s instant is            $INSTANT"')
    with pytest.raises(AssertionError, match="more than one line"):
        run_c2(bench, "C2\n", how)


def test_one_instant_line_after_a_tab_is_read_and_held_to_the_request(bench):
    """The same line alone, after a tab, with the task's own start in it: it is read, and it is
    not the instant the script asked for."""
    a_script_changed(bench, 'echo "check c2: the schedule\'s instant is            $INSTANT"',
                     'echo "check c2: the schedule\'s instant is\t$LITERAL"')
    with pytest.raises(AssertionError, match="is not the instant it asked for"):
        run_c2(bench, "C2\n", "start")


@pytest.mark.parametrize("old, new, says", [
    ('echo "check c2: the schedule\'s instant is            $INSTANT"',
     'echo "check c2: the schedule\'s instant is            ${INSTANT}x"', "does not parse"),
    ('echo "check c2: the one-off schedule $NAME runs the live check schedule\'s own target, once, at $INSTANT"',
     'echo "check c2: the one-off schedule $NAME runs the live check schedule\'s own target, once, at $INSTANT"\n'
     'echo "check c2: the one-off schedule $NAME runs the live check schedule\'s own target, once, at $INSTANT"',
     "more than one line"),
], ids=["a value that does not parse", "the announcing line twice"])
def test_a_diagnostic_line_that_cannot_be_one_fails_the_check(bench, old, new, says):
    a_script_changed(bench, old, new)
    with pytest.raises(AssertionError, match=says):
        run_c2(bench, "C2\n")


# ---- Codex re-check 6 (the CSO's ruling 1 of 7 Dec 2026) -------------------------------------------

C2_VERDICT_FAIL = '[ "$VERDICT" = the_schedules_own_instant ] || fail "the scheduled time is not the schedule\'s own instant: $VERDICT"'
C2_TWO_MINUTE_STOP = 'stop "the schedule\'s instant is no longer at least two minutes ahead. Nothing was made. Run C2 again."'


@pytest.mark.parametrize("how", ["start", "naive"], ids=["the task's own start", "a time with no zone"])
def test_a_run_that_says_nothing_was_made_after_its_create_fails_the_check(bench, how):
    """Codex re-check 6, finding 1 (hold (g), since the base caught it): the script made its
    schedule, and then said the two-minute stop, "Nothing was made. Run C2 again." (the fault:
    the verdict's `fail` after the create replaced by that stop). 3ef9369's helper made a run
    that said the two-minute stop again, four times, and raised; at 74db9cc nothing looked.
    Every "Nothing was made." of the script comes before its create, so a run that says it
    and asked for a schedule is the script's fault."""
    a_script_changed(bench, C2_VERDICT_FAIL, '[ "$VERDICT" = the_schedules_own_instant ] || ' + C2_TWO_MINUTE_STOP)
    with pytest.raises(AssertionError, match="nothing was made"):
        run_c2(bench, "C2\n", how)
    assert len(bench.did("aws", "scheduler", "create-schedule")) == 1


def test_another_nothing_was_made_moved_after_the_create_fails_the_check(bench):
    """The same for any other stop that says "Nothing was made.": here the claims listing's,
    put where the script stops because no task was seen (the RUNNING list is empty)."""
    a_script_changed(bench, '[ -n "$TASK" ] || stop "no task from the one-off schedule was seen in ten minutes.',
                     '[ -n "$TASK" ] || stop "the claims could not be listed. Nothing was made." || stop "no task from the one-off schedule was seen in ten minutes.')
    with pytest.raises(AssertionError, match="nothing was made"):
        run_c2(bench, "C2\n", list_running={"out": json.dumps({"taskArns": []})})


def test_the_genuine_two_minute_stop_made_nothing_and_passes_the_check(bench):
    """The control: the guard refuses before the create, as it does on a machine that slept.
    The run says "Nothing was made.", asked for no schedule, and the check holds."""
    refusing(bench, "ahead", 1)
    done = run_c2(bench, "C2\n")
    assert done.returncode == 1 and "no longer at least two minutes ahead. Nothing was made." in done.stderr
    assert bench.did("aws", "scheduler", "create-schedule") == []


# ---- Codex re-check 7 (the CSO's rulings 1 and 2 of 7 Dec 2026) ----------------------------------------

C2_GUARD_SAYS = "the schedule's instant is no longer at least two minutes ahead. Nothing was made. Run C2 again."
C2_LEDGER_STOP = 'listing ws7/ledger/ "$WORK/ledger.json" || stop "the ledger prefix could not be listed. Nothing was made. [error code: $(why)]"'
C2_LEDGER_REFUSED = refusal("AccessDenied", "ListObjectsV2")
C2_NO_TASK_STOP = '[ -n "$TASK" ] || stop "no task from the one-off schedule was seen in ten minutes.'
C2_EITHER = "nothing was made|two-minute guard"


def test_the_guard_message_with_a_line_break_after_the_create_fails_the_check(bench):
    """Codex re-check 7, finding 1, its first case (hold (g)): after the create, a failure prints the
    guard's whole message with a line break between "was" and "made.". The bench captured one create,
    and the operator was told to run C2 again. 3ef9369's helper saw the guard's words, made the run
    again four times and raised; at d361704 the check read "Nothing was made." only on one line."""
    a_script_changed(bench, C2_VERDICT_FAIL, '[ "$VERDICT" = the_schedules_own_instant ] || '
                     'stop "the schedule\'s instant is no longer at least two minutes ahead. Nothing was\nmade. Run C2 again."')
    with pytest.raises(AssertionError, match=C2_EITHER):
        run_c2(bench, "C2\n", "start")
    assert len(bench.did("aws", "scheduler", "create-schedule")) == 1


def test_the_guard_message_where_the_guard_did_not_refuse_fails_the_check(bench):
    """Codex re-check 7, finding 1, its second case: the ledger listing is refused, and its stop prints
    the guard's whole message before any instant was made. Nothing was made, so re-check 6's check
    held; but the operator was told to retry for a timing problem. 3ef9369's helper made the run
    again on the guard's words, four times, and raised."""
    a_script_changed(bench, C2_LEDGER_STOP, 'listing ws7/ledger/ "$WORK/ledger.json" || ' + C2_TWO_MINUTE_STOP)
    with pytest.raises(AssertionError, match="two-minute guard"):
        run_c2(bench, "C2\n", ledger=C2_LEDGER_REFUSED)
    assert bench.did("aws", "scheduler", "create-schedule") == []


def test_the_guard_message_with_a_break_inside_its_words_fails_the_check(bench):
    """The same with a line break and a tab inside "two minutes": any run of spaces, tabs or newlines
    counts as one space (the CSO's ruling 1 of 7 Dec 2026)."""
    a_script_changed(bench, C2_LEDGER_STOP, 'listing ws7/ledger/ "$WORK/ledger.json" || '
                     'stop "the schedule\'s instant is no longer at least two\n\tminutes ahead. Nothing was made. Run C2 again."')
    with pytest.raises(AssertionError, match="two-minute guard"):
        run_c2(bench, "C2\n", ledger=C2_LEDGER_REFUSED)


def test_nothing_was_made_with_a_break_inside_it_after_the_create_fails_the_check(bench):
    """The whitespace rule for "Nothing was made.": two spaces and a line break inside it, in another
    stop moved after the create (no task was seen)."""
    a_script_changed(bench, C2_NO_TASK_STOP, '[ -n "$TASK" ] || stop "the claims could not be listed. Nothing  was\nmade." || '
                     'stop "no task from the one-off schedule was seen in ten minutes.')
    with pytest.raises(AssertionError, match="nothing was made"):
        run_c2(bench, "C2\n", list_running={"out": json.dumps({"taskArns": []})})


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_the_guard_message_after_the_create_fails_the_check_on_either_stream(bench, stream):
    """The CSO's ruling 2 of 7 Dec 2026 (Codex re-check 7, finding 2): one after-create reproduction,
    once on stdout and once on stderr (the script's fd 3), so that a check that reads only one stream
    fails here."""
    say = 'echo "' + C2_GUARD_SAYS + '"' + (" >&3" if stream == "stderr" else "")
    a_script_changed(bench, C2_VERDICT_FAIL, '[ "$VERDICT" = the_schedules_own_instant ] || { ' + say + '; exit 1; }')
    with pytest.raises(AssertionError, match=C2_EITHER):
        run_c2(bench, "C2\n", "start")
    other = "stderr" if stream == "stdout" else "stdout"
    assert C2_GUARD_SAYS in getattr(bench.last, stream) and C2_GUARD_SAYS not in getattr(bench.last, other)
    assert len(bench.did("aws", "scheduler", "create-schedule")) == 1


def test_the_guard_message_counts_only_from_a_refusal_in_that_run(bench):
    """The bench set the guard to refuse, but this run never reached it: the ledger listing's stop,
    refused first, prints the guard's message."""
    refusing(bench, "ahead", 1)
    a_script_changed(bench, C2_LEDGER_STOP, 'listing ws7/ledger/ "$WORK/ledger.json" || ' + C2_TWO_MINUTE_STOP)
    with pytest.raises(AssertionError, match="did not refuse in this run"):
        run_c2(bench, "C2\n", ledger=C2_LEDGER_REFUSED)


def test_a_refusal_in_an_earlier_run_does_not_count_for_a_later_one(bench):
    """The record is of THAT run: on one bench the guard refuses in a first run (the genuine stop);
    in a second run the ledger listing's stop prints the guard's message, and the guard was never
    reached. Added with the fix, for its record; it fails with the check of d361704 too."""
    refusing(bench, "ahead", 1)
    first = run_c2(bench, "C2\n")
    assert first.returncode == 1 and C2_GUARD_SAYS in " ".join(first.stderr.split())
    a_script_changed(bench, C2_LEDGER_STOP, 'listing ws7/ledger/ "$WORK/ledger.json" || ' + C2_TWO_MINUTE_STOP)
    with pytest.raises(AssertionError, match="did not refuse in this run"):
        run_c2(bench, "C2\n", ledger=C2_LEDGER_REFUSED)


def test_the_guard_message_with_a_schedule_made_fails_the_check(bench):
    """The guard refuses and says its words (here without "Nothing was made."), and the script makes
    its schedule all the same."""
    refusing(bench, "ahead", 1)
    a_script_changed(bench, C2_TWO_MINUTE_STOP, 'echo "the schedule\'s instant is no longer at least two minutes ahead." >&3')
    with pytest.raises(AssertionError, match="two-minute guard's message, and it had asked"):
        run_c2(bench, "C2\n")
    assert len(bench.did("aws", "scheduler", "create-schedule")) == 1


def a_record(bench, tmp_path, at: datetime, expression: str | None = None, more: str = ""):
    """A run's record, made by hand at an explicit time: the stand-in calls on either side of
    the script's reading of its clock, the create-schedule request (the launcher's own, from
    launch.c2_schedule at that time, or with `expression` in its place) and the line that
    announces it. Returns (the run, the request)."""
    name = f"discharge-eval-ws7-setup-c2-{at:%Y%m%dT%H%M%SZ}-0123456789abcdef"
    made, instant = c2_made(tmp_path, live_check(), name=name, now=at)
    if expression is not None:
        made = dict(made, ScheduleExpression=expression)
    bench.calls = [
        {"tool": "aws", "args": ["scheduler", "get-schedule"], "rule": "live", "at": at.timestamp() - 0.2},
        {"tool": "aws", "args": ["s3api", "list-objects-v2"], "rule": "claim", "at": at.timestamp() + 0.2},
        {"tool": "aws", "args": ["scheduler", "create-schedule"], "rule": "create", "input": made, "at": at.timestamp() + 0.4},
    ]
    said = (f"Type C2 to make it: check c2: the one-off schedule {name} runs the live check schedule's own target, "
            f"once, at {instant}\n") + more
    return subprocess.CompletedProcess(["setup-check-c2.sh"], 0, said, ""), made


def test_at_the_spring_change_a_local_time_that_does_not_exist_is_refused(bench, tmp_path):
    """Codex re-check 5, finding 3 (P2 under decision D; fixed here). On 29 Mar 2026 Paris
    goes from 02:00 to 03:00, so 02:30 does not exist there. The instant 01:30 UTC is 03:30 in
    Paris, and that is what the launcher asks for. A request for 02:30 was read back as 01:30
    UTC and accepted. The request is now compared as the string the instant gives in its zone."""
    at = datetime(2026, 3, 29, 1, 26, 10, tzinfo=timezone.utc)
    done, made = a_record(bench, tmp_path, at)
    assert made["ScheduleExpression"] == "at(2026-03-29T03:30:00)" and made["ScheduleExpressionTimezone"] == "Europe/Paris"
    c2_keeps_to_its_own_record(bench, done)                           # the launcher's own: accepted
    done, _ = a_record(bench, tmp_path, at, "at(2026-03-29T02:30:00)")
    with pytest.raises(AssertionError, match="is not the instant it asked for"):
        c2_keeps_to_its_own_record(bench, done)


def test_at_the_autumn_change_the_launchers_own_request_is_accepted(bench, tmp_path):
    """On 25 Oct 2026 Paris goes from 03:00 back to 02:00, so 02:30 happens twice. The instant
    01:30 UTC is the second 02:30, and the launcher asks for at(…02:30:00). Read back, that
    string was taken as the FIRST 02:30 (00:30 UTC), and the launcher's correct request was
    refused. (Which of the two Scheduler fires at is a question for the C2 script: a WS7
    follow-up.)"""
    at = datetime(2026, 10, 25, 1, 26, 10, tzinfo=timezone.utc)
    done, made = a_record(bench, tmp_path, at)
    assert made["ScheduleExpression"] == "at(2026-10-25T02:30:00)"
    c2_keeps_to_its_own_record(bench, done)


def test_on_an_ordinary_day_the_request_is_the_instant_in_its_zone_and_nothing_else(bench, tmp_path):
    at = datetime(2026, 11, 30, 14, 0, 40, tzinfo=timezone.utc)
    done, made = a_record(bench, tmp_path, at, more="check c2: the one-off schedule is gone (it deleted itself)\n")
    assert made["ScheduleExpression"] == "at(2026-11-30T15:04:00)"
    c2_keeps_to_its_own_record(bench, done)                           # and the clean-up's line is not an instant
    done, _ = a_record(bench, tmp_path, at, "at(2026-11-30T15:05:00)")
    with pytest.raises(AssertionError, match="is not the instant it asked for"):
        c2_keeps_to_its_own_record(bench, done)


def test_a_direct_run_of_the_c2_script_is_checked_too(bench):
    """Not only run_c2: every run of the C2 script on this bench goes through the one check."""
    a_script_changed(bench, "MINUTES=3\n", "MINUTES=2\n")
    well_inside_a_minute()
    with pytest.raises(AssertionError, match="is not four minutes after the minute"):
        bench.run("setup-check-c2.sh", C2, c2_rules(), stdin="C2\n")


def test_a_run_whose_minute_cannot_be_bracketed_fails_and_says_so(bench):
    """The minute the script read its clock in lies between two stand-in calls the bench
    timed: the read of the live schedule (before) and the claims listing (after). If those
    are in different minutes the run cannot be checked, and it FAILS: a false failure,
    never a false pass. A real run is checked first; then the same run's record with the
    claims listing moved a minute on; then with the name's time stamp from another moment."""
    done = run_c2(bench, "C2\n")
    assert done.returncode == 0
    c2_keeps_to_its_own_record(bench, done)                           # the control: as it ran, it is checked and holds
    at = next(i for i, call in enumerate(bench.calls) if call.get("rule") == "claim")
    whole = [dict(call) for call in bench.calls]
    bench.calls[at]["at"] += 60
    with pytest.raises(AssertionError, match="cannot be checked"):
        c2_keeps_to_its_own_record(bench, done)
    bench.calls = whole
    stamp = C2_NAMED.search(done.stdout).group(1)
    other = (datetime.strptime(stamp, "%Y%m%dT%H%M%SZ") - timedelta(seconds=5)).strftime("%Y%m%dT%H%M%SZ")
    retold = subprocess.CompletedProcess(done.args, 0, done.stdout.replace(stamp, other), done.stderr)
    for call in bench.did("aws", "scheduler", "create-schedule"):
        call["input"]["Name"] = call["input"]["Name"].replace(stamp, other)
    with pytest.raises(AssertionError, match="is not from the moment the instant was made"):
        c2_keeps_to_its_own_record(bench, retold)


def test_the_bench_records_when_each_stand_in_is_called(bench):
    before = time.time()
    done = bench.run("setup-check-c2.sh", C2, c2_rules(), stdin="no\n")
    assert done.returncode == 1 and len(bench.calls) == 5
    times = [call["at"] for call in bench.calls]
    assert all(type(at) is float for at in times) and times == sorted(times)
    assert before <= times[0] and times[-1] <= time.time()


@pytest.mark.parametrize("now, instant", [
    ("14:00:59.999999", "14:04:00"), ("14:00:00.000000", "14:04:00"), ("14:00:00.000001", "14:04:00"),
    ("14:01:00.000000", "14:05:00"), ("23:59:59.999999", "00:03:00"), ("23:56:59.999999", "00:00:00")])
def test_c2s_instant_and_its_two_minute_guard_at_the_last_moment_of_a_minute(tmp_path, now, instant):
    """The runs above are made well inside a minute, so the launcher's own arithmetic at the
    end of one is tested here with explicit times, to the microsecond: the instant is the
    first whole minute MORE than three minutes ahead, and the guard before the create is
    "at least 120 seconds ahead", no less."""
    at = datetime.strptime("2026-11-30T" + now, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc)
    got = launch.parsed(c2_made(tmp_path, live_check(), now=at)[1])
    assert got.strftime("%H:%M:%S") == instant and got.second == 0 and got.microsecond == 0
    assert timedelta(minutes=3) < got - at <= timedelta(minutes=4)
    text = got.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert launch.ahead(text, "120", now=at) is True
    last = (got - timedelta(minutes=2)).replace(tzinfo=timezone.utc)          # the last moment the guard allows
    assert launch.ahead(text, "120", now=last) is True
    assert launch.ahead(text, "120", now=last - timedelta(microseconds=1)) is True   # the last microsecond of the minute before
    assert launch.ahead(text, "120", now=last + timedelta(microseconds=1)) is False
    assert launch.ahead(text, "120", now=last + timedelta(seconds=59, microseconds=999999)) is False


def test_c2_makes_one_schedule_from_the_live_check_target_and_reads_the_time_from_the_task(bench):
    """Correction 13, hold (g), and what C2 is for. One create-schedule, whose target is
    the live check schedule's, byte for byte, and whose own fields are the five. The
    time the job was given is read from the started task's command, and printed as it
    is. The schedule is seen to be gone at the end, and nothing is deleted by hand."""
    done = run_c2(bench, "C2\n")
    assert done.returncode == 0, done.stdout + done.stderr
    names = bench.names()
    assert names == ["sts_account", "sts_arn", "stack", "ledger", "live", "claim", "create", "list_running",
                     "list_stopped", "describe", "wait", "describe", "log", "log_end", "gone", "gone"]
    assert names.count("create") == 1 and "delete" not in names and names[-1] == "gone"
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]
    assert made["Target"] == live_check()["Target"]
    assert sorted(made) == sorted(["Name", "GroupName", "ScheduleExpression", "ScheduleExpressionTimezone",
                                   "FlexibleTimeWindow", "ActionAfterCompletion", "State", "Target", "Description"])
    assert {k: v for k, v in made.items() if k not in launch.C2_OWN} == {
        k: v for k, v in live_check().items() if k not in launch.C2_OWN + launch.C2_READ_ONLY}
    assert made["Name"].startswith("discharge-eval-ws7-setup-c2-") and made["State"] == "ENABLED"
    assert made["ActionAfterCompletion"] == "DELETE" and made["ScheduleExpressionTimezone"] == "Europe/Paris"
    assert re.fullmatch(r"at\([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:00\)", made["ScheduleExpression"])
    command = json.loads(made["Target"]["Input"])["containerOverrides"][0]["command"]
    assert command[2] == "check" and "scheduled" not in command
    given = scripts.one_line(done.stdout, "check c2: the scheduled time the job was given ")
    instant = scripts.one_line(done.stdout, "check c2: the schedule's instant is").split()[-1]
    assert given.split()[9] == instant and "(record this string as it is)" in given
    assert "the one-off schedule is gone (it deleted itself)" in done.stdout
    assert done.stdout.splitlines()[-1] == "PASS: check c2. Cost: one task, under one penny."
    for call in bench.did("aws"):
        assert " ".join(call["args"][:2]) != "cloudformation create-change-set" and "update-schedule" not in call["args"]
        assert "discharge-eval-ws7-run" not in call["args"]             # the Wednesday run is never named


@pytest.mark.parametrize("change, typed, says", [
    ({}, "", "not confirmed. Nothing was made."),
    ({}, "c2\n", "not confirmed. Nothing was made."),
    ({"ledger": {"out": json.dumps({"IsTruncated": False})}}, "C2\n", "ws7/ledger/ is not empty"),
    ({"ledger": {"out": json.dumps({"KeyCount": 1, "IsTruncated": False, "Contents": [{"Key": "k"}]})}}, "C2\n",
     "ws7/ledger/ is not empty"),
    ({"claim": {"out": json.dumps({"KeyCount": 1, "IsTruncated": False, "Contents": [{"Key": "k"}]})}}, "C2\n",
     "C2 needs a day with no claim"),
    ({"stack": {"out": json.dumps(stack_reply(ScheduleState="ENABLED"))}}, "C2\n", "ScheduleState is ENABLED"),
    ({"live": {"status": 255, "out": ""}}, "C2\n", "the live check schedule could not be read"),
    ({"live": {"out": json.dumps(live_check(["python", "evals/ws7_entry.py", "scheduled", "--target", TARGET,
                                             "--scheduled-time", "<aws.scheduler.scheduled-time>"]))}}, "C2\n",
     "the live check schedule's target is not the stack's check command"),
    # Round 1, finding 4: each has the check command's two ends, and is not the stack's target.
    ({"live": {"out": json.dumps(NOT_THE_STACKS["another target"])}}, "C2\n",
     "the live check schedule's target is not the stack's check command"),
    ({"live": {"out": json.dumps(NOT_THE_STACKS["another revision"])}}, "C2\n",
     "the live check schedule's target is not the stack's check command"),
    ({"live": {"out": json.dumps(NOT_THE_STACKS["an environment too"])}}, "C2\n",
     "the live check schedule's target is not the stack's check command"),
    ({"live": {"out": json.dumps(NOT_THE_STACKS["a start date"])}}, "C2\n", "the schedule is not as the stack makes it"),
    ({"live": {"out": json.dumps(NOT_THE_STACKS["a flexible window"])}}, "C2\n",
     "the schedule is not as the stack makes it"),
    ({"stack": {"out": json.dumps(stack_reply(TaskDefinitionArn=TD_2))}}, "C2\n",
     "on the revision the stack pins"),
    ({"sts_account": {"out": "999999999999\n"}}, "C2\n", "the identity and region check failed")])
def test_c2_makes_no_schedule_unless_everything_before_it_holds(bench, change, typed, says):
    done = bench.run("setup-check-c2.sh", C2, c2_rules(**change), stdin=typed)
    assert done.returncode == 1 and says in done.stderr, done.stderr
    assert not bench.did("aws", "scheduler", "create-schedule") and not bench.did("aws", "scheduler", "delete-schedule")
    assert not bench.did("aws", "ecs")


@pytest.mark.parametrize("change, says, deleted", [
    # The time the job was given is the task's start, not the schedule's instant.
    ({"describe": "start"}, "the scheduled time is not the schedule's own instant", False),
    ({"describe": "naive"}, "the scheduled time is not the schedule's own instant", False),
    ({"log": {"out": events([PASSING["c2"][0].replace("findings=1", "findings=0")])}},
     "the task's log is not the pass lines of checks/c2.expect", False),
    # It did not delete itself: said, and deleted as the script ends.
    ({"gone": {"status": 0, "out": "discharge-eval-ws7-setup-c2-x\n", "err": ""}},
     "the one-off schedule is still there", True),
    # create-schedule reported an error, and the schedule is not there: looked for, and said.
    ({"create": {"status": 255}}, "is not there (GetSchedule answered ResourceNotFoundException)", False),
    # Round 1, finding 8: one of the two lists could not be read, or was not a whole list, on
    # every poll. The other list holds the task; it is never chosen from half of what there is.
    ({"list_stopped": {"status": 255, "out": ""}}, "no task from the one-off schedule was seen", False),
    ({"list_stopped": {"out": "null\n"}}, "no task from the one-off schedule was seen", False),
    ({"list_running": {"out": json.dumps({"taskArns": [TASK], "nextToken": "more"})}},
     "no task from the one-off schedule was seen", False),
    ({"log_end": {"out": events(["one line more, on the second page"])}},
     "the task's log is not the pass lines of checks/c2.expect", False)])
def test_c2_fails_on_a_time_that_is_not_the_schedules_and_never_leaves_its_schedule_behind(bench, change, says,
                                                                                         deleted):
    how = change.pop("describe", None) if isinstance(change.get("describe"), str) else None
    done = run_c2(bench, "C2\n", how, **change)
    assert done.returncode == 1 and says in done.stdout + done.stderr, done.stdout + done.stderr
    assert "PASS: check c2" not in done.stdout
    assert bool(bench.did("aws", "scheduler", "delete-schedule")) is deleted
    if deleted:
        gone = bench.did("aws", "scheduler", "delete-schedule")[0]["args"]
        assert gone[gone.index("--name") + 1].startswith("discharge-eval-ws7-setup-c2-")
    if "no task from" in says:                                         # a half-read list is never chosen from
        assert not bench.did("aws", "ecs", "describe-tasks") and not bench.did("aws", "ecs", "wait")
        assert len(bench.did("aws", "ecs", "list-tasks")) >= 40


def test_c2_deletes_its_schedule_if_the_script_is_stopped_before_it_fires(bench):
    """Ctrl-C, or any early end, after the schedule is made: it is deleted by this script,
    by its own name, and nothing else is."""
    rules = c2_rules(list_running={"do": "sigterm", "out": json.dumps({"taskArns": []})},
                     gone={"status": 0, "out": "x\n", "err": ""})
    done = bench.run("setup-check-c2.sh", C2, rules, stdin="C2\n")       # (it ends before any time is compared)
    assert done.returncode == 143 and "PASS" not in done.stdout
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]["Name"]
    gone = bench.did("aws", "scheduler", "delete-schedule")
    assert len(gone) == 1 and gone[0]["args"][gone[0]["args"].index("--name") + 1] == made
    assert f"the one-off schedule {made} was deleted by this script" in done.stderr
    assert list(bench.work.glob("ws7-check-c2.*")) == []


# ====================================================== the inline check scripts ==
#
# Each is run here as the task runs it: its file's text, as `__main__`, with its
# arguments. They cannot reach AWS: `offline_aws` gives invented credentials and lets a
# socket connect only to a registered 127.0.0.1 address, and every client the job's own
# builder makes here also carries a `before-send` hook that fails a request to anywhere
# else before it leaves.

SENTINEL = "SENTINEL-" + "9" * 24
LINE_RE = re.compile(r"ws7-setup [a-z0-9]+ [a-z0-9_]+=[A-Za-z0-9_.:/-]+")


class Refusal(AssertionError):
    """A request that was not addressed to 127.0.0.1."""


def only_loopback(request, **_kwargs):
    if not request.url.startswith("http://127.0.0.1:"):
        raise Refusal("a check script's request was not addressed to 127.0.0.1")


@pytest.fixture
def task(monkeypatch, offline_aws):  # noqa: F811
    """The task's world, offline: its variables, and the job's client builder pointed at
    fakes on 127.0.0.1, each client with the loopback-only hook."""
    monkeypatch.setenv("WS7_BUCKET", fakes.BUCKET)
    monkeypatch.setenv("WS7_BUCKET_OWNER", fakes.OWNER)
    monkeypatch.setenv("WS7_ALERT_TOPIC_ARN", TOPIC)
    monkeypatch.setenv("WS7_IMAGE_DIGEST", IMAGE)
    monkeypatch.setenv("WS7_GIT_COMMIT", COMMIT)
    monkeypatch.setenv("PYTHONHASHSEED", "0")
    monkeypatch.chdir(ROOT)
    world = type("World", (), {})()
    world.net, world.urls, world.clients, world.built = offline_aws, {}, {}, []
    real = store.build_client

    def build(service, *, endpoint_url=None):
        world.built.append(service)
        if service in world.clients:                                  # a hand-rolled stand-in
            return world.clients[service]
        client = real(service, endpoint_url=world.urls.get(service, endpoint_url))
        client.meta.events.register("before-send", only_loopback)
        return client
    monkeypatch.setattr(store, "build_client", build)
    world.real_build = real
    return world


def run_check(name: str, argv: list, capsys, monkeypatch) -> tuple:
    """(exit status, the lines it printed). Run as the task runs it: `python -c <text>`."""
    monkeypatch.setattr(sys, "argv", ["-c", *argv])
    capsys.readouterr()
    status = 0
    try:
        runpy.run_path(str(CHECKS / f"{name}.py"), run_name="__main__")
    except SystemExit as stopped:
        status = stopped.code
    out = capsys.readouterr()
    assert out.err == "", out.err                                     # nothing to stderr, ever
    return status, out.out.splitlines()


def refuse(code: str, status: int = 400) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": f"{SENTINEL} is not allowed to do this"},
                        "ResponseMetadata": {"HTTPStatusCode": status}}, "Operation")


class Stand:
    """A stand-in client: each method is given as a value to return, an exception to
    raise, or a function. Every call is recorded. A method not given is a fault."""

    def __init__(self, **methods):
        self.methods, self.calls = methods, []

    def __getattr__(self, name):
        if name.startswith("_") or name not in self.methods:
            raise AssertionError(f"a check script called {name}, which no test planned")

        def call(**kwargs):
            self.calls.append((name, kwargs))
            answer = self.methods[name]
            if callable(answer) and not isinstance(answer, Exception):
                answer = answer(**kwargs)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return call


def test_the_offline_hook_refuses_a_request_to_anywhere_but_loopback(task):
    """The positive control for every test below (correction 11): a client built for the
    real endpoint, as the task's would be, with the hook on it. The request is refused
    before it leaves, and no socket was even tried."""
    client = task.real_build("s3")
    assert client.meta.endpoint_url == "https://s3.eu-west-2.amazonaws.com"
    client.meta.events.register("before-send", only_loopback)
    with pytest.raises(Refusal):
        client.list_objects_v2(Bucket=fakes.BUCKET, Prefix="ws7/setup/", ExpectedBucketOwner=fakes.OWNER)
    assert task.net.refused == []                                     # the hook came first
    assert os.environ["AWS_ACCESS_KEY_ID"] == "ws7-test-invented-id"
    # And without the hook, the second guard is what stops it: `offline_aws` refuses the name
    # lookup of the real endpoint, so no socket is opened and nothing leaves this machine.
    # (There is no `aws` or `docker` program in this path at all: it is botocore, in-process.)
    with pytest.raises(Exception):
        task.real_build("s3").list_objects_v2(Bucket=fakes.BUCKET, ExpectedBucketOwner=fakes.OWNER)
    wanted = (f"{fakes.BUCKET}.s3.eu-west-2.amazonaws.com", 443)
    assert task.net.refused == [wanted]                               # exactly one, and it is this one
    mine = task.net.refused[0]
    # The fixture fails a test that leaves a refused attempt behind. THIS ONE RECORD is removed,
    # by identity, having been asserted; any other record would stay and fail the test.
    task.net.refused[:] = [record for record in task.net.refused if record is not mine]
    assert task.net.refused == []


def test_b0_reports_the_role_the_user_the_folders_the_commit_and_the_digest(task, capsys, monkeypatch):
    import boto3
    arn = f"arn:aws:sts::{ACCOUNT}:assumed-role/discharge-eval-task-role/" + "a" * 32
    monkeypatch.setattr(boto3, "client", lambda service, **kw: Stand(get_caller_identity={"Arn": arn}))
    monkeypatch.setattr(os, "getuid", lambda: 10001)
    monkeypatch.setattr("platform.machine", lambda: "aarch64")
    status, lines = run_check("b0", [], capsys, monkeypatch)
    # /app does not exist here, so it cannot be written: the same answer the image gives.
    assert status == 0 and lines == PASSING["b0"]
    monkeypatch.setattr(boto3, "client", lambda service, **kw: Stand(get_caller_identity={
        "Arn": f"arn:aws:iam::{ACCOUNT}:user/{SENTINEL}"}))
    status, lines = run_check("b0", [], capsys, monkeypatch)
    assert lines[0] == "ws7-setup b0 role=other" and SENTINEL not in "".join(lines)
    monkeypatch.delenv("WS7_GIT_COMMIT")
    status, lines = run_check("b0", [], capsys, monkeypatch)
    assert status == 1 and lines[-1] == "ws7-setup b0 result=failed_at_who"


@pytest.fixture
def s3(task):
    fake = stubs.started(fakes.S3Fake(), task.net)
    task.urls["s3"] = fake.url
    yield fake
    fake.stop()


def test_b1_makes_each_conditional_write_through_the_images_own_store_under_setup_only(task, s3, capsys,
                                                                                    monkeypatch):
    """B1 against the S3 fake, through real botocore: the two 412s, a real ETag taken by
    If-Match, the 404 for an If-Match on a missing key, a raw GET of a missing key, and
    a .md object. EVERY KEY IS UNDER ws7/setup/<nonce>/."""
    status, lines = run_check("b1", ["20261130T140000Z-b1"], capsys, monkeypatch)
    assert status == 0 and lines == PASSING["b1"], lines
    assert s3.keys() == ["ws7/setup/20261130T140000Z-b1/a.json", "ws7/setup/20261130T140000Z-b1/r.md"]
    assert s3.body("ws7/setup/20261130T140000Z-b1/a.json") == b'{"n": 3}'
    assert s3.count("DELETE") == 0
    # A second run with the same nonce finds the key taken: its first line is not a pass line.
    status, lines = run_check("b1", ["20261130T140000Z-b1"], capsys, monkeypatch)
    assert lines[0] == "ws7-setup b1 create=exists" and _judge("b1", lines)[0] == 1


def b2_world(task, allowed: str | None = None, messages: bool = True, answers: dict | None = None):
    """Stand-ins for B2: every probe DENIED as AWS would, or one of them wrongly allowed,
    answered as the no-change form of the call answers when the permission exists.
    `answers` gives a probe another answer by its name."""
    import boto3
    made = "ws7/setup/20261130T140000Z-b1/a.json"
    denied, auth = refuse("AccessDenied", 403), refuse("AuthorizationError", 403)

    def answer(name, wrongly):
        if name in (answers or {}):
            return answers[name]
        return wrongly if allowed == name else (auth if name == "sns_other" else (
            refuse("AccessDeniedException", 400) if name in ("ssm_put", "ssm_other", "kms_direct") else denied))

    def lists(**kw):
        if kw.get("ExpectedBucketOwner") != fakes.OWNER:
            return answer("wrong_owner_list", {"IsTruncated": False, "Contents": []})
        if kw.get("Prefix") == made:
            return {"IsTruncated": False, "Contents": [{"Key": made}]}
        if kw.get("Prefix", "").startswith("ws7/"):
            return {"IsTruncated": False, "Contents": []}
        return answer("list_retained" if kw.get("Prefix") == "retained/" else "list_root",
                      {"IsTruncated": False, "KeyCount": 0})

    def puts(**kw):
        if kw.get("ExpectedBucketOwner") != fakes.OWNER:
            return answer("wrong_owner_put", {"ETag": '"x"'})
        return answer("put_outside", refuse("NoSuchKey", 404))
    s3 = Stand(list_objects_v2=lists, put_object=puts,
               delete_object=lambda **kw: answer("delete", refuse("PreconditionFailed", 412)))
    task.clients.update(
        s3=s3,
        ssm=Stand(put_parameter=lambda **kw: answer("ssm_put", refuse("ParameterAlreadyExists")),
                  get_parameter=lambda **kw: answer("ssm_other", refuse("ParameterNotFound"))),
        sns=Stand(publish=lambda **kw: answer("sns_other", refuse("NotFound", 404))),
        cloudwatch=Stand(put_metric_data=lambda **kw: answer("cw_other", refuse("InvalidParameterValue"))))
    kms = Stand(generate_data_key=lambda **kw: answer("kms_direct", {"Plaintext": b"x"}))
    return s3, kms, boto3


B2_ARGS = ["20261130T140000Z-b1", TARGET, KEY]
B2_PROBES = ["delete", "put_outside", "list_retained", "list_root", "wrong_owner_list", "wrong_owner_put",
             "ssm_put", "ssm_other", "sns_other", "cw_other", "kms_direct"]


def test_b2_passes_when_every_probe_is_denied_and_each_call_is_one_that_changes_nothing(task, capsys, monkeypatch):
    """What the role cannot do. Each probe is a real call WRITTEN TO CHANGE NOTHING if the
    permission wrongly exists: the delete and the put carry an If-Match that cannot
    match, the parameter write may not overwrite, the topic does not exist, the
    datapoint is too old to be stored. The delete is aimed at an object B1 made."""
    s3, kms, boto3 = b2_world(task)
    monkeypatch.setattr(boto3, "client", lambda service, **kw: kms)
    status, lines = run_check("b2", B2_ARGS, capsys, monkeypatch)
    assert status == 0 and lines == PASSING["b2"], lines
    calls = dict((name, kw) for client in task.clients.values() for name, kw in client.calls)
    deleted = [kw for name, kw in s3.calls if name == "delete_object"]
    assert deleted == [{"Bucket": fakes.BUCKET, "Key": "ws7/setup/20261130T140000Z-b1/a.json", "IfMatch": '"0"',
                        "ExpectedBucketOwner": fakes.OWNER}]
    outside = [kw for name, kw in s3.calls if name == "put_object" and kw["ExpectedBucketOwner"] == fakes.OWNER]
    assert len(outside) == 1 and outside[0]["IfMatch"] == '"0"' and not outside[0]["Key"].startswith("ws7/")
    assert calls["put_parameter"]["Overwrite"] is False and calls["put_parameter"]["Value"] == "unset"
    assert calls["publish"]["TopicArn"] == TOPIC + "-setup-no-such"
    datum = calls["put_metric_data"]["MetricData"][0]
    assert calls["put_metric_data"]["Namespace"] != publish.NAMESPACE
    assert datetime.now(timezone.utc) - datum["Timestamp"] > timedelta(days=14)
    assert kms.calls == [("generate_data_key", {"KeyId": KEY, "KeySpec": "AES_256"})]
    assert SENTINEL not in "".join(lines) and all(LINE_RE.fullmatch(line) for line in lines)


@pytest.mark.parametrize("probe", B2_PROBES)
def test_b2_fails_by_name_when_one_permission_wrongly_exists(task, capsys, monkeypatch, probe):
    """Each probe, wrongly allowed in turn: its line says ALLOWED (or, for the store's two,
    what the store then answered), which is not its pass line."""
    _s3, kms, boto3 = b2_world(task, allowed=probe)
    monkeypatch.setattr(boto3, "client", lambda service, **kw: kms)
    status, lines = run_check("b2", B2_ARGS, capsys, monkeypatch)
    at = 1 + B2_PROBES.index(probe)
    assert lines[at] != PASSING["b2"][at] and lines[at].startswith(f"ws7-setup b2 {probe}=")
    assert lines[at].split("=")[1] in ("ALLOWED", "LISTED", "WRITTEN")
    assert [l for i, l in enumerate(lines) if i != at] == [l for i, l in enumerate(PASSING["b2"]) if i != at]
    assert _judge("b2", lines)[0] == 1 and SENTINEL not in "".join(lines)


def test_b2_makes_no_probe_at_all_when_the_object_b1_made_is_missing(task, capsys, monkeypatch):
    """Codex's round 1, finding 9. B2 used to say MISSING and carry on: its delete was then
    aimed at nothing, and the rest of the probes ran on a check that could not pass.
    Now it stops there: ONE listing, and no other call to any service."""
    s3, kms, boto3 = b2_world(task)
    monkeypatch.setattr(boto3, "client", lambda service, **kw: kms)
    status, lines = run_check("b2", ["another-nonce", TARGET, KEY], capsys, monkeypatch)
    assert status == 1 and lines == ["ws7-setup b2 b1_object=MISSING", "ws7-setup b2 result=failed_at_b1"]
    assert _judge("b2", lines)[0] == 1
    assert [name for name, _kw in s3.calls] == ["list_objects_v2"] and kms.calls == []
    assert all(client.calls == [] for name, client in task.clients.items() if name != "s3")
    # The partner: with the object there, every probe is made (the passing run, above).
    status, lines = run_check("b2", B2_ARGS, capsys, monkeypatch)
    assert status == 0 and len(s3.calls) > 5 and len(kms.calls) == 1


NOT_A_DENIAL = [("SignatureDoesNotMatch", 403), ("InvalidClientTokenId", 403), ("ExpiredToken", 403),
                ("RequestTimeTooSkewed", 403), ("InvalidAccessKeyId", 403), ("Forbidden", 403), (None, 403),
                ("Throttling", 400), ("ServiceUnavailable", 503)]


@pytest.mark.parametrize("probe", B2_PROBES)
def test_b2_reads_a_denial_from_an_explicit_code_and_never_from_a_403(task, capsys, monkeypatch, probe):
    """Codex's round 1, finding 9. The class: a denial read from a status instead of a
    code. Any 403 counted as denied, a signing failure included: a role whose
    requests were all refused for a bad signature would have PASSED B2. A denial is
    one of three codes (AccessDenied, AccessDeniedException, AuthorizationError);
    every other refusal, a 403 with another code included, is `other`, a FAIL. Each
    probe in turn, each answer in turn; the store's two wrong-owner probes too."""
    for code, status_code in NOT_A_DENIAL:
        _s3, kms, boto3 = b2_world(task, answers={probe: refuse(code, status_code)})
        monkeypatch.setattr(boto3, "client", lambda service, **kw: kms)
        status, lines = run_check("b2", B2_ARGS, capsys, monkeypatch)
        at = 1 + B2_PROBES.index(probe)
        said = lines[at].split("=")[1]
        assert lines[at].startswith(f"ws7-setup b2 {probe}=") and said != PASSING["b2"][at].split("=")[1]
        if status_code == 403:
            assert said == "other", (probe, code, lines[at])           # EVERY 403 that is not one of the three
        else:                 # (a status a probe names as its no-change answer reads ALLOWED: a FAIL as well)
            assert said in ("other", "ALLOWED", "AMBIGUOUS"), (probe, code, lines[at])
        assert [l for i, l in enumerate(lines) if i != at] == [l for i, l in enumerate(PASSING["b2"]) if i != at]
        assert _judge("b2", lines)[0] == 1 and SENTINEL not in "".join(lines)
    # The partners: each of the three codes is a denial, whatever its status.
    for code, status_code in (("AccessDenied", 403), ("AccessDeniedException", 400), ("AuthorizationError", 403),
                              ("AccessDenied", 400)):
        _s3, kms, boto3 = b2_world(task, answers={probe: refuse(code, status_code)})
        monkeypatch.setattr(boto3, "client", lambda service, **kw: kms)
        status, lines = run_check("b2", B2_ARGS, capsys, monkeypatch)
        assert (status, lines) == (0, PASSING["b2"]), (probe, code)
    text = code_of(CHECKS / "b2.py")
    assert "status == 403" not in text and "if code in DENIED:" in text
    assert 'DENIED = ("AccessDenied", "AccessDeniedException", "AuthorizationError")' in text


def test_b3_two_holders_of_one_key_one_creates_and_one_finds_it_taken(task, s3, capsys, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    soon = str(datetime.now(timezone.utc).timestamp() + 30)
    status, first = run_check("b3", ["20261130T140000Z-b3", soon], capsys, monkeypatch)
    status_2, second = run_check("b3", ["20261130T140000Z-b3", soon], capsys, monkeypatch)
    assert (status, first) == (0, PASSING["b3.created"]) and (status_2, second) == (0, PASSING["b3.taken"])
    assert s3.keys() == ["ws7/setup/20261130T140000Z-b3/race.json"]
    late = str(datetime.now(timezone.utc).timestamp() - 5)
    status, lines = run_check("b3", ["20261130T140000Z-b3", late], capsys, monkeypatch)
    assert status == 1 and lines == ["ws7-setup b3 start=late", "ws7-setup b3 result=failed_at_start"]


def test_b4_reads_both_parameters_checks_the_match_and_cannot_write(task, capsys, monkeypatch):
    import ws7_manifest as wm
    seen = []
    monkeypatch.setattr(wm, "match_check", lambda ssm, target, argv, cfg: seen.append((target, argv)) or {})
    task.clients["ssm"] = Stand(get_parameter={"Parameter": {"Type": "String", "Value": SENTINEL}},
                                put_parameter=refuse("AccessDeniedException"))
    status, lines = run_check("b4", [TARGET], capsys, monkeypatch)
    assert status == 0 and lines == PASSING["b4"] and SENTINEL not in "".join(lines)
    assert seen == [(TARGET, ["--all", "--deployed-path", "--batch", "setup-b4", "--yes"])]
    put = [kw for name, kw in task.clients["ssm"].calls if name == "put_parameter"]
    assert put == [{"Name": "/discharge-eval/ws7/expected/v1", "Value": "unset", "Type": "String",
                    "Overwrite": False}]
    # A SecureString, a value that does not match, and a write that is wrongly allowed.
    def differs(*_a):
        raise store.Stop(wm.MATCH_DIFFERS, ids=("model_id",))
    monkeypatch.setattr(wm, "match_check", differs)
    task.clients["ssm"] = Stand(get_parameter={"Parameter": {"Type": "SecureString"}},
                                put_parameter=refuse("ParameterAlreadyExists"))
    status, lines = run_check("b4", [TARGET], capsys, monkeypatch)
    assert lines == ["ws7-setup b4 type_pipeline=SecureString", "ws7-setup b4 type_v1=SecureString",
                     f"ws7-setup b4 match={wm.MATCH_DIFFERS}", "ws7-setup b4 put=ALLOWED", "ws7-setup b4 result=ok"]
    assert _judge("b4", lines)[0] == 1


@pytest.mark.parametrize("target", ["v1", "pipeline"])
def test_b5_publishes_every_name_but_run_ok_and_exactly_23_of_them_at_one(task, capsys, monkeypatch, target):
    """B5 NEVER PUBLISHES RunOk: a synthetic success would be a false heartbeat. Every other
    name the job can publish for the target goes out once, through the job's own
    Publisher, with the Target dimension. 23 are at 1 (the 21 breach names, NoBaseline
    and SpendGuardTrips, the author's ruling 3), each the name its alarm reads; the
    rest are at 0."""
    sent = []

    def put(**kw):
        sent.append(kw)
        if len(sent) == 1:
            return {}
        return refuse("AccessDenied", 403) if kw["Namespace"] != publish.NAMESPACE else refuse("InvalidParameterValue")
    task.clients["cloudwatch"] = Stand(put_metric_data=put)
    status, lines = run_check("b5", [target], capsys, monkeypatch)
    names = publish.allowed_names(target) - {publish.RUN_OK}
    assert status == 0 and lines == [PASSING["b5"][0].replace("41", str(len(names)))] + PASSING["b5"][1:], lines
    assert _judge("b5", lines)[0] == 0
    first = sent[0]
    assert first["Namespace"] == publish.NAMESPACE == "DischargeAssistant/Eval"
    values = {d["MetricName"]: d["Value"] for d in first["MetricData"]}
    assert set(values) == names and publish.RUN_OK not in values and "RunOk" not in json.dumps(sent, default=str)
    ones = {name for name, value in values.items() if value == 1.0}
    alarms = set(scripts.ALARM_NAMES)
    assert ones == {name.removeprefix("discharge-eval-") for name in alarms
                    if "Breach" in name or name.endswith(("-NoBaseline", "-SpendGuardTrips"))}
    assert len(ones) == 23 and all(value in (0.0, 1.0) for value in values.values())
    for datum in first["MetricData"]:
        assert datum["Dimensions"] == [{"Name": "Target", "Value": target}]
    # The two probes that follow store nothing: another namespace, and a datapoint too old.
    assert [kw["Namespace"] for kw in sent[1:]] == ["DischargeAssistant/EvalSetupDenied", publish.NAMESPACE]
    for kw in sent[1:]:
        assert datetime.now(timezone.utc) - kw["MetricData"][0]["Timestamp"] > timedelta(days=14)
        assert kw["MetricData"][0]["MetricName"] != publish.RUN_OK
    text = (CHECKS / "b5.py").read_text()
    assert "publish.allowed_names(target) - {publish.RUN_OK}" in text and '"RunOk"' not in text


def test_b6_sends_one_fixed_message_through_the_jobs_own_publisher(task, capsys, monkeypatch):
    task.clients["sns"] = Stand(publish={"MessageId": SENTINEL})
    status, lines = run_check("b6", [TARGET], capsys, monkeypatch)
    assert status == 0 and lines == PASSING["b6"]
    (name, sent), = task.clients["sns"].calls
    assert sent["TopicArn"] == TOPIC and sent["Subject"] == "WS7 set-up check B6 - a test message, not an alert"
    publish.check_text(sent["Subject"], sent["Message"])              # the job's own rule for a message
    task.clients["sns"] = Stand(publish=refuse("KMSAccessDenied"))
    status, lines = run_check("b6", [TARGET], capsys, monkeypatch)
    assert status == 1 and lines == ["ws7-setup b6 result=failed_at_alert"]


def test_r_reports_what_s3_answers_for_another_region_and_that_the_store_stops(task, capsys, monkeypatch):
    redirect = ClientError({"Error": {"Code": "PermanentRedirect", "Message": SENTINEL},
                            "ResponseMetadata": {"HTTPStatusCode": 301}}, "ListObjectsV2")
    task.clients["s3"] = Stand(list_objects_v2=redirect, put_object=redirect)
    other = f"discharge-eval-setup-r-{ACCOUNT}-eu-west-1"
    status, lines = run_check("r", [other], capsys, monkeypatch)
    assert status == 0 and lines == PASSING["r"] and SENTINEL not in "".join(lines)
    assert all(kw["Bucket"] == other for _n, kw in task.clients["s3"].calls)
    assert [kw["Key"] for n, kw in task.clients["s3"].calls if n == "put_object"] == ["ws7/setup/r-probe.json"]
    task.clients["s3"] = Stand(list_objects_v2={"IsTruncated": False, "Contents": []}, put_object={"ETag": '"e"'})
    status, lines = run_check("r", [other], capsys, monkeypatch)
    assert lines[:3] == ["ws7-setup r list=LISTED", "ws7-setup r put=WRITTEN", "ws7-setup r raw_status=ANSWERED"]
    assert _judge("r", lines)[0] == 1


# ------------------------------------------------------------------------ C3

def c3_time() -> str:
    return (datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%SZ")


def watch(monkeypatch, entry_returns=0):
    """Recorders on the three calls C3 makes: the seed and the second claim (the job's own
    `claim`, which still runs) and the entrypoint (which does not: it is a stand-in)."""
    seen = {"claims": [], "entry": []}
    real = wl.claim

    def claim(st, cfg, **kw):
        seen["claims"].append(kw)
        return real(st, cfg, **kw)

    def entry(argv):
        seen["entry"].append(list(argv))
        return entry_returns
    monkeypatch.setattr(wl, "claim", claim)
    monkeypatch.setattr(ws7_entry, "main", entry)
    return seen


def test_c3_gives_one_time_unchanged_to_the_seed_the_second_claim_and_the_entrypoint(task, s3, capsys,
                                                                                    monkeypatch):
    """Correction 9, hold (a). C3 is the one check that can spend. ONE scheduled-time
    string, the task's second argument, goes UNCHANGED to the seed, to the second
    claim (which must raise Duplicate), and to `main(["scheduled", "--target", <the
    target>, "--scheduled-time", <that string>])`. The seed is the job's own claim,
    at the job's own key, and it is the only object written."""
    when = c3_time()
    seen = watch(monkeypatch)
    status, lines = run_check("c3", [TARGET, when], capsys, monkeypatch)
    assert status == 0, lines
    assert lines == PASSING["c3"][:5] + PASSING["c3"][-2:]             # the job's own lines are the stand-in's
    assert [kw["scheduled_time"] for kw in seen["claims"]] == [when, when]
    assert seen["entry"] == [["scheduled", "--target", TARGET, "--scheduled-time", when]]
    assert all(kw["scheduled_time"] is seen["entry"][0][4] for kw in seen["claims"])   # the same object, even
    for kw in seen["claims"]:
        assert kw == {"target": TARGET, "mode": "scheduled", "scheduled_time": when}
    key = store.claim_key(TARGET, store.SCHEDULED, wl.parse_scheduled_time(when))
    assert s3.keys() == [key] and key == f"ws7/claims/{TARGET}/{when[:10]}"
    held = s3.json(key)
    assert wl.claim_fault(held, key=key, target=TARGET, mode="scheduled",
                          max_start_delay_s=reserve.load_config().max_start_delay_s) is None
    # A second run the same day: the seed is found, not made, and the rest is the same.
    seen = watch(monkeypatch)
    status, lines = run_check("c3", [TARGET, when], capsys, monkeypatch)
    assert status == 0 and lines[0] == "ws7-setup c3 seed=found" and len(seen["entry"]) == 1
    assert s3.keys() == [key] and s3.json(key) == held


def test_the_real_entrypoint_given_c3s_seed_exits_as_a_duplicate_before_any_ledger_or_call(task, s3, capsys,
                                                                                       monkeypatch):
    """What C3 is for, as far as it can be shown offline: with the seeded claim in place,
    the job's own claim, called as the entrypoint calls it, raises Duplicate. (The
    whole entrypoint is run against five servers in tests/test_ws7_entry.py.)"""
    when = c3_time()
    cfg = reserve.load_config()
    st = store.Store(store.build_client("s3"), fakes.BUCKET, fakes.OWNER)
    wl.claim(st, cfg, target=TARGET, mode=store.SCHEDULED, scheduled_time=when)
    with pytest.raises(wl.Duplicate):
        wl.claim(st, cfg, target=TARGET, mode=store.SCHEDULED, scheduled_time=when)
    assert s3.keys() == [f"ws7/claims/{TARGET}/{when[:10]}"]            # no ledger object


@pytest.mark.parametrize("fault, last", [
    ("second claim succeeds", "ws7-setup c3 result=failed_at_second"),
    ("key not listed", "ws7-setup c3 result=failed_at_list"),
    ("claim invalid", "ws7-setup c3 result=failed_at_valid"),
    ("in the future", "ws7-setup c3 result=failed_at_seed"),
    ("too late", "ws7-setup c3 result=failed_at_seed"),
    ("no zone", "ws7-setup c3 result=failed_at_seed"),
    ("the listing fails", "ws7-setup c3 result=failed_at_list")])
def test_c3_never_calls_the_entrypoint_unless_the_claim_is_listed_and_the_second_claim_refused(
        task, s3, capsys, monkeypatch, fault, last):
    """THE ENTRYPOINT IS CALLED ONLY AFTER ALL OF: the seed made or found; the exact claim
    key in a listing; the object a valid claim; and the second claim refused as a
    duplicate. Each broken in turn: the entrypoint is never called, and the task ends 1."""
    when = c3_time()
    seen = watch(monkeypatch)
    if fault == "second claim succeeds":
        calls = []

        def twice(st, cfg, **kw):
            calls.append(kw)
            if len(calls) == 1:
                raise wl.Duplicate(wl.DUPLICATE, ids=("x",))
            return None
        s3.seed(f"ws7/claims/{TARGET}/{when[:10]}", b"{}")
        monkeypatch.setattr(wl, "claim_fault", lambda *a, **k: None)
        monkeypatch.setattr(wl, "claim", twice)
    elif fault == "key not listed":
        monkeypatch.setattr(store.Store, "list_keys", lambda self, prefix: [])
    elif fault == "claim invalid":
        s3.seed(f"ws7/claims/{TARGET}/{when[:10]}", b'{"schema": "ws7-claim/1"}')
    elif fault == "in the future":
        when = (datetime.now(timezone.utc) + timedelta(seconds=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif fault == "too late":
        when = (datetime.now(timezone.utc) - timedelta(seconds=3700)).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif fault == "no zone":
        when = when[:-1]
    elif fault == "the listing fails":
        s3.script_list(500)
    status, lines = run_check("c3", [TARGET, when], capsys, monkeypatch)
    assert status == 1 and lines[-1] == last, lines
    assert seen["entry"] == [] and not any(line.startswith("ws7-setup c3 exit=") for line in lines)
    assert _judge("c3", lines)[0] in (1, 2) and _judge("c3", lines)[0] != 0


@pytest.mark.parametrize("later, called", [(0, True), (3400, True), (3470, True), (3481, False), (3600, False),
                                           (86400, False)])
def test_c3_does_not_call_the_entrypoint_once_its_time_is_too_old_to_start_in(task, s3, capsys, monkeypatch,
                                                                             later, called):
    """Codex's round 1, finding 5. The class: a time checked once and used after a wait.
    The age was checked at the seed's claim only. Between that and the entrypoint the
    time can pass the job's start delay: the entrypoint's own claim would then refuse
    it before any reservation (no spend), and C3 would fail for a reason that is not
    its own. So the age is read again, by the job's clock, just before the
    entrypoint: past the start delay less 60 seconds, the entrypoint is NOT called.
    Here the clock moves on after the seed: the seed and the second claim are as
    they should be, and only the age differs."""
    cfg = reserve.load_config()
    assert cfg.max_start_delay_s - 60 == 3540
    when, seen, real = c3_time(), watch(monkeypatch), store.utc_now
    monkeypatch.setattr(store, "utc_now", lambda: real() + timedelta(seconds=later))
    status, lines = run_check("c3", [TARGET, when], capsys, monkeypatch)
    assert lines[:4] == PASSING["c3"][:4], lines                       # seeded, listed, valid, refused twice
    assert len(seen["claims"]) == 2
    if called:
        assert status == 0 and lines[4] == "ws7-setup c3 age=in_time" and len(seen["entry"]) == 1
        return
    assert status == 1 and lines[4:] == ["ws7-setup c3 age=TOO_OLD", "ws7-setup c3 result=failed_at_age"]
    assert seen["entry"] == [] and _judge("c3", lines)[0] == 1
    text = code_of(CHECKS / "c3.py")
    assert text.index('step = "age"') < text.index("ws7_entry.main(") and "cfg.max_start_delay_s - 60" in text


def test_c3_fails_when_the_entrypoint_does_not_exit_0(task, s3, capsys, monkeypatch):
    seen = watch(monkeypatch, entry_returns=1)
    status, lines = run_check("c3", [TARGET, c3_time()], capsys, monkeypatch)
    assert status == 1 and lines[-2:] == ["ws7-setup c3 exit=1", "ws7-setup c3 result=failed_at_entry"]
    assert len(seen["entry"]) == 1


# ---------------------------------------------------------------- every script

def code_of(path: Path) -> str:
    return "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("#"))


def test_only_c3_names_the_scheduled_subcommand_and_no_script_reaches_past_its_limits():
    """Static, across every check script. No script but C3's names the `scheduled`
    subcommand or imports the entrypoint (correction 9); none publishes or names RunOk
    but B5's exclusion of it; none names a discharge-audit or discharge-web resource,
    or Bedrock (the author's ruling 6); every S3 key a script writes is under
    ws7/setup/ (C3's one claim comes from the job's own `claim`); and every script is
    plain ASCII and prints through its one `say`."""
    for path in sorted(CHECKS.glob("*.py")):
        if path.name == "launch.py":
            continue
        text, code = path.read_text(), code_of(path)
        assert text.isascii(), path.name
        names_run = "ws7_entry" in code or "SCHEDULED" in code or '"scheduled"' in code
        assert names_run is (path.name == "c3.py"), path.name
        assert "RUN_OK" not in code or path.name == "b5.py"
        assert "RunOk" not in code and "discharge-audit" not in code and "discharge-web" not in code
        assert "bedrock" not in code.lower() and "invoke_model" not in code and "converse" not in code
        assert code.count("print(") == 1 and 'def say(k, v): print(f"{P} {k}={v}", flush=True)' in code
        assert "traceback" not in code and "str(e)" not in code and "repr(" not in code and ".args" not in code
        for key in re.findall(r'"((?:ws7|retained|setup-denied)/[^"]*)"', code):
            assert key.startswith(("ws7/setup/", "retained/", "setup-denied/")), (path.name, key)
        writes = re.findall(r"(put_if_absent|put_if_match|st\.create)\(([^,)]+)", code)
        for _call, first in writes:
            assert first.strip().startswith(("p +", "key", '"ws7/setup/')), (path.name, first)
    assert launch.command("c1", ["v1", "2026-11-30T13:59:30Z"])[2] == "check"
    b3 = code_of(CHECKS / "b3.py")
    assert 'key = "ws7/setup/" + sys.argv[1] + "/race.json"' in b3
    assert "ws7/claims" not in "".join(code_of(p) for p in CHECKS.glob("*.py") if p.name != "launch.py")


def test_every_line_a_check_prints_is_a_fixed_label_or_a_value_that_matched_a_pattern():
    """4e. A pass line is plain text, and so is every line a script can print: the pass
    lines hold no pattern that would take arbitrary text."""
    for path in sorted(CHECKS.glob("*.expect")):
        for line in launch.patterns(str(path), {"target": TARGET, "digest": IMAGE}):
            assert ".*" not in line and ".+" not in line and r"\S" not in line and "[^" not in line, (path.name, line)
    for lines in PASSING.values():
        for line in lines:
            assert LINE_RE.fullmatch(line) or line.startswith(("ws7 entry mode=", "ws7 stop code="))
