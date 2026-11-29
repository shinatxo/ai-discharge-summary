#!/bin/bash
# schedules.sh - the only thing that switches the two eval schedules on or off
# (ADR-011, "The order of work", slice 6; docs/WS7-RUNBOOK.md).
#
#   infra/eval/schedules.sh --account <12 digits> status
#   infra/eval/schedules.sh --account <12 digits> on
#   infra/eval/schedules.sh --account <12 digits> off
#   infra/eval/schedules.sh --account <12 digits> force-off
#
# NOTHING ON A PATH TO DISABLED ENABLES ANYTHING (the author's ruling, 26 Nov 2026).
# When a live schedule is ENABLED and should not be, the answer is `force-off`: it
# reads each live eval schedule that is ENABLED and writes it back with State
# DISABLED and its definition otherwise unchanged. It changes nothing else, reads both
# again, and exits 0 only if both are DISABLED. It does not touch the stack; if the
# stack's ScheduleState is ENABLED it says to run `off` afterwards. It needs python3
# to copy the schedule's definition. (`on` needs python3 too, to read the alarms' names.)
#
# It changes the stack's ScheduleState parameter through a change set that reuses
# the deployed template and every other parameter, and it refuses a change set that
# holds anything but the two schedules.
#
# `on` REFUSES unless the stack's alarms are the 26 the template names, BY NAME, each
# with its actions on and the eval topic as its one action; and unless the email
# subscription for the stack's own AlertEmail is confirmed, was confirmed with
# authentication (so the link at the foot of an alert email cannot remove it), and
# has no filter policy. A schedule that runs with a silent alarm, or with nobody
# listening, is the failure this guards against. The address is never printed.
#
# Switching on needs the CSO's approval of the incident-log wording (slice 5) and the
# author's yes. Switch on between Thursday 10:00 and Wednesday 04:00 London, so that
# the first event is the Wednesday run and not a check that finds no claim.
#
# COST: none for the switch. Once on, a weekly run spends up to its reservation
# (ADR-011, Costs), inside the £15 a month ceiling.

set -u
# THE C LOCALE, BEFORE ANY PATTERN (locale.sh says why). The call is checked: a
# failed `.` does not stop bash, so a missing locale.sh is caught there.
LC_ALL=C; export LC_ALL

HERE=$(cd "$(dirname "$0")" && pwd) || exit 1
# shellcheck source=locale.sh
. "$HERE/locale.sh"
ws7_locale_selftest || { echo "STOP: this shell does not match patterns as this script needs (the C locale did not take, or infra/eval/locale.sh is missing). Nothing was done." >&2; exit 1; }
# shellcheck source=guard.sh
. "$HERE/guard.sh"

stop() {
  echo "STOP: $*" >&2
  exit 1
}

ACCOUNT="" ACTION=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --account) [ "$#" -ge 2 ] || stop "--account needs a value"; ACCOUNT="$2"; shift 2 ;;
    status|on|off|force-off) [ -z "$ACTION" ] || stop "give one of status, on, off, force-off"; ACTION="$1"; shift ;;
    *) stop "usage: schedules.sh --account <12 digits> status|on|off|force-off" ;;
  esac
done
[ -n "$ACTION" ] || stop "usage: schedules.sh --account <12 digits> status|on|off|force-off"

ws7_guard "$ACCOUNT" || stop "the identity and region check failed"

cfn() { aws cloudformation --region "$WS7_REGION" "$@"; }

stack_parameter() {   # stack_parameter <key>: prints its value; fails if it cannot be read
  local value
  if ! value=$(cfn describe-stacks --stack-name "$WS7_STACK" \
      --query "Stacks[0].Parameters[?ParameterKey=='$1'].ParameterValue | [0]" --output text); then
    return 1
  fi
  printf '%s' "$value"
}

schedule_state() {    # schedule_state <name>: prints ENABLED or DISABLED
  local value
  if ! value=$(aws scheduler get-schedule --region "$WS7_REGION" \
      --group-name "$WS7_SCHEDULE_GROUP" --name "$1" --query State --output text) \
      || [ -z "$value" ]; then
    return 1
  fi
  printf '%s' "$value"
}

SCHEDULES="discharge-eval-ws7-run discharge-eval-ws7-check"

# EVERY SUCCESS THIS SCRIPT REPORTS IS ABOUT THE LIVE SCHEDULES (the author's ruling,
# 26 Nov 2026). The class it closes: exit 0 while a live schedule's state differs from
# the stack's parameter (a schedule changed outside the stack, which CloudFormation
# does not see). `status`, a switch to the state the stack is already in, and a
# switch that was made all end here: both live states are read, and both must be the
# wanted one.
#
# The STOP names each schedule that is out of step and points to `force-off`. IT NEVER
# TELLS THE OPERATOR TO SWITCH ANYTHING ON: a path to DISABLED that enables the
# Wednesday run on the way could start a paid run.
live_must_be() {      # live_must_be <ENABLED|DISABLED>
  local name state drifted=""
  for name in $SCHEDULES; do
    state=$(schedule_state "$name") || stop "the schedule $name could not be read"
    echo "schedule $name is $state"
    if [ "$state" != "$1" ]; then
      drifted="$drifted $name($state)"
    fi
  done
  if [ -n "$drifted" ]; then
    echo "STOP: not $1, which is what the stack's ScheduleState says:$drifted" >&2
    echo "Changed outside the stack. To switch every live eval schedule off, enabling nothing:" >&2
    echo "  infra/eval/schedules.sh --account $ACCOUNT force-off" >&2
    if [ "$1" = ENABLED ]; then
      echo "and then, to bring the stack into line with them:" >&2
      echo "  infra/eval/schedules.sh --account $ACCOUNT off" >&2
    fi
    exit 1
  fi
}

# force-off: every live eval schedule that is ENABLED is written back DISABLED, with
# its definition otherwise unchanged. Nothing is enabled, and the stack is not touched.
if [ "$ACTION" = force-off ]; then
  TMP=$(mktemp -d "${TMPDIR:-/tmp}/ws7-force-off.XXXXXXXX") || stop "no temporary folder could be made"
  [ -n "$TMP" ] && [ -d "$TMP" ] || stop "no temporary folder could be made"
  trap 'rm -rf "$TMP"' EXIT
  whole() {             # whole <name> <file>: the schedule as it is, whole, into <file>
    aws scheduler get-schedule --region "$WS7_REGION" --group-name "$WS7_SCHEDULE_GROUP" \
      --name "$1" --output json >"$2"
  }
  todo=""
  for name in $SCHEDULES; do
    state=$(schedule_state "$name") || stop "the schedule $name could not be read. Nothing was changed."
    echo "schedule $name is $state"
    case "$state" in
      ENABLED) todo="$todo $name" ;;
      DISABLED) ;;
      *) stop "the schedule $name is neither ENABLED nor DISABLED. Nothing was changed." ;;
    esac
  done
  moved=""
  if [ -n "$todo" ]; then
    # The definition as it is BEFORE the operator is asked: kept only to be compared
    # with the one read just before the write.
    for name in $todo; do
      whole "$name" "$TMP/$name.before.json" \
        || stop "the schedule $name could not be read. Nothing was changed."
    done
    printf 'This writes State DISABLED to:%s. Type the stack name to go on: ' "$todo"
    IFS= read -r answer || answer=""
    [ "$answer" = "$WS7_STACK" ] || stop "not confirmed. Nothing was changed."
    for name in $todo; do
      # THE WRITE IS BUILT FROM A READ MADE JUST BEFORE IT, never from the earlier one
      # (the author's ruling, 28 Nov 2026). The class: a read, then a write with no
      # condition, so a stack update between the two is undone by the write.
      # update-schedule takes no condition, so the gap cannot be closed here; it is
      # made as short as this script can make it, and a definition that moved is SAID.
      # (Closing it is a condition on slice 6: ADR-011, "The order of work".)
      whole "$name" "$TMP/$name.json" \
        || stop "the schedule $name could not be read. It was not changed."
      # The same definition with State DISABLED and nothing else different. The three
      # fields the service sets itself are left out, and so is a field with no value.
      # THE NAME AND THE GROUP WRITTEN ARE THE ONES THIS SCRIPT ASKED FOR, never the
      # ones the reply carried (the same ruling): the class is writing back an
      # identifier the service returned. A reply that names another schedule is not
      # copied at all. Status 3: written from a definition that differs from the
      # earlier read.
      python3 -c '
import json, sys
have = json.load(open(sys.argv[1]))
if have.get("Name") != sys.argv[3] or have.get("State") != "ENABLED":
    sys.exit(1)
left_out = ("Arn", "CreationDate", "LastModificationDate")
want = {k: v for k, v in have.items() if k not in left_out and v is not None}
want["Name"], want["GroupName"] = sys.argv[3], sys.argv[4]
want["State"] = "DISABLED"
json.dump(want, open(sys.argv[2], "w"))
before = json.load(open(sys.argv[5]))
sys.exit(0 if before == have else 3)
' "$TMP/$name.json" "$TMP/$name.off.json" "$name" "$WS7_SCHEDULE_GROUP" "$TMP/$name.before.json"
      built=$?
      case "$built" in
        0) ;;
        3) moved="$moved $name(before-the-write)" ;;
        *) stop "the definition of $name could not be copied. It was not changed." ;;
      esac
      [ -s "$TMP/$name.off.json" ] || stop "the definition of $name could not be copied. It was not changed."
      aws scheduler update-schedule --region "$WS7_REGION" \
        --cli-input-json "file://$TMP/$name.off.json" >/dev/null \
        || stop "the schedule $name could not be written. Read both schedules again: run force-off once more."
      echo "schedule $name: written with State DISABLED"
      # And read once more: what is there now must be what was written. Anything else
      # means another writer came after this one. The State is judged below, from a
      # read of its own; this only says that the definition moved.
      if whole "$name" "$TMP/$name.after.json"; then
        python3 -c '
import json, sys
wrote, have = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
left_out = ("Arn", "CreationDate", "LastModificationDate")
now = {k: v for k, v in have.items() if k not in left_out and v is not None}
sys.exit(0 if now == wrote else 3)
' "$TMP/$name.off.json" "$TMP/$name.after.json" || moved="$moved $name(after-the-write)"
      else
        moved="$moved $name(could-not-be-read-after-the-write)"
      fi
    done
  fi
  # Believed only when read back: both DISABLED, or this is not a success.
  left=""
  for name in $SCHEDULES; do
    state=$(schedule_state "$name") || stop "the schedule $name could not be read after the change"
    echo "schedule $name is $state"
    if [ "$state" != DISABLED ]; then
      left="$left $name($state)"
    fi
  done
  [ -z "$left" ] || stop "still not DISABLED:$left"
  echo "force-off: both live eval schedules are DISABLED."
  if [ -n "$moved" ]; then
    echo "WARNING: a definition changed while this script ran:$moved." >&2
    echo "Both schedules are DISABLED. A schedule named above may hold a target that is not the stack's" >&2
    echo "(a stack update, or another writer, at the same time). Before any switch on, re-apply the" >&2
    echo "stack's own definition with infra/eval/deploy.sh, and read its change set." >&2
  fi
  if NOW=$(stack_parameter ScheduleState) && [ "$NOW" = DISABLED ]; then
    echo "The stack's ScheduleState is DISABLED too: nothing more to do."
  else
    echo "The stack's ScheduleState is not DISABLED (or could not be read). Bring the stack into line:"
    echo "  infra/eval/schedules.sh --account $ACCOUNT off"
  fi
  exit 0
fi

NOW=$(stack_parameter ScheduleState) || stop "the stack's ScheduleState could not be read"
case "$NOW" in
  DISABLED|ENABLED) ;;
  *) stop "the stack's ScheduleState is neither DISABLED nor ENABLED" ;;
esac
DIGEST=$(stack_parameter ImageDigest) || stop "the stack's ImageDigest could not be read"
case "$DIGEST" in
  sha256:*) ;;
  *) stop "the stack has no image yet, so it has no schedules (deploy phase 2 first)" ;;
esac

if [ "$ACTION" = status ]; then
  echo "the stack's ScheduleState is $NOW"
  live_must_be "$NOW"
  exit 0
fi

if [ "$ACTION" = on ]; then WANT=ENABLED WORD=ENABLE; else WANT=DISABLED WORD=DISABLE; fi
if [ "$NOW" = "$WANT" ]; then
  echo "the stack's ScheduleState is already $WANT"
  live_must_be "$WANT"
  exit 0
fi

if [ "$ACTION" = on ]; then
  # Every alarm's actions are on, and each alarm's one action is the eval topic.
  if ! TOPIC=$(cfn describe-stacks --stack-name "$WS7_STACK" \
      --query "Stacks[0].Outputs[?OutputKey=='AlertsTopicArn'].OutputValue | [0]" --output text) \
      || [ -z "$TOPIC" ]; then
    stop "the eval topic's ARN could not be read"
  fi
  case "$TOPIC" in
    arn:aws:sns:"$WS7_REGION":"$ACCOUNT":discharge-eval-alerts) ;;
    *) stop "the eval topic is not the one this script expects" ;;
  esac
  # THE ALARMS, BY NAME (Astra's P2 on PR #11). The class: a count standing in for
  # identity. 26 alarms under the prefix is also what one deleted alarm and one made
  # by hand would count. So the names found must be the template's own list
  # (WS7_ALARM_NAMES in guard.sh, which a test holds to the template), and the same
  # list must come back when only the alarms with their actions on are asked for, and
  # again when only those whose one action is the eval topic are.
  #
  # THE NAMES ARE COMPLETE NAMES, NEVER WORDS (Codex's review of PR #12, finding 2; the
  # author's ruling, 28 Nov 2026). The class: a list from AWS judged after the shell
  # has split it on white space. CloudWatch allows a space in an alarm's name, so ONE
  # alarm named with two of the template's names and a space between them would count
  # as both, and a required alarm could be missing while the comparison passed. So
  # the reply is read as a JSON array, each element is one name, and a name that
  # holds white space or is not plain printable ASCII is refused outright: no alarm
  # of the template has one. Only then are the names put one a line.
  alarm_names() {       # alarm_names <[] or a JMESPath filter>: the names, sorted, one a line.
    local raw           # Status 1: not read. Status 3: a name that is not a plain word.
    if ! raw=$(aws cloudwatch describe-alarms --region "$WS7_REGION" --alarm-name-prefix "$WS7_ALARM_PREFIX" \
        --alarm-types MetricAlarm --query "MetricAlarms$1.AlarmName" --output json); then
      return 1
    fi
    printf '%s' "$raw" | python3 -c '
import json, sys
try:
    names = json.load(sys.stdin)
except ValueError:
    sys.exit(1)
if type(names) is not list:
    sys.exit(1)
for name in names:
    if type(name) is not str or not name or not name.isascii() or not name.isprintable() or " " in name:
        sys.exit(3)
sys.stdout.write("".join(name + "\n" for name in sorted(names)))
'
  }
  names_or_stop() {     # names_or_stop <filter>: sets NAMES, or stops
    NAMES=$(alarm_names "$1")
    case "$?" in
      0) ;;
      3) stop "an alarm under $WS7_ALARM_PREFIX has a name that holds white space or is not plain ASCII. The stack's alarms are not the template's: no alarm of the template is named so." ;;
      *) stop "the alarms could not be read" ;;
    esac
  }
  missing_from() {      # missing_from <names found>: the template's names that are not among them
    local name out=""
    for name in $WS7_ALARM_NAMES; do
      case "
$1
" in
        *"
$name
"*) ;;
        *) out="$out $name" ;;
      esac
    done
    printf '%s' "$out"
  }
  # shellcheck disable=SC2086
  WANT_NAMES=$(printf '%s\n' $WS7_ALARM_NAMES | sort) || stop "the alarm names could not be sorted"
  names_or_stop "[]"; have=$NAMES
  if [ "$have" != "$WANT_NAMES" ]; then
    extra=""
    for name in $have; do
      case " $(printf '%s ' $WS7_ALARM_NAMES)" in
        *" $name "*) ;;
        *) extra="$extra $name" ;;
      esac
    done
    stop "the stack's alarms are not the $WS7_ALARM_COUNT the template names. Missing:$(missing_from "$have"). Not the template's:$extra."
  fi
  names_or_stop '[?ActionsEnabled==`true`]'; armed=$NAMES
  [ "$armed" = "$WANT_NAMES" ] \
    || stop "these alarms do not have their actions on:$(missing_from "$armed"). Run: aws cloudwatch enable-alarm-actions, then try again."
  names_or_stop "[?length(AlarmActions)==\`1\` && AlarmActions[0]=='$TOPIC']"; wired=$NAMES
  [ "$wired" = "$WANT_NAMES" ] \
    || stop "these alarms do not have the eval topic as their one action:$(missing_from "$wired")."

  # SOMEONE IS LISTENING: THE CONFIGURED RECIPIENT, ON A PATH NOBODY ELSE CAN CUT (the
  # author's rulings, 26 and 28 Nov 2026). The class: "someone is listening" judged
  # by a subscription existing, not by the configured recipient's own delivery path.
  # - It is the subscription for the stack's own AlertEmail: exactly one.
  # - It is confirmed (it has an ARN, and is not pending).
  # - It was confirmed WITH AUTHENTICATION. One confirmed through the email's link
  #   can be removed by anyone who has an alert email, through the link at its foot.
  # - It has no filter policy, which could drop an alarm.
  # THE ADDRESS IS NEVER PRINTED. (With shell tracing on, bash would print it: it is
  # the operator's own address, on the operator's own screen.)
  email=$(stack_parameter AlertEmail) || stop "the stack's AlertEmail could not be read"
  case "$email" in
    ''|None) stop "the stack has no AlertEmail, so nobody is told. Deploy with WS7_ALERT_EMAIL set." ;;
  esac
  SUBS=$(mktemp "${TMPDIR:-/tmp}/ws7-subs.XXXXXXXX") || stop "no temporary file could be made"
  trap 'rm -f "$SUBS"' EXIT
  aws sns list-subscriptions-by-topic --region "$WS7_REGION" --topic-arn "$TOPIC" \
    --query "Subscriptions[?Protocol=='email'].[SubscriptionArn,Endpoint]" --output text >"$SUBS" \
    || stop "the topic's subscriptions could not be read"
  TAB=$(printf '\t')
  ours=0 sub=""
  while IFS= read -r line || [ -n "$line" ]; do
    if [ "${line#*"$TAB"}" = "$email" ] && [ "${line%%"$TAB"*}" != "$line" ]; then
      ours=$((ours + 1))
      sub=${line%%"$TAB"*}
    fi
  done <"$SUBS"
  rm -f "$SUBS"
  [ "$ours" -eq 1 ] \
    || stop "the eval topic has $ours email subscription(s) for the stack's AlertEmail; it must have exactly one"
  case "$sub" in
    "$TOPIC":?*) ;;
    *) stop "the email subscription for the stack's AlertEmail is not confirmed" ;;
  esac
  attribute() {         # attribute <name>: the subscription's attribute, as text ("None" when absent)
    aws sns get-subscription-attributes --region "$WS7_REGION" --subscription-arn "$sub" \
      --query "Attributes.$1" --output text
  }
  if ! got=$(attribute PendingConfirmation) || [ -z "$got" ]; then
    stop "the subscription's attributes could not be read"
  fi
  [ "$got" = false ] || stop "the email subscription for the stack's AlertEmail is not confirmed"
  if ! got=$(attribute ConfirmationWasAuthenticated) || [ -z "$got" ]; then
    stop "the subscription's attributes could not be read"
  fi
  [ "$got" = true ] \
    || stop "the email subscription was not confirmed with authentication, so the link in any alert email removes it. Replace it: docs/WS7-RUNBOOK.md, section 1, 'The alert subscription'."
  if ! got=$(attribute FilterPolicy) || [ -z "$got" ]; then
    stop "the subscription's attributes could not be read"
  fi
  [ "$got" = None ] || stop "the email subscription has a filter policy, which could drop an alarm. Remove it first."
  echo "schedules: $WS7_ALARM_COUNT alarms, each the template's by name, armed and wired to the eval topic; the configured address is subscribed, confirmed with authentication, and unfiltered"
fi

NAME="ws7-schedules-$(date -u +%Y%m%dT%H%M%SZ)"
cfn create-change-set --stack-name "$WS7_STACK" --change-set-name "$NAME" \
  --change-set-type UPDATE --use-previous-template --capabilities CAPABILITY_NAMED_IAM \
  --parameters "ParameterKey=Target,UsePreviousValue=true" \
               "ParameterKey=ImageDigest,UsePreviousValue=true" \
               "ParameterKey=AlertEmail,UsePreviousValue=true" \
               "ParameterKey=ScheduleState,ParameterValue=$WANT" >/dev/null \
  || stop "the change set could not be created"

# The deletion is tried, and the line says whether it was made (deploy.sh says why).
discard() {
  if cfn delete-change-set --stack-name "$WS7_STACK" --change-set-name "$NAME" >/dev/null 2>&1; then
    echo "The change set was not executed. It was deleted. The schedules are as they were." >&2
  else
    echo "The change set was not executed. ITS DELETION WAS TRIED AND COULD NOT BE CONFIRMED: $NAME may still be listed on $WS7_STACK. It changes nothing unless someone executes it. Delete it by hand. The schedules are as they were." >&2
  fi
}

cfn wait change-set-create-complete --stack-name "$WS7_STACK" --change-set-name "$NAME" \
  || { discard; stop "the change set was not created"; }

# The change set must be the two schedules, modified, and nothing else.
query() {
  cfn describe-change-set --stack-name "$WS7_STACK" --change-set-name "$NAME" --query "$1" --output text
}
if ! all=$(query 'length(Changes)') || [ -z "$all" ]; then
  discard; stop "the change set could not be read"
fi
if ! ours=$(query "length(Changes[?ResourceChange.ResourceType=='AWS::Scheduler::Schedule' && ResourceChange.Action=='Modify' && (ResourceChange.LogicalResourceId=='RunSchedule' || ResourceChange.LogicalResourceId=='CheckSchedule')])") \
    || [ -z "$ours" ]; then
  discard; stop "the change set could not be read"
fi
if [ "$all" != "2" ] || [ "$ours" != "2" ]; then
  discard; stop "the change set is not the two schedules and nothing else ($all changes, $ours of them the schedules)"
fi

printf 'This sets both schedules to %s. Type %s to go on: ' "$WANT" "$WORD"
IFS= read -r answer || answer=""
if [ "$answer" != "$WORD" ]; then
  discard; stop "not confirmed"
fi

cfn execute-change-set --stack-name "$WS7_STACK" --change-set-name "$NAME" \
  || stop "the change set could not be executed"
cfn wait stack-update-complete --stack-name "$WS7_STACK" || stop "the stack did not finish updating"

live_must_be "$WANT"
echo "schedules: done. Both are $WANT."
exit 0
