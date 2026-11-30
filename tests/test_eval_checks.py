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
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
           "ws7-setup c3 second=duplicate",
           f"ws7 entry mode=scheduled target={TARGET} stage=precheck scenarios=18",
           f"ws7 entry mode=scheduled target={TARGET} stage=match",
           f"ws7 stop code=ws7_duplicate ids={RUN_ID} duplicates=1", "ws7-setup c3 exit=0",
           "ws7-setup c3 result=ok"],
    "r": ["ws7-setup r list=ws7_store_wrong_region", "ws7-setup r put=ws7_store_wrong_region",
          "ws7-setup r raw_status=301", "ws7-setup r raw_code=PermanentRedirect", "ws7-setup r result=ok"],
}
PASSING["c2"] = PASSING["c4"] = PASSING["c1"]
VALUES = {"target": TARGET, "digest": IMAGE}


def events(lines) -> str:
    return json.dumps({"events": [{"message": line} for line in lines]})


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
    assert status == 1 and "\x1b" not in "".join(shown) and "(a line that is not plain text)" in shown[0]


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
    ([ACTED], ["no_change_to_ALARM"]),
    ([], ["no_change_to_ALARM", "no_action_carried_out"]),
    # Before the task: A3's forced state on 28 Nov does not count for B5.
    ([("2026-11-28T08:28:59+00:00",) + WENT[1:], ("2026-11-28T08:28:59+00:00",) + ACTED[1:]],
     ["no_change_to_ALARM", "no_action_carried_out"]),
    ([WENT, (ACTED[0], "Action", "Failed to execute action " + TOPIC)], ["no_action_carried_out"]),
    ([WENT, (ACTED[0], "Action", "Successfully executed action " + TOPIC + "-other")], ["no_action_carried_out"]),
    ([(WENT[0], "StateUpdate", "Alarm updated from ALARM to OK"), ACTED], ["no_change_to_ALARM"])])
def test_an_alarm_saw_its_datapoint_only_if_it_went_to_alarm_and_acted_since_the_task(tmp_path, items, missing):
    assert launch.alarm(write(tmp_path, "h.json", history(*items)), TOPIC, SINCE) == missing
    for reply in ({}, {"AlarmHistoryItems": None}, {"AlarmHistoryItems": [{}]}):
        with pytest.raises(launch.Refused):
            launch.alarm(write(tmp_path, "h.json", reply), TOPIC, SINCE)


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


C2_NAME = "discharge-eval-ws7-setup-c2-20261130T140000Z"


def test_c2s_one_off_schedule_is_the_live_check_schedules_own_target_and_five_fields_of_its_own(tmp_path):
    """Correction 13 and the pins of hold (g). The one-off schedule's Target is the live
    check schedule's, byte for byte: the role, the pinned revision, the network, the
    input. Only the name, the at() expression, the time zone, ActionAfterCompletion
    and State are its own. It fires in minutes, in a zone that is not at UTC in winter,
    and deletes itself."""
    live = live_check()
    now = datetime(2026, 11, 30, 14, 0, 40, tzinfo=timezone.utc)
    made, instant = launch.c2_schedule(write(tmp_path, "live.json", live), C2_NAME, "3", now=now)
    assert made["Target"] == live["Target"] and json.dumps(made["Target"]) == json.dumps(live["Target"])
    assert {k: v for k, v in made.items() if k != "Target"} == {
        "Name": C2_NAME, "GroupName": "discharge-eval", "ScheduleExpression": "at(2026-11-30T15:03:00)",
        "ScheduleExpressionTimezone": "Europe/Paris", "FlexibleTimeWindow": {"Mode": "OFF"},
        "ActionAfterCompletion": "DELETE", "State": "ENABLED"}
    assert instant == "2026-11-30T14:03:00Z"                          # 15:03 in Paris is 14:03 UTC
    assert made["Name"] not in ("discharge-eval-ws7-run", "discharge-eval-ws7-check")
    assert set(made) - set(live) == set() and "Arn" not in made and "CreationDate" not in made


@pytest.mark.parametrize("live", [
    # THE INPUT MUST RUN `check`, AND NEVER `scheduled`: a schedule that fires must not start a run.
    live_check(["python", "evals/ws7_entry.py", "scheduled", "--target", TARGET, "--scheduled-time",
                "<aws.scheduler.scheduled-time>"]),
    live_check(CHECK_COMMAND[:3] + ["scheduled"] + CHECK_COMMAND[3:]),
    live_check(["python", "-c", "import os"]),
    live_check(CHECK_COMMAND[:-1] + ["2026-12-03T10:00:00Z"]),          # a fixed time, not the schedule's own
    live_check(Name="discharge-eval-ws7-run"), live_check(GroupName="default"),
    live_check(Target={"Arn": "x"}), live_check(Target=None), {}, None])
def test_c2_makes_nothing_unless_the_live_target_runs_check_and_never_scheduled(tmp_path, live):
    with pytest.raises(launch.Refused):
        launch.c2_schedule(write(tmp_path, "live.json", live), C2_NAME, "3")
    out = tmp_path / "once.json"
    assert launch.main(["c2-schedule", write(tmp_path, "live.json", live), str(out), C2_NAME, "3"]) == 3
    assert not out.exists()                                           # nothing to hand to create-schedule


def test_c2s_name_and_delay_are_its_own_and_nothing_else(tmp_path):
    path = write(tmp_path, "live.json", live_check())
    for name, minutes in (("discharge-eval-ws7-run", "3"), ("discharge-eval-ws7-check", "3"),
                          ("discharge-eval-ws7-setup-c2-", "3"), (C2_NAME + "x", "3"), (C2_NAME, "0"),
                          (C2_NAME, "60"), ("other-" + C2_NAME, "3")):
        with pytest.raises(launch.Refused):
            launch.c2_schedule(path, name, minutes)
    assert launch.c2_schedule(path, C2_NAME, "3")[0]["State"] == "ENABLED"


INSTANT = "2026-11-30T14:03:00Z"


def started(literal: str, created: str = "2026-11-30T14:03:02.250000+00:00", arn: str = TASK, **change) -> dict:
    command = CHECK_COMMAND[:-1] + [literal]
    return dict({"taskArn": arn, "createdAt": created,
                 "overrides": {"containerOverrides": [{"name": "ws7", "command": command}]}}, **change)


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
    ("2026-11-30T14:03:00.000Z", ["scheduled_time_has_no_zone_or_is_not_a_time"])])
def test_c2_compares_the_time_the_job_was_given_with_the_schedules_instant_as_instants(tmp_path, literal, wrong):
    """The proof C2 exists for. `check` never prints its scheduled time, so it is read
    from the started task's own command. It must be the schedule's instant to the
    second, and it passes whether it carries Z or +01:00. The literal is returned to be
    recorded. The job's own parser agrees about what is a time."""
    arn, got, found = launch.c2_task(write(tmp_path, "t.json", {"tasks": [started(literal)]}), INSTANT)
    assert arn == TASK and found == wrong
    if not wrong:
        assert got == literal and wl.parse_scheduled_time(literal) == wl.parse_scheduled_time(INSTANT)
    if wrong == ["scheduled_time_has_no_zone_or_is_not_a_time"]:
        with pytest.raises(store.Stop):
            wl.parse_scheduled_time(literal)


def test_c2_takes_exactly_one_task_made_by_the_schedule_and_no_other(tmp_path):
    ours = started("2026-11-30T14:03:00Z")
    earlier = started("2026-11-30T13:00:00Z", "2026-11-30T13:00:03+00:00", TASK_2)      # an older check task
    other = dict(started("x", arn=TASK_2), overrides={"containerOverrides": [{"command": ["python", "-c", "x"]}]})
    bare = {"taskArn": TASK_2, "createdAt": "2026-11-30T14:03:05+00:00", "overrides": {"containerOverrides": [{}]}}
    for found in ([ours], [ours, earlier], [earlier, other, ours, bare]):
        assert launch.c2_task(write(tmp_path, "t.json", {"tasks": found}), INSTANT)[0] == TASK
    for found in ([], [earlier], [other], [ours, started("2026-11-30T14:03:00Z", arn=TASK_2)], None):
        with pytest.raises(launch.Refused):
            launch.c2_task(write(tmp_path, "t.json", {"tasks": found}), INSTANT)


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
        done = run("c2-schedule", live, str(tmp_path / "once.json"), C2_NAME, "3")
        assert done.returncode == 0 and WHEN_RE.fullmatch(done.stdout.strip()), (version, done.stderr)
        assert json.loads((tmp_path / "once.json").read_text())["Target"] == live_check()["Target"]
        done = run("c2-task", c2, INSTANT)
        assert done.returncode == 0 and done.stdout.splitlines() == [
            TASK, "2026-11-30T15:03:00+01:00", "the_schedules_own_instant"], (version, done.stderr)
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
    return made


NETWORK = f"awsvpcConfiguration={{subnets=[{SUBNET}],securityGroups=[{GROUP}],assignPublicIp=ENABLED}}"
LEDGER_EMPTY = {"KeyCount": 0, "IsTruncated": False, "Name": BUCKET, "Prefix": "ws7/ledger/"}


def listing(prefix) -> list:
    return ["s3api", "list-objects-v2", "--region", REGION, "--bucket", BUCKET, "--expected-bucket-owner",
            ACCOUNT, "--prefix", prefix, "--max-keys", "2", "--no-paginate", "--output", "json"]


def stream(task: str) -> list:
    return ["logs", "get-log-events", "--region", REGION, "--log-group-name", "/discharge-eval/ws7",
            "--log-stream-name", "ws7/ws7/" + task.rsplit("/", 1)[1], "--start-from-head", "--output", "json"]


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
             json.dumps(stopped_reply(*[{"taskArn": t} for t in tasks]))),
        rule("log", "aws", stream(TASK), events(PASSING[name])),
        rule("log_2", "aws", stream(TASK_2), events(PASSING["b3.taken"])),
        rule("head", "aws", ["s3api", "head-object", "--region", REGION, "--bucket", BUCKET,
                             "--expected-bucket-owner", ACCOUNT, "--key", ANY, "--query", "ContentType",
                             "--output", "text"], "text/markdown; charset=utf-8"),
        rule("history", "aws", ["cloudwatch", "describe-alarm-history", "--region", REGION, "--alarm-name", ANY,
                                "--start-date", ANY, "--output", "json"], json.dumps(history(
                                    (now_text(120), WENT[1], WENT[2]), (now_text(121), ACTED[1], ACTED[2])))),
    ]
    assert set(change) <= {r["name"] for r in rules}, change
    for r in rules:
        r.update(change.get(r["name"], {}))
    return rules


def today() -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=60)).strftime("%Y-%m-%d")


def now_text(ahead: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=ahead)).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def args_for(check: str) -> list:
    return ["--account", ACCOUNT, check] + (["--b1", "20261130T140000Z-b1"] if check == "b2" else [])


BEFORE_THE_TASK = ["sts_account", "sts_arn", "stack", "task_definition"]
EXTRA_READS = {"c1": ["ledger", "claim"], "c4": ["ledger", "claim"], "r": ["other_where", "other_empty"]}
AFTER = {"b1": ["head"], "b5": ["history"] * 23, "r": ["other_empty"], "b3": ["log", "log", "log_2", "log_2"]}


def is_wednesday() -> bool:
    try:
        launch.when("60", "3600", False)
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
    logs = AFTER.get(check, []) if check == "b3" else ["log"] + AFTER.get(check, [])
    if check == "b3":
        logs = ["log", "log_2", "log_2"]                              # the first task held it; the second did not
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
                        "cloudwatch describe-alarm-history"), verb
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
    ("c3", {"log": {"out": events(PASSING["c3"][:6] + [
        f"ws7 entry mode=scheduled target={TARGET} stage=claim run={RUN_ID}"])}}, "the task's log is not the pass"),
    ("b1", {"head": {"out": "application/json\n"}}, "the .md object is not stored as Markdown"),
    ("b1", {"head": {"status": 255, "out": ""}}, "the .md object could not be read back"),
    ("r", {"other_empty": {"seq": [{"out": json.dumps({"KeyCount": 0, "IsTruncated": False})},
                                   {"out": json.dumps({"KeyCount": 1, "IsTruncated": False,
                                                       "Contents": [{"Key": "ws7/setup/r-probe.json"}]})}]}},
     "the throwaway bucket is not empty afterwards"),
    ("b3", {"log_2": {"out": events(PASSING["b3.created"])}}, "not exactly one holder"),
    ("b3", {"log": {"out": events(PASSING["b3.taken"])}}, "not exactly one holder"),
    ("b5", {"history": {"out": json.dumps(history((now_text(120), WENT[1], WENT[2])))}},
     "these alarms did not go to ALARM and act on the eval topic: discharge-eval-NoBaseline")])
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
    looked = [c["args"][c["args"].index("--alarm-name") + 1] for c in bench.did("aws", "cloudwatch")]
    assert len(looked) == 23 == len(set(looked)) and "discharge-eval-RunOk" not in looked
    assert sorted(looked) == sorted(n for n in scripts.ALARM_NAMES if "Breach" in n or n.endswith(
        ("-NoBaseline", "-SpendGuardTrips")))
    assert "23 alarm emails are expected" in done.stdout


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
        assert text.count('. "$HERE/locale.sh" || {') == 1 and text.count('. "$HERE/guard.sh" || {') == 1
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
    assert 'NAME="discharge-eval-ws7-setup-c2-$STAMP"' in c2 and "LIVE=discharge-eval-ws7-check\n" in c2
    assert c2.count("--name \"$NAME\"") == 2 and "run-task" not in c2      # it reads and deletes only its own


# --------------------------------------------------------------------- C2, run

def c2_rules(**change) -> list:
    once = ["scheduler", "get-schedule", "--region", REGION, "--group-name", "discharge-eval", "--name", ANY,
            "--query", "Name", "--output", "text"]
    made_at = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=3)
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


def run_c2(bench, stdin: str, how=None, **change):
    """Run the C2 script against a fresh plan. THE STAND-IN'S TASK CARRIES "now, to the
    minute, plus three", and so does the script, each from its own reading of the clock:
    if a minute begins between the two readings they differ, and that says nothing
    about the script. So when the instant the script printed is not the plan's, the
    run is made again (a new plan, a new reading). `how` makes the task's time wrong on
    purpose: "start" (the task's own start) or "naive" (no zone)."""
    for _ in range(4):
        rules = c2_rules(**change)
        described = next(r for r in rules if r["name"] == "describe")
        task = json.loads(described["out"])["tasks"][0]
        command = task["overrides"]["containerOverrides"][0]["command"]
        planned = command[-1]
        if how == "start":
            command[-1] = task["createdAt"][:19] + "Z"
        elif how == "naive":
            command[-1] = command[-1][:-1]
        if how and "describe" not in change:
            described["out"] = json.dumps({"tasks": [task]}) + "\n"
        done = bench.run("setup-check-c2.sh", C2, rules, stdin=stdin)
        printed = [line.split()[-1] for line in done.stdout.splitlines()
                   if line.startswith("check c2: the schedule's instant is")]
        if not printed or printed[0] == planned:
            return done
    raise AssertionError("four runs in a row straddled a minute")


def test_c2_makes_one_schedule_from_the_live_check_target_and_reads_the_time_from_the_task(bench):
    """Correction 13, hold (g), and what C2 is for. One create-schedule, whose target is
    the live check schedule's, byte for byte, and whose own fields are the five. The
    time the job was given is read from the started task's command, and printed as it
    is. The schedule is seen to be gone at the end, and nothing is deleted by hand."""
    done = run_c2(bench, "C2\n")
    assert done.returncode == 0, done.stdout + done.stderr
    names = bench.names()
    assert names[:7] == ["sts_account", "sts_arn", "stack", "ledger", "live", "claim", "create"]
    assert names.count("create") == 1 and "delete" not in names and names[-1] == "gone"
    made = bench.did("aws", "scheduler", "create-schedule")[0]["input"]
    assert made["Target"] == live_check()["Target"]
    assert sorted(made) == sorted(["Name", "GroupName", "ScheduleExpression", "ScheduleExpressionTimezone",
                                   "FlexibleTimeWindow", "ActionAfterCompletion", "State", "Target"])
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
    ({"create": {"status": 255}}, "the one-off schedule could not be made", False)])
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


def b2_world(task, allowed: str | None = None, messages: bool = True):
    """Stand-ins for B2: every probe DENIED as AWS would, or one of them wrongly allowed,
    answered as the no-change form of the call answers when the permission exists."""
    import boto3
    made = "ws7/setup/20261130T140000Z-b1/a.json"
    denied, auth = refuse("AccessDenied", 403), refuse("AuthorizationError", 403)

    def answer(name, wrongly):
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


def test_b2_needs_the_object_b1_made_and_says_other_for_an_answer_it_does_not_know(task, capsys, monkeypatch):
    s3, kms, boto3 = b2_world(task)
    monkeypatch.setattr(boto3, "client", lambda service, **kw: kms)
    status, lines = run_check("b2", ["another-nonce", TARGET, KEY], capsys, monkeypatch)
    assert lines[0] == "ws7-setup b2 b1_object=MISSING" and _judge("b2", lines)[0] == 1
    task.clients["sns"] = Stand(publish=refuse("Throttling " + SENTINEL, 400))
    status, lines = run_check("b2", B2_ARGS, capsys, monkeypatch)
    assert "ws7-setup b2 sns_other=other" in lines and SENTINEL not in "".join(lines)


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
    assert lines == PASSING["c3"][:4] + PASSING["c3"][-2:]             # the job's own lines are the stand-in's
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
