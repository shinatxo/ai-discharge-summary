"""launch.py - what the set-up check scripts hand to python3 (docs/WS7-RUNBOOK.md, section 5).

Run by infra/eval/setup-check.sh and infra/eval/setup-check-c2.sh on the operator's
machine, never in the image and never by the job. It makes NO AWS CALL: the scripts
make every call, behind the guard, and give this the replies as files. It reads each
reply WHOLE, as JSON, and judges it: a reply that is not the shape it expects is a
refusal, never an empty answer.

WHICH PYTHON. The scripts call `python3` by name, so it is whichever one the operator's
PATH finds first: on the author's Mac that may be the system's 3.9 or a newer one. This
file is written for 3.9 and later, refuses anything older, and is tested under every
python3 the test machine has. (The check scripts beside it, b0.py to r.py, are not run
here at all: their text is sent to the task, and runs under the image's Python.)

  stack <describe-stacks.json> <name>         one value of the stack, checked by its shape
  empty <list-objects-v2.json>                status 0 only for an empty, untruncated listing
  holds <list-objects-v2.json> <key>          status 0 only when the listing is exactly that key
  when <seconds> <max delay> [any-day]        a scheduled time that many seconds ago, UTC
  later <YYYY-MM-DDTHH:MM:SSZ> <days> <HH:MM> the UTC time that many days after its date
  overrides <check> <out.json> [arg ...]      the task's overrides, checked against the limit
  tasks <run-task.json> <count>               the tasks' ARNs, or why there are none
  stopped <describe-tasks.json> <digest> <n>  did each task stop cleanly, on the pinned image
  judge <expect> <events.json> [k=v ...]      the task's log against the written pass lines
  alarm <history.json> <topic> <since>        did this alarm go to ALARM and act, since then
  c2-schedule <get-schedule.json> <out.json> <name> <minutes>   the one-off schedule to create
  c2-task <describe-tasks.json> <instant>     the task the schedule started, and its time

Everything it prints is a fixed label, or a value from AWS that matched a pattern.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
OVERRIDES_LIMIT = 8192        # ECS, RunTask, `overrides`: "A total of 8192 characters are allowed"
OVERRIDES_BUDGET = 6000       # ours: how ECS counts is unchecked, so a margin is kept
INLINE = ("b0", "b1", "b2", "b3", "b4", "b5", "b6", "c3", "r")
ENTRY = ("c1", "c4")          # the job's own `check` subcommand, with no inline script
CHECKS = INLINE + ENTRY
TARGETS = ("pipeline", "v1")
ACCOUNT_RE = r"[0-9]{12}"
SHAPES = {
    "ImageDigest": r"sha256:[0-9a-f]{64}",
    "Target": r"pipeline|v1",
    "ScheduleState": r"DISABLED|ENABLED",
    "TaskDefinitionArn": r"arn:aws:ecs:eu-west-2:[0-9]{12}:task-definition/discharge-eval-ws7:[1-9][0-9]{0,5}",
    "SubnetId": r"subnet-[0-9a-f]{8,17}",
    "SecurityGroupId": r"sg-[0-9a-f]{8,17}",
    "BucketName": r"discharge-eval-[0-9]{12}-eu-west-2",
    "KeyArn": r"arn:aws:kms:eu-west-2:[0-9]{12}:key/[0-9a-f-]{36}",
    "AlertsTopicArn": r"arn:aws:sns:eu-west-2:[0-9]{12}:discharge-eval-alerts",
}
PARAMETERS = ("ImageDigest", "Target", "ScheduleState")
TASK_RE = re.compile(r"arn:aws:ecs:eu-west-2:[0-9]{12}:task/discharge-eval/[0-9a-f]{32}")
WHEN_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
PLAIN_RE = re.compile(r"[ -~]{0,400}")


class Refused(Exception):
    """A reply, or an argument, that is not what this expects. Its text is a fixed label."""


def load(path: str) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused("not_json") from None


def need(value: object, pattern: str, label: str) -> str:
    if type(value) is not str or not re.fullmatch(pattern, value):
        raise Refused(label)
    return value


# ------------------------------------------------------------------ the stack

def stack(path: str, name: str) -> str:
    reply = load(path)
    stacks = reply.get("Stacks") if type(reply) is dict else None
    if type(stacks) is not list or len(stacks) != 1 or type(stacks[0]) is not dict or name not in SHAPES:
        raise Refused("stack_unreadable")
    rows, key = ((stacks[0].get("Parameters"), "Parameter") if name in PARAMETERS
                 else (stacks[0].get("Outputs"), "Output"))
    if type(rows) is not list:
        raise Refused("stack_unreadable")
    found = [row.get(key + "Value") for row in rows if type(row) is dict and row.get(key + "Key") == name]
    if len(found) != 1:
        raise Refused("stack_has_no_" + name)
    return need(found[0], SHAPES[name], "stack_" + name + "_malformed")


# --------------------------------------------------------------- S3 listings

def listing(path: str) -> list:
    """The keys of one whole ListObjectsV2 reply. S3 leaves `Contents` out when nothing
    is listed, so emptiness is `KeyCount` 0 with `IsTruncated` false, never a missing
    list. A reply with no KeyCount, or a truncated one, is refused."""
    reply = load(path)
    if type(reply) is not dict or type(reply.get("KeyCount")) is not int or reply.get("IsTruncated") is not False:
        raise Refused("listing_unreadable")
    contents = reply.get("Contents", [])
    if type(contents) is not list or len(contents) != reply["KeyCount"] \
            or not all(type(item) is dict and type(item.get("Key")) is str for item in contents):
        raise Refused("listing_unreadable")
    return [item["Key"] for item in contents]


# --------------------------------------------------------------------- times

def when(seconds: str, max_delay: str, any_day: bool, now: datetime | None = None) -> str:
    """A scheduled time `seconds` before now, in UTC to the second. The margin keeps it in
    the past by AWS's clock although this machine's clock may run fast. Refused on a
    Wednesday (in UTC or in London) unless `any_day`: a claim seeded on a Wednesday
    would be the real run's."""
    from zoneinfo import ZoneInfo
    margin, limit = int(seconds), int(max_delay)
    if not 0 < margin < limit:
        raise Refused("margin_not_inside_the_start_delay")
    moment = (now or datetime.now(timezone.utc)).replace(microsecond=0) - timedelta(seconds=margin)
    if not any_day and 2 in (moment.weekday(), moment.astimezone(ZoneInfo("Europe/London")).weekday()):
        raise Refused("wednesday")
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def later(text: str, days: str, clock: str) -> str:
    if not WHEN_RE.fullmatch(text) or not re.fullmatch(r"[0-2][0-9]:[0-5][0-9]", clock):
        raise Refused("time_malformed")
    day = datetime.strptime(text[:10], "%Y-%m-%d") + timedelta(days=int(days))
    return day.strftime("%Y-%m-%d") + "T" + clock + ":00Z"


# ----------------------------------------------------------------- overrides

def command(check: str, args: list) -> list:
    if check in INLINE:
        text = (HERE / (check + ".py")).read_text(encoding="utf-8")
        return ["python", "-c", text, *args]
    if check in ENTRY:
        if len(args) != 2 or args[0] not in TARGETS or not WHEN_RE.fullmatch(args[1]):
            raise Refused("arguments")
        # The Thursday check, as the stack's own schedule runs it. Never `scheduled`.
        return ["python", "evals/ws7_entry.py", "check", "--target", args[0], "--scheduled-time", args[1]]
    raise Refused("no_such_check")


def overrides(check: str, args: list) -> str:
    parts = command(check, args)
    if not all(type(part) is str and part.isascii() and "\x00" not in part for part in parts):
        raise Refused("overrides_not_ascii")
    text = json.dumps({"containerOverrides": [{"name": "ws7", "command": parts}]}, separators=(",", ":"))
    if len(text) > OVERRIDES_LIMIT:
        raise Refused("overrides_over_the_limit")
    return text


# --------------------------------------------------------------------- tasks

def tasks(path: str, count: str) -> list:
    reply = load(path)
    if type(reply) is not dict or reply.get("failures") or type(reply.get("tasks")) is not list:
        raise Refused("run_task_failed")
    arns = [task.get("taskArn") if type(task) is dict else None for task in reply["tasks"]]
    if len(arns) != int(count) or not all(type(arn) is str and TASK_RE.fullmatch(arn) for arn in arns):
        raise Refused("run_task_gave_other_tasks")
    return arns


def stopped(path: str, digest: str, count: str) -> list:
    """Why a task did not stop cleanly on the pinned image: fixed labels, or nothing."""
    reply = load(path)
    found = reply.get("tasks") if type(reply) is dict else None
    if type(found) is not list or len(found) != int(count):
        return ["tasks_unreadable"]
    wrong = []
    for task in found:
        containers = task.get("containers") if type(task) is dict else None
        if type(containers) is not list or len(containers) != 1 or type(containers[0]) is not dict:
            wrong.append("containers_unreadable")
            continue
        if task.get("lastStatus") != "STOPPED":
            wrong.append("not_stopped")
        if task.get("stopCode") != "EssentialContainerExited":
            wrong.append("stop_code_is_not_EssentialContainerExited")
        if containers[0].get("exitCode") != 0 or type(containers[0].get("exitCode")) is not int:
            wrong.append("exit_code_is_not_0")
        if containers[0].get("imageDigest") != digest:
            wrong.append("image_digest_is_not_the_stacks")
    return wrong


# ------------------------------------------------------------------- the log

def messages(path: str) -> list:
    reply = load(path)
    events = reply.get("events") if type(reply) is dict else None
    if type(events) is not list:
        raise Refused("log_unreadable")
    lines = []
    for event in events:
        text = event.get("message") if type(event) is dict else None
        if type(text) is not str:
            raise Refused("log_unreadable")
        lines.extend(text.rstrip("\n").split("\n"))
    return lines


def patterns(path: str, values: dict) -> list:
    """The written pass lines: one regular expression a line, `{name}` standing for a
    value the launcher knows. A line starting `#` is a comment."""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        for name, value in values.items():
            line = line.replace("{" + name + "}", re.escape(value))
        if re.search(r"\{[a-z_]+\}", line):
            raise Refused("pass_line_names_a_value_the_launcher_does_not_have")
        out.append(line)
    return out


def judge(expect: str, events: str, values: dict) -> tuple:
    """(status, lines to print). 0: every line of the log is its pass line, in order, and
    there is no other line. 2: the log is a correct beginning (it may not all have
    arrived). 1: anything else. A line that is not plain text is never printed."""
    want, have = patterns(expect, values), messages(events)
    shown, bad = [], False
    for index in range(max(len(want), len(have))):
        line = have[index] if index < len(have) else None
        plain = line is not None and PLAIN_RE.fullmatch(line) is not None
        ok = plain and index < len(want) and re.fullmatch(want[index], line) is not None
        if line is None:
            shown.append("  MISSING   a pass line had no line of the log: line " + str(index + 1))
        elif ok:
            shown.append("  ok        " + line)
        else:
            bad = True
            shown.append("  NOT A PASS LINE  " + (line if plain else "(a line that is not plain text)"))
    if bad:
        return 1, shown
    return (0 if len(have) == len(want) else 2), shown


# ---------------------------------------------------------------- the alarms

def alarm(path: str, topic: str, since: str) -> list:
    """What is missing, since `since`, from this alarm's history: a change to ALARM, and
    the action on the eval topic carried out."""
    reply = load(path)
    items = reply.get("AlarmHistoryItems") if type(reply) is dict else None
    if type(items) is not list:
        raise Refused("history_unreadable")
    began = datetime.strptime(since, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    went = acted = False
    for item in items:
        if type(item) is not dict or type(item.get("Timestamp")) is not str:
            raise Refused("history_unreadable")
        at = datetime.fromisoformat(item["Timestamp"].replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        summary = item.get("HistorySummary") if type(item.get("HistorySummary")) is str else ""
        if at < began:
            continue
        if item.get("HistoryItemType") == "StateUpdate" and summary.endswith(" to ALARM"):
            went = True
        if item.get("HistoryItemType") == "Action" and summary == "Successfully executed action " + topic:
            acted = True
    return [label for label, seen in (("no_change_to_ALARM", went), ("no_action_carried_out", acted)) if not seen]


# ------------------------------------------------------------------------ C2

C2_PREFIX = "discharge-eval-ws7-setup-c2-"
C2_ZONE = "Europe/Paris"      # not at UTC in winter: the value's form under an offset is seen now
LIVE_CHECK = "discharge-eval-ws7-check"


def c2_schedule(path: str, name: str, minutes: str, now: datetime | None = None) -> tuple:
    """The one-off schedule: THE LIVE CHECK SCHEDULE'S OWN TARGET, copied whole, with only
    the name, the at() expression, the time zone, ActionAfterCompletion and State of
    its own. Refused unless that target runs `check` and never `scheduled`."""
    from zoneinfo import ZoneInfo
    live = load(path)
    if type(live) is not dict or live.get("Name") != LIVE_CHECK or live.get("GroupName") != "discharge-eval" \
            or type(live.get("Target")) is not dict or type(live["Target"].get("Input")) is not str:
        raise Refused("live_check_schedule_unreadable")
    try:
        given = json.loads(live["Target"]["Input"])
        ran = given["containerOverrides"][0]["command"]
    except (ValueError, LookupError, TypeError):
        raise Refused("live_check_schedule_unreadable") from None
    if type(ran) is not list or ran[:3] != ["python", "evals/ws7_entry.py", "check"] or "scheduled" in ran \
            or ran[-2:] != ["--scheduled-time", "<aws.scheduler.scheduled-time>"]:
        raise Refused("live_check_schedule_does_not_run_check")
    if not re.fullmatch(re.escape(C2_PREFIX) + r"[0-9]{8}T[0-9]{6}Z", name) or not 2 <= int(minutes) <= 10:
        raise Refused("arguments")
    fire = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0) + timedelta(minutes=int(minutes))
    local = fire.astimezone(ZoneInfo(C2_ZONE))
    made = {"Name": name, "GroupName": "discharge-eval",
            "ScheduleExpression": "at(" + local.strftime("%Y-%m-%dT%H:%M:%S") + ")",
            "ScheduleExpressionTimezone": C2_ZONE, "FlexibleTimeWindow": {"Mode": "OFF"},
            "ActionAfterCompletion": "DELETE", "State": "ENABLED", "Target": live["Target"]}
    return made, fire.strftime("%Y-%m-%dT%H:%M:%SZ")


def c2_task(path: str, instant: str) -> tuple:
    """(the task's ARN, the literal scheduled time it was given, labels of what is wrong).
    The one task created at or after the instant whose command is the check's."""
    reply = load(path)
    found = reply.get("tasks") if type(reply) is dict else None
    if type(found) is not list:
        raise Refused("tasks_unreadable")
    fire = datetime.strptime(instant, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    ours = []
    for task in found:
        try:
            ran = task["overrides"]["containerOverrides"][0]["command"]
            made = datetime.fromisoformat(str(task["createdAt"]).replace("Z", "+00:00"))
        except (LookupError, TypeError, ValueError):
            continue
        if made.tzinfo is None:
            made = made.replace(tzinfo=timezone.utc)
        if type(ran) is list and ran[:3] == ["python", "evals/ws7_entry.py", "check"] \
                and "--scheduled-time" in ran[:-1] and made >= fire - timedelta(seconds=5):
            ours.append((task.get("taskArn"), ran[ran.index("--scheduled-time") + 1], made))
    if len(ours) != 1 or type(ours[0][0]) is not str or not TASK_RE.fullmatch(ours[0][0]):
        raise Refused("not_exactly_one_task_from_the_schedule")
    arn, literal, made = ours[0]
    wrong = []
    shape = re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})",
                         literal if type(literal) is str else "")
    if not shape:
        return arn, "(not a time with a zone)", ["scheduled_time_has_no_zone_or_is_not_a_time"]
    given = datetime.fromisoformat(literal.replace("Z", "+00:00"))
    if given != fire:
        wrong.append("scheduled_time_is_not_the_schedules_instant")
    if given == made.replace(microsecond=0) and made != fire:
        wrong.append("scheduled_time_is_the_tasks_start")
    return arn, literal, wrong


# ---------------------------------------------------------------------- main

def main(argv: list) -> int:
    if sys.version_info < (3, 9):
        print("refused: python3 is older than 3.9", file=sys.stderr)
        return 3
    try:
        what, rest = argv[0], argv[1:]
        if what == "stack":
            print(stack(rest[0], rest[1]))
        elif what == "empty":
            return 0 if listing(rest[0]) == [] else 1
        elif what == "holds":
            return 0 if listing(rest[0]) == [rest[1]] else 1
        elif what == "when":
            print(when(rest[0], rest[1], rest[2:] == ["any-day"]))
        elif what == "later":
            print(later(rest[0], rest[1], rest[2]))
        elif what == "overrides":
            text = overrides(rest[0], rest[2:])
            Path(rest[1]).write_text(text, encoding="ascii")
            print(len(text))
        elif what == "tasks":
            print(" ".join(tasks(rest[0], rest[1])))
        elif what == "stopped":
            wrong = stopped(rest[0], rest[1], rest[2])
            print(" ".join(wrong) if wrong else "stopped_cleanly_on_the_pinned_image")
            return 1 if wrong else 0
        elif what == "judge":
            status, shown = judge(rest[0], rest[1], dict(item.split("=", 1) for item in rest[2:]))
            print("\n".join(shown))
            return status
        elif what == "alarm":
            wrong = alarm(rest[0], rest[1], rest[2])
            print(" ".join(wrong) if wrong else "went_to_ALARM_and_acted")
            return 1 if wrong else 0
        elif what == "c2-schedule":
            made, instant = c2_schedule(rest[0], rest[2], rest[3])
            Path(rest[1]).write_text(json.dumps(made), encoding="utf-8")
            print(instant)
        elif what == "c2-task":
            arn, literal, wrong = c2_task(rest[0], rest[1])
            print(arn)
            print(literal if PLAIN_RE.fullmatch(literal) else "(not plain text)")
            print(" ".join(wrong) if wrong else "the_schedules_own_instant")
            return 1 if wrong else 0
        else:
            raise Refused("no_such_command")
        return 0
    except Refused as refused:
        print("refused: " + str(refused), file=sys.stderr)
        return 3
    except (IndexError, ValueError):
        print("refused: arguments", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
