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
# group are the stack's outputs. It starts the task. B0 to B6, C3 and R run an inline
# `python -c` command (the text of checks/<check>.py) that uses the image's own code, so
# nothing the image holds changes for a check. C1 AND C4 RUN NO INLINE SCRIPT: their
# command is the job's own `check` subcommand. It waits for the task, needs it to have
# stopped cleanly on the stack's digest, reads EVERY PAGE of that task's own log stream,
# and compares EVERY LINE, in order, with the pass lines in checks/<check>.expect. It
# prints PASS or FAIL. For C1 and C4 the script's PASS is half of the pass: the two
# logs are the same, and which finding the check made is in the email, which the author
# reads and records.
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
# AFTER THE TYPED WORD THE TIME IS LOOKED AT AGAIN (a wait at the prompt can cross
# midnight): a STOP if it is now a Wednesday, if the UTC day has changed, or if the time
# has grown too old. The string itself is never made twice.
#
# COST: a task is under one penny (Fargate, 0.5 vCPU and 1 GB, a minute or two). B5 also
# adds about an hour of some 40 custom metrics, about a penny (unchecked). C3: as above.
#
# EVERY LINE THIS PRINTS IS A FIXED LABEL OR A VALUE THAT MATCHED A PATTERN (hold (c):
# what it prints is recorded in a pull request). So:
# - a line of the task's log is printed only when it is its pass line; any other is named
#   by its number and a fixed reason, and the stream's name is printed to read it by;
# - THE AWS CLI'S OWN ERROR TEXT NEVER REACHES THE TERMINAL. It can hold an ARN and the
#   caller's name. Every `aws` call here sends its stderr to a file in the work folder,
#   and a STOP prints at most the error's code, when it matches a code's pattern;
# - the guard's own line names the caller, and its STOP sentences can carry a value, so
#   this script prints the account and the region itself, and one fixed sentence if the
#   guard fails: never a line of the guard's output;
# - ON ANY PATH, INTERRUPTS INCLUDED: after its first lines this script sends descriptor 2
#   nowhere, for itself and for every program it runs, and writes its own STOPs to the
#   terminal through descriptor 3.
# aws and python3 are called by name only.

set -u
# THE C LOCALE, BEFORE ANY PATTERN (locale.sh says why). Both the source and the call
# are checked.
LC_ALL=C; export LC_ALL

HERE=$({ cd "$(dirname "$0")" && pwd; } 2>/dev/null) || { echo "STOP: this script's own folder could not be read. Nothing was done." >&2; exit 1; }
# shellcheck source=locale.sh
. "$HERE/locale.sh" 2>/dev/null || { echo "STOP: infra/eval/locale.sh could not be read. Nothing was done." >&2; exit 1; }
ws7_locale_selftest || { echo "STOP: this shell does not match patterns as this script needs (the C locale did not take, or infra/eval/locale.sh is missing). Nothing was done." >&2; exit 1; }
# shellcheck source=guard.sh
. "$HERE/guard.sh" 2>/dev/null || { echo "STOP: infra/eval/guard.sh could not be read. Nothing was done." >&2; exit 1; }

# FROM HERE NOTHING BUT THIS SCRIPT'S OWN LINES REACHES THE TERMINAL, ON ANY PATH (hold (c);
# Codex's re-check 1 of PR #13). File descriptor 3 is the terminal's stderr, and only this
# script's own `echo`s write to it. Descriptor 2, which every program this script runs
# inherits, goes nowhere: so the error message of a utility (mktemp, rm, mkdir, cat, date,
# sleep), of bash itself, of python3 or of anything interrupted, which can carry a path or
# a value, is never shown. Where a program's stderr is NEEDED it is sent to a file in the
# work folder and only a code is read out of it. A failure is told by a fixed STOP.
exec 3>&2 2>/dev/null
CHECKS="$HERE/checks"
MARGIN_S=60

WORK="" ERR=""
cleanup() {
  local status=$?
  # An end this script did not name (a command it could not run, a signal): one fixed line,
  # since nothing else would say so now that descriptor 2 goes nowhere.
  if [ "$status" -ne 0 ] && [ "${SAID:-0}" -eq 0 ]; then
    echo "STOP: this script ended early, with status $status, without a STOP or a FAIL of its own (130 and 143 are an interrupt). Nothing above is a PASS." >&3
  fi
  if [ -n "$WORK" ] && [ -d "$WORK" ]; then
    rm -rf "$WORK"
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

SAID=0
stop() {
  SAID=1
  echo "STOP: $*" >&3
  exit 1
}
quit() {              # after a STOP that a $(...) printed: end here, having said why
  SAID=1
  exit 1
}
py() { python3 "$CHECKS/launch.py" "$@"; }
why() {               # the error code of the aws call that just failed, or `none`; never its message
  py code "$ERR"
}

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

# The work folder first (it is on this machine: no AWS call). mktemp's own message, which
# names the path it tried, goes nowhere (descriptor 2, above).
WORK=$(mktemp -d "${TMPDIR:-/tmp}/ws7-check.XXXXXXXX") || stop "no temporary folder could be made"
[ -n "$WORK" ] && [ -d "$WORK" ] || stop "no temporary folder could be made"
ERR="$WORK/aws-stderr.txt"

# THE GUARD, BEFORE ANY AWS CALL OF THIS SCRIPT'S. NO LINE OF THE GUARD'S OWN OUTPUT IS
# SHOWN: its last line names the caller, and its STOP sentences can carry a value (the
# region it found in the shell). A failure is this script's one fixed sentence.
if ! ws7_guard "$ACCOUNT" >/dev/null; then
  stop "the identity and region check failed. Nothing was done. This script does not print the guard's reason: the check day's first block (infra/eval/schedules.sh --account ... status) runs the same check and says it."
fi
echo "guard: account $ACCOUNT, region $WS7_REGION"

# ------------------------------------------------------------------ the stack

aws cloudformation describe-stacks --region "$WS7_REGION" --stack-name "$WS7_STACK" --output json \
  >"$WORK/stack.json" 2>"$ERR" || stop "the stack could not be read [error code: $(why)]"
value() {             # value <name>: one value of the stack, checked by its shape; or a STOP
  py stack "$WORK/stack.json" "$1" || stop "the stack's $1 could not be read, or is not what it should be"
}
DIGEST=$(value ImageDigest) || quit
TARGET=$(value Target) || quit
STATE=$(value ScheduleState) || quit
TASK_DEFINITION=$(value TaskDefinitionArn) || quit
SUBNET=$(value SubnetId) || quit
GROUP=$(value SecurityGroupId) || quit
BUCKET=$(value BucketName) || quit
KEY=$(value KeyArn) || quit
TOPIC=$(value AlertsTopicArn) || quit
[ "$STATE" = DISABLED ] || stop "the stack's ScheduleState is $STATE. The set-up checks are run with both schedules DISABLED."
[ "$BUCKET" = "discharge-eval-$ACCOUNT-$WS7_REGION" ] || stop "the stack's bucket is not the eval bucket of this account"

# THE REVISION THE STACK PINS, AND NO OTHER: its image must be the stack's digest.
if ! IMAGE=$(aws ecs describe-task-definition --region "$WS7_REGION" --task-definition "$TASK_DEFINITION" \
    --query 'taskDefinition.containerDefinitions[0].image' --output text 2>"$ERR") || [ -z "$IMAGE" ]; then
  stop "the task definition the stack pins could not be read [error code: $(why)]"
fi
[ "$IMAGE" = "$ACCOUNT.dkr.ecr.$WS7_REGION.amazonaws.com/$WS7_REPOSITORY@$DIGEST" ] \
  || stop "the task definition the stack pins does not run the stack's image digest"
echo "check $CHECK: target $TARGET, image $DIGEST"
echo "check $CHECK: task definition $TASK_DEFINITION"

# ------------------------------------------------ what each check needs first

listing() {           # listing <prefix> <file>: one whole ListObjectsV2 reply, with the author's credentials
  aws s3api list-objects-v2 --region "$WS7_REGION" --bucket "$BUCKET" --expected-bucket-owner "$ACCOUNT" \
    --prefix "$1" --max-keys 2 --no-paginate --output json >"$2" 2>"$ERR"
}
ledger_must_be_empty() {
  listing ws7/ledger/ "$WORK/ledger.json" || stop "the ledger prefix could not be listed. Nothing was started. [error code: $(why)]"
  py empty "$WORK/ledger.json" \
    || stop "ws7/ledger/ is not empty, or its listing could not be judged. The job's check would call ledger.expire(), which can write a ledger object. Nothing was started."
  echo "check $CHECK: ws7/ledger/ is empty (KeyCount 0, not truncated)"
}

STAMP=$(date -u +%Y%m%dT%H%M%SZ) || stop "the time could not be read"
NONCE="$STAMP-$CHECK"
COUNT=1
EXPECT="$CHECKS/$CHECK.expect"
WHEN=""
ALARMS=""
ARGS=()
case "$CHECK" in
  b0) ;;
  b1) ARGS=("$NONCE") ;;
  b2)
    # TWO OF B2'S PROBES CHANGE NOTHING ONLY IN A STATE NOBODY HAD CHECKED (the ruling of
    # 26 Nov: every "cannot" changes nothing if the permission wrongly exists). The
    # parameter write may not overwrite: so the parameter must exist. The publish goes to
    # a topic that does not exist: so it must not. Both are seen here first, with the
    # author's credentials, or nothing is started.
    PARAMETER="/discharge-eval/ws7/expected/$TARGET"
    if ! HAVE=$(aws ssm get-parameter --region "$WS7_REGION" --name "$PARAMETER" \
        --query Parameter.Name --output text 2>"$ERR") || [ "$HAVE" != "$PARAMETER" ]; then
      stop "the parameter B2's write probe is aimed at could not be shown to exist. The probe changes nothing only if it does. Nothing was started. [error code: $(why)]"
    fi
    if aws sns get-topic-attributes --region "$WS7_REGION" --topic-arn "$TOPIC-setup-no-such" \
        --output json >/dev/null 2>"$ERR"; then
      stop "the topic B2's publish probe is aimed at exists. The probe changes nothing only if it does not. Nothing was started."
    fi
    case "$(why)" in
      NotFound|NotFoundException) ;;
      *) stop "the topic B2's publish probe is aimed at could not be shown not to exist. Nothing was started. [error code: $(why)]" ;;
    esac
    echo "check b2: the parameter its write probe names exists, and the topic its publish probe names does not"
    ARGS=("$B1" "$TARGET" "$KEY") ;;
  b3)
    COUNT=2
    START=$(($(date -u +%s) + 150)) || stop "the time could not be read"
    ARGS=("$NONCE" "$START") ;;
  b4|b6) ARGS=("$TARGET") ;;
  b5)
    # The 23 alarms B5 looks at, by name. EACH MUST BE IN OK BEFORE THE TASK: an alarm still
    # in ALARM from an earlier attempt would make no change for this one to see, and what
    # it did then is not evidence for now. A retry waits until all 23 are back in OK.
    seen=0
    for name in $WS7_ALARM_NAMES; do
      case "$name" in
        discharge-eval-Breach*|discharge-eval-NoBaseline|discharge-eval-SpendGuardTrips)
          ALARMS="$ALARMS $name"; seen=$((seen + 1)) ;;
      esac
    done
    [ "$seen" -eq 23 ] || stop "the list of alarms to look at is $seen names, not 23. Nothing was started."
    # shellcheck disable=SC2086
    aws cloudwatch describe-alarms --region "$WS7_REGION" --alarm-names $ALARMS --output json \
      >"$WORK/alarms.json" 2>"$ERR" || stop "the 23 alarms could not be read. Nothing was started. [error code: $(why)]"
    # shellcheck disable=SC2086
    py quiet "$WORK/alarms.json" $ALARMS \
      || stop "not every one of the 23 alarms B5 looks at is in OK, or they could not be judged. B5 (and a retry of B5) waits until all 23 are back in OK. Nothing was started."
    echo "check b5: each of the 23 alarms is in OK before the task"
    ARGS=("$TARGET") ;;
  c1)
    # `check` looks at the UTC day before its scheduled time: there must be no claim there.
    ledger_must_be_empty
    WHEN=$(py when "$MARGIN_S" 3600 any-day) || stop "a scheduled time could not be made"
    DAY=$(py later "$WHEN" -1 00:00) || stop "the day before could not be worked out"
    listing "ws7/claims/$TARGET/${DAY%%T*}" "$WORK/claim.json" || stop "the claims could not be listed. Nothing was started. [error code: $(why)]"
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
    listing "ws7/claims/$TARGET/${NOW%%T*}" "$WORK/claim.json" || stop "the claims could not be listed. Nothing was started. [error code: $(why)]"
    py holds "$WORK/claim.json" "ws7/claims/$TARGET/${NOW%%T*}" \
      || stop "there is no claim for ${NOW%%T*}. C4 follows C3 on the same UTC day. Nothing was started."
    WHEN=$(py later "$NOW" 1 10:00) || stop "the next day could not be worked out"
    ARGS=("$TARGET" "$WHEN") ;;
  r)
    # The author's throwaway bucket, by its one fixed name: in eu-west-1, this account's, empty.
    OTHER="discharge-eval-setup-r-$ACCOUNT-eu-west-1"
    if ! WHERE=$(aws s3api get-bucket-location --region eu-west-1 --bucket "$OTHER" \
        --expected-bucket-owner "$ACCOUNT" --query LocationConstraint --output text 2>"$ERR") || [ -z "$WHERE" ]; then
      stop "the throwaway bucket $OTHER could not be read. Make it first (the runbook, check R). [error code: $(why)]"
    fi
    [ "$WHERE" = eu-west-1 ] || stop "the throwaway bucket is not in eu-west-1"
    aws s3api list-objects-v2 --region eu-west-1 --bucket "$OTHER" --expected-bucket-owner "$ACCOUNT" \
      --max-keys 2 --no-paginate --output json >"$WORK/other.json" 2>"$ERR" \
      || stop "the throwaway bucket could not be listed [error code: $(why)]"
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
  # THE TIME WAS CHECKED WHEN IT WAS MADE, AND THE PROMPT WAITED. Looked at again, now:
  # not a Wednesday (UTC or London), still the same UTC day (C4 follows on it), and not
  # too old for the task to start in. The one string is kept; it is never made again.
  py still "$WHEN" 3600 "$MARGIN_S" \
    || stop "since C3's time was made it has become a Wednesday (in UTC or in London), or another UTC day, or the time has grown too old to start in. Nothing was started. Run C3 again."
fi

# -------------------------------------------------------------------- the task

aws ecs run-task --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --task-definition "$TASK_DEFINITION" \
  --launch-type FARGATE --count "$COUNT" \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNET],securityGroups=[$GROUP],assignPublicIp=ENABLED}" \
  --overrides "file://$WORK/overrides.json" --output json >"$WORK/run.json" 2>"$ERR" \
  || stop "the task could not be started, as far as this script was told. Read the cluster's tasks by hand before trying again. [error code: $(why)]"
TASKS=$(py tasks "$WORK/run.json" "$COUNT") || stop "the task was not started as asked. Read the cluster's tasks by hand before trying again."
echo "check $CHECK: started $TASKS"
# shellcheck disable=SC2086
aws ecs wait tasks-stopped --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks $TASKS 2>"$ERR" \
  || stop "the task did not stop while this script waited. It may still be running: read it by hand ($TASKS)."
# shellcheck disable=SC2086
aws ecs describe-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks $TASKS --output json \
  >"$WORK/tasks.json" 2>"$ERR" || stop "the stopped task could not be read [error code: $(why)]"

FAILED=0
fail() {
  echo "FAIL: $*"
  FAILED=1
}
ENDED=$(py stopped "$WORK/tasks.json" "$DIGEST" "$COUNT") || fail "the task did not stop cleanly on the stack's image: $ENDED"
echo "check $CHECK: $ENDED"

# ----------------------------------------------------- its log, line by line

log_of() {            # log_of <task ARN> <folder>: EVERY page of that task's own stream, from its first line
  # The class: a reply judged on its first page. get-log-events gives a page and a
  # nextForwardToken; the end of the stream is the token coming back unchanged. So it is
  # asked again until the token repeats, and every page is kept for the judgement.
  local token="" next="" page=0
  rm -rf "$2"
  mkdir "$2" || return 1
  while [ "$page" -lt 50 ]; do
    page=$((page + 1))
    if [ -z "$token" ]; then
      aws logs get-log-events --region "$WS7_REGION" --log-group-name /discharge-eval/ws7 \
        --log-stream-name "ws7/ws7/${1##*/}" --start-from-head --output json >"$2/page-$page.json" 2>"$ERR" \
        || return 1
    else
      aws logs get-log-events --region "$WS7_REGION" --log-group-name /discharge-eval/ws7 \
        --log-stream-name "ws7/ws7/${1##*/}" --start-from-head --next-token "$token" --output json \
        >"$2/page-$page.json" 2>"$ERR" || return 1
    fi
    next=$(py token "$2/page-$page.json" 2>/dev/null) || return 1
    [ "$next" != "$token" ] || return 0
    token="$next"
  done
  return 1            # fifty pages and no end: not judged
}
judged() {            # judged <task ARN> <expect file>: 0 a pass; 1 not; the lines are in $WORK/judged.txt
  local try=0 status=1
  echo "  the log could not be read whole" >"$WORK/judged.txt"
  while [ "$try" -lt 6 ]; do
    try=$((try + 1))
    if log_of "$1" "$WORK/log"; then
      py judge "$2" "$WORK/log" "target=$TARGET" "digest=$DIGEST" >"$WORK/judged.txt"
      status=$?
      # 2: a correct beginning. The rest of the log may not have arrived yet.
      [ "$status" -eq 2 ] || break
    fi
    sleep 10
  done
  return "$status"
}
shown() {             # shown <task ARN>: the judgement, and where to read the lines themselves
  echo "the log of $1, line by line (a line that is not its pass line is not printed here:"
  echo "read it in the console, stream ws7/ws7/${1##*/} of log group /discharge-eval/ws7):"
  cat "$WORK/judged.txt"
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
    shown "$task"
  done
  [ "$created" -eq 1 ] && [ "$taken" -eq 1 ] \
    || fail "not exactly one holder and one that found the key taken ($created held it, $taken found it taken)"
else
  # shellcheck disable=SC2086
  judged $TASKS "$EXPECT" || fail "the task's log is not the pass lines of checks/$CHECK.expect"
  # shellcheck disable=SC2086
  shown $TASKS
fi

# ------------------------------------------- what the author's own credentials add

case "$CHECK" in
  b1)
    echo "check b1: its objects are under ws7/setup/$NONCE/ (for B2: --b1 $NONCE)"
    if ! KIND=$(aws s3api head-object --region "$WS7_REGION" --bucket "$BUCKET" --expected-bucket-owner "$ACCOUNT" \
        --key "ws7/setup/$NONCE/r.md" --query ContentType --output text 2>"$ERR") || [ -z "$KIND" ]; then
      fail "the .md object could not be read back [error code: $(why)]"
    elif [ "$KIND" != "text/markdown; charset=utf-8" ]; then
      fail "the .md object is not stored as Markdown"
    else
      echo "check b1: the .md object is stored as text/markdown; charset=utf-8"
    fi ;;
  b5)
    # Each of the 23 alarms must have gone to ALARM, and THEN acted on the eval topic, SINCE
    # THE TASK'S OWN START as ECS reports it (the class: evidence credited to this attempt
    # that could be an earlier one's). Never this machine's clock, and never a time from
    # before the task: an earlier attempt's alarms are outside the window.
    if ! SINCE=$(py started "$WORK/tasks.json") || [ -z "$SINCE" ]; then
      fail "the task's own start time could not be read, so no alarm's history can be credited to it"
    else
      echo "check b5: the alarms' histories are read from the task's own start, $SINCE"
      try=0 left="$ALARMS"
      while [ -n "$left" ] && [ "$try" -lt 20 ]; do
        try=$((try + 1))
        still=""
        for name in $left; do
          if ! aws cloudwatch describe-alarm-history --region "$WS7_REGION" --alarm-name "$name" \
              --start-date "$SINCE" --output json >"$WORK/history.json" 2>"$ERR" \
              || ! py alarm "$WORK/history.json" "$TOPIC" "$SINCE" >/dev/null; then
            still="$still $name"
          fi
        done
        left="$still"
        [ -z "$left" ] || sleep 30
      done
      if [ -n "$left" ]; then
        fail "these alarms did not go to ALARM and act on the eval topic:$left"
      else
        echo "check b5: each of the 23 alarms went to ALARM and then carried out its action on the eval topic"
        echo "check b5: 23 alarm emails are expected. Each alarm returns to OK by itself, with no email."
        echo "check b5: to run B5 again, wait until all 23 are back in OK: the script stops otherwise."
      fi
    fi ;;
  b6) echo "check b6: one email is expected, 'WS7 set-up check B6 - a test message, not an alert'. Its arrival is yours to see." ;;
  c1)
    echo "check c1: THIS SCRIPT'S PASS IS HALF OF THE PASS. The log says a finding was sent, not which."
    echo "check c1: the other half is the email: it must say 'no claim: the run did not start, or stopped before its claim'. Read it and record it." ;;
  c3) echo "check c3: the claim is at ws7/claims/$TARGET/${WHEN%%T*}. C4 follows on the same UTC day." ;;
  c4)
    echo "check c4: THIS SCRIPT'S PASS IS HALF OF THE PASS. The log says a finding was sent, not which."
    echo "check c4: the other half is the email: it must say 'run ... started and did not finish: no success record'. Read it and record it." ;;
  r)
    aws s3api list-objects-v2 --region eu-west-1 --bucket "$OTHER" --expected-bucket-owner "$ACCOUNT" \
      --max-keys 2 --no-paginate --output json >"$WORK/other.json" 2>"$ERR" \
      || fail "the throwaway bucket could not be listed afterwards [error code: $(why)]"
    py empty "$WORK/other.json" || fail "the throwaway bucket is not empty afterwards: something was written"
    [ "$FAILED" -ne 0 ] || echo "check r: the throwaway bucket is still empty. Delete it now (the runbook, check R)." ;;
esac

if [ "$FAILED" -ne 0 ]; then
  echo "FAIL: check $CHECK. A task that ends with a status other than 0 also sends one 'WS7 eval task stopped' email."
  quit
fi
echo "PASS: check $CHECK. Cost: one task, under one penny."
exit 0
