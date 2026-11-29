# guard.sh - the identity and region check that comes before every AWS step
# (docs/WS7-RUNBOOK.md). Sourced, never run: by the scripts in this folder (bash) and
# by the runbook's blocks (zsh). It defines names and one function, and calls nothing.
#
#   ws7_guard <account>    returns 0 only when the credentials in use belong to the
#                          12-digit account the operator typed, and nothing in the
#                          shell points the AWS CLI at another region or at another
#                          endpoint. It leaves AWS_IGNORE_CONFIGURED_ENDPOINT_URLS=true
#                          exported, so no later command follows a configured endpoint.
#
# It RETURNS; it never exits, so a failed check does not close the operator's shell.
# A script calls it as:   ws7_guard "$ACCOUNT" || exit 1
# A runbook block as:     ws7_guard <account> && { ... }
#
# The one AWS call it makes is sts:GetCallerIdentity, which is free and changes nothing.
# `aws` is called by name only: the tests put a stub first on PATH.
#
# THE LOCALE (28 Nov 2026). This file is sourced into the operator's own zsh, so it
# must not set a locale there. Instead NO PATTERN IN IT HAS A RANGE: the digits are
# written out, and a test holds that. (In a UTF-8 locale bash 3.2 compares a range by
# collation order; see locale.sh.)
#
# NO VALUE OF THE ENVIRONMENT IS EVER HELD IN A SHELL VARIABLE HERE (Codex's re-check
# of PR #11). With shell tracing on, an assignment prints what it assigns, and the
# environment holds the credentials. The endpoint check reads the variables' NAMES
# only, inside a pipe.

WS7_REGION=eu-west-2
WS7_STACK=discharge-eval
WS7_REPOSITORY=discharge-eval
WS7_CLUSTER=discharge-eval
WS7_SCHEDULE_GROUP=discharge-eval
WS7_ALARM_PREFIX=discharge-eval-
WS7_ALARM_COUNT=26
# The stack's alarms BY NAME (Astra's P2 on PR #11). A count cannot tell an alarm that
# was deleted and another made by hand under the prefix. tests/test_eval_template.py
# holds this list to the AlarmName values in infra/eval-template.yaml, both ways.
WS7_ALARM_NAMES="discharge-eval-RunOk discharge-eval-NoBaseline discharge-eval-SpendGuardTrips
discharge-eval-SchedulerTargetError discharge-eval-SchedulerDropped
discharge-eval-BreachRunKind1 discharge-eval-BreachRunKind2 discharge-eval-BreachRunKind3
discharge-eval-BreachSafetyNettingKind1 discharge-eval-BreachSafetyNettingKind2 discharge-eval-BreachSafetyNettingKind3
discharge-eval-BreachMedicationsKind1 discharge-eval-BreachMedicationsKind2 discharge-eval-BreachMedicationsKind3
discharge-eval-BreachStep2AdviceKind1 discharge-eval-BreachStep2AdviceKind2 discharge-eval-BreachStep2AdviceKind3
discharge-eval-BreachCompositionKind1 discharge-eval-BreachCompositionKind2 discharge-eval-BreachCompositionKind3
discharge-eval-BreachHaz03Kind1 discharge-eval-BreachHaz03Kind2 discharge-eval-BreachHaz03Kind3
discharge-eval-BreachAssemblyKind1 discharge-eval-BreachAssemblyKind2 discharge-eval-BreachAssemblyKind3"

ws7_guard() {
  local want="$1" have arn name found
  case "$want" in
    ''|*[!0123456789]*) echo "STOP: give the 12-digit AWS account you mean to act on." >&2; return 1 ;;
  esac
  if [ "${#want}" -ne 12 ]; then
    echo "STOP: give the 12-digit AWS account you mean to act on." >&2; return 1
  fi
  # A shell set up for another region is a mistake to stop on, not one to correct.
  for name in "${AWS_REGION:-}" "${AWS_DEFAULT_REGION:-}"; do
    if [ -n "$name" ] && [ "$name" != "$WS7_REGION" ]; then
      echo "STOP: this shell is set for region $name. The eval stack is in $WS7_REGION only." >&2
      return 1
    fi
  done
  # ANY CONFIGURED ENDPOINT would send the calls somewhere else, STS's answer about
  # who the caller is included (the author's ruling, 26 Nov 2026). Two forms, both
  # closed here before the first call:
  # - a variable: AWS_ENDPOINT_URL, or one for a service (AWS_ENDPOINT_URL_STS, ...).
  #   Any variable whose name starts AWS_ENDPOINT_URL is a STOP.
  # - an `endpoint_url` in a profile of the AWS config file. The AWS CLI is told to
  #   ignore every configured endpoint, and that stays set for every command after
  #   the guard.
  # The names only, and inside the pipe: awk's status is the whole answer (0 none,
  # 3 one is set, anything else the environment could not be read, which is a STOP
  # too). A line of a value that itself begins AWS_ENDPOINT_URL is a STOP as well:
  # it fails closed.
  env | LC_ALL=C awk '/^AWS_ENDPOINT_URL/ { hit = 1 } END { if (NR == 0) exit 4; if (hit) exit 3; exit 0 }'
  found=$?
  if [ "$found" -eq 3 ]; then
    echo "STOP: a variable named AWS_ENDPOINT_URL... is set. Unset every one first." >&2; return 1
  fi
  if [ "$found" -ne 0 ]; then
    echo "STOP: the environment could not be read. Nothing was done." >&2; return 1
  fi
  export AWS_IGNORE_CONFIGURED_ENDPOINT_URLS=true
  # Each command is checked before its output is used.
  if ! have=$(aws sts get-caller-identity --region "$WS7_REGION" --query Account --output text) \
      || [ -z "$have" ]; then
    echo "STOP: the caller's identity could not be read. Nothing was done." >&2; return 1
  fi
  if [ "$have" != "$want" ]; then
    echo "STOP: these credentials are for another account, not the one you named. Nothing was done." >&2
    return 1
  fi
  if ! arn=$(aws sts get-caller-identity --region "$WS7_REGION" --query Arn --output text) \
      || [ -z "$arn" ]; then
    echo "STOP: the caller's identity could not be read. Nothing was done." >&2; return 1
  fi
  export AWS_REGION="$WS7_REGION" AWS_DEFAULT_REGION="$WS7_REGION" AWS_PAGER=""
  echo "guard: account $have, region $WS7_REGION, as $arn"
  return 0
}
