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
  still <YYYY-MM-DDTHH:MM:SSZ> <max delay> <margin>   C3's time AFTER a wait: the same UTC day,
                                              not a Wednesday now, not too old to start in
  ahead <YYYY-MM-DDTHH:MM:SSZ> <seconds>      status 0 only when that time is that far ahead
  later <YYYY-MM-DDTHH:MM:SSZ> <days> <HH:MM> the UTC time that many days after its date
  overrides <check> <out.json> [arg ...]      the task's overrides, checked against the limit
  tasks <run-task.json> <count>               the tasks' ARNs, or why there are none
  stopped <describe-tasks.json> <digest> <n>  did each task stop cleanly, on the pinned image
  started <describe-tasks.json>               the one task's own start time, UTC to the second
  token <get-log-events.json>                 that page's nextForwardToken
  judge <expect> <pages folder> [k=v ...]     the task's WHOLE log against the written pass lines
  code <stderr file>                          the AWS CLI's error code, never its message
  answered <stderr file> <code> <operation>   status 0 only when the CLI's one refusal is that
                                              code FROM THAT OPERATION, and no other
  nonce                                       16 hex characters, new on every call
  quiet <describe-alarms.json> <name> ...     status 0 only when exactly these alarms are in OK
  alarm <history.json> <topic> <since>        did this alarm go to ALARM and then act, since then
  c2-live <get-schedule.json> <target> <task definition ARN>    is the live check target the stack's
  c2-schedule <get-schedule.json> <out.json> <name> <minutes> <target> <task definition ARN>
                                              the one-off schedule to create
  listed <list-tasks.json> <list-tasks.json>  the ARNs of both lists, each a whole list
  c2-task <describe-tasks.json> <instant> <n> the task the schedule started, and its time

EVERYTHING IT PRINTS IS A FIXED LABEL, OR A VALUE THAT MATCHED A PATTERN. A line of a
task's log is printed only when it is its pass line; any other line is named by its
number and a fixed reason. The AWS CLI's error text is never printed: only its code.
ON ANY PATH, AN INTERRUPT INCLUDED: whatever ends this program other than its own exit
(Ctrl-C, or any error nothing below foresaw) is one fixed line, `refused: interrupted` or
`refused: unexpected`, and never a traceback.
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
TOKEN_RE = r"[A-Za-z0-9/+=_.-]{1,1024}"
# The AWS CLI's own line for a refused call. Only the code in the brackets is ever used.
CODE_RE = re.compile(r"An error occurred \(([A-Za-z0-9.]{1,64})\) when calling the ([A-Za-z0-9]{1,64}) operation")
LONDON = "Europe/London"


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


def moment(value: object) -> datetime:
    """A time from an AWS reply, as the CLI writes it: ISO 8601 text, or seconds since
    1970 when the CLI is set to give the wire's form. Anything else is refused."""
    try:
        if type(value) in (int, float):
            return datetime.fromtimestamp(value, timezone.utc)
        if type(value) is str:
            at = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    raise Refused("time_unreadable")


def code(path: str) -> str:
    """The error code of the AWS CLI's last refusal in a file of its stderr, or `none`.
    THE MESSAGE IS NEVER RETURNED: it can hold an ARN and the caller's name."""
    try:
        found = CODE_RE.findall(Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return "none"
    return found[-1][0] if found else "none"


def answered(path: str, wanted: str, operation: str) -> bool:
    """Did the AWS CLI's refusal come FROM THAT OPERATION, with that code, and is it the
    only refusal in the file? The CLI's line names the operation it was calling. A
    credential provider can fail with the same code while the command never reached
    the service (`... when calling the AssumeRole operation`): that is not the
    service's answer, and neither is a file that holds two refusals."""
    try:
        found = CODE_RE.findall(Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return False
    return found == [(wanted, operation)]


def nonce() -> str:
    import secrets
    return secrets.token_hex(8)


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
    made = (now or datetime.now(timezone.utc)).replace(microsecond=0) - timedelta(seconds=margin)
    if not any_day and 2 in (made.weekday(), made.astimezone(ZoneInfo(LONDON)).weekday()):
        raise Refused("wednesday")
    return made.strftime("%Y-%m-%dT%H:%M:%SZ")


def parsed(text: str) -> datetime:
    if type(text) is not str or not WHEN_RE.fullmatch(text):
        raise Refused("time_malformed")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def still(text: str, max_delay: str, margin: str, now: datetime | None = None) -> None:
    """C3's one scheduled time, looked at AGAIN after the wait at the prompt (the class: a
    time checked once and used after a wait). Refused if it is NOW a Wednesday, in UTC
    or in London; if the UTC date is no longer the time's own (C4 finds C3's claim by
    today's date); or if it has grown older than the start delay less the margin."""
    from zoneinfo import ZoneInfo
    made, limit, kept = parsed(text), int(max_delay), int(margin)
    if not 0 < kept < limit:
        raise Refused("margin_not_inside_the_start_delay")
    at = now or datetime.now(timezone.utc)
    if 2 in (at.weekday(), at.astimezone(ZoneInfo(LONDON)).weekday()):
        raise Refused("wednesday")
    if at.strftime("%Y-%m-%d") != text[:10]:
        raise Refused("the_utc_day_changed")
    if (at - made).total_seconds() > limit - kept:
        raise Refused("too_old")


def ahead(text: str, seconds: str, now: datetime | None = None) -> bool:
    """Is that time at least `seconds` ahead of now?"""
    return (parsed(text) - (now or datetime.now(timezone.utc))).total_seconds() >= int(seconds)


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


def started(path: str) -> str:
    """The one task's own start time, by ECS's clock, in UTC, with its fraction dropped."""
    reply = load(path)
    found = reply.get("tasks") if type(reply) is dict else None
    if type(found) is not list or len(found) != 1 or type(found[0]) is not dict:
        raise Refused("tasks_unreadable")
    return moment(found[0].get("startedAt")).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------- the log

def pages(path: str) -> list:
    """The reply files of one log: a folder of page-1.json, page-2.json, ... (every page
    the launcher was given, in order), or one file."""
    if not Path(path).is_dir():
        return [path]
    found = sorted(Path(path).glob("page-*.json"), key=lambda page: int(page.stem[5:]) if page.stem[5:].isdigit() else -1)
    if not found or [page.name for page in found] != ["page-%d.json" % (n + 1) for n in range(len(found))]:
        raise Refused("log_unreadable")
    return [str(page) for page in found]


def token(path: str) -> str:
    """One page's nextForwardToken. The launcher asks again with it until it repeats: a
    page with no such token cannot be shown to be the last, and is refused."""
    reply = load(path)
    if type(reply) is not dict or type(reply.get("events")) is not list:
        raise Refused("log_unreadable")
    return need(reply.get("nextForwardToken"), TOKEN_RE, "log_unreadable")


def messages(path: str) -> list:
    """Every line of EVERY page, in order (the class: a reply judged on its first page).
    Exactly one newline at a message's end is its own; any more are lines, and are judged."""
    lines = []
    for page in pages(path):
        reply = load(page)
        events = reply.get("events") if type(reply) is dict else None
        if type(events) is not list:
            raise Refused("log_unreadable")
        for event in events:
            text = event.get("message") if type(event) is dict else None
            if type(text) is not str:
                raise Refused("log_unreadable")
            lines.extend((text[:-1] if text.endswith("\n") else text).split("\n"))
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
    arrived). 1: anything else.

    WHAT IS PRINTED (hold (c): what these lines say is recorded in a pull request). A
    line of the log is printed only when it IS its pass line, word for word. Any other
    line is never printed, plain text or not: only its number and one of four fixed
    reasons. The author reads the line itself in the console, by the stream's name."""
    want, have = patterns(expect, values), messages(events)
    shown, bad = [], False
    for index in range(max(len(want), len(have))):
        if index >= len(have):
            shown.append("  line %d: missing" % (index + 1))
            continue
        line = have[index]
        if index >= len(want):
            reason = "extra_line"
        elif PLAIN_RE.fullmatch(line) is None:
            reason = "not_plain_text"
        elif re.fullmatch(want[index], line) is None:
            reason = "not_its_pass_line"
        else:
            shown.append("  ok        " + line)
            continue
        bad = True
        shown.append("  line %d: %s" % (index + 1, reason))
    if bad:
        return 1, shown
    return (0 if len(have) == len(want) else 2), shown


# ---------------------------------------------------------------- the alarms

def quiet(path: str, names: list) -> bool:
    """Are exactly these alarms listed, each in OK? B5 is not started otherwise: an alarm
    still in ALARM from an earlier attempt would make no change for this one to see."""
    reply = load(path)
    rows = reply.get("MetricAlarms") if type(reply) is dict else None
    if type(rows) is not list or reply.get("NextToken") or reply.get("CompositeAlarms") \
            or not names or len(set(names)) != len(names) \
            or not all(type(row) is dict and type(row.get("AlarmName")) is str for row in rows) \
            or sorted(row["AlarmName"] for row in rows) != sorted(names):
        raise Refused("alarms_unreadable")
    return all(row.get("StateValue") == "OK" for row in rows)


def alarm(path: str, topic: str, since: str) -> list:
    """What is missing, since `since` (THE TASK'S OWN START, by ECS's clock), from this
    alarm's history: a change to ALARM, and the action on the eval topic carried out
    AFTER that change. An action with no change to ALARM before it, inside the window,
    is an earlier attempt's and does not count."""
    reply = load(path)
    items = reply.get("AlarmHistoryItems") if type(reply) is dict else None
    if type(items) is not list:
        raise Refused("history_unreadable")
    began = parsed(since)
    went, acted = [], []
    for item in items:
        if type(item) is not dict or type(item.get("Timestamp")) not in (str, int, float):
            raise Refused("history_unreadable")
        try:
            at = moment(item["Timestamp"])
        except Refused:
            raise Refused("history_unreadable") from None
        summary = item.get("HistorySummary") if type(item.get("HistorySummary")) is str else ""
        if at < began:
            continue
        if item.get("HistoryItemType") == "StateUpdate" and summary.endswith(" to ALARM"):
            went.append(at)
        if item.get("HistoryItemType") == "Action" and summary == "Successfully executed action " + topic:
            acted.append(at)
    followed = bool(went) and any(at >= min(went) for at in acted)
    return [label for label, seen in (("no_change_to_ALARM", bool(went)), ("no_action_carried_out", followed))
            if not seen]


# ------------------------------------------------------------------------ C2

C2_PREFIX = "discharge-eval-ws7-setup-c2-"
# A time stamp and 16 hex characters: unique to each INVOCATION, not only to its second. 61
# characters; EventBridge Scheduler allows a name 64.
C2_NAME = re.escape(C2_PREFIX) + r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{16}"
C2_ZONE = "Europe/Paris"      # not at UTC in winter: the value's form under an offset is seen now
LIVE_CHECK = "discharge-eval-ws7-check"


C2_OWN = ("Name", "ScheduleExpression", "ScheduleExpressionTimezone", "ActionAfterCompletion", "State")
C2_READ_ONLY = ("Arn", "CreationDate", "LastModificationDate")      # get-schedule gives them; create-schedule does not take them
C2_COPIED = ("GroupName", "Description", "FlexibleTimeWindow", "KmsKeyArn", "Target")
C2_DATES = ("StartDate", "EndDate")


def c2_live(path: str, target: str, definition: str) -> dict:
    """The live check schedule, CHECKED AGAINST WHAT THE STACK PINS before anything is
    copied from it (the class: a copied target enabled without being checked). Its
    input must be one container override, named ws7, whose command is exactly the
    check's, for the stack's Target, with the schedule's own time; its task definition
    must be the revision the stack pins, by its ARN; its task count 1, or not given;
    its window OFF; and it may carry no start or end date, and no field this does not
    know. Anything else is refused, and nothing is built."""
    live = load(path)
    if target not in TARGETS or type(definition) is not str \
            or not re.fullmatch(SHAPES["TaskDefinitionArn"], definition):
        raise Refused("arguments")
    if type(live) is not dict or live.get("Name") != LIVE_CHECK or live.get("GroupName") != "discharge-eval" \
            or type(live.get("Target")) is not dict or type(live["Target"].get("Input")) is not str:
        raise Refused("live_check_schedule_unreadable")
    if any(name in live for name in C2_DATES):
        raise Refused("live_check_schedule_has_a_start_or_an_end_date")
    if set(live) - set(C2_OWN + C2_READ_ONLY + C2_COPIED):
        raise Refused("live_check_schedule_has_a_field_this_does_not_know")
    if live.get("FlexibleTimeWindow") != {"Mode": "OFF"}:
        raise Refused("live_check_schedule_window_is_not_OFF")
    try:
        given = json.loads(live["Target"]["Input"])
    except ValueError:
        raise Refused("live_check_schedule_unreadable") from None
    wanted = {"containerOverrides": [{"name": "ws7", "command": [
        "python", "evals/ws7_entry.py", "check", "--target", target,
        "--scheduled-time", "<aws.scheduler.scheduled-time>"]}]}
    if given != wanted:
        raise Refused("live_check_schedule_does_not_run_check")
    ecs = live["Target"].get("EcsParameters")
    if type(ecs) is not dict or ecs.get("TaskDefinitionArn") != definition:
        raise Refused("live_check_schedule_is_not_on_the_pinned_revision")
    if "TaskCount" in ecs and (type(ecs["TaskCount"]) is not int or ecs["TaskCount"] != 1):
        raise Refused("live_check_schedule_task_count_is_not_1")
    return live


def c2_schedule(path: str, name: str, minutes: str, target: str, definition: str,
                now: datetime | None = None) -> tuple:
    """The one-off schedule: EVERY FIELD get-schedule RETURNED, the target unchanged, with
    only the name, the at() expression, the time zone, ActionAfterCompletion and State
    of its own, and the three read-only fields left out. Built only from a live check
    schedule that `c2_live` took. It fires at the first whole minute that is MORE than
    `minutes` ahead: between `minutes` and `minutes` + 1 from now, never less."""
    from zoneinfo import ZoneInfo
    live = c2_live(path, target, definition)
    if not re.fullmatch(C2_NAME, name) or len(name) > 64 or not 2 <= int(minutes) <= 10:
        raise Refused("arguments")
    fire = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0) + timedelta(minutes=int(minutes) + 1)
    local = fire.astimezone(ZoneInfo(C2_ZONE))
    made = {field: value for field, value in live.items() if field not in C2_READ_ONLY}
    made.update({"Name": name, "ScheduleExpression": "at(" + local.strftime("%Y-%m-%dT%H:%M:%S") + ")",
                 "ScheduleExpressionTimezone": C2_ZONE, "ActionAfterCompletion": "DELETE", "State": "ENABLED"})
    return made, fire.strftime("%Y-%m-%dT%H:%M:%SZ")


def listed(*paths: str) -> list:
    """The task ARNs of every list-tasks reply given, each of which must be a WHOLE list
    (the class: a choice made from part of a list). A reply that is not a list of task
    ARNs, or that says there is more, is refused: that poll then counts for nothing."""
    arns = []
    for path in paths:
        reply = load(path)
        found = reply.get("taskArns") if type(reply) is dict else None
        if type(found) is not list or reply.get("nextToken") \
                or not all(type(arn) is str and TASK_RE.fullmatch(arn) for arn in found):
            raise Refused("task_list_not_whole")
        arns.extend(arn for arn in found if arn not in arns)
    return arns


def c2_task(path: str, instant: str, count: str) -> tuple:
    """(the task's ARN, the literal scheduled time it was given, labels of what is wrong).
    The one task CREATED AT OR AFTER THE INSTANT whose command is the check's. Every
    task asked about must have been described, with no failure, or the reply is refused."""
    reply = load(path)
    found = reply.get("tasks") if type(reply) is dict else None
    if type(found) is not list or reply.get("failures") or len(found) != int(count):
        raise Refused("tasks_unreadable")
    fire = parsed(instant)
    ours = []
    for task in found:
        try:
            ran = task["overrides"]["containerOverrides"][0]["command"]
            made = moment(task["createdAt"])
        except (LookupError, TypeError, Refused):
            continue
        if type(ran) is list and ran[:3] == ["python", "evals/ws7_entry.py", "check"] \
                and "--scheduled-time" in ran[:-1] and made >= fire:
            ours.append((task.get("taskArn"), ran[ran.index("--scheduled-time") + 1], made))
    if len(ours) != 1 or type(ours[0][0]) is not str or not TASK_RE.fullmatch(ours[0][0]):
        raise Refused("not_exactly_one_task_from_the_schedule")
    arn, literal, made = ours[0]
    shape = re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})",
                         literal if type(literal) is str else "")
    if not shape:
        return arn, "(not a time with a zone)", ["scheduled_time_has_no_zone_or_is_not_a_time"]
    try:
        given = datetime.fromisoformat(literal.replace("Z", "+00:00"))
    except ValueError:
        return arn, "(not a time with a zone)", ["scheduled_time_has_no_zone_or_is_not_a_time"]
    if given == fire:
        return arn, literal, []                                       # the schedule's own instant: a pass
    wrong = ["scheduled_time_is_not_the_schedules_instant"]
    if given == made.replace(microsecond=0):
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
        elif what == "still":
            still(rest[0], rest[1], rest[2])
        elif what == "ahead":
            return 0 if ahead(rest[0], rest[1]) else 1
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
        elif what == "started":
            print(started(rest[0]))
        elif what == "token":
            print(token(rest[0]))
        elif what == "code":
            print(code(rest[0]))
        elif what == "answered":
            return 0 if answered(rest[0], rest[1], rest[2]) else 1
        elif what == "nonce":
            print(nonce())
        elif what == "quiet":
            return 0 if quiet(rest[0], rest[1:]) else 1
        elif what == "listed":
            print(" ".join(listed(rest[0], rest[1])))
        elif what == "c2-live":
            c2_live(rest[0], rest[1], rest[2])
        elif what == "judge":
            status, shown = judge(rest[0], rest[1], dict(item.split("=", 1) for item in rest[2:]))
            print("\n".join(shown))
            return status
        elif what == "alarm":
            wrong = alarm(rest[0], rest[1], rest[2])
            print(" ".join(wrong) if wrong else "went_to_ALARM_and_acted")
            return 1 if wrong else 0
        elif what == "c2-schedule":
            made, instant = c2_schedule(rest[0], rest[2], rest[3], rest[4], rest[5])
            Path(rest[1]).write_text(json.dumps(made), encoding="utf-8")
            print(instant)
        elif what == "c2-task":
            arn, literal, wrong = c2_task(rest[0], rest[1], rest[2])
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
    except Exception:                 # never a traceback: its last line can hold a reply's text
        print("refused: unexpected", file=sys.stderr)
        return 3


def run(argv: list) -> int:
    """main(), with EVERY other way out closed: Ctrl-C (KeyboardInterrupt), and any other
    BaseException but SystemExit, is one fixed line and status 3. Python would otherwise
    print a traceback, whose lines quote this file's code and can quote a reply."""
    try:
        return main(argv)
    except SystemExit:
        raise
    except BaseException:
        try:
            print("refused: interrupted", file=sys.stderr)
        except BaseException:
            pass
        return 3


if __name__ == "__main__":
    try:
        status = run(sys.argv[1:])
    except SystemExit:
        raise
    except BaseException:             # an interrupt that arrived between the two
        status = 3
    sys.exit(status)
