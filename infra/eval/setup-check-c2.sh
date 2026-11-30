#!/bin/bash
# setup-check-c2.sh - set-up check C2: the scheduled time EventBridge Scheduler hands the
# job, its format, and that it is the schedule's own time and not the task's start
# (ADR-011, "Set-up acceptance checks for slice 3"; docs/WS7-RUNBOOK.md, section 5).
#
#   infra/eval/setup-check-c2.sh --account <12 digits>
#
# IT MAKES ONE SCHEDULE THAT FIRES, ONCE. This is the only script that creates a
# schedule, and it holds exactly one create-schedule (a test holds that).
# - It COPIES THE LIVE CHECK SCHEDULE'S OWN TARGET, whole, as get-schedule returns it: the
#   role, the pinned task-definition revision, the network and the input. So it tests
#   the stack's own check target, not one written here. It changes only the name, the
#   at() expression, the time zone, ActionAfterCompletion and State.
# - That target must run `check`, and never `scheduled`: otherwise nothing is created.
#   `check` makes no claim and no model call.
# - Its name starts discharge-eval-ws7-setup-c2- and ends in a time stamp. create-schedule
#   cannot write over a schedule that exists, and this script never names either of the
#   stack's two schedules in a write. It never touches the stack or its ScheduleState.
# - It fires three minutes after it is made, in Europe/Paris (not at UTC in winter, so
#   the value's form under an offset is seen now), and deletes itself after it fires.
# - FOR THOSE MINUTES THE EVAL SCHEDULE GROUP HOLDS ONE ENABLED SCHEDULE. deploy.sh and
#   schedules.sh read the stack's two schedules by name and do not see it; force-off
#   does not disable it. To stop it before it fires: Ctrl-C here (this script deletes
#   it), or the one delete-schedule command it prints.
#
# `check` calls ledger.expire(), which writes a ledger object when an open entry is past
# its expiry: so this STOPS unless ws7/ledger/ is empty. It sends one email ("no claim").
#
# THE PROOF IS NOT IN THE LOG: `check` never prints its scheduled time. It is read from the
# started task's own command, as ECS reports it. The value must be the schedule's instant,
# to the second, compared as instants: it passes whether it carries Z or an offset. The
# literal string is printed, to be recorded.
#
# COST: one task, under one penny. Every line this prints is a fixed label or a value
# from AWS that matched a pattern. aws and python3 are called by name only.

set -u
# THE C LOCALE, BEFORE ANY PATTERN (locale.sh says why). Both the source and the call
# are checked.
LC_ALL=C; export LC_ALL

HERE=$(cd "$(dirname "$0")" && pwd) || exit 1
# shellcheck source=locale.sh
. "$HERE/locale.sh" || { echo "STOP: infra/eval/locale.sh could not be read. Nothing was done." >&2; exit 1; }
ws7_locale_selftest || { echo "STOP: this shell does not match patterns as this script needs (the C locale did not take, or infra/eval/locale.sh is missing). Nothing was done." >&2; exit 1; }
# shellcheck source=guard.sh
. "$HERE/guard.sh" || { echo "STOP: infra/eval/guard.sh could not be read. Nothing was done." >&2; exit 1; }
CHECKS="$HERE/checks"
LIVE=discharge-eval-ws7-check
MINUTES=3

WORK="" NAME="" MADE=0
gone() {              # is the one-off schedule gone? 0 only on a clear "not found"
  aws scheduler get-schedule --region "$WS7_REGION" --group-name "$WS7_SCHEDULE_GROUP" --name "$NAME" \
    --query Name --output text >/dev/null 2>"$WORK/gone.txt" && return 1
  grep -q ResourceNotFoundException "$WORK/gone.txt"
}
cleanup() {
  # The schedule deletes itself after it fires. If this script ends first, it is deleted here.
  if [ "$MADE" -eq 1 ] && [ -n "$WORK" ] && [ -d "$WORK" ] && ! gone; then
    if aws scheduler delete-schedule --region "$WS7_REGION" --group-name "$WS7_SCHEDULE_GROUP" \
        --name "$NAME" >/dev/null 2>&1; then
      echo "the one-off schedule $NAME was deleted by this script" >&2
    else
      echo "THE ONE-OFF SCHEDULE $NAME MAY STILL EXIST. Delete it:" >&2
      echo "  aws scheduler delete-schedule --region $WS7_REGION --group-name $WS7_SCHEDULE_GROUP --name $NAME" >&2
    fi
  fi
  if [ -n "$WORK" ] && [ -d "$WORK" ]; then
    rm -rf "$WORK"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

stop() {
  echo "STOP: $*" >&2
  exit 1
}
py() { python3 "$CHECKS/launch.py" "$@"; }

ACCOUNT=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --account) [ "$#" -ge 2 ] || stop "--account needs a value"; ACCOUNT="$2"; shift 2 ;;
    *) stop "usage: setup-check-c2.sh --account <12 digits>" ;;
  esac
done

ws7_guard "$ACCOUNT" || stop "the identity and region check failed"

WORK=$(mktemp -d "${TMPDIR:-/tmp}/ws7-check-c2.XXXXXXXX") || stop "no temporary folder could be made"
[ -n "$WORK" ] && [ -d "$WORK" ] || stop "no temporary folder could be made"

aws cloudformation describe-stacks --region "$WS7_REGION" --stack-name "$WS7_STACK" --output json \
  >"$WORK/stack.json" || stop "the stack could not be read"
value() {
  py stack "$WORK/stack.json" "$1" || stop "the stack's $1 could not be read, or is not what it should be"
}
DIGEST=$(value ImageDigest) || exit 1
TARGET=$(value Target) || exit 1
STATE=$(value ScheduleState) || exit 1
BUCKET=$(value BucketName) || exit 1
[ "$STATE" = DISABLED ] || stop "the stack's ScheduleState is $STATE. The set-up checks are run with both schedules DISABLED."
[ "$BUCKET" = "discharge-eval-$ACCOUNT-$WS7_REGION" ] || stop "the stack's bucket is not the eval bucket of this account"

listing() {
  aws s3api list-objects-v2 --region "$WS7_REGION" --bucket "$BUCKET" --expected-bucket-owner "$ACCOUNT" \
    --prefix "$1" --max-keys 2 --no-paginate --output json >"$2"
}
listing ws7/ledger/ "$WORK/ledger.json" || stop "the ledger prefix could not be listed. Nothing was made."
py empty "$WORK/ledger.json" \
  || stop "ws7/ledger/ is not empty, or its listing could not be judged. The job's check would call ledger.expire(), which can write a ledger object. Nothing was made."
echo "check c2: ws7/ledger/ is empty (KeyCount 0, not truncated)"

# THE LIVE CHECK SCHEDULE, AS IT IS: its target is what the one-off schedule runs.
aws scheduler get-schedule --region "$WS7_REGION" --group-name "$WS7_SCHEDULE_GROUP" --name "$LIVE" \
  --output json >"$WORK/live.json" || stop "the live check schedule could not be read. Nothing was made."
STAMP=$(date -u +%Y%m%dT%H%M%SZ) || stop "the time could not be read"
NAME="discharge-eval-ws7-setup-c2-$STAMP"
INSTANT=$(py c2-schedule "$WORK/live.json" "$WORK/once.json" "$NAME" "$MINUTES") \
  || stop "the one-off schedule was not built: the live check schedule's target is not the stack's check command. Nothing was made."
# `check` at that instant looks at the UTC day before it: there must be no claim there.
DAY=$(py later "$INSTANT" -1 00:00) || stop "the day before could not be worked out"
listing "ws7/claims/$TARGET/${DAY%%T*}" "$WORK/claim.json" || stop "the claims could not be listed. Nothing was made."
py empty "$WORK/claim.json" \
  || stop "there is a claim for ${DAY%%T*} (C3 ran that day?). C2 needs a day with no claim. Nothing was made."

echo "check c2: the one-off schedule $NAME runs the live check schedule's own target, once, at $INSTANT"
echo "check c2: for about $MINUTES minutes the eval schedule group holds one ENABLED schedule. It runs check only."
printf 'Type C2 to make it: '
IFS= read -r answer || answer=""
[ "$answer" = C2 ] || stop "not confirmed. Nothing was made."

MADE=1
aws scheduler create-schedule --region "$WS7_REGION" --cli-input-json "file://$WORK/once.json" >/dev/null \
  || { MADE=0; stop "the one-off schedule could not be made"; }
echo "check c2: made. To stop it before it fires: Ctrl-C here, or"
echo "  aws scheduler delete-schedule --region $WS7_REGION --group-name $WS7_SCHEDULE_GROUP --name $NAME"

# Wait for the task it starts: up to ten minutes from now.
try=0 TASK="" LITERAL="" VERDICT=""
while [ "$try" -lt 40 ] && [ -z "$TASK" ]; do
  try=$((try + 1))
  sleep 15
  found=""
  for wanted in RUNNING STOPPED; do
    if ! aws ecs list-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --desired-status "$wanted" \
        --output json >"$WORK/list.json"; then
      continue
    fi
    arns=$(python3 -c '
import json, sys
arns = json.load(open(sys.argv[1])).get("taskArns")
ok = type(arns) is list and all(type(a) is str and a.isascii() and a.isprintable() and " " not in a for a in arns)
print(" ".join(arns) if ok else "")
' "$WORK/list.json") || arns=""
    found="$found $arns"
  done
  # shellcheck disable=SC2086
  set -- $found
  [ "$#" -gt 0 ] || continue
  aws ecs describe-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks "$@" --output json \
    >"$WORK/tasks.json" || continue
  if py c2-task "$WORK/tasks.json" "$INSTANT" >"$WORK/c2.txt" 2>/dev/null || [ "$?" -eq 1 ]; then
    { IFS= read -r TASK; IFS= read -r LITERAL; IFS= read -r VERDICT; } <"$WORK/c2.txt"
  fi
done
[ -n "$TASK" ] || stop "no task from the one-off schedule was seen in ten minutes. Read the SchedulerTargetError alarm, and the cluster's tasks, by hand."

FAILED=0
fail() {
  echo "FAIL: $*"
  FAILED=1
}
echo "check c2: the schedule started $TASK"
echo "check c2: the schedule's instant is            $INSTANT"
echo "check c2: the scheduled time the job was given $LITERAL   (record this string as it is)"
[ "$VERDICT" = the_schedules_own_instant ] || fail "the scheduled time is not the schedule's own instant: $VERDICT"

aws ecs wait tasks-stopped --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks "$TASK" \
  || stop "the task did not stop while this script waited. Read it by hand ($TASK)."
aws ecs describe-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks "$TASK" --output json \
  >"$WORK/tasks.json" || stop "the stopped task could not be read"
ENDED=$(py stopped "$WORK/tasks.json" "$DIGEST" 1) || fail "the task did not stop cleanly on the stack's image: $ENDED"
echo "check c2: $ENDED"

try=0 status=1
while [ "$try" -lt 6 ]; do
  try=$((try + 1))
  if aws logs get-log-events --region "$WS7_REGION" --log-group-name /discharge-eval/ws7 \
      --log-stream-name "ws7/ws7/${TASK##*/}" --start-from-head --output json >"$WORK/log.json"; then
    py judge "$CHECKS/c2.expect" "$WORK/log.json" "target=$TARGET" >"$WORK/judged.txt"
    status=$?
    [ "$status" -eq 2 ] || break
  fi
  sleep 10
done
[ "$status" -eq 0 ] || fail "the task's log is not the pass lines of checks/c2.expect"
echo "the log of $TASK:"
cat "$WORK/judged.txt"

# The schedule deleted itself after it fired: seen, not assumed.
try=0
while [ "$try" -lt 6 ] && ! gone; do
  try=$((try + 1))
  sleep 10
done
if gone; then
  MADE=0
  echo "check c2: the one-off schedule is gone (it deleted itself)"
else
  fail "the one-off schedule is still there. It is deleted as this script ends."
fi

if [ "$FAILED" -ne 0 ]; then
  echo "FAIL: check c2."
  exit 1
fi
echo "check c2: one email is expected: 'no claim: the run did not start, or stopped before its claim'. Its arrival is yours to see."
echo "PASS: check c2. Cost: one task, under one penny."
exit 0
