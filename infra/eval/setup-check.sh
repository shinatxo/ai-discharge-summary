#!/bin/bash
# setup-check.sh - run one set-up check as an eval task and judge it against written
# pass lines (ADR-011, "Set-up acceptance checks for slice 3"; docs/WS7-RUNBOOK.md,
# section 5). The author runs each by hand, each on a yes at the time.
#
#   infra/eval/setup-check.sh --account <12 digits> b0|b1|b3|b4|b5|b6|c1|c3|c4
#   infra/eval/setup-check.sh --account <12 digits> b2 --b1 <the nonce B1 printed>
#   infra/eval/setup-check.sh --account <12 digits> r
#   (C2 makes a schedule, and is a script of its own: setup-check-c2.sh.)
#
# WHAT EVERY CHECK DOES. The guard first. Then it reads the stack: the image digest, the
# target, and THE TASK DEFINITION REVISION THE STACK PINS, by its ARN, whose image must
# end in that digest; it is never run by its family name. The subnet and the security
# group are the stack's outputs. It starts the task with an inline `python -c` command
# (the text of checks/<check>.py) that uses the image's own code, so nothing the image
# holds changes for a check. It waits for the task, needs it to have stopped cleanly on
# the stack's digest, reads that task's own log stream, and compares EVERY LINE, in
# order, with the pass lines in checks/<check>.expect. It prints PASS or FAIL.
#
# WHAT A CHECK WRITES. In the bucket: only under ws7/setup/, except C3's one seeded
# claim; never a ledger object. C1 and C4 run the job's `check`, which calls
# ledger.expire(), and THAT WRITES A LEDGER OBJECT WHEN AN OPEN ENTRY IS PAST ITS EXPIRY.
# So before C1 and C4 this script lists ws7/ledger/ with the author's credentials and
# STOPS unless it is empty: "never a ledger object" is held, not assumed. Outside the
# bucket: B5 publishes metrics (never RunOk), B6, C1 and C4 send one message each, and C3
# publishes `Duplicate`.
#
# C3 IS THE ONE CHECK THAT CAN SPEND. If the run did not find the seeded claim it would
# claim, reserve and generate: up to the target's reservation (£1.96 for v1). The
# scheduled time is made ONCE, here, 60 seconds before now, so that this machine's clock
# running fast cannot put it in the future by AWS's clock; it leaves the task 3,540 of
# the job's 3,600 seconds to start. It is refused on a Wednesday. It needs a typed word.
#
# COST: a task is under one penny (Fargate, 0.5 vCPU and 1 GB, a minute or two). B5 also
# adds about an hour of some 40 custom metrics, about a penny (unchecked). C3: as above.
#
# Every line this prints is a fixed label or a value from AWS that matched a pattern.
# aws and python3 are called by name only.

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
MARGIN_S=60

WORK=""
cleanup() {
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

USAGE="usage: setup-check.sh --account <12 digits> b0|b1|b2|b3|b4|b5|b6|c1|c3|c4|r [--b1 <nonce>]"
ACCOUNT="" CHECK="" B1=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --account) [ "$#" -ge 2 ] || stop "--account needs a value"; ACCOUNT="$2"; shift 2 ;;
    --b1) [ "$#" -ge 2 ] || stop "--b1 needs a value"; B1="$2"; shift 2 ;;
    b0|b1|b2|b3|b4|b5|b6|c1|c3|c4|r) [ -z "$CHECK" ] || stop "give one check"; CHECK="$1"; shift ;;
    *) stop "$USAGE" ;;
  esac
done
[ -n "$CHECK" ] || stop "$USAGE"
if [ "$CHECK" = b2 ]; then
  case "$B1" in
    ''|*[!0-9A-Za-z-]*) stop "b2 needs --b1 <the nonce B1 printed>: it probes an object B1 made" ;;
  esac
else
  [ -z "$B1" ] || stop "--b1 is for b2 only"
fi

ws7_guard "$ACCOUNT" || stop "the identity and region check failed"

WORK=$(mktemp -d "${TMPDIR:-/tmp}/ws7-check.XXXXXXXX") || stop "no temporary folder could be made"
[ -n "$WORK" ] && [ -d "$WORK" ] || stop "no temporary folder could be made"

# ------------------------------------------------------------------ the stack

aws cloudformation describe-stacks --region "$WS7_REGION" --stack-name "$WS7_STACK" --output json \
  >"$WORK/stack.json" || stop "the stack could not be read"
value() {             # value <name>: one value of the stack, checked by its shape; or a STOP
  py stack "$WORK/stack.json" "$1" || stop "the stack's $1 could not be read, or is not what it should be"
}
DIGEST=$(value ImageDigest) || exit 1
TARGET=$(value Target) || exit 1
STATE=$(value ScheduleState) || exit 1
TASK_DEFINITION=$(value TaskDefinitionArn) || exit 1
SUBNET=$(value SubnetId) || exit 1
GROUP=$(value SecurityGroupId) || exit 1
BUCKET=$(value BucketName) || exit 1
KEY=$(value KeyArn) || exit 1
TOPIC=$(value AlertsTopicArn) || exit 1
[ "$STATE" = DISABLED ] || stop "the stack's ScheduleState is $STATE. The set-up checks are run with both schedules DISABLED."
[ "$BUCKET" = "discharge-eval-$ACCOUNT-$WS7_REGION" ] || stop "the stack's bucket is not the eval bucket of this account"

# THE REVISION THE STACK PINS, AND NO OTHER: its image must be the stack's digest.
if ! IMAGE=$(aws ecs describe-task-definition --region "$WS7_REGION" --task-definition "$TASK_DEFINITION" \
    --query 'taskDefinition.containerDefinitions[0].image' --output text) || [ -z "$IMAGE" ]; then
  stop "the task definition the stack pins could not be read"
fi
[ "$IMAGE" = "$ACCOUNT.dkr.ecr.$WS7_REGION.amazonaws.com/$WS7_REPOSITORY@$DIGEST" ] \
  || stop "the task definition the stack pins does not run the stack's image digest"
echo "check $CHECK: target $TARGET, image $DIGEST"
echo "check $CHECK: task definition $TASK_DEFINITION"

# ------------------------------------------------ what each check needs first

listing() {           # listing <prefix> <file>: one whole ListObjectsV2 reply, with the author's credentials
  aws s3api list-objects-v2 --region "$WS7_REGION" --bucket "$BUCKET" --expected-bucket-owner "$ACCOUNT" \
    --prefix "$1" --max-keys 2 --no-paginate --output json >"$2"
}
ledger_must_be_empty() {
  listing ws7/ledger/ "$WORK/ledger.json" || stop "the ledger prefix could not be listed. Nothing was started."
  py empty "$WORK/ledger.json" \
    || stop "ws7/ledger/ is not empty, or its listing could not be judged. The job's check would call ledger.expire(), which can write a ledger object. Nothing was started."
  echo "check $CHECK: ws7/ledger/ is empty (KeyCount 0, not truncated)"
}

STAMP=$(date -u +%Y%m%dT%H%M%SZ) || stop "the time could not be read"
NONCE="$STAMP-$CHECK"
COUNT=1
EXPECT="$CHECKS/$CHECK.expect"
WHEN=""
ARGS=()
case "$CHECK" in
  b0) ;;
  b1) ARGS=("$NONCE") ;;
  b2) ARGS=("$B1" "$TARGET" "$KEY") ;;
  b3)
    COUNT=2
    START=$(($(date -u +%s) + 150)) || stop "the time could not be read"
    ARGS=("$NONCE" "$START") ;;
  b4|b5|b6) ARGS=("$TARGET") ;;
  c1)
    # `check` looks at the UTC day before its scheduled time: there must be no claim there.
    ledger_must_be_empty
    WHEN=$(py when "$MARGIN_S" 3600 any-day) || stop "a scheduled time could not be made"
    DAY=$(py later "$WHEN" -1 00:00) || stop "the day before could not be worked out"
    listing "ws7/claims/$TARGET/${DAY%%T*}" "$WORK/claim.json" || stop "the claims could not be listed. Nothing was started."
    py empty "$WORK/claim.json" \
      || stop "there is a claim for ${DAY%%T*} (C3 ran that day?). C1 needs a day with no claim: run it on another day. Nothing was started."
    ARGS=("$TARGET" "$WHEN") ;;
  c3)
    # ONE scheduled-time string, made once: 60 seconds ago, never a Wednesday.
    if ! WHEN=$(py when "$MARGIN_S" 3600); then
      stop "no scheduled time was made. C3 is not run on a Wednesday: its seeded claim would be the real run's. Nothing was started."
    fi
    ARGS=("$TARGET" "$WHEN") ;;
  c4)
    # `check` for tomorrow looks at today's claim: C3's, which must be there.
    ledger_must_be_empty
    NOW=$(py when "$MARGIN_S" 3600 any-day) || stop "the time could not be made"
    listing "ws7/claims/$TARGET/${NOW%%T*}" "$WORK/claim.json" || stop "the claims could not be listed. Nothing was started."
    py holds "$WORK/claim.json" "ws7/claims/$TARGET/${NOW%%T*}" \
      || stop "there is no claim for ${NOW%%T*}. C4 follows C3 on the same UTC day. Nothing was started."
    WHEN=$(py later "$NOW" 1 10:00) || stop "the next day could not be worked out"
    ARGS=("$TARGET" "$WHEN") ;;
  r)
    # The author's throwaway bucket, by its one fixed name: in eu-west-1, this account's, empty.
    OTHER="discharge-eval-setup-r-$ACCOUNT-eu-west-1"
    if ! WHERE=$(aws s3api get-bucket-location --region eu-west-1 --bucket "$OTHER" \
        --expected-bucket-owner "$ACCOUNT" --query LocationConstraint --output text) || [ -z "$WHERE" ]; then
      stop "the throwaway bucket $OTHER could not be read. Make it first (the runbook, check R)."
    fi
    [ "$WHERE" = eu-west-1 ] || stop "the throwaway bucket is not in eu-west-1"
    aws s3api list-objects-v2 --region eu-west-1 --bucket "$OTHER" --expected-bucket-owner "$ACCOUNT" \
      --max-keys 2 --no-paginate --output json >"$WORK/other.json" || stop "the throwaway bucket could not be listed"
    py empty "$WORK/other.json" || stop "the throwaway bucket is not empty. Nothing was started."
    ARGS=("$OTHER") ;;
esac

# ---------------------------------------------------------------- the command

if ! SIZE=$(py overrides "$CHECK" "$WORK/overrides.json" ${ARGS[@]+"${ARGS[@]}"}) || [ -z "$SIZE" ]; then
  stop "the task's command could not be built, or is over the 8,192 characters a task's overrides may hold. Nothing was started."
fi
echo "check $CHECK: the overrides are $SIZE characters (the limit is 8192)"

if [ "$CHECK" = c3 ]; then
  echo "C3 SEEDS A CLAIM AND THEN STARTS THE REAL SCHEDULED RUN, for target $TARGET at $WHEN."
  echo "It should find the claim and exit as a duplicate, spending nothing. IF IT DOES NOT, IT RUNS:"
  echo "it claims, reserves and generates, up to the target's reservation (1.96 pounds for v1; 6.62 for the pipeline)."
  echo "Run B4 first: its match=ok is what lets the run reach its claim."
  printf 'Type C3-MAY-SPEND to start it: '
  IFS= read -r answer || answer=""
  [ "$answer" = C3-MAY-SPEND ] || stop "not confirmed. Nothing was started."
fi

# -------------------------------------------------------------------- the task

SINCE=$(py when 1 3600 any-day) || stop "the time could not be made"
aws ecs run-task --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --task-definition "$TASK_DEFINITION" \
  --launch-type FARGATE --count "$COUNT" \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNET],securityGroups=[$GROUP],assignPublicIp=ENABLED}" \
  --overrides "file://$WORK/overrides.json" --output json >"$WORK/run.json" \
  || stop "the task could not be started"
TASKS=$(py tasks "$WORK/run.json" "$COUNT") || stop "the task was not started as asked. Read the cluster's tasks by hand before trying again."
echo "check $CHECK: started $TASKS"
# shellcheck disable=SC2086
aws ecs wait tasks-stopped --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks $TASKS \
  || stop "the task did not stop while this script waited. It may still be running: read it by hand ($TASKS)."
# shellcheck disable=SC2086
aws ecs describe-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks $TASKS --output json \
  >"$WORK/tasks.json" || stop "the stopped task could not be read"

FAILED=0
fail() {
  echo "FAIL: $*"
  FAILED=1
}
ENDED=$(py stopped "$WORK/tasks.json" "$DIGEST" "$COUNT") || fail "the task did not stop cleanly on the stack's image: $ENDED"
echo "check $CHECK: $ENDED"

# ----------------------------------------------------- its log, line by line

log_of() {            # log_of <task ARN> <file>: that task's own stream, from its first line
  aws logs get-log-events --region "$WS7_REGION" --log-group-name /discharge-eval/ws7 \
    --log-stream-name "ws7/ws7/${1##*/}" --start-from-head --output json >"$2"
}
judged() {            # judged <task ARN> <expect file>: 0 a pass; 1 not; the lines are in $WORK/judged.txt
  local try=0 status=1
  while [ "$try" -lt 6 ]; do
    try=$((try + 1))
    if log_of "$1" "$WORK/log.json"; then
      py judge "$2" "$WORK/log.json" "target=$TARGET" "digest=$DIGEST" >"$WORK/judged.txt"
      status=$?
      # 2: a correct beginning. The rest of the log may not have arrived yet.
      [ "$status" -eq 2 ] || break
    fi
    sleep 10
  done
  return "$status"
}

if [ "$CHECK" = b3 ]; then
  # Two tasks, one key: exactly one holds it and exactly one found it taken.
  created=0 taken=0
  for task in $TASKS; do
    if judged "$task" "$CHECKS/b3.created.expect"; then
      created=$((created + 1))
    elif judged "$task" "$CHECKS/b3.taken.expect"; then
      taken=$((taken + 1))
    fi
    echo "the log of $task:"
    cat "$WORK/judged.txt"
  done
  [ "$created" -eq 1 ] && [ "$taken" -eq 1 ] \
    || fail "not exactly one holder and one that found the key taken ($created held it, $taken found it taken)"
else
  # shellcheck disable=SC2086
  judged $TASKS "$EXPECT" || fail "the task's log is not the pass lines of checks/$CHECK.expect"
  echo "the log of $TASKS:"
  cat "$WORK/judged.txt"
fi

# ------------------------------------------- what the author's own credentials add

case "$CHECK" in
  b1)
    echo "check b1: its objects are under ws7/setup/$NONCE/ (for B2: --b1 $NONCE)"
    if ! KIND=$(aws s3api head-object --region "$WS7_REGION" --bucket "$BUCKET" --expected-bucket-owner "$ACCOUNT" \
        --key "ws7/setup/$NONCE/r.md" --query ContentType --output text) || [ -z "$KIND" ]; then
      fail "the .md object could not be read back"
    elif [ "$KIND" != "text/markdown; charset=utf-8" ]; then
      fail "the .md object is not stored as Markdown"
    else
      echo "check b1: the .md object is stored as text/markdown; charset=utf-8"
    fi ;;
  b5)
    # Each of the 23 alarms must have gone to ALARM, and acted on the eval topic, since the task.
    names=""
    for name in $WS7_ALARM_NAMES; do
      case "$name" in
        discharge-eval-Breach*|discharge-eval-NoBaseline|discharge-eval-SpendGuardTrips) names="$names $name" ;;
      esac
    done
    try=0 left="$names"
    while [ -n "$left" ] && [ "$try" -lt 20 ]; do
      try=$((try + 1))
      still=""
      for name in $left; do
        if ! aws cloudwatch describe-alarm-history --region "$WS7_REGION" --alarm-name "$name" \
            --start-date "$SINCE" --output json >"$WORK/history.json" \
            || ! py alarm "$WORK/history.json" "$TOPIC" "$SINCE" >/dev/null; then
          still="$still $name"
        fi
      done
      left="$still"
      [ -z "$left" ] || sleep 30
    done
    seen=0
    for name in $names; do seen=$((seen + 1)); done
    [ "$seen" -eq 23 ] || fail "the list of alarms to look at is $seen names, not 23"
    if [ -n "$left" ]; then
      fail "these alarms did not go to ALARM and act on the eval topic:$left"
    else
      echo "check b5: each of the 23 alarms went to ALARM and carried out its action on the eval topic"
      echo "check b5: 23 alarm emails are expected. Each alarm returns to OK by itself, with no email."
    fi ;;
  b6) echo "check b6: one email is expected, 'WS7 set-up check B6 - a test message, not an alert'. Its arrival is yours to see." ;;
  c1) echo "check c1: one email is expected: 'no claim: the run did not start, or stopped before its claim'. Its arrival is yours to see." ;;
  c3) echo "check c3: the claim is at ws7/claims/$TARGET/${WHEN%%T*}. C4 follows on the same UTC day." ;;
  c4) echo "check c4: one email is expected: 'run ... started and did not finish: no success record'. Its arrival is yours to see." ;;
  r)
    aws s3api list-objects-v2 --region eu-west-1 --bucket "$OTHER" --expected-bucket-owner "$ACCOUNT" \
      --max-keys 2 --no-paginate --output json >"$WORK/other.json" || fail "the throwaway bucket could not be listed afterwards"
    py empty "$WORK/other.json" || fail "the throwaway bucket is not empty afterwards: something was written"
    [ "$FAILED" -ne 0 ] || echo "check r: the throwaway bucket is still empty. Delete it now (the runbook, check R)." ;;
esac

if [ "$FAILED" -ne 0 ]; then
  echo "FAIL: check $CHECK. A task that ends with a status other than 0 also sends one 'WS7 eval task stopped' email."
  exit 1
fi
echo "PASS: check $CHECK. Cost: one task, under one penny."
exit 0
