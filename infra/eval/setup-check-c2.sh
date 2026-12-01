#!/bin/bash
# setup-check-c2.sh - set-up check C2: the scheduled time EventBridge Scheduler hands the
# job, its format, and that it is the schedule's own time and not the task's start
# (ADR-011, "Set-up acceptance checks for slice 3"; docs/WS7-RUNBOOK.md, section 5).
#
#   infra/eval/setup-check-c2.sh --account <12 digits>
#
# IT MAKES ONE SCHEDULE THAT FIRES, ONCE. This is the only script that creates a
# schedule, and it holds exactly one create-schedule (a test holds that).
# - It COPIES THE LIVE CHECK SCHEDULE'S OWN TARGET, unchanged, as get-schedule returns it:
#   the role, the pinned task-definition revision, the network and the input. So it
#   tests the stack's own check target, not one written here. It is built from every
#   field get-schedule returns but the three read-only ones, and changes only the name,
#   the at() expression, the time zone, ActionAfterCompletion and State.
# - THAT TARGET IS CHECKED AGAINST WHAT THE STACK PINS BEFORE IT IS COPIED: one container
#   override, named ws7, whose command is exactly the stack's check command (`check`,
#   the stack's Target, the schedule's own time); the task-definition revision the stack
#   pins, by its ARN; a task count of 1; a window that is OFF; no start or end date.
#   Otherwise nothing is created. `check` makes no claim and no model call.
# - Its name starts discharge-eval-ws7-setup-c2- and ends in a time stamp. create-schedule
#   cannot write over a schedule that exists, and this script never names either of the
#   stack's two schedules in a write. It never touches the stack or its ScheduleState.
# - ITS INSTANT IS MADE AFTER THE TYPED C2, never before: the first whole minute more
#   than three minutes ahead (so three to four), in Europe/Paris (not at UTC in winter,
#   so the value's form under an offset is seen now). Just before create-schedule the
#   instant must still be at least two minutes ahead, or nothing is made. It deletes
#   itself after it fires.
# - FOR THOSE MINUTES THE EVAL SCHEDULE GROUP HOLDS ONE ENABLED SCHEDULE. deploy.sh and
#   schedules.sh read the stack's two schedules by name and do not see it; force-off
#   does not disable it. To stop it before it fires: Ctrl-C here (this script deletes
#   it), or the one guarded delete-schedule command it prints.
# - DELETED ON ANY END THIS SCRIPT CAN CATCH. From just before create-schedule the
#   schedule is treated as POSSIBLY MADE, whatever the CLI returns: a create that reports
#   an error may still have made it. The clean-up looks for it by its own name and
#   deletes it unless GetSchedule itself answers ResourceNotFoundException, and says which.
#   - ITS OWN SCHEDULE ONLY: the name is unique to each invocation (a time stamp and 16
#     random hex characters), and a ConflictException from this script's own
#     CreateSchedule means the schedule is not this attempt's: it is left alone.
#   - NO AMBIGUOUS VERDICT: "not there" is said only when the Scheduler operation that was
#     called answered ResourceNotFoundException. The same code from anything else (a
#     credential provider, say) is "may still exist", with the command.
#   - IT FINISHES: INT and TERM that arrive while the clean-up runs are deferred until it
#     is done, and the script then ends with the status the signal asked for.
#   - A KILL IT CANNOT CATCH: the guarded delete command is printed once BEFORE the create.
#
# `check` calls ledger.expire(), which writes a ledger object when an open entry is past
# its expiry: so this STOPS unless ws7/ledger/ is empty. It sends one email ("no claim").
#
# THE PROOF IS NOT IN THE LOG: `check` never prints its scheduled time. It is read from the
# started task's own command, as ECS reports it. The value must be the schedule's instant,
# to the second, compared as instants: it passes whether it carries Z or an offset. The
# literal string is printed, to be recorded.
#
# COST: one task, under one penny. EVERY LINE THIS PRINTS IS A FIXED LABEL OR A VALUE THAT
# MATCHED A PATTERN (hold (c)): a line of the log only when it is its pass line; never
# the AWS CLI's own error text, whose stderr goes to a file in the work folder (a STOP
# prints at most the error's code); and no line of the guard's output, which names the
# caller and can carry a value. ON ANY PATH, INTERRUPTS INCLUDED: after its first lines
# this script sends descriptor 2 nowhere, for itself and every program it runs, and
# writes its own lines for stderr through descriptor 3.
# EVERY AWS COMMAND IT PRINTS FOR THE AUTHOR TO RUN BY HAND STARTS WITH THE GUARD (hold (h)).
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
LIVE=discharge-eval-ws7-check
MINUTES=3

WORK="" ERR="" NAME="" MAYBE=0 ENDING=0 SIGNALLED=0
# MAYBE: 0 nothing of this attempt's can exist; 1 this attempt's schedule may exist (from
# just before create-schedule until it is SEEN to be gone); 2 a schedule of this name was
# already there when this script tried to create it, so it is NOT this attempt's.
gone() {              # is the one-off schedule gone? 0 ONLY when GetSchedule itself answers ResourceNotFoundException
  aws scheduler get-schedule --region "$WS7_REGION" --group-name "$WS7_SCHEDULE_GROUP" --name "$NAME" \
    --query Name --output text >/dev/null 2>"$WORK/gone.txt" && return 1
  # The code AND the operation the CLI was calling: the same code from a credential
  # provider (the command never reached Scheduler) is not Scheduler's answer.
  py answered "$WORK/gone.txt" ResourceNotFoundException GetSchedule
}
by_hand() {           # the one command for the author to run by hand: THE GUARD FIRST, as the runbook writes it
  # ${ACCOUNT} is printed as it stands, braced: the author's shell holds it (the runbook's set-up).
  echo "  ws7_guard \${ACCOUNT} && aws scheduler delete-schedule --region $WS7_REGION --group-name $WS7_SCHEDULE_GROUP --name $NAME"
}
on_signal() {         # INT and TERM. WHILE THE CLEAN-UP RUNS THEY ARE DEFERRED: noted, and obeyed when it has finished
  if [ "$ENDING" -eq 1 ]; then
    SIGNALLED=$1
  else
    exit "$1"
  fi
}
cleanup() {
  local status=$?
  ENDING=1
  # The schedule deletes itself after it fires. If this script ends first, it is deleted
  # here: THIS ATTEMPT'S OWN, by its own name, and no other. One line says what was found.
  # "Not there" is said only on ResourceNotFoundException from the Scheduler operation
  # that was called. Anything else is "may still exist", with the command.
  if [ "$MAYBE" -eq 2 ]; then
    echo "the clean-up: a schedule named $NAME was there before this script tried to make it (CreateSchedule answered ConflictException). It is not this attempt's: it was left alone, and nothing was deleted." >&3
  elif [ "$MAYBE" -eq 1 ] && [ -n "$WORK" ] && [ -d "$WORK" ]; then
    if gone; then
      echo "the clean-up: the one-off schedule $NAME is not there (GetSchedule answered ResourceNotFoundException)" >&3
    elif aws scheduler delete-schedule --region "$WS7_REGION" --group-name "$WS7_SCHEDULE_GROUP" \
        --name "$NAME" >/dev/null 2>"$WORK/delete.txt"; then
      echo "the clean-up: the one-off schedule $NAME was deleted by this script" >&3
    elif py answered "$WORK/delete.txt" ResourceNotFoundException DeleteSchedule; then
      echo "the clean-up: the one-off schedule $NAME is not there (DeleteSchedule answered ResourceNotFoundException)" >&3
    else
      echo "the clean-up: THE ONE-OFF SCHEDULE $NAME MAY STILL EXIST. Delete it:" >&3
      by_hand >&3
    fi
  elif [ "$MAYBE" -eq 1 ]; then
    echo "the clean-up: THE ONE-OFF SCHEDULE $NAME MAY STILL EXIST (this script's work folder is gone, so it could not look). Delete it:" >&3
    by_hand >&3
  fi
  if [ "$SIGNALLED" -ne 0 ]; then
    status=$SIGNALLED       # a signal came while the clean-up ran: it finished first, and ends as the signal asked
  fi
  if [ "$status" -ne 0 ] && [ "${SAID:-0}" -eq 0 ]; then
    echo "STOP: this script ended early, with status $status, without a STOP or a FAIL of its own (130 and 143 are an interrupt). Nothing above is a PASS." >&3
  fi
  if [ -n "$WORK" ] && [ -d "$WORK" ]; then
    rm -rf "$WORK"
  fi
  trap - EXIT
  exit "$status"
}
trap cleanup EXIT
trap 'on_signal 130' INT
trap 'on_signal 143' TERM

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

ACCOUNT=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --account) [ "$#" -ge 2 ] || stop "--account needs a value"; ACCOUNT="$2"; shift 2 ;;
    *) stop "usage: setup-check-c2.sh --account <12 digits>" ;;
  esac
done

# The work folder first (it is on this machine: no AWS call). mktemp's own message, which
# names the path it tried, goes nowhere (descriptor 2, above).
WORK=$(mktemp -d "${TMPDIR:-/tmp}/ws7-check-c2.XXXXXXXX") || stop "no temporary folder could be made"
[ -n "$WORK" ] && [ -d "$WORK" ] || stop "no temporary folder could be made"
ERR="$WORK/aws-stderr.txt"

# THE GUARD, BEFORE ANY AWS CALL OF THIS SCRIPT'S. NO LINE OF THE GUARD'S OWN OUTPUT IS
# SHOWN: its last line names the caller, and its STOP sentences can carry a value (the
# region it found in the shell). A failure is this script's one fixed sentence.
if ! ws7_guard "$ACCOUNT" >/dev/null; then
  stop "the identity and region check failed. Nothing was done. This script does not print the guard's reason: the check day's first block (infra/eval/schedules.sh --account ... status) runs the same check and says it."
fi
echo "guard: account $ACCOUNT, region $WS7_REGION"

aws cloudformation describe-stacks --region "$WS7_REGION" --stack-name "$WS7_STACK" --output json \
  >"$WORK/stack.json" 2>"$ERR" || stop "the stack could not be read [error code: $(why)]"
value() {
  py stack "$WORK/stack.json" "$1" || stop "the stack's $1 could not be read, or is not what it should be"
}
DIGEST=$(value ImageDigest) || quit
TARGET=$(value Target) || quit
STATE=$(value ScheduleState) || quit
BUCKET=$(value BucketName) || quit
TASK_DEFINITION=$(value TaskDefinitionArn) || quit
[ "$STATE" = DISABLED ] || stop "the stack's ScheduleState is $STATE. The set-up checks are run with both schedules DISABLED."
[ "$BUCKET" = "discharge-eval-$ACCOUNT-$WS7_REGION" ] || stop "the stack's bucket is not the eval bucket of this account"

listing() {
  aws s3api list-objects-v2 --region "$WS7_REGION" --bucket "$BUCKET" --expected-bucket-owner "$ACCOUNT" \
    --prefix "$1" --max-keys 2 --no-paginate --output json >"$2" 2>"$ERR"
}
listing ws7/ledger/ "$WORK/ledger.json" || stop "the ledger prefix could not be listed. Nothing was made. [error code: $(why)]"
py empty "$WORK/ledger.json" \
  || stop "ws7/ledger/ is not empty, or its listing could not be judged. The job's check would call ledger.expire(), which can write a ledger object. Nothing was made."
echo "check c2: ws7/ledger/ is empty (KeyCount 0, not truncated)"

# THE LIVE CHECK SCHEDULE, AS IT IS: its target is what the one-off schedule runs. It is
# held to what the stack pins BEFORE the author is asked for anything.
aws scheduler get-schedule --region "$WS7_REGION" --group-name "$WS7_SCHEDULE_GROUP" --name "$LIVE" \
  --output json >"$WORK/live.json" 2>"$ERR" \
  || stop "the live check schedule could not be read. Nothing was made. [error code: $(why)]"
py c2-live "$WORK/live.json" "$TARGET" "$TASK_DEFINITION" \
  || stop "the live check schedule's target is not the stack's check command on the revision the stack pins, or the schedule is not as the stack makes it. Nothing was made."

echo "check c2: the live check schedule's target is the stack's check command for $TARGET, on $TASK_DEFINITION"
echo "check c2: a one-off schedule will run that target, once, between $MINUTES and $((MINUTES + 1)) minutes after you type C2."
echo "check c2: until it fires the eval schedule group holds one ENABLED schedule. It runs check only."
printf 'Type C2 to make it: '
IFS= read -r answer || answer=""
[ "$answer" = C2 ] || stop "not confirmed. Nothing was made."

# THE INSTANT IS MADE NOW, AFTER THE TYPED WORD (the class: a time checked once and used
# after a wait). The name's stamp and the claim-day check below are made from this
# moment too.
STAMP=$(date -u +%Y%m%dT%H%M%SZ) || stop "the time could not be read. Nothing was made."
# A NAME UNIQUE TO THIS INVOCATION, not only to its second: two runs started in one second
# must never share a name, or one's clean-up would act on the other's schedule. 61
# characters; Scheduler allows 64.
UNIQUE=$(py nonce) || stop "no name could be made for the schedule. Nothing was made."
NAME="discharge-eval-ws7-setup-c2-$STAMP-$UNIQUE"
INSTANT=$(py c2-schedule "$WORK/live.json" "$WORK/once.json" "$NAME" "$MINUTES" "$TARGET" "$TASK_DEFINITION") \
  || stop "the one-off schedule was not built: the live check schedule's target is not the stack's check command. Nothing was made."
# `check` at that instant looks at the UTC day before it: there must be no claim there.
DAY=$(py later "$INSTANT" -1 00:00) || stop "the day before could not be worked out. Nothing was made."
listing "ws7/claims/$TARGET/${DAY%%T*}" "$WORK/claim.json" || stop "the claims could not be listed. Nothing was made. [error code: $(why)]"
py empty "$WORK/claim.json" \
  || stop "there is a claim for ${DAY%%T*} (C3 ran that day?). C2 needs a day with no claim. Nothing was made."
echo "check c2: the one-off schedule $NAME runs the live check schedule's own target, once, at $INSTANT"

# JUST BEFORE THE CREATE: the instant must still be at least two minutes ahead, or
# nothing is made. What Scheduler does with a time that has passed is not relied on.
py ahead "$INSTANT" 120 \
  || stop "the schedule's instant is no longer at least two minutes ahead. Nothing was made. Run C2 again."

# BEFORE THE CREATE, the one command that deletes this attempt's schedule, so that it is
# on the screen whatever happens next (a kill this script cannot catch included).
echo "check c2: IF THIS SCRIPT STOPS BEFORE A LINE STARTING 'the clean-up:' APPEARS, the schedule may exist. This deletes it:"
by_hand

# FROM HERE THE SCHEDULE MAY EXIST, WHATEVER create-schedule RETURNS. MAYBE is set before
# the call and is never set back by a failure: the clean-up looks for the schedule by its
# name on any end. ONE EXCEPTION: ConflictException from this script's own CreateSchedule
# says a schedule of this name was already there, so it is not this attempt's. The
# clean-up then leaves it alone, and says so.
MAYBE=1
if ! aws scheduler create-schedule --region "$WS7_REGION" --cli-input-json "file://$WORK/once.json" >/dev/null 2>"$ERR"; then
  if py answered "$ERR" ConflictException CreateSchedule; then
    MAYBE=2
    stop "a schedule of this attempt's name already exists, and this script did not make it. Nothing was made, and nothing is deleted. Run C2 again."
  fi
  stop "the one-off schedule could not be made, as far as this script was told. IT MAY EXIST ALL THE SAME: the clean-up below looks for it by its name and says what it found. [error code: $(why)]"
fi
echo "check c2: made. To stop it before it fires: Ctrl-C here (this script then deletes it), or the command above."

# Wait for the task it starts: up to ten minutes from now.
try=0 TASK="" LITERAL="" VERDICT=""
while [ "$try" -lt 40 ] && [ -z "$TASK" ]; do
  try=$((try + 1))
  sleep 15
  # BOTH lists, each a whole list, or this poll counts for nothing (the class: a choice
  # made from part of a list).
  aws ecs list-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --desired-status RUNNING \
    --output json >"$WORK/running.json" 2>"$ERR" || continue
  aws ecs list-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --desired-status STOPPED \
    --output json >"$WORK/stopped.json" 2>"$ERR" || continue
  found=$(py listed "$WORK/running.json" "$WORK/stopped.json" 2>/dev/null) || continue
  # shellcheck disable=SC2086
  set -- $found
  [ "$#" -gt 0 ] || continue
  aws ecs describe-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks "$@" --output json \
    >"$WORK/tasks.json" 2>"$ERR" || continue
  if py c2-task "$WORK/tasks.json" "$INSTANT" "$#" >"$WORK/c2.txt" 2>/dev/null || [ "$?" -eq 1 ]; then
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

aws ecs wait tasks-stopped --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks "$TASK" 2>"$ERR" \
  || stop "the task did not stop while this script waited. Read it by hand ($TASK)."
aws ecs describe-tasks --region "$WS7_REGION" --cluster "$WS7_CLUSTER" --tasks "$TASK" --output json \
  >"$WORK/tasks.json" 2>"$ERR" || stop "the stopped task could not be read [error code: $(why)]"
ENDED=$(py stopped "$WORK/tasks.json" "$DIGEST" 1) || fail "the task did not stop cleanly on the stack's image: $ENDED"
echo "check c2: $ENDED"

log_of() {            # log_of <task ARN> <folder>: EVERY page of that task's own stream, from its first line
  # The class: a reply judged on its first page. The end of the stream is the
  # nextForwardToken coming back unchanged: it is asked again until the token repeats.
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
try=0 status=1
echo "  the log could not be read whole" >"$WORK/judged.txt"
while [ "$try" -lt 6 ]; do
  try=$((try + 1))
  if log_of "$TASK" "$WORK/log"; then
    py judge "$CHECKS/c2.expect" "$WORK/log" "target=$TARGET" >"$WORK/judged.txt"
    status=$?
    [ "$status" -eq 2 ] || break
  fi
  sleep 10
done
[ "$status" -eq 0 ] || fail "the task's log is not the pass lines of checks/c2.expect"
echo "the log of $TASK, line by line (a line that is not its pass line is not printed here:"
echo "read it in the console, stream ws7/ws7/${TASK##*/} of log group /discharge-eval/ws7):"
cat "$WORK/judged.txt"

# The schedule deleted itself after it fired: seen, not assumed.
try=0
while [ "$try" -lt 6 ] && ! gone; do
  try=$((try + 1))
  sleep 10
done
if gone; then
  MAYBE=0
  echo "check c2: the one-off schedule is gone (it deleted itself)"
else
  fail "the one-off schedule is still there. It is deleted as this script ends."
fi

if [ "$FAILED" -ne 0 ]; then
  echo "FAIL: check c2."
  quit
fi
echo "check c2: one email is expected: 'no claim: the run did not start, or stopped before its claim'. Read it and record it."
echo "PASS: check c2. Cost: one task, under one penny."
exit 0
