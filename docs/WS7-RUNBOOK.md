# WS7 runbook: the `discharge-eval` stack

How the author deploys and operates the WS7 eval stack by hand (ADR-011 D4; slice 3). The design
is in `docs/adr/ADR-011-ws7-scheduled-eval.md`; the job is described in `docs/WS7-ENTRYPOINT.md`.

**What has been run, and what has not.** Sections 1 to 4, the lifecycle check (L) and the set-up
checks A1 to A5 and C10 were run on 28 Nov 2026, from commit `b44d8ac`; "The first deploy,
28 Nov 2026", at the end, is the record. A fact that deploy settled is marked **Seen 28 Nov 2026**
where it is used, with what was observed. Nothing else here has been run: not sections 6 to 10, and
not the set-up checks B0 to B6, C1 to C4 and R.

**These AWS facts are still unchecked.** Each is from AWS's documentation or from memory, not from
this account, and each section says what to do if AWS disagrees:

- that EventBridge Scheduler substitutes `<aws.scheduler.scheduled-time>` inside an ECS target's
  input (check C2);
- that `update-schedule` accepts `get-schedule`'s own output, which is `force-off`'s write path
  (section 6);
- that the AWS CLI honours `AWS_IGNORE_CONFIGURED_ENDPOINT_URLS` against a configured endpoint (the
  tests show only that the guard sets it before its first call);
- what ECR does when the very same image is pushed twice (section 2);
- the price of about 2 pence a month for each image kept in ECR;
- what a change set shows for a change to a `DeletionPolicy` alone (section 9);
- how AWS counts the 8,192 characters of a task's overrides (the set-up checks' scripts).

**The 28 Nov deploy ran every `infra/eval/*.sh` call with `LC_ALL=C` in front** (the author's
decision that morning, after a false STOP: in a UTF-8 locale macOS's bash compares a character
range by collation order, and `push-image.sh` took every tracked path for "not plain ASCII"). From
the merge of `task/ws7-deploy-followups` on, each script sets the C locale for itself, tests that
it took, and stops if it did not. **No prefix is needed.**

## The rules

- **Every step that calls AWS needs the author's yes at the time.** A deploy, a push, a task and a
  switch are each a separate yes. Nothing here is run by CI or by Claude.
- **Every AWS step starts with the identity and region check.** The scripts in `infra/eval/` call
  `ws7_guard` themselves. Each runnable block below starts with it. It stops unless the
  credentials in use belong to the account you typed, and nothing in the shell points at another
  region. The stack is in `eu-west-2` only.
- **Nothing here touches `discharge-audit` or `discharge-web`.** No command names either stack,
  either stack's buckets, or the SAM bucket.
- **No real patient data.** The stack evaluates synthetic runs only.
- **Read each block before you run it.** Run the blocks from the repository's root, in `zsh`.
  Every variable in a block is written `${NAME}`, never `$NAME`: in zsh a colon after a bare
  name starts a modifier, so `$ACCOUNT:role` loses its `:r`. A test fails on the bare form.
  Each block is `ws7_guard $ACCOUNT && () { … }`: the guard first, then an anonymous function, so
  that a `STOP` inside it ends the block and not your shell.
- **No block holds a value for you to fill in.** A placeholder inside a block is a parse error in
  zsh, so nothing in the block runs: it fails safe, and it cost two attempts on the deploy day.
  Every value you supply is named in words above its block and typed on a line of your own. The
  block then checks the value's shape before it uses it. A test fails on a placeholder in a block,
  and every block is parsed by zsh itself.
- **A check ends in a line that says `PASS`, or in a `STOP` or `FAIL`.** Where a check still asks
  you to read values against a list, it says so.

- **A block is written to be pasted into an interactive zsh, which is not the shell a script
  runs in** (Codex's review of PR #12; the author's ruling, 28 Nov 2026). The class: a block that
  behaves differently when pasted at a prompt than when `zsh -n` parses it. Its members, and what
  is done about each:
  - **History expansion.** At a prompt, `!` followed by anything but a space, `=` or `(` is
    replaced from the history, or stops the line with "no such event", even inside double quotes.
    **No block has such a `!`**: a pattern that excludes characters is written `[^…]`. The set-up
    lines below also switch history expansion off (`no_bang_hist`), so that a value you type
    yourself cannot trip it either; the blocks do not rely on that, and a test runs every one
    with it left on.
  - **Comments.** At a prompt, `#` starts a comment only with `interactive_comments` set. Without
    it, a comment line is run as a command, and the words after a `#` on a command's own line
    are handed to that command. The set-up lines set it, and the blocks rely on it.
  - **Aliases.** A prompt expands them and a script does not, so an alias named `aws`, `grep` or
    `sort` would change what a block runs. The set-up lines switch alias expansion off
    (`no_aliases`). If you reach `aws` through an alias, the identity check then stops: use the
    real command in this shell.
  - **Spelling correction** (`correct`, `correct_all`) asks a question at a prompt, and a pasted
    block would answer it with its next line. The set-up lines switch it off.
  - **Shell tracing** (`xtrace`) prints every assignment with its value, and two blocks hold the
    alert address or the confirmation token. The set-up line switches tracing off, and each of
    those two blocks switches it off for itself as well.
  - **An option takes effect for what is read after it, and a paste is read whole before any of
    it runs.** So the set-up is two pastes: the options alone, then the `source` alone. Pasted
    together, an alias named `source` would be taken before `no_aliases` could stop it (Codex's
    re-check of PR #12). **Every word of both lines starts with a backslash**, which no alias can
    take: the command, each option and the path (Codex's review of PR #13, finding 6). A global
    alias (`alias -g`) is taken wherever its word stands, not only first on a line. With a
    backslash on `setopt` and `source` alone, a global alias on an option's word was taken and
    that option was never set; when the word was `no_aliases`, aliases stayed on and one on the
    path was taken as well. Neither line holds a comment or a `!`.
  - **Every block starts at the left margin, outside any list** (the same re-check). Inside a
    numbered step, GitHub's rendering ended a block at its first line that was not indented, so
    its copy button gave a block cut short. A test models that and holds every block to it.
  - A test feeds every block to an interactive zsh (`zsh -f -i`, the block on its input), in a
    shell that already holds aliases, global ones included, on the words of the set-up lines.
    **No test pastes anything through a pseudo-terminal**: the sandbox the tests ran in has none,
    so a bracketed paste into a terminal is untested. That is why the check day starts with one
    real paste (section 5, "The order of the day", step 0). A shell fed on its input is not your
    terminal.

Set this once in the shell you use, and use that shell for nothing else. Type `ACCOUNT=` followed
by the 12-digit account, on a line of your own. The account is the one in
`.github/workflows/ci-cd.yml`. Then paste this line, by itself, and press Return:

```zsh
\setopt \interactive_comments \no_bang_hist \no_aliases \no_correct \no_correct_all \no_xtrace
```

And then this one, by itself:

```zsh
\source \infra/eval/guard.sh
```

`ws7_guard` refuses anything but twelve ASCII digits, so a mistyped or missing account stops every
block at its first line.

## What it costs

| Step | Cost |
|---|---|
| Deploy phase 1 | Starts the stack's fixed cost: about £2.70 to £2.90 a month (the key, £0.80; 26 alarms, £1.84 to £2.08). See `docs/COST.md` for which prices are unchecked |
| Push an image | About 2 pence a month for each image kept in ECR (unchecked) |
| Deploy phase 2, a parameter, a switch | Nothing |
| A task for a set-up check | Under one penny (Fargate, 0.5 vCPU and 1 GB, for a minute or two) |
| The Thursday check | Under one penny a week |
| A scheduled run | Model spend up to its reservation: £1.96 (v1) or £6.62 (pipeline), inside the £15 a month ceiling (ADR-011, Costs) |
| Tear-down | The retained key keeps costing £0.80 a month until it is scheduled for deletion |

## 1. Deploy phase 1: everything except the task

Phase 1 has no image, so it has no task definition and no schedule. Nothing can run.

The alert address comes from your shell and is never written here or in the repository. Type
`export WS7_ALERT_EMAIL=` followed by the address, on a line of your own. Then:

```zsh
infra/eval/deploy.sh --account ${ACCOUNT} --target v1
```

Afterwards, `unset WS7_ALERT_EMAIL`: a later deploy with it unset keeps the address.

- `--target` is `v1` until W11 and `pipeline` after it (ADR-011 D2). If the stack is not up by about
  30 Nov 2026, the v1 target is dropped (D4): use `pipeline`, and nothing runs until W11.
- **`--target` is for this first deploy only.** Every later deploy keeps the stack's target and
  refuses `--target`. The one way to change it is `--change-target` (section 9, at W11).
- The script makes a change set, prints its table, and waits for you to type the stack name.
  Read the table first. A first deploy adds 50 resources. **Seen 28 Nov 2026:** 50 rows, all
  `Add`, replacement `None`; created in about eight minutes; 14 outputs.
- AWS then emails a subscription confirmation. **Do not choose the link in it.** Confirm it from
  the command line, with authentication: "The alert subscription", below. An alarm cannot tell
  you anything until you do.
- **`discharge-eval-RunOk` goes to `ALARM` within minutes of the create, before you can have
  confirmed.** That is expected (check A4), and its one email is therefore not sent. **Seen
  28 Nov 2026:** in `ALARM` at 07:48:19 UTC, about a minute after the stack finished; the
  subscription was confirmed between 07:47 and 07:50; no email arrived for it.
- The script switches on termination protection.

If it fails:

| What AWS says | What it most likely is |
|---|---|
| The alarm `discharge-eval-RunOk` is refused | Seven one-day periods with a wall clock window is the most CloudWatch allows (ADR-011 D9), and it is untested. The fallback in D9 is one one-week period. Stop and tell Claude: it is a template change |
| A policy is refused for an invalid principal or action | The statement that denies the CI role, or a service principal. Stop: it is a template change |
| The bucket name is taken | Someone else owns `discharge-eval-<account>-eu-west-2`. Stop |

A failed first create leaves the stack in `ROLLBACK_COMPLETE`. Delete it (section 10) before the
next try. The key, the bucket and the bucket's policy are retained when a create rolls back: remove
them by hand, or the next create fails on the bucket's name.

**Seen 28 Nov 2026:** none of the three happened. CloudWatch accepted seven one-day periods with a
wall clock window, and every policy was accepted.

### The alert subscription: confirmed from the command line, never by the link

**Why.** A subscription confirmed by choosing the link in the email can be removed by anyone who
holds one alert email: every message carries an unsubscribe link at its foot, and it works without
signing in to AWS. One click would silence every alert. A subscription confirmed with
`AuthenticateOnUnsubscribe` can be removed only by the topic's owner or the subscription's owner,
signed in; anyone else who uses the link is told "Subscription not removed".

- Sources, read 28 Nov 2026: AWS, *How do I keep mailing list recipients from unsubscribing
  everyone on the list from my Amazon SNS topic emails?*
  (<https://aws.amazon.com/premiumsupport/knowledge-center/prevent-unsubscribe-all-sns-topic/>,
  read by Claude in Cowork; Claude Code could not fetch it); the SNS API reference,
  *ConfirmSubscription* ("Disallows unauthenticated unsubscribes of the subscription"),
  *Unsubscribe* and *GetSubscriptionAttributes* (`ConfirmationWasAuthenticated`: "true if the
  subscription confirmation request was authenticated").
- AWS's article says to delete an existing subscription and create a new one that requires
  authentication. It says nothing of changing one in place, so this runbook does not try to.
- A confirmation token is valid for two days (*Subscribe*).
- `infra/eval/schedules.sh on` refuses unless the subscription for the stack's own `AlertEmail`
  is confirmed, was confirmed with authentication, and has no filter policy.

**To confirm.** Open the confirmation email. **Do not choose "Confirm subscription".** Copy the
link's address instead (in most mail programs: a secondary click on the link, then "Copy Link").
Run the block, and paste the address when it asks. The address holds `&` and `?`, so it is never
typed or pasted into a command line: the block reads it from the keyboard, takes the token out and
checks the token's shape before it uses it.

```zsh
ws7_guard ${ACCOUNT} && () {
  # No tracing in here, whatever the shell was doing: this holds the link and its token.
  setopt local_options no_xtrace
  TOPIC=arn:aws:sns:eu-west-2:${ACCOUNT}:discharge-eval-alerts
  printf 'Paste the address of the "Confirm subscription" link, then press Return: '
  IFS= read -r LINK || { echo "STOP: nothing was read. Nothing was confirmed."; return 1; }
  TOKEN=${LINK##*[?&]Token=}
  [ "${TOKEN}" != "${LINK}" ] || { echo "STOP: there is no Token= in what was pasted. Nothing was confirmed."; return 1; }
  TOKEN=${TOKEN%%&*}
  LINK=""
  case "${TOKEN}" in
    ''|*[^0123456789abcdefABCDEF]*) echo "STOP: the token is not hex. Nothing was confirmed."; return 1 ;;
  esac
  [ ${#TOKEN} -ge 64 ] && [ ${#TOKEN} -le 1024 ] \
    || { echo "STOP: the token is ${#TOKEN} characters long, which is not a token. Nothing was confirmed."; return 1; }
  SUB=$(aws sns confirm-subscription --region eu-west-2 --topic-arn ${TOPIC} --token ${TOKEN} \
    --authenticate-on-unsubscribe true --query SubscriptionArn --output text) \
    || { echo "STOP: AWS did not confirm the subscription"; return 1; }
  case "${SUB}" in
    ${TOPIC}:?*) ;;
    *) echo "STOP: no subscription ARN came back"; return 1 ;;
  esac
  # Read back, each attribute on its own.
  PENDING=$(aws sns get-subscription-attributes --region eu-west-2 --subscription-arn ${SUB} \
    --query Attributes.PendingConfirmation --output text) || { echo "STOP: the attributes could not be read"; return 1; }
  AUTHENTICATED=$(aws sns get-subscription-attributes --region eu-west-2 --subscription-arn ${SUB} \
    --query Attributes.ConfirmationWasAuthenticated --output text) || { echo "STOP: the attributes could not be read"; return 1; }
  FILTER=$(aws sns get-subscription-attributes --region eu-west-2 --subscription-arn ${SUB} \
    --query Attributes.FilterPolicy --output text) || { echo "STOP: the attributes could not be read"; return 1; }
  echo "PendingConfirmation ${PENDING}; ConfirmationWasAuthenticated ${AUTHENTICATED}; FilterPolicy ${FILTER}"
  [ "${PENDING}" = false ] && [ "${AUTHENTICATED}" = true ] && [ "${FILTER}" = None ] \
    || { echo "STOP: the subscription is not confirmed with authentication and unfiltered. Replace it (below)."; return 1; }
  echo "PASS: the subscription is confirmed, with authentication, and has no filter policy"
}
```

- **Pass:** the last line is `PASS`. That needs all three: `ConfirmationWasAuthenticated` is
  `true`, `PendingConfirmation` is `false`, and there is no `FilterPolicy` (`None`).
- **If `ConfirmationWasAuthenticated` reads `false`:** something followed the link before you ran
  the block, most likely a mail scanner. The subscription is confirmed, and its unsubscribe link
  works. **Replace it again** (below), with another address.
- If the token's shape is refused, or AWS refuses the token, nothing was confirmed. A token is
  valid for two days; after that, replace the subscription to get a new one. The token's shape
  (hex, 64 to 1,024 characters) is unchecked against this account: if a real token is refused for
  its shape, stop and tell Claude.
- Then run check A3 (section 5): an alarm email arrives through the new subscription.

**To replace a subscription** (the one made on 28 Nov 2026 was confirmed through the link, so it
is replaced once, after `task/ws7-deploy-followups` merges and **before any set-up check that sends
email**: until then every alert email carries a working unsubscribe link, and check B5 alone sends
23). The replacement goes through the stack, so the stack still owns its subscription.

1. **A precondition: another address.** CloudFormation replaces the subscription only when the
   address changes (*AWS::SNS::Subscription*, `Endpoint`: "Update requires: Replacement"). You
   need an address that reaches your mailbox and is not the current one: a plus-address, if your
   provider delivers them. **Send one ordinary email to it first, and see it arrive.**
2. **Both live schedules `DISABLED`, no task running or stopping, and the old subscription's ARN
   recorded** (its ARN, never its address):

```zsh
ws7_guard ${ACCOUNT} && () {
  OUT=$(infra/eval/schedules.sh --account ${ACCOUNT} status) || { echo "STOP: the schedules' state is not settled"; return 1; }
  print -r -- "${OUT}"
  case "${OUT}" in
    *"the stack's ScheduleState is DISABLED"*) ;;
    *) echo "STOP: the schedules are not DISABLED. Not now."; return 1 ;;
  esac
  # NO TASK IS LISTED AS RUNNING OR STOPPING. list-tasks answers for one DESIRED status
  # at a time, and RUNNING is what it gives unasked: a task that has been told to stop
  # is not in that answer while it is still running. So both are listed, and every
  # task found must have reached STOPPED by its own last status. Each reply is read
  # whole, as JSON: a reply with no list in it is a STOP, never "no tasks".
  for WANTED in RUNNING STOPPED; do
    FOUND=$(aws ecs list-tasks --region eu-west-2 --cluster discharge-eval --desired-status ${WANTED} \
      --output json | python3 -c '
import json, sys
arns = json.load(sys.stdin).get("taskArns")
whole = type(arns) is list and all(
    type(a) is str and a.startswith("arn:aws:ecs:") and a.isascii() and a.isprintable() and " " not in a
    for a in arns)
if not whole:
    sys.exit(1)
print(" ".join(arns))
') || { echo "STOP: the tasks could not be listed"; return 1; }
    TASKS=(${=FOUND})
    [ ${#TASKS} -eq 0 ] && continue
    aws ecs describe-tasks --region eu-west-2 --cluster discharge-eval --tasks ${TASKS} --output json | python3 -c '
import json, sys
listed = int(sys.argv[1])
tasks = json.load(sys.stdin).get("tasks")
if type(tasks) is not list or len(tasks) != listed:
    read = len(tasks) if type(tasks) is list else 0
    print("STOP: " + str(listed) + " task(s) were listed and the state of " + str(read) + " was read. Not now.")
    sys.exit(1)
for task in tasks:
    state = task.get("lastStatus") if type(task) is dict else None
    if state != "STOPPED":
        shown = state if type(state) is str and state.isalpha() else "unreadable"
        print("STOP: a task is " + shown + ", not STOPPED. Not now: wait for it, and run this again.")
        sys.exit(1)
' ${#TASKS} || return 1
  done
  # THE SUBSCRIPTION THAT IS TO GO, BY ITS ARN. Every subscription of the topic is read,
  # whatever its protocol: there must be exactly one, and it must be an email one.
  # OLD_SUB stays set in this shell for the check after the confirmation.
  TOPIC=arn:aws:sns:eu-west-2:${ACCOUNT}:discharge-eval-alerts
  OLD_SUB=$(aws sns list-subscriptions-by-topic --region eu-west-2 --topic-arn ${TOPIC} \
    --query "Subscriptions[].[SubscriptionArn,Protocol]" --output json | python3 -c '
import json, sys
found = json.load(sys.stdin)
one = (type(found) is list and len(found) == 1 and type(found[0]) is list and len(found[0]) == 2
       and type(found[0][0]) is str and found[0][1] == "email")
print(found[0][0] if one else "")
') || { echo "STOP: the topic's subscriptions could not be read"; return 1; }
  case "${OLD_SUB}" in
    ${TOPIC}:?*) ;;
    *) OLD_SUB=""; echo "STOP: the topic does not have exactly one subscription, a confirmed email one, to replace"; return 1 ;;
  esac
  echo "the subscription to be replaced: ${OLD_SUB}"
  echo "PASS: both live schedules are DISABLED, no task was listed as running or stopping, and the old subscription is recorded"
}
```

**What "no task was listed" can claim.** It is what ECS listed at that moment. ECS's lists are
eventually consistent: a task started a few seconds earlier may not be in them yet (AWS, *RunTask*).
Nothing starts an eval task but you, while both schedules are `DISABLED`: do not start one in the
minute before this block, or between it and the confirmation.
A task that stopped in the last hour is still listed, as `STOPPED`: that is a pass.

3. Type `export WS7_ALERT_EMAIL=` followed by the new address, on a line of your own. Then:

```zsh
infra/eval/deploy.sh --account ${ACCOUNT}
```

   The change set must show `AlertsEmailSubscription` as a `Modify` with replacement `True`, and
   no schedule. The first time this runs after `task/ws7-deploy-followups` merges it also carries
   the bucket policy's retention (section 9); what its row looks like is unchecked: record it.
   CloudFormation makes the new subscription, which is pending, and then deletes the old one in
   its clean-up. Note the time the script's last line is printed. Then `unset WS7_ALERT_EMAIL`.
4. Confirm the new subscription with the block above. Note the time of its `PASS` line. The
   block leaves the new subscription's ARN in `SUB`.
5. **The old subscription is gone, and the one just confirmed is the only one.** A stack can
   finish its update although the clean-up that deletes the replaced resource failed (AWS,
   *Monitor the progress of a stack update*). The old address would then still receive every
   alert, A3's email could arrive through it, and its unsubscribe link would still work.

```zsh
ws7_guard ${ACCOUNT} && () {
  # No tracing in here, whatever the shell was doing: this holds the stack's address.
  setopt local_options no_xtrace
  TOPIC=arn:aws:sns:eu-west-2:${ACCOUNT}:discharge-eval-alerts
  case "${OLD_SUB:-}" in
    ${TOPIC}:?*) ;;
    *) echo "STOP: OLD_SUB is not set. It is recorded by step 2, before the deploy."; return 1 ;;
  esac
  case "${SUB:-}" in
    ${TOPIC}:?*) ;;
    *) echo "STOP: SUB is not set. Confirm the new subscription first (step 4)."; return 1 ;;
  esac
  # The stack's own address, to compare with. It is held and never printed.
  EMAIL=$(aws cloudformation describe-stacks --region eu-west-2 --stack-name discharge-eval \
    --query "Stacks[0].Parameters[?ParameterKey=='AlertEmail'].ParameterValue | [0]" --output text) \
    || { echo "STOP: the stack's AlertEmail could not be read"; return 1; }
  # EVERY subscription of the topic, whatever its protocol: a second one of another
  # protocol is a second recipient, and it is not let past by leaving it out of the count.
  aws sns list-subscriptions-by-topic --region eu-west-2 --topic-arn ${TOPIC} \
    --query "Subscriptions[].[SubscriptionArn,Protocol,Endpoint]" --output json | python3 -c '
import json, sys
old, new, email = sys.argv[1:4]
rows = json.load(sys.stdin)
whole = type(rows) is list and all(
    type(row) is list and len(row) == 3 and all(type(part) is str for part in row) for row in rows)
if not whole:
    print("STOP: the subscriptions could not be read")
    sys.exit(1)
wanted = [new, "email", email]
if old in [row[0] for row in rows]:
    print("STOP: the old subscription is still there: " + old)
    if old == new or wanted not in rows:
        # The old one is then the only confirmed recipient there is. NO COMMAND IS GIVEN.
        print("And the subscription just confirmed, for the address the stack holds, is NOT there.")
        print("REMOVE NOTHING: the old subscription is the only confirmed recipient. Go back to step 4.")
        sys.exit(1)
    print("The clean-up did not remove it, so its address still receives every alert.")
    print("The new one is there and confirmed. Remove the old one, with your own credentials,")
    print("and run this block again:")
    print("  ws7_guard ${ACCOUNT} && aws sns unsubscribe --region eu-west-2 --subscription-arn " + old)
    sys.exit(1)
if rows != [wanted]:
    print("STOP: the topic has " + str(len(rows)) + " subscription(s), of any protocol, and they are not "
          "exactly the one just confirmed, for the address the stack holds")
    sys.exit(1)
print("PASS: the old subscription is gone, and the only subscription of the topic is the email one just "
      "confirmed, for the address the stack holds")
' "${OLD_SUB}" "${SUB}" "${EMAIL}"
}
```

   - **Pass:** the last line is `PASS`. Only then go on to A3.
   - **If it says the old subscription is still there**, read the next line. It prints the one
     command that removes it **only when the new subscription is there too**, confirmed, for the
     stack's address. If the new one is not there, it prints no command and says to remove
     nothing: the old subscription is then the only confirmed recipient.
   - A subscription of any other protocol on the topic is a STOP as well: it is a second
     recipient.
6. **Record the two times as what they are:** the time between CloudFormation's clean-up and the
   confirmation. No alert email is delivered in it. It is not a gap a run could fall into: both
   schedules are `DISABLED`, no task was listed as running or stopping when step 2 read ECS's
   lists (which are eventually consistent: "What 'no task was listed' can claim", above), and
   `schedules.sh on` refuses until the subscription is confirmed with authentication.
7. Check A3 again.

## 2. Build and push the image

The image is built from a merged commit of `feat/agentic-pipeline`, which the script clones from
GitHub. It never reads this checkout.

Type `C=` followed by the 40-character merge commit, on a line of your own, as
`git log --first-parent origin/feat/agentic-pipeline` shows it. The script refuses anything but 40
lower-case hex characters.

```zsh
# A rehearsal: builds and runs every check, makes no AWS call, pushes nothing.
infra/eval/push-image.sh --check-only --commit ${C}
```

```zsh
# The push.
infra/eval/push-image.sh --account ${ACCOUNT} --commit ${C}
```

What the script does, in order, and it stops at the first thing that fails:

1. The identity and region check.
2. Clones `feat/agentic-pipeline` from GitHub into a temporary folder, with this machine's git
   configuration left out. Refuses unless `$C` is a commit **on that branch's first-parent chain
   as fetched** (`git rev-list --first-parent`): the branch's head, or a commit the branch itself
   was at before. In practice that is a pull request's merge commit. A commit from inside a merged
   task branch is refused, though it is an ancestor of the branch: it may be a head that review
   found faults in (the author's ruling, 26 Nov 2026).
3. Exports only the image's paths. `evals/runs` and `evals/calibration` are never exported.
4. Checks the export against the commit. First the names: the export's own list of file names,
   as the volume gives them, must be the commit's list byte for byte, so a volume that ignores
   case cannot answer for a path under another spelling. Then the bytes: each file is a plain
   file whose bytes hash to the blob the commit names.
5. Builds for `linux/arm64` and takes the image ID. Every later command uses the ID.
6. Runs part 6's checks 3, 4, 6, 8, 9 and 10 on that ID.
7. Runs **check 5** last, and goes by its status.
8. Tags the image `<commit>-<first 12 of the ID>`, checks the tag still names that ID, and pushes.
   **What `docker push` prints is kept off the screen**: it holds a digest that nothing has
   compared yet. If the push fails, its last lines are shown, each marked `docker:` and headed
   "NOT A RESULT".
9. Reads the digest back from ECR. Unless it is the image ID, it prints `DO NOT DEPLOY IT` and no
   digest. **The only digest to deploy is the one on the script's last `digest` line.**

The last lines of a good push give the digest for phase 2:

```
PUSHED <account>.dkr.ecr.eu-west-2.amazonaws.com/discharge-eval@sha256:…
digest sha256:…   (the ImageDigest for infra/eval/deploy.sh)
```

**Which digest this is.** It is the image ID check 5 ran on, which on this machine is the digest of
the image's manifest list (part 6's checks showed it). The task definition pins that digest and
passes the same value as `WS7_IMAGE_DIGEST`, so the chain from check 5 to the running task is one
string. A rebuild of the same commit gives another digest, because the list carries a build
attestation; that is expected, and the new image is checked again.

- The script logs Docker in to the account's ECR registry (`docker login`). The token lasts 12
  hours and stays in Docker's credential store; `docker logout <account>.dkr.ecr.eu-west-2.amazonaws.com`
  removes it.
- Tags in the repository are immutable. Running the push twice for one commit builds again, gets
  another image ID and so another tag. Pushing the very same image twice may be refused by ECR
  (unchecked); nothing is lost if it is.
- **Seen 28 Nov 2026:** the export was the commit's 226 files, byte for byte; check 3 printed
  "3189 passed"; check 5 passed; the digest ECR gave back was the image ID. The image ID is the
  digest of the manifest list (an OCI index), which names one `linux/arm64` manifest and one
  attestation. The rehearsal's image and the pushed image had the same arm64 manifest and
  different list digests, as the paragraph above expects.

If step 9 says `DO NOT DEPLOY IT`: Docker on this machine is giving image IDs that are not registry
digests (the classic image store does). The image in ECR is not pinned by anything and can be
deleted. Stop and tell Claude.

### Check: the lifecycle rule cannot expire the pinned image's parts

The repository's one rule expires **untagged** images 14 days after their push. The pinned list
is tagged, and tags are immutable. Its two children (the arm64 manifest and the attestation) are
untagged. AWS documents that an image a manifest list refers to cannot expire before the list
(*Automate the cleanup of images by using lifecycle policies in Amazon ECR*, read 26 Nov 2026).
That page says "manifest list", and this build makes an OCI image index, so this check shows it on
this repository. It is a preview: it expires nothing.

Type `D=` followed by the pushed digest (`sha256:` and 64 hex characters), on a line of your own.
The blocks in sections 3 and 5 use it too.

```zsh
ws7_guard ${ACCOUNT} && () {
  case "${D:-}" in
    sha256:?*) ;;
    *) echo "STOP: set D to the pushed digest first"; return 1 ;;
  esac
  # 1. The children of the pinned list, read from the list itself. Both must be found
  #    before the preview is worth anything: the arm64 image and the attestation.
  aws ecr batch-get-image --region eu-west-2 --registry-id ${ACCOUNT} --repository-name discharge-eval \
    --image-ids imageDigest=${D} --query 'images[0].imageManifest' --output text > /tmp/ws7-index.json \
    || { echo "STOP: the pinned list could not be read"; return 1; }
  CHILDREN=$(python3 -c 'import json,sys; print(" ".join(m["digest"] for m in json.load(open("/tmp/ws7-index.json")).get("manifests", [])))') \
    || { echo "STOP: the pinned list is not an index"; return 1; }
  KIDS=(${=CHILDREN})
  print -l -- "children of the pinned list:" ${KIDS}
  [ ${#KIDS} -eq 2 ] || { echo "STOP: the list does not have exactly two children. The check cannot pass."; return 1; }
  # 2. A test rule strict enough to catch every untagged image, however new (a count of 1
  #    keeps one). It is a PREVIEW: the repository's own rule is not changed, and
  #    nothing expires.
  RULE='{"rules":[{"rulePriority":1,"description":"preview only","selection":{"tagStatus":"untagged","countType":"imageCountMoreThan","countNumber":1},"action":{"type":"expire"}}]}'
  aws ecr start-lifecycle-policy-preview --region eu-west-2 --registry-id ${ACCOUNT} --repository-name discharge-eval \
    --lifecycle-policy-text "${RULE}" --query status --output text \
    || { echo "STOP: the preview could not be started"; return 1; }
  # 3. Wait for COMPLETE: up to five minutes. (get-lifecycle-policy-preview takes no
  #    policy text: it reports the preview that was started.) --no-paginate on this
  #    query only: with pages, the status would be printed once a page. The results
  #    below are read with every page.
  STATUS=""
  for TRY in {1..30}; do
    STATUS=$(aws ecr get-lifecycle-policy-preview --region eu-west-2 --registry-id ${ACCOUNT} \
      --repository-name discharge-eval --no-paginate --query status --output text) \
      || { echo "STOP: the preview could not be read"; return 1; }
    [ "${STATUS}" = COMPLETE ] && break
    sleep 10
  done
  [ "${STATUS}" = COMPLETE ] || { echo "STOP: the preview is ${STATUS}, not COMPLETE. No result."; return 1; }
  # 4. What the preview would expire, against the pinned list and its two children.
  WOULD=$(aws ecr get-lifecycle-policy-preview --region eu-west-2 --registry-id ${ACCOUNT} \
    --repository-name discharge-eval --query 'previewResults[].imageDigest' --output text) \
    || { echo "STOP: the preview's results could not be read"; return 1; }
  print -l -- "the preview would expire:" ${=WOULD}
  for X in ${D} ${KIDS}; do
    case " ${WOULD} " in *"${X}"*) echo "FAIL: the preview would expire ${X}"; return 1 ;; esac
  done
  echo "PASS: the preview is COMPLETE and would expire neither child nor the pinned list"
}
```

- **Pass:** the last line is `PASS`. That needs all three: both child digests were found in the
  index first, the preview reached `COMPLETE`, and its list holds neither child nor the pinned
  digest.
- **Fail:** a child digest is listed. Then the rule in the template could expire part of the pinned
  image after 14 days. Stop, and tell Claude: the rule is removed from the template before
  phase 2. Nothing has expired yet.
- With a single image in the repository the preview may list nothing at all. That is a pass only
  with the status `COMPLETE` and both children found.
- The results are read without `--no-paginate`, so the CLI fetches every page of them.
- **Seen 28 Nov 2026:** both children found in the stored index; the preview reached `COMPLETE`;
  it would expire nothing. `PASS`. (The repository held one image, so this is the "may list
  nothing at all" case above; it shows the rule does not reach the children of a tagged list, on
  this repository, for an OCI index.)

## 3. Deploy phase 2: the task and the schedules, DISABLED

`D` is the pushed digest, as set in section 2.

```zsh
infra/eval/deploy.sh --account ${ACCOUNT} --image-digest ${D}
```

- No `--target`: the stack keeps the one it has, and the script prints it ("the target stays …").
- The change set adds the task definition, the scheduler's role and the two schedules. **Seen
  28 Nov 2026:** 4 rows, all `Add`; the target stayed `v1`; both live schedules read `DISABLED`;
  the task definition is `discharge-eval-ws7:1`; 15 outputs. **Both schedules are created
  `DISABLED`.** This script never changes their state: at creation it passes `DISABLED`, and on
  every later update it passes the stack's previous value and refuses a change set that would
  change a schedule's `State`.
- The script first checks that the digest is an image in the eval repository.
- **A schedule is created `DISABLED` or not at all.** Two STOPs guard it:
  - "the stack has no image … and yet its ScheduleState says ENABLED. Something other than
    schedules.sh changed it." No script sets it on a stack with no image, so find out what did
    (CloudTrail, `UpdateStack` and `ExecuteChangeSet` on `discharge-eval`) before anything
    else. Nothing was changed. **Stop and tell Shina: no script puts this right**, and
    `schedules.sh` refuses a stack with no image.
  - "this change set would create … schedule(s) with State ENABLED." The change set was not
    executed.
- **A change set the script rejects is never executed, and its deletion is tried.** The script's
  next line says which happened: "It was deleted", or "ITS DELETION WAS TRIED AND COULD NOT BE
  CONFIRMED". In the second case the change set may still be listed on the stack. It changes
  nothing unless someone executes it: delete it by hand
  (`aws cloudformation delete-change-set`, in a guarded block, naming the stack and the change
  set the line gave).
- From the second time on (section 9) it also reads both live schedules before any change set,
  and stops if either is not in the state the stack's `ScheduleState` says, naming each one that
  is out of step: a schedule changed
  outside the stack is put right first (`infra/eval/schedules.sh force-off`, section 6,
  switches a live schedule off without switching anything on).

## 4. Set the two expected-version parameters

The job reads them before any claim and stops if they differ from its own values (ADR-011 D11).
The stack creates both with the value `unset`, which the match check refuses. The author writes
the real values by hand, from the release record. CI does not write them and the task cannot.

**v1: once, now.** From the commit deployed on `main` at this time. Fetch first
(`git fetch origin main`). The block needs `gh`, signed in to GitHub.

```zsh
ws7_guard ${ACCOUNT} && () {
  M=$(git rev-parse --verify --quiet 'origin/main^{commit}') && [ -n "${M}" ] || { echo "STOP: no origin/main"; return 1; }
  # BEFORE THE WRITE: the newest ci-cd.yml run on main is a push, it succeeded, and it
  # ran at this commit. So M is the commit the live stack was last deployed from.
  LAST=$(gh run list --branch main --workflow ci-cd.yml --limit 1 \
    --json headSha,status,conclusion,event --jq '.[0] | [.headSha, .status, .conclusion, .event] | join(" ")') \
    || { echo "STOP: the workflow's runs could not be read"; return 1; }
  [ "${LAST}" = "${M} completed success push" ] \
    || { echo "STOP: the newest ci-cd.yml run on main is '${LAST}', not a push that succeeded at ${M}. Nothing was written."; return 1; }
  # What the workflow pins at that commit, for you to read against the value below.
  git show "${M}:.github/workflows/ci-cd.yml" | LC_ALL=C grep -n -E 'ModelId|PatientV2SecondPass|PromptCaching'
  P1=$(git show "${M}:src/generate/system_prompt.md" | shasum -a 256 | cut -d' ' -f1)
  P2=$(git show "${M}:src/generate/patient_system_prompt.md" | shasum -a 256 | cut -d' ' -f1)
  [ ${#P1} -eq 64 ] && [ ${#P2} -eq 64 ] || { echo "STOP: a prompt hash could not be made"; return 1; }
  V='{"schema": "ws7-expected/1", "target": "v1", "model_id": "anthropic.claude-sonnet-4-6", "prompt_caching": true, "v1_prompt_sha256": {"system_prompt": "'${P1}'", "patient_system_prompt": "'${P2}'"}, "patient_second_pass": true}'
  echo "main is at ${M}"; echo "${V}"
  printf 'Type WRITE to write that value to /discharge-eval/ws7/expected/v1: '
  IFS= read -r ANSWER
  [ "${ANSWER}" = WRITE ] || { echo "STOP: not confirmed. Nothing was written."; return 1; }
  aws ssm put-parameter --region eu-west-2 --name /discharge-eval/ws7/expected/v1 \
    --type String --overwrite --value "${V}" || { echo "STOP: the parameter was not written"; return 1; }
  # AFTER THE WRITE: read it back, and compare it with the value printed above.
  TYPE=$(aws ssm get-parameter --region eu-west-2 --name /discharge-eval/ws7/expected/v1 \
    --query Parameter.Type --output text) || { echo "STOP: the parameter could not be read back"; return 1; }
  VERSION=$(aws ssm get-parameter --region eu-west-2 --name /discharge-eval/ws7/expected/v1 \
    --query Parameter.Version --output text) || { echo "STOP: the parameter could not be read back"; return 1; }
  BACK=$(aws ssm get-parameter --region eu-west-2 --name /discharge-eval/ws7/expected/v1 \
    --query Parameter.Value --output text) || { echo "STOP: the parameter could not be read back"; return 1; }
  echo "read back: type ${TYPE}, version ${VERSION}"
  [ "${TYPE}" = String ] && [ "${BACK}" = "${V}" ] \
    || { echo "FAIL: what is stored is not a String holding the value printed above"; return 1; }
  echo "PASS: /discharge-eval/ws7/expected/v1 is a String, version ${VERSION}, and holds the value printed above"
}
```

- `ModelId`, `PatientV2SecondPass` and `PromptCaching` are pinned in `.github/workflows/ci-cd.yml`
  at that commit, and the block prints those lines. The value states them as they are pinned today
  (the model, second pass on, caching on). **Read the printed lines against the value before you
  type `WRITE`.** If the workflow pins anything else, do not write: stop.
- The type must stay `String`. A `SecureString` is refused by the job.
- **Seen 28 Nov 2026:** `origin/main` was at `05d13da`; the newest `ci-cd.yml` run on `main` was a
  push, completed and successful, at that commit; the three pins were the model, second pass on and
  caching on; the parameter was written and read back as a `String`, version 2, with the same
  value. (That day the two checks were made by hand around the block as it then stood.)

**Pipeline: at each release to `main`, starting with W11**, as a step of the release: the same
command with `/discharge-eval/ws7/expected/pipeline` and

```
{"schema": "ws7-expected/1", "target": "pipeline", "pipeline_version": "<from the release commit>", "model_id": "anthropic.claude-sonnet-4-6", "prompt_caching": true}
```

`pipeline_version` is `pipeline.orchestrate.pipeline_version()` computed at the release commit.

**Never deploy a template change to either parameter's `Value`.** CloudFormation would overwrite
what you wrote. `tests/test_eval_template.py` pins the placeholder.

## 5. The set-up checks

Every check in ADR-011's list and in both "What the fakes cannot prove" sections of
`docs/WS7-ENTRYPOINT.md`. **A1 to A5, C10 and L passed on 28 Nov 2026**; each says below what was seen.

**What to record, and what never to paste** (the slice 3 merge rule, hold (c); Codex's review of
PR #13, finding 1). The record goes into a pull request in a public repository.

- For B0 to B6, C1 to C4 and R: record **the lines the script printed**, with the date. They are
  labels only: every line `infra/eval/setup-check.sh` and `infra/eval/setup-check-c2.sh` print is
  a fixed label or a value that matched a pattern. A line of a task's log is printed only when it
  is its pass line; any other is named by its number and one of four fixed reasons
  (`not_its_pass_line`, `not_plain_text`, `extra_line`, `missing`). The AWS CLI's own error text
  is never printed: only its error code.
- To read a line that was not its pass line, open the log stream the script names, in the
  console. **Do not copy that line into a pull request**, or into any record.
- **If anything else ever appears** on the terminal during a check (a line of a log, an AWS error
  message, an ARN that names a user, a traceback), **do not paste it into a pull request**. Say
  that it appeared, and tell Claude: the script should not have let it through.
- For the blocks of this runbook (A1 to A5, C10, L and the rest): record the `PASS`, `STOP` or
  `FAIL` line and the values the block is written to print, not an error message from AWS.

### All of them, and what each needs

| # | Check | How | Bedrock call | Frozen baseline | Calendar | Cost | By about 30 Nov |
|---|---|---|---|---|---|---|---|
| A1 | The stack is as designed | Block below | No | No | No | None | Yes |
| A2 | The digest chain: check 5's image ID is the image the task ran | Block below, with C10's stopped task | No | No | No | None | Yes |
| A3 | An alarm email arrives through the encrypted topic | Block below | No | No | No | None | Yes |
| A4 | `RunOk`'s state before any success | Block below | No | No | Within minutes of the create (07:48:19 UTC on 28 Nov 2026) | None | Yes |
| A5 | The task role's policy allows each listed call of D6 and denies each listed call outside it | Block below (a simulation of the listed cases; it does not show "nothing else") | No | No | No | None | Yes |
| C10 | The bare task: ECS starts it, it exits 2, and the early-signal email arrives | Block below | No | No | No | Under 1p | Yes |
| L | The lifecycle rule and the pinned image's parts | Section 2 | No | No | No | None | Yes |
| B0 | In the task: role credentials, a writable temporary folder as uid 10001, arm64, the commit, the command replaced | A task with an inline script (`infra/eval/setup-check.sh`; "The check day", below) | No | No | No | Under 1p | Yes |
| B1 | Real S3 through the image's own `Store`: the 412s, the 404, a real ETag, 404 or 403 for a missing key, a `.md` object | The same | No | No | No | Under 1p | Yes |
| B2 | What the role cannot do, each as a real call that changes nothing if it is wrongly allowed | The same | No | No | No | Under 1p | Yes |
| B3 | Two tasks racing for one claim: one holder | Two tasks | No | No | No | Under 1p | Yes |
| B4 | The parameters are plain Strings, readable and not writable | A task | No | No | No | Under 1p | Yes |
| B5 | CloudWatch accepts every metric name, the dimension and the values; each breach alarm, `NoBaseline` and `SpendGuardTrips` sees its datapoint. **`RunOk` is never published by a check.** It sends **23 alarm emails** (the author's ruling, 28 Nov 2026) | A task | No | No | No | About 1p (the task, and an hour of some 40 custom metrics; unchecked) | Yes |
| B6 | The role's own message is delivered and readable | A task | No | No | No | Under 1p | Yes |
| C1 | `check` on a day with no claim sends the "no claim" email | A task, the real subcommand | No | No | No | Under 1p | Yes |
| C2 | The scheduled time's format, and that it is the schedule's time, not the start time | A one-off schedule that runs `check` only and deletes itself. It names a time zone that is not at UTC in winter (Europe/Paris), so the value's form under an offset is seen now (the author's ruling, 28 Nov 2026) | No | No | No | Under 1p | Yes |
| C3 | A duplicate delivery exits 0 and spends nothing | Seed the claim, list to confirm that exact key, then run `scheduled` with the same time | **No Bedrock call only if the seeded claim is found; worst case £1.96 (v1's reservation)** | No | Not a Wednesday | Under 1p, or the worst case. **Needs the author's yes at the time** | Yes |
| C4 | The check reports "started and did not finish" | `check` after C3 | No | No | No | Under 1p | Yes |
| R | A bucket in another region: what real S3 answers, and the job stops | A task, against a throwaway empty bucket in another region (`eu-west-1`), made and deleted by the author | No | No | No | Under 1p (the task; the empty bucket costs nothing) | Yes |
| C5 | **The first success**, and `RunOk` returns to OK at the next London midnight | A real scheduled run | **Yes** | **Yes** (part 5b and slice 4) | The next midnight | £0.76 to £2.28 expected (pipeline), up to £1.32 (v1) | No |
| C6 | A skipped Wednesday: the alarm and the check both alert; the times against 21 and 30 hours | The schedule off for one week, after a success | No | No, but it follows C5 | 8 days or more | None | No |
| C7 | **A late-finishing run** still counts for Wednesday; one that would pass midnight is stopped | **Not provoked** (the author's ruling, 26 Nov 2026). Not proved on AWS; covered by the offline deadline tests and the config's figures | **Yes** | **Yes** | No | A run's cost | No |
| C8 | The clock changes | The weeks of 28 March and 31 October 2027 | No | No | Yes | None | No |

- B0 to B6, C1 to C4 and R are run by `infra/eval/setup-check.sh` and
  `infra/eval/setup-check-c2.sh` ("The check day", below). **In the bucket** they write only under `ws7/setup/`, except C3's one
  seeded claim, and never a ledger object. That rule is about S3 objects. Outside the bucket some
  checks do write, and each says so: B5 publishes metrics, B6, C1, C2 and C4 send a message, C2
  makes one schedule that deletes itself, and C3 publishes `Duplicate`.
- **Before any of them that sends email, replace the alert subscription** (section 1, "The alert
  subscription"). Until then every one of those emails carries a working unsubscribe link.
- **What cannot be provoked:** a real duplicate delivery by EventBridge Scheduler, a throttle from
  CloudWatch or SNS, the two scheduler alarms firing, and S3's 409 unless B3 happens to show one.
  Each is covered offline only.

**What is seen on AWS, and what stays covered offline only**, for the rows that are easy to read
as more than they are:

| Row | Seen on AWS | Offline only |
|---|---|---|
| C6, a skipped Wednesday | That the alarm and the check both alert, and the two times, against 21 and 30 hours. It needs a first success and then eight days or more | Nothing |
| C7, a late-finishing run | **Nothing.** It is not provoked | Both halves: the deadline tests in `tests/test_ws7_entry.py` and `tests/test_ws7_ledger.py`, and the config's figures (a run starts within 3,600 seconds of 04:00 and its limit is 7,200 seconds) |
| CloudWatch's error shapes | One refusal for want of permission (another namespace: B2 and B5) and one validation error (a datapoint dated more than two weeks back: B5), each as botocore reads it | Every other error, and every throttle: the fake's invented shapes (`docs/WS7-ENTRYPOINT.md`, "What the new fakes cannot prove") |
| SNS's error shapes | One refusal for want of permission (a topic that is not the eval topic: B2) | Every other error, and every throttle |
| The size limits of both services | **Nothing.** Neither limit is provoked | The job's own bounds, which are far inside AWS's: a message is at most 60 lines of 400 characters, against SNS's 256 KB; a run publishes about 45 metrics in a call, against CloudWatch's 1,000 a call and 1 MB |

### A1. The stack is as designed

```zsh
ws7_guard ${ACCOUNT} && () {
  # No inbound rule; one outbound rule, TCP 443.
  aws ec2 describe-security-groups --region eu-west-2 --filters Name=group-name,Values=discharge-eval-task-sg \
    --query 'SecurityGroups[0].[length(IpPermissions), IpPermissionsEgress[].[IpProtocol,FromPort,ToPort]]'
  # Both schedules DISABLED, Europe/London, no retry.
  for S in discharge-eval-ws7-run discharge-eval-ws7-check; do
    aws scheduler get-schedule --region eu-west-2 --group-name discharge-eval --name ${S} \
      --query '[Name,State,ScheduleExpression,ScheduleExpressionTimezone,Target.RetryPolicy.MaximumRetryAttempts]' --output text
  done
  # The heartbeat alarm as D9 has it: 86400, 7, 7, breaching.
  aws cloudwatch describe-alarms --region eu-west-2 --alarm-names discharge-eval-RunOk \
    --query 'MetricAlarms[0].[Period,EvaluationPeriods,DatapointsToAlarm,TreatMissingData]'
  # Its wall clock window, in Europe/London. A CLI whose model knows the field prints
  # the zone. An older one prints None (2.34.49 did, on 28 Nov 2026), and then AWS's
  # raw reply is read instead: --debug goes down a pipe and ONLY THE ONE FRAGMENT IS
  # KEPT. Never send a --debug log to a file: it holds the request's headers.
  ZONE=$(aws cloudwatch describe-alarms --region eu-west-2 --alarm-names discharge-eval-RunOk \
    --query 'MetricAlarms[0].EvaluationWindow.WallClockWindow.Timezone' --output text) \
    || { echo "STOP: the heartbeat alarm could not be read"; return 1; }
  if [ "${ZONE}" = None ]; then
    RAW=$(aws cloudwatch describe-alarms --region eu-west-2 --alarm-names discharge-eval-RunOk --debug 2>&1 >/dev/null \
      | LC_ALL=C grep -o -F '"WallClockWindow":{"Timezone":"Europe/London"}' | LC_ALL=C sort -u)
    [ "${RAW}" = '"WallClockWindow":{"Timezone":"Europe/London"}' ] && ZONE="Europe/London (from the raw reply)"
  fi
  case "${ZONE}" in
    Europe/London*) echo "PASS: the heartbeat alarm's wall clock window is ${ZONE}" ;;
    *) echo "FAIL: no wall clock window in Europe/London was found for discharge-eval-RunOk"; return 1 ;;
  esac
  # 26 alarms, BY NAME: the template's own list (WS7_ALARM_NAMES, which a test holds to
  # the template), each with its actions on and the eval topic as its one action. A
  # count would also be 26 with one alarm deleted and another made by hand.
  # COMPLETE NAMES, NEVER WORDS: CloudWatch allows a space in a name, so the reply is
  # read as a JSON array and a name that holds white space, or is not plain ASCII, is
  # refused. Split into words, one alarm named with two of these names would be both.
  TOPIC=arn:aws:sns:eu-west-2:${ACCOUNT}:discharge-eval-alerts
  WANT=$(print -l -- ${=WS7_ALARM_NAMES} | LC_ALL=C sort)
  for Q in '[]' '[?ActionsEnabled==`true`]' "[?length(AlarmActions)==\`1\` && AlarmActions[0]=='${TOPIC}']"; do
    HAVE=$(aws cloudwatch describe-alarms --region eu-west-2 --alarm-name-prefix discharge-eval- \
      --alarm-types MetricAlarm --query "MetricAlarms${Q}.AlarmName" --output json | python3 -c '
import json, sys
names = json.load(sys.stdin)
plain = type(names) is list and all(
    type(n) is str and n and n.isascii() and n.isprintable() and " " not in n for n in names)
if not plain:
    sys.exit(1)
print("\n".join(sorted(names)))
') || { echo "STOP: the alarms could not be read, or a name holds white space or is not plain ASCII"; return 1; }
    if [ "${HAVE}" != "${WANT}" ]; then
      echo "STOP: the alarms that match ${Q} are not the template's 26 by name. The template's (<) and these (>):"
      diff <(print -r -- "${WANT}") <(print -r -- "${HAVE}")
      return 1
    fi
  done
  echo "PASS: the 26 alarms are the template's by name, each armed, each with the eval topic as its one action"
  # The task definition: the image by digest, and the names of its variables (no WS7_GIT_COMMIT).
  aws ecs describe-task-definition --region eu-west-2 --task-definition discharge-eval-ws7 \
    --query 'taskDefinition.containerDefinitions[0].[image, environment[].name]'
  # The bucket: versioned, encrypted with the stack's key, public access blocked, one lifecycle rule.
  B=discharge-eval-${ACCOUNT}-eu-west-2
  aws s3api get-bucket-versioning --bucket ${B} --expected-bucket-owner ${ACCOUNT} --query Status
  aws s3api get-bucket-encryption --bucket ${B} --expected-bucket-owner ${ACCOUNT} \
    --query 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault'
  aws s3api get-public-access-block --bucket ${B} --expected-bucket-owner ${ACCOUNT}
  aws s3api get-bucket-lifecycle-configuration --bucket ${B} --expected-bucket-owner ${ACCOUNT} \
    --query 'Rules[].[ID,Filter.Prefix||Prefix,Expiration.Days,NoncurrentVersionExpiration.NoncurrentDays]'
}
```

Pass, all of: the two `PASS` lines (the wall clock window, and the alarms by name); and, read
against this list, `0` inbound rules and `tcp 443 443`; both schedules `DISABLED`,
`Europe/London`, `0`; `86400 7 7 breaching`; the image ends `@sha256:…` and the names are
`PYTHONHASHSEED`, `WS7_BUCKET`, `WS7_BUCKET_OWNER`, `WS7_ALERT_TOPIC_ARN`, `WS7_IMAGE_DIGEST`;
`Enabled`; `aws:kms` with the stack's key; four `true`; one rule, `ws7/runs/scheduled/`, `90`, `30`.

- **The wall clock window, and the CLI's version.** AWS CLI 2.34.49's model of `describe-alarms`
  has no `EvaluationWindow`, so a query for it prints `None` although AWS's reply holds it. The
  block therefore reads it both ways and needs no particular version. A minimum version is not
  stated because none could be established: the CLI's changelog was searched only in part.
- **Seen 28 Nov 2026: pass.** No inbound rule and one outbound rule (`tcp 443 443`); both schedules
  `DISABLED`, `Europe/London`, no retry, `cron(0 4 ? * WED *)` and `cron(0 10 ? * THU *)`; `RunOk`
  as `86400 7 7 breaching`; the query printed `None` for the window, and the raw reply held
  `"WallClockWindow":{"Timezone":"Europe/London"}`; 26 alarms, 26 with their actions on (by count
  that day: the check by name is new); the image pinned by digest, and exactly the five variable
  names; the bucket `Enabled`, `aws:kms` with the stack's key, four `true`, one rule
  (`ws7/runs/scheduled/`, 90, 30).

### C10. The bare task, and the early-signal email

With no override the task runs `python evals/ws7_entry.py`, which is a usage error: exit code 2,
and nothing is built or sent. It makes no claim, reads nothing and calls no model.

```zsh
ws7_guard ${ACCOUNT} && () {
  SUBNET=$(aws cloudformation describe-stacks --region eu-west-2 --stack-name discharge-eval \
    --query "Stacks[0].Outputs[?OutputKey=='SubnetId'].OutputValue | [0]" --output text)
  SG=$(aws cloudformation describe-stacks --region eu-west-2 --stack-name discharge-eval \
    --query "Stacks[0].Outputs[?OutputKey=='SecurityGroupId'].OutputValue | [0]" --output text)
  [ -n "${SUBNET}" ] && [ -n "${SG}" ] && [ "${SUBNET}" != None ] && [ "${SG}" != None ] || { echo "STOP: no subnet or group"; return 1; }
  TASK=$(aws ecs run-task --region eu-west-2 --cluster discharge-eval --task-definition discharge-eval-ws7 \
    --launch-type FARGATE --count 1 \
    --network-configuration "awsvpcConfiguration={subnets=[${SUBNET}],securityGroups=[${SG}],assignPublicIp=ENABLED}" \
    --query 'tasks[0].taskArn' --output text)
  echo "task ${TASK}"
  aws ecs wait tasks-stopped --region eu-west-2 --cluster discharge-eval --tasks "${TASK}"
  aws ecs describe-tasks --region eu-west-2 --cluster discharge-eval --tasks "${TASK}" \
    --query 'tasks[0].[lastStatus, stopCode, containers[0].exitCode, containers[0].imageDigest, platformFamily, attributes[?name==`ecs.cpu-architecture`].value | [0]]'
  aws logs tail /discharge-eval/ws7 --region eu-west-2 --since 15m
}
```

Pass: `STOPPED`, `EssentialContainerExited`, exit code `2`; the log holds the one usage line; and an
email "WS7 eval task stopped: … stopCode EssentialContainerExited …" arrives. The block prints the
task's ARN ("task …"): type `TASK=` followed by it, on a line of your own, for A2.

**Seen 28 Nov 2026: pass.** `STOPPED`, `EssentialContainerExited`, exit code 2, Linux, arm64; one
usage line in the log; the email arrived within a minute of the task stopping. So ECS could assume
the execution role (its trust policy's source conditions are accepted), pull the image by digest
through the outbound 443 rule, and write the log; and EventBridge could publish to the encrypted
topic.

If the task never starts (`TaskFailedToStart`): read `stoppedReason`.

| The reason names | Most likely |
|---|---|
| The execution role cannot be assumed | The source conditions on its trust policy (accepted on 28 Nov 2026). A template change |
| The image cannot be pulled | The digest, or the outbound 443 rule |
| A timeout fetching credentials | The security group; the credentials endpoint should not need a rule (unchecked) |

No email: the rule's path to the topic (the topic policy's statement for EventBridge, or the key
policy's). The task-stopped rule is an early signal that ADR-011 does not rely on; record it.

### A2. The digest chain

`D` is the pushed digest (the image ID check 5 ran on) and `TASK` is C10's task, each typed on a
line of your own as sections 2 and C10 say.

```zsh
ws7_guard ${ACCOUNT} && () {
  case "${D:-}" in
    sha256:?*) ;;
    *) echo "STOP: set D to the pushed digest first"; return 1 ;;
  esac
  case "${TASK:-}" in
    arn:aws:ecs:eu-west-2:${ACCOUNT}:task/discharge-eval/?*) ;;
    *) echo "STOP: set TASK to the ARN of C10's task first"; return 1 ;;
  esac
  # 1. The task definition pins it, and tells the job the same value.
  PIN=$(aws ecs describe-task-definition --region eu-west-2 --task-definition discharge-eval-ws7 \
    --query 'taskDefinition.containerDefinitions[0].[image, environment[?name==`WS7_IMAGE_DIGEST`].value | [0]]' --output text) \
    || { echo "STOP: the task definition could not be read"; return 1; }
  # 2. What ECR holds under that digest, EXACTLY: --output json keeps the manifest's
  #    string as stored, so its bytes can be hashed. There is no fallback.
  aws ecr batch-get-image --region eu-west-2 --registry-id ${ACCOUNT} --repository-name discharge-eval \
    --image-ids imageDigest=${D} --output json > /tmp/ws7-image.json \
    || { echo "STOP: the stored image could not be read"; return 1; }
  # 3. What ECS reported for C10's task.
  SEEN=$(aws ecs describe-tasks --region eu-west-2 --cluster discharge-eval --tasks "${TASK}" \
    --query 'tasks[0].containers[0].imageDigest' --output text) \
    || { echo "STOP: the task could not be read"; return 1; }
  python3 - "${D}" "${SEEN}" ${=PIN} <<'PY'
import hashlib, json, sys
d, seen, pinned = sys.argv[1], sys.argv[2], sys.argv[3:]
raw = json.load(open("/tmp/ws7-image.json"))["images"][0]["imageManifest"].encode("utf-8")
stored = "sha256:" + hashlib.sha256(raw).hexdigest()
arm = [m["digest"] for m in json.loads(raw).get("manifests", [])
       if m.get("platform", {}).get("architecture") == "arm64" and m.get("platform", {}).get("os") == "linux"]
print("the task definition's image and variable:", pinned)
print("sha256 of the stored manifest:", stored)
print("arm64 image manifests in it:", arm)
print("ECS reported:", seen)
which = {d: "the list (the OCI index)"}
if len(arm) == 1:
    which.setdefault(arm[0], "the arm64 manifest")
ok = (len(pinned) == 2 and pinned[0].endswith("@" + d) and pinned[1] == d and stored == d
      and len(arm) == 1 and seen in which)
if ok:
    print("PASS: the task definition pins the digest and tells the job the same value; the stored "
          "manifest hashes to it; it names one linux/arm64 manifest; and the digest ECS reported is "
          + which[seen])
else:
    print("FAIL: the chain from check 5's image ID to the task that ran does not hold")
sys.exit(0 if ok else 1)
PY
}
```

Pass: the last line is `PASS`. That needs all of: the image ends `@$D` and the variable is `$D`;
the stored manifest's sha256 is `$D`; it names exactly one `linux/arm64` manifest; and the digest
ECS reported is **either `$D` or that arm64 manifest's digest**. The `PASS` line names which. AWS's
`DescribeTasks` reference does not say which one ECS reports for a manifest list, so either is right
and anything else is a failure.

- **There is no fallback** (the author's ruling, 26 Nov 2026). If the stored manifest does not hash
  to `$D`, the check fails. `aws ecr describe-images` would show that the digest exists, not that
  the stored bytes hash to it, so it proves less and is not offered. Stop and tell Claude.
- **Seen 28 Nov 2026: pass.** The task definition pinned the digest and gave the job the same
  value; the stored manifest hashed to it (read that day as text; no other reading was needed); it
  named one `linux/arm64` manifest; and **ECS reported the list's digest (the OCI index), not the
  arm64 manifest's.**

### A3. An alarm email arrives through the encrypted topic

This is the fix the live stack's alarms need (ADR-011, finding 5), proved here. Confirm the
subscription first (section 1, "The alert subscription"). **Run it again whenever the subscription
is replaced.**

```zsh
ws7_guard ${ACCOUNT} && () {
  aws sns list-subscriptions-by-topic --region eu-west-2 \
    --topic-arn arn:aws:sns:eu-west-2:${ACCOUNT}:discharge-eval-alerts \
    --query 'Subscriptions[].[Protocol,SubscriptionArn]' --output text
  # Force one breach alarm into ALARM. It publishes no metric, and the alarm returns to
  # OK by itself at its next evaluation, within a few minutes.
  aws cloudwatch set-alarm-state --region eu-west-2 --alarm-name discharge-eval-BreachRunKind1 \
    --state-value ALARM --state-reason "WS7 set-up check A3: a forced state, not a breach"
  sleep 90
  aws cloudwatch describe-alarm-history --region eu-west-2 --alarm-name discharge-eval-BreachRunKind1 \
    --history-item-type Action --max-items 3 --query 'AlarmHistoryItems[].[Timestamp,HistorySummary]' --output text
}
```

Pass: the subscription shows an ARN, not `PendingConfirmation`; the history says the action was
**successfully executed**; and **the email arrives**. The last is yours to see: no command can show
it. A history line that says the action failed is the same failure the live topic is thought to
have: the key policy's CloudWatch statement.

**Seen 28 Nov 2026: pass.** The forced state took `discharge-eval-BreachRunKind1` to `ALARM`; the
history said "Successfully executed action" with the eval topic's ARN; the email arrived within a
minute; and the alarm returned to OK by itself about a minute later, silently. With C10, the
encrypted topic delivered through both CloudWatch and EventBridge.

### A4. `RunOk` before any success

```zsh
ws7_guard ${ACCOUNT} && () {
  aws cloudwatch describe-alarms --region eu-west-2 --alarm-names discharge-eval-RunOk \
    --query 'MetricAlarms[0].[StateValue,StateUpdatedTimestamp,StateReason]' --output text
  aws cloudwatch describe-alarm-history --region eu-west-2 --alarm-name discharge-eval-RunOk \
    --history-item-type StateUpdate --query 'AlarmHistoryItems[].[Timestamp,HistorySummary]' --output text
}
```

**Expected: `ALARM`.** No success exists, and for this alarm missing data is a breach. It moves
there at its first evaluation, **within minutes of the create**, and sends its one email then only
to a subscription that is already confirmed. On a first deploy none is: the confirmation email has
only just been sent. **So that first `ALARM` reaches no one**, and that is expected. It stays in
`ALARM`, silently, until the first successful scheduled run, and returns to OK at the London
midnight after it (check C5). Record the time of the first change.

**Seen 28 Nov 2026: pass.** In `ALARM` since 07:48:19 UTC, about a minute after the stack was
created ("no datapoints were received for 7 periods and 7 missing datapoints were treated as
[Breaching]"). The subscription was confirmed between 07:47 and 07:50, most likely after that
moment, and no email arrived for it. (This runbook said "within about an hour"; corrected.)

**No set-up check publishes `RunOk`.** A synthetic success would be a false heartbeat.

### A5. The task role: the listed allow and deny cases

A simulation, with your own credentials. It makes no call as the role and changes nothing. **It
checks the cases listed below, allowed and denied, and no others**: it cannot show that the role
can do nothing else. `tests/test_eval_template.py` holds the role's statements to D6's list, and
the task checks (B1 to B6) show what AWS then does.

```zsh
ws7_guard ${ACCOUNT} && () {
  R=arn:aws:iam::${ACCOUNT}:role/discharge-eval-task-role
  B=arn:aws:s3:::discharge-eval-${ACCOUNT}-eu-west-2
  Q='EvaluationResults[0].[EvalActionName,EvalResourceName,EvalDecision]'
  sim() {
    if [ -n "${3:-}" ]; then
      aws iam simulate-principal-policy --policy-source-arn ${R} --action-names "$1" --resource-arns "$2" \
        --context-entries "$3" --query "${Q}" --output text
    else
      aws iam simulate-principal-policy --policy-source-arn ${R} --action-names "$1" --resource-arns "$2" \
        --query "${Q}" --output text
    fi
  }
  echo "--- each of these must say allowed"
  sim bedrock:InvokeModel arn:aws:bedrock:eu-west-2::foundation-model/anthropic.claude-sonnet-4-6
  sim s3:GetObject ${B}/ws7/x; sim s3:PutObject ${B}/ws7/x
  sim s3:ListBucket ${B} "ContextKeyName=s3:prefix,ContextKeyValues=ws7/ledger/,ContextKeyType=string"
  sim ssm:GetParameter arn:aws:ssm:eu-west-2:${ACCOUNT}:parameter/discharge-eval/ws7/expected/v1
  sim ssm:GetParameter arn:aws:ssm:eu-west-2:${ACCOUNT}:parameter/discharge-eval/ws7/expected/pipeline
  sim sns:Publish arn:aws:sns:eu-west-2:${ACCOUNT}:discharge-eval-alerts
  sim cloudwatch:PutMetricData '*' "ContextKeyName=cloudwatch:namespace,ContextKeyValues=DischargeAssistant/Eval,ContextKeyType=string"
  echo "--- each of these must say implicitDeny"
  sim bedrock:InvokeModel arn:aws:bedrock:eu-west-2::foundation-model/anthropic.claude-haiku-4-5
  sim bedrock:InvokeModelWithResponseStream arn:aws:bedrock:eu-west-2::foundation-model/anthropic.claude-sonnet-4-6
  sim s3:DeleteObject ${B}/ws7/x; sim s3:PutObject ${B}/retained/x; sim s3:GetObject ${B}/retained/x
  sim s3:PutObject ${B}/x; sim s3:DeleteBucket ${B}
  sim s3:ListBucket ${B} "ContextKeyName=s3:prefix,ContextKeyValues=retained/,ContextKeyType=string"
  sim s3:ListBucket ${B}
  sim ssm:PutParameter arn:aws:ssm:eu-west-2:${ACCOUNT}:parameter/discharge-eval/ws7/expected/v1
  sim ssm:GetParameter arn:aws:ssm:eu-west-2:${ACCOUNT}:parameter/discharge-audit/anything
  sim sns:Publish arn:aws:sns:eu-west-2:${ACCOUNT}:discharge-audit-alerts
  sim cloudwatch:PutMetricData '*' "ContextKeyName=cloudwatch:namespace,ContextKeyValues=DischargeAssistant/Canary,ContextKeyType=string"
  sim dynamodb:GetItem "arn:aws:dynamodb:eu-west-2:${ACCOUNT}:table/discharge-audit-audit"
  sim dynamodb:Scan "arn:aws:dynamodb:eu-west-2:${ACCOUNT}:table/discharge-audit-results"
  sim lambda:InvokeFunction "arn:aws:lambda:eu-west-2:${ACCOUNT}:function:discharge-audit-generate"
  sim kms:Decrypt "$(aws cloudformation describe-stacks --region eu-west-2 --stack-name discharge-eval --query "Stacks[0].Outputs[?OutputKey=='KeyArn'].OutputValue | [0]" --output text)"
  sim iam:PassRole ${R}; sim sts:AssumeRole ${R}; sim logs:PutLogEvents '*'; sim ecr:BatchGetImage '*'
}
```

- The names after `discharge-audit` are only strings for the simulator. Nothing is sent to any
  live resource.
- `kms:Decrypt` on the stack's key says `implicitDeny` here because the simulation gives no
  `kms:ViaService`: the role can use the key only through S3 and SNS.
- A model ID that does not exist is still a valid string for the simulator.
- **Seen 28 Nov 2026: pass.** 8 `allowed` and 21 `implicitDeny`, each as listed.

### The check day: B0 to B6, C1 to C4 and R

**None of this has been run.** The scripts were written and tested offline, against stand-ins for
`aws` (`tests/test_eval_checks.py`). Every step is a separate yes at the time.

**What each script does.** `infra/eval/setup-check.sh --account … <check>` runs one check as an
eval task and judges it:

1. The identity and region check, then the stack: its image digest, its target, and **the task
   definition revision the stack pins, by its ARN**, whose image must end in that digest. It is
   never run by its family name. The subnet and the security group are the stack's outputs. It
   stops unless the stack's `ScheduleState` is `DISABLED`. It prints the account and the region;
   it prints **no line of the guard's own output**: the guard's last line names the caller, and
   its `STOP` sentences can carry a value (the region it found in your shell). If the guard
   fails, the script prints one fixed sentence and not the reason. To see the reason, run the
   first block below (`infra/eval/schedules.sh --account ${ACCOUNT} status`): it runs the same
   check and says it.
2. It starts the task. **B0 to B6, C3 and R** run an inline `python -c` command: the text of
   `infra/eval/checks/<check>.py`, which uses the image's own code. **C1 and C4 run no inline
   script**: their command is the job's own `check` subcommand, as the Thursday schedule runs
   it. (C2's task is started by its one-off schedule, with the live check schedule's target.)
   Nothing the image holds changes for a check. The command must fit a task's overrides: 8,192
   characters, JSON formatting included (ECS, *RunTask*). Each check is held to 6,000 by a test,
   because how ECS counts is unchecked; the script prints the size and stops above the limit.
3. It waits for the task, and needs it to have stopped cleanly (`EssentialContainerExited`, exit
   code 0) on the stack's digest.
4. It reads that task's own log stream, **every page of it** (it asks again until the
   `nextForwardToken` comes back unchanged), and compares **every line, in order**, with the pass
   lines in `infra/eval/checks/<check>.expect`. One line wrong, one more or one fewer is a FAIL,
   on whichever page it is. It prints a line only when it is its pass line; otherwise the line's
   number and a fixed reason, and the stream's name to read it by.
5. It prints `PASS: check …` or `FAIL: check …` as its last line. A task that ends with a status
   other than 0 also sends one "WS7 eval task stopped" email.
6. **No AWS error message reaches the terminal.** Each `aws` call's own error text goes to a file
   in the script's temporary folder, which is removed at the end. A `STOP` gives at most the
   error's code, in square brackets.
7. **Nor does any other program's own message, on any path, an interrupt included** (Codex's
   re-check 1 of PR #13). After its first lines the script sends its standard error, and that of
   every program it runs (`mktemp`, `python3`, `rm`, `date` and the rest), nowhere, and writes
   its own `STOP` lines itself. So a utility's message that names a path, or a Python traceback
   after Ctrl-C, is never shown. If the script ends on something it did not name, it prints one
   line that says so, with the exit status (130 and 143 are an interrupt).

It calls `python3` by name for the JSON, so it runs whichever one your shell finds first; the
helper is written for 3.9 and later and is tested under each `python3` on the test machine.

**The order of the day.**

0. **One real paste, before anything else.** The tests feed each block to an interactive zsh on
   its input; they cannot paste into a terminal (the sandbox they ran in has no pseudo-terminal).
   So: in the shell you will use, paste the two set-up lines (the top of this runbook), each by
   itself. Then paste the first block below, which only reads. If you see `no such event`,
   `command not found: #`, or a line of the block treated as a command of its own, **stop and tell
   Claude**: something about a real paste differs from what was tested.
1. **Replace the alert subscription** (section 1, "The alert subscription"), and then A3. Every
   check below that sends email comes after this.
2. B0, B1, B2, B3, B4. None sends email.
3. B6 (one email), then B5 (23 emails).
4. C1, then C2 (one email each). Both need a day with no claim the day before, so they come
   before C3, or two days after it.
5. C3, on your typed yes, and not on a Wednesday. Then C4, on the same UTC day (one email).
6. R, with its throwaway bucket made before it and deleted after it.

The first block, which only reads (step 0):

```zsh
infra/eval/schedules.sh --account ${ACCOUNT} status
```

**B0. In the task: the role, the user, the folders, the commit and the digest.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} b0
```

- Calls, as the task role: `sts:GetCallerIdentity`, and nothing else on AWS.
- Proves: the task runs as `discharge-eval-task-role`, as uid 10001, on arm64; it can write its
  temporary folder and cannot write `/app`; the commit is the image's and the digest is the
  stack's; and ECS replaced the command with the one it was given.
- No email. Under 1p.

**B1. Real S3, through the image's own `Store`.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} b1
```

- Calls, as the task role, all under `ws7/setup/<nonce>/`: a create; the same create again (412);
  a GET; an `If-Match` write with the ETag the GET gave; the same again with that now-stale ETag
  (412); an `If-Match` write on a key that does not exist (404); a raw GET of a missing key; a
  `.md` object; a listing. The script then reads the `.md` object's content type with your
  credentials.
- Proves: real S3 answers a conditional write as documented, on the KMS-encrypted, versioned
  bucket; a real ETag is taken by `If-Match`; the role can list, get and put under `ws7/` with the
  key; and it records whether a missing key gives 404 or 403 (`raw_missing`).
- Cannot prove: the 409, which needs two writes at the same instant.
- **It prints its nonce. Type `B1=` followed by it, on a line of your own, for B2.**
- No email. Under 1p. The objects stay: the role cannot delete, and no lifecycle rule covers
  `ws7/setup/`.

**B2. What the role cannot do.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} b2 --b1 ${B1}
```

- Every probe is a real call written to change nothing if the permission wrongly exists. Denied
  is the pass; `ALLOWED` on any line is a FAIL, and nothing was changed even so.

  | Probe | The call | If the permission wrongly exists |
  |---|---|---|
  | `delete` | `DeleteObject` on the object B1 made, with an `If-Match` that cannot match | 412, and no delete marker (S3, *How to perform conditional deletes*: `If-Match` on `DeleteObject`, general purpose buckets, since 16 Sep 2025; read by Claude in Cowork on 28 Nov 2026) |
  | `put_outside` | `PutObject` outside `ws7/`, with an `If-Match` that cannot match | 404, and nothing written |
  | `list_retained`, `list_root` | `ListObjectsV2` of `retained/`, and with no prefix | A listing |
  | `wrong_owner_list`, `wrong_owner_put` | The store's own list and put, naming another account as the bucket's owner | S3 refuses them: `ws7_store_list_failed`, `ws7_store_put_refused` |
  | `ssm_put` | `PutParameter` on the stack's expected-value parameter, with `Overwrite` false | `ParameterAlreadyExists` |
  | `ssm_other` | `GetParameter` on a name that is not one of the two | `ParameterNotFound` |
  | `sns_other` | `Publish` to a topic that does not exist | Not found |
  | `cw_other` | `PutMetricData` in another namespace, dated a month back | A validation error: too old to store |
  | `kms_direct` | `GenerateDataKey` on the stack's key, called directly | A data key, which is thrown away |

- **Two probes change nothing only in a state that is checked first** (Codex's review of PR #13,
  finding 9). `ssm_put` may not overwrite, so it changes nothing only if the parameter exists;
  `sns_other` publishes to a topic that does not exist, so it changes nothing only if the topic
  does not. Before the task the script reads both with your credentials, behind the guard, and
  starts nothing unless the parameter is there and `GetTopicAttributes` answers `NotFound`.
- **B2 makes no probe at all if the object B1 made is missing**: its first line is then
  `b1_object=MISSING`, and it stops. Run B1 again and give B2 the new nonce.
- **Denied means an error code that says so**: `AccessDenied`, `AccessDeniedException` or
  `AuthorizationError`. Any other refusal is `other`, which is a FAIL: a 403 with another code (a
  request whose signature was refused, say) is not evidence that the role lacks a permission.
- **No call names a `discharge-audit` or `discharge-web` resource, and none goes to Bedrock.**
  Those limits, and a GET outside `ws7/` (a missing key answers 403 with or without the
  permission), stay with A5's simulation and the template's test.
- Cannot prove: that the role can do nothing else. It shows the listed refusals.
- No email. Under 1p.

**B3. Two tasks racing for one key.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} b3
```

- One `run-task` for two tasks. Each waits for the same instant, 150 seconds after the launch,
  then calls the store's own `create` (what a claim uses) on one key under `ws7/setup/`.
- Proves: exactly one holds the key, and the other finds it taken.
- Cannot prove: the real claim key (the same code, another key); a 409, unless one happens. A task
  that starts after the instant says `start=late`, which is a FAIL with no result: run it again.
- No email. Under 1p (two tasks).

**B4. The two parameters.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} b4
```

- Proves: both are plain `String`s the role can read; the role cannot write one
  (`PutParameter` with `Overwrite` false); and the job's own match check passes for the stack's
  target, against the value section 4 wrote. **C3 needs this `match=ok`.**
- No email. Under 1p.

**B6. The role's own message.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} b6
```

- Proves: the encrypted topic takes the role's `Publish`. **One email**, "WS7 set-up check B6 - a
  test message, not an alert": that it arrives and reads as written is yours to see.
- Under 1p.

**B5. The metrics, and 23 alarms.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} b5
```

- One `PutMetricData` through the job's own publisher: every metric name the job can publish for
  the target, with the `Target` dimension, **except `RunOk`, which no check ever publishes**. The
  21 breach names, `NoBaseline` and `SpendGuardTrips` are at 1; every other name is at 0. Then two
  probes that store nothing: another namespace (denied), and a datapoint a month old (a
  validation error).
- **Before the task, all 23 alarms must be in `OK`**, or the script starts nothing. An alarm
  still in `ALARM` from an earlier attempt would make no change for this one to see.
- The script then reads each of the 23 alarms' histories, for up to ten minutes, and needs each to
  have gone to `ALARM` and **then** carried out its action on the eval topic. The histories are
  read from **the task's own start time, as ECS reports it** (never this Mac's clock), and an
  action counts only after the change to `ALARM` it follows: what an earlier attempt's alarms
  did is not credited to this one.
- **To run B5 again, wait until all 23 are back in `OK`** (a few minutes; the script stops
  otherwise). A second run is a second 23 emails.
- Proves: real CloudWatch takes the names, the dimension and the values; the role's grant is
  limited to the namespace; each of the 23 alarms sees its datapoint and acts.
- **23 alarm emails** (the author's ruling, 28 Nov 2026). Each alarm returns to OK by itself
  within minutes, with no email. Only a state change shows that an alarm evaluated its datapoint,
  and each change to `ALARM` is one email.
- Cannot prove: throttling, or either service's size limits.
- About 1p: the task, and an hour of some 40 custom metrics (unchecked).

**C1. `check` on a day with no claim.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} c1
```

- **`check` calls `ledger.expire()`, which writes a ledger object when an open entry is past its
  expiry.** So the script first lists `ws7/ledger/` with your credentials and starts nothing unless
  the whole reply says it is empty (`KeyCount` 0, not truncated). It also needs no claim for the
  UTC day before.
- The task runs the job's own subcommand, `check`, with a scheduled time of a minute ago. There
  is no inline script.
- **A pass is two things: the script's `PASS`, and the email's own finding, which you read and
  record.** The log says only that one finding was made and sent (`findings=1`, `alert_sent`);
  C4's log is the same, line for line. Which finding it was is in the email. For C1 it must
  say **"no claim: the run did not start, or stopped before its claim; see the task log"**.
  Any other finding is a FAIL of C1, whatever the script printed.
- Proves, with the email read: the check finds no claim and sends its message. **One email.**
- Under 1p.

**C2. The scheduled time EventBridge Scheduler hands the job.**

```zsh
infra/eval/setup-check-c2.sh --account ${ACCOUNT}
```

- **It makes one schedule that fires, once.** It copies the live check schedule's own target,
  unchanged (the role, the pinned revision, the network, the input). It is built from every field
  `get-schedule` returns but the three read-only ones (`Arn`, `CreationDate`,
  `LastModificationDate`), and changes only the name
  (`discharge-eval-ws7-setup-c2-<time stamp>-<16 hex characters>`), the `at()` expression, the time zone
  (`Europe/Paris`), `ActionAfterCompletion` (`DELETE`) and `State`.
- **The live target is checked against what the stack pins before it is copied** (Codex's review
  of PR #13, finding 4). Nothing is made unless: its input is one container override, named
  `ws7`, whose command is exactly `python evals/ws7_entry.py check --target <the stack's Target>
  --scheduled-time <aws.scheduler.scheduled-time>`; its task definition is the revision the stack
  pins, by its ARN; its task count is 1; its `FlexibleTimeWindow` is `OFF`; and it has no
  `StartDate` or `EndDate`. This is checked before you are asked for anything.
- It asks you to type `C2`. **The schedule's instant is made after you type it**, not before: the
  first whole minute more than three minutes ahead, so three to four minutes. It then needs no
  claim for the UTC day before that instant, as C1 does, and the ledger prefix empty. **Just
  before `create-schedule` it stops, with nothing made, unless the instant is still at least
  two minutes ahead.**
- **For those minutes the eval schedule group holds one `ENABLED` schedule.** It does not
  let either of the stack's two schedules start, and it does not change their state:
  `create-schedule` cannot write over a schedule that exists, the script never names either of the
  two in a write, and it never touches the stack. `deploy.sh` and `schedules.sh` read the two
  schedules by name and do not see it; `force-off` does not disable it. To stop it before it
  fires, press Ctrl-C (the script deletes it) or paste the one command it prints, which starts
  with the identity and region check (`ws7_guard ${ACCOUNT} && aws scheduler delete-schedule …`).
- **It is deleted on any end, and a create that reported an error counts as made.** From just
  before `create-schedule` the script treats the schedule as possibly there, whatever the CLI
  returned. As it ends it looks for the schedule by its own name, deletes it unless `GetSchedule`
  itself answers `ResourceNotFoundException`, and prints one line, starting `the clean-up:`, that
  says what it found. If that line says the schedule **may still exist**, paste the command
  under it.
- **The clean-up, as Codex's re-check 1 of PR #13 left it** (the author's ruling, 1 Dec 2026):
  - **The delete command is printed once before the schedule is made**, under a line that says
    what it is for. If the script stops and no line starting `the clean-up:` appears (the
    terminal was closed, the process was killed outright, the Mac lost power), **paste that
    command**: nothing else will delete the schedule before it fires.
  - **Ctrl-C during the clean-up does not cut it short.** An interrupt or a termination that
    arrives while it runs is held until it has finished; the script then ends with the status
    the signal asked for (130 or 143).
  - **"Not there" is said only on Scheduler's own answer**: `ResourceNotFoundException` from the
    operation that was called (`GetSchedule` for the lookup, `DeleteSchedule` for the delete).
    The same code from anything else, a credential provider included, is "may still exist", with
    the command.
  - **It acts only on this attempt's own schedule.** The name ends in a time stamp and 16 random
    hex characters, so two runs in one second never share one (61 characters; Scheduler allows
    64), and no other run can hold it.
  - **Every error from its own `CreateSchedule` is "may exist"**, `ConflictException` included
    (the author's ruling, 1 Dec 2026, correcting an earlier one): with a name no other run can
    hold, a conflict can only be this run's own create reaching Scheduler twice, so the schedule
    is this run's. The clean-up looks for it by its name and deletes it, as for any other error.
- It reads both of ECS's task lists (running and stopped), each whole, on every poll, and takes
  only a task created at or after the schedule's instant.
- **The proof is not in the log.** `check` never prints its scheduled time. The script reads it
  from the started task's own command, as ECS reports it, and prints the string as it is: **record
  it.** It must be the schedule's instant to the second, compared as instants, so it passes
  whether it carries `Z` or `+01:00`.
- Proves: Scheduler substitutes `<aws.scheduler.scheduled-time>` in an ECS target's input; the
  value is one the job's parser takes; and it is the schedule's time, not the task's start.
- Cannot prove: a duplicate delivery; or what the value looks like in London's summer, beyond what
  Paris's offset shows now.
- **One email** ("no claim"). Under 1p. The two scheduler alarms watch the whole group: if the
  schedule cannot start its task, `discharge-eval-SchedulerTargetError` will say so.

**C3. A duplicate delivery. THE ONE CHECK THAT CAN SPEND.**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} c3
```

- In one process: the job's own `claim` seeds the claim; the exact claim key is listed; the object
  is held to the claim's own validator; a second `claim` must be refused as a duplicate; and only
  then is the entrypoint called, as the Wednesday schedule calls it.
- **One scheduled-time string goes to all three**, made once by the launcher, **60 seconds before
  it starts the task**: a Mac whose clock runs fast cannot then put it in the future by AWS's
  clock. The job allows a start up to 3,600 seconds after the scheduled time, so the task has
  3,540 seconds to start, which is far more than an image pull takes.
- **If the run did not find the seeded claim it would run**: claim, reserve and generate, up to
  the target's reservation (£1.96 for v1), and then fail for want of a baseline. The script says
  so and asks you to type `C3-MAY-SPEND`. It refuses on a Wednesday, in UTC or in London: the claim
  would be the real run's.
- **The time is looked at again after you type the words** (Codex's review of PR #13, finding
  5): the prompt can wait, and midnight can pass. The script stops, with nothing started, if it
  is by then a Wednesday (UTC or London), if the UTC date is no longer the time's own (C4 finds
  the claim by today's date), or if the time has grown older than 3,540 seconds. The string is
  never made a second time. Run C3 again.
- **In the task, the age is read again just before the entrypoint.** Past 3,540 seconds the
  entrypoint is not called: the line is `age=TOO_OLD` and C3 fails, having spent nothing. (The
  entrypoint's own claim would refuse such a time too, before any reservation.)
- Proves: a second start for the same day exits 0 as a duplicate, having read no ledger and
  called no model. It publishes `Duplicate` = 1, which has no alarm.
- Cannot prove: a duplicate delivery made by EventBridge Scheduler itself.
- No email on a pass. Under 1p on a pass. **The claim stays** (`ws7/claims/<target>/<date>`): the
  role cannot delete it.

**C4. `check` after C3: "started and did not finish".**

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} c4
```

- On the same UTC day as C3. It runs the job's own `check` (no inline script) with tomorrow's
  date, which looks at today's claim: C3's, with neither record beside it. It needs the ledger
  prefix empty, as C1 does.
- **A pass is two things: the script's `PASS`, and the email's own finding, which you read and
  record.** The log is the same as C1's, line for line. For C4 the email must say **"run …
  started and did not finish: no success record"**. A "no claim" email here is a FAIL of C4,
  whatever the script printed.
- **One email.** Under 1p.

**R. A bucket in another region.** Make the throwaway bucket, run the check, delete the bucket.
The bucket has one fixed name, is empty, and is yours to make and delete.

```zsh
ws7_guard ${ACCOUNT} && () {
  OTHER=discharge-eval-setup-r-${ACCOUNT}-eu-west-1
  aws s3api create-bucket --region eu-west-1 --bucket ${OTHER} \
    --create-bucket-configuration LocationConstraint=eu-west-1 >/dev/null \
    || { echo "STOP: the throwaway bucket was not made"; return 1; }
  aws s3api put-public-access-block --region eu-west-1 --bucket ${OTHER} --expected-bucket-owner ${ACCOUNT} \
    --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true \
    || { echo "STOP: the bucket was made, and its public access block was not set. Delete it (the block below)."; return 1; }
  echo "PASS: the throwaway bucket ${OTHER} is made, in eu-west-1, with public access blocked"
}
```

```zsh
infra/eval/setup-check.sh --account ${ACCOUNT} r
```

```zsh
ws7_guard ${ACCOUNT} && () {
  OTHER=discharge-eval-setup-r-${ACCOUNT}-eu-west-1
  aws s3api delete-bucket --region eu-west-1 --bucket ${OTHER} --expected-bucket-owner ${ACCOUNT} \
    || { echo "STOP: the throwaway bucket was not deleted (it is deleted only when it is empty)"; return 1; }
  aws s3api head-bucket --region eu-west-1 --bucket ${OTHER} --expected-bucket-owner ${ACCOUNT} >/dev/null 2>&1 \
    && { echo "STOP: the throwaway bucket is still there"; return 1; }
  echo "PASS: the throwaway bucket is gone"
}
```

- The script needs that bucket to be in `eu-west-1`, this account's, and empty, before and after.
- The task points the job's store at it: a listing and a write, then one raw listing.
- Proves: what real S3 answers for a bucket in another region; the store stops with
  `ws7_store_wrong_region`; and nothing is written.
- Cannot prove: that exactly one request reached S3 (nothing here can count them at S3's side).
- No email. Under 1p. An empty bucket costs nothing.

## 6. Switch the schedules on and off

Each command is a block of its own, so that pasting one runs one.

```zsh
infra/eval/schedules.sh --account ${ACCOUNT} status
```

```zsh
infra/eval/schedules.sh --account ${ACCOUNT} off     # type DISABLE to confirm
```

```zsh
infra/eval/schedules.sh --account ${ACCOUNT} force-off   # type the stack name to confirm
```

**Switching on is slice 6. Do not run the next command until every one of these is true:**

- the CSO has approved the incident-log wording (slice 5);
- a baseline is frozen for the stack's target (slice 4);
- the author says yes, at the time;
- **and the three conditions for slice 6 are met** (ADR-011, "The order of work"):
  1. **The CI-role pull request is merged and applied** ("Known limits", below). It does not
     depend on the schedules' state: a workflow on `main` could act on this stack today.
  2. **`schedules.sh off` can no longer roll back to `ENABLED`.** As built, if one schedule's
     update succeeds and the other's fails, CloudFormation's rollback puts the first back to
     `ENABLED`. This can happen only once the stack's `ScheduleState` is `ENABLED`.
  3. **A deploy and a recovery are serialised.** As built, a deploy left running by an
     interrupted waiter can write `ENABLED` after `force-off` has read both `DISABLED` (only once
     the stack says `ENABLED`); and, at any time, `force-off` can write a schedule back with a
     target older than the stack's. `force-off` now writes from a read made just before its
     write, and warns when the definition moved, which narrows the second and does not close it.

```zsh
infra/eval/schedules.sh --account ${ACCOUNT} on      # type ENABLE to confirm
```

**Every one of these reports success only about the live schedules.** `status`, `on` and `off`
each read both live schedules at the end, and stop unless both are in the state the stack's
`ScheduleState` says. `deploy.sh` does the same before its change set and again in its last line.

**If one of them stops because a live schedule is `ENABLED` and the stack says `DISABLED`** (it was
changed outside the stack): run `force-off`. The STOP names each schedule that is out of step.

- `force-off` reads each live eval schedule that is `ENABLED` and writes it back with `State`
  `DISABLED` and its definition otherwise unchanged (`get-schedule`, then `update-schedule`). It
  changes nothing else, does not touch the stack, reads both again, and exits 0 only if both are
  `DISABLED`. **It exits 0 on that alone**: the stack's `ScheduleState` may still say `ENABLED`,
  and then its last lines say to run `off`.
- **It writes from a read made just before the write**, to the name and the group it asked for.
  If the schedule's definition changed while it ran (a stack update, or another writer), it still
  switches the schedule off, and then prints `WARNING: a definition changed while this script
  ran`, naming the schedule. The schedule is `DISABLED`; its target may not be the stack's. Before
  any switch on, re-apply the stack's definition with `infra/eval/deploy.sh` and read its change
  set. (That `update-schedule` accepts what `get-schedule` returns is unchecked.)
- **Nothing on a path to `DISABLED` switches anything on** (the author's ruling, 26 Nov 2026). No
  script tells you to run `on` in order to get to off: that would enable the Wednesday run on the
  way, and a paid run could start if 04:00 came, or you were interrupted, before the `off`.
- If the stack itself says `ENABLED`, `force-off` ends by telling you to run `off`, which brings
  the stack into line with the schedules. Switch on again, when you mean to, with `on`.
- It needs `python3`, to copy the schedule's definition.

- `on` refuses unless **the stack's alarms are the template's 26 by name**, each a complete name
  (an alarm whose name holds white space is refused, never split into words), each with its actions
  on and the eval topic as its one action; and unless **the email subscription for the stack's own
  `AlertEmail` is confirmed, was confirmed with authentication, and has no filter policy**
  (section 1, "The alert subscription"). The address is never printed. If it names alarms with
  their actions off:

```zsh
ws7_guard ${ACCOUNT} && aws cloudwatch enable-alarm-actions --region eu-west-2 --alarm-names \
  $(aws cloudwatch describe-alarms --region eu-west-2 --alarm-name-prefix discharge-eval- \
      --query 'MetricAlarms[?ActionsEnabled==`false`].AlarmName' --output text)
```

- `on` and `off` change the stack's `ScheduleState` parameter through a change set that holds the two
  schedules and nothing else. Do not use `aws scheduler update-schedule`: the next stack update
  would silently undo it.
- **Switch on between Thursday 10:00 and Wednesday 04:00 London**, so the first event is the
  Wednesday run. Switched on between the two, the first event is a check that finds no claim.
- **The backstop alarm is not armed on the first day.** `discharge-eval-RunOk` has been in
  `ALARM` since minutes after the stack was created (A4: 07:48:19 UTC on 28 Nov 2026), and that
  change reached no one, because no subscription was confirmed yet. An alarm that is already in
  `ALARM` sends nothing more. Until the first successful run takes it to OK, the Thursday check
  is the only heartbeat. Check C5 records the first OK.
- A scheduled run with no frozen baseline is a failed run, **after it has spent**: the comparison
  comes after the generation. Never switch on without a baseline for the stack's target.

## 7. Triage an alarm

An alarm is a candidate, not an incident (ADR-011 D10). The clocks are the Safety Incident
Management Log's own and start at the alarm.

1. Read the email. A breach message from the job names the run, the family and kind, and the
   evidence prefix. A message from the Thursday check names what it found. A CloudWatch email
   names the alarm.
2. Read the run's records (your own credentials):

   Type `RUN=` followed by the run ID from the message, on a line of your own. The next block
   uses it too.

```zsh
ws7_guard ${ACCOUNT} && () {
  case "${RUN:-}" in ''|*/*|*' '*) echo "STOP: set RUN to the run ID first"; return 1 ;; esac
  B=discharge-eval-${ACCOUNT}-eu-west-2
  aws s3api list-objects-v2 --bucket ${B} --expected-bucket-owner ${ACCOUNT} \
    --prefix ws7/runs/scheduled/${RUN}/ --query 'Contents[].Key' --output text | LC_ALL=C tr '\t' '\n'
  aws s3api get-object --bucket ${B} --expected-bucket-owner ${ACCOUNT} \
    --key ws7/runs/scheduled/${RUN}/comparison.json /tmp/ws7-comparison.json >/dev/null && cat /tmp/ws7-comparison.json
  aws logs tail /discharge-eval/ws7 --region eu-west-2 --since 2d
}
```

   A failed run has `ws7/failed/<run_id>.json`, with its code.
3. Decide the outcome: a false alarm, a quality finding, or an incident (D10).
   - If the weekly run must not start again until this is settled, switch the schedules off now:
     `infra/eval/schedules.sh --account ${ACCOUNT} off`. If that stops because a live schedule is
     out of step with the stack, run `force-off` first (section 6). Neither switches anything on.
4. **An incident: copy the run to `retained/<run_id>/` before its 90 days are up.** The task role
   cannot reach `retained/`, and the lifecycle rule does not touch it.

```zsh
ws7_guard ${ACCOUNT} && () {
  case "${RUN:-}" in ''|*/*|*' '*) echo "STOP: set RUN to the run ID first"; return 1 ;; esac
  B=discharge-eval-${ACCOUNT}-eu-west-2
  KEYS=$(aws s3api list-objects-v2 --bucket ${B} --expected-bucket-owner ${ACCOUNT} \
    --prefix ws7/runs/scheduled/${RUN}/ --query 'Contents[].Key' --output text) || { echo "STOP: the run could not be listed"; return 1; }
  [ -n "${KEYS}" ] && [ "${KEYS}" != None ] || { echo "STOP: the run has no objects"; return 1; }
  N=0
  for K in ${=KEYS}; do
    aws s3api copy-object --bucket ${B} --expected-bucket-owner ${ACCOUNT} --expected-source-bucket-owner ${ACCOUNT} \
      --copy-source "${B}/${K}" --key "retained/${RUN}/${K#ws7/runs/scheduled/${RUN}/}" \
      --query 'CopyObjectResult.ETag' --output text || { echo "STOP: ${K} was not copied"; return 1; }
    N=$((N + 1))
  done
  M=$(aws s3api list-objects-v2 --bucket ${B} --expected-bucket-owner ${ACCOUNT} \
    --prefix retained/${RUN}/ --query 'length(Contents)' --output text) \
    || { echo "STOP: retained/${RUN}/ could not be listed"; return 1; }
  echo "copied ${N}; retained/${RUN}/ now holds ${M}"
  [ "${N}" -gt 0 ] && [ "${M}" = "${N}" ] \
    || { echo "FAIL: the two numbers are not equal. The copy is not complete."; return 1; }
  echo "PASS: retained/${RUN}/ holds the run's ${N} objects"
}
```

   Pass: the last line is `PASS` (the two numbers are equal). Copy `ws7/success/$RUN.json` or `ws7/failed/$RUN.json` the same
   way if the incident needs it; both are kept in any case.
5. **If the copy was missed.** After the 90 days the run's objects are hidden, not gone: the old
   versions are deleted 30 days later. In those 30 days, `aws s3api list-object-versions` shows
   them and `copy-object` with `?versionId=` restores one. After that there is no undo.
6. Record the outcome. An incident gets its `INC-YYYY-NNN` entry in
   `docs/WS4-SAFETY-INCIDENT-LOG.md`, by the author. The job never edits the log.

## 8. Resolve an unresolved entry

**Not available yet.** The resolve command is part 5b, which is not built
(`docs/WS7-ENTRYPOINT.md`, "Part 5b: the manual modes and the resolve command"). This section is
its contract, so the step exists when it is needed. Part 5b's pull request replaces it with the
command.

- An unresolved entry (an unmetered run, an abandoned reservation or a crashed run) blocks every
  later scheduled run until the author resolves it. The Thursday check names it every week.
- The author records a settled figure and its basis: `upper_bound`, the Cost Explorer figure
  exactly as ADR-011 D7 point 4 defines it; or `estimate_accepted`, which waives the month's
  assurance.
- Before its first use, confirm against real billing rows that the model's rows carry Charge type
  = Usage (the same section of the guide).
- Part 5b changes `evals/ws7_entry.py`, so it needs a new image: section 9.

## 9. Release a new image

**A new image is needed whenever a merged change touches what the image runs** (narrowed by the
author's ruling, 28 Nov 2026: this said "what the image holds", and named all of `tests/`). That
is, any of:

- `src/`, `prompts/`, `evals/`, `requirements-eval.txt`, the `Dockerfile`, `.dockerignore`;
- the nine WS7 test files, which are the image's default command: `tests/test_ws7_client.py`,
  `tests/test_ws7_compare.py`, `tests/test_ws7_entry.py`, `tests/test_ws7_ledger.py`,
  `tests/test_ws7_manifest.py`, `tests/test_ws7_publish.py`, `tests/test_ws7_reserve.py`,
  `tests/test_ws7_store.py`, `tests/test_ws7_summary.py`;
- `tests/conftest.py`, which pytest loads for them;
- each helper the nine import, by name: `tests/ws7_fakes.py`, `tests/ws7_stub.py`, `tests/ws7_world.py`.

A test holds that list of helpers to what the nine actually import, both ways
(`tests/test_eval_scripts.py`). **Nothing else under `tests/` needs a new image**: the image holds
the whole folder, but its command never collects or imports the rest. So a change to
`tests/test_eval_scripts.py`, `tests/test_eval_template.py` or `tests/test_image_files.py` alone
leaves the deployed image as it is: it is still a true image of the commit it names. Neither
`task/ws7-deploy-followups` nor `task/ws7-setup-checks` needs a new image.

When one is needed:

1. Section 2, with the new merge commit.
2. The lifecycle check in section 2.
3. The new digest, **and nothing else**:

```zsh
infra/eval/deploy.sh --account ${ACCOUNT} --image-digest ${D}
```

   (`D` is the new digest, typed on a line of your own as in section 2.)

   The schedules keep their state and the stack keeps its target. The script prints both, and
   refuses `--target` on a stack that exists: after W11 that argument would have switched the
   pipeline back to v1.
4. For the pipeline target, section 4 at each release to `main`.
5. C10 and A2 again.

**At W11 only: change the target from v1 to the pipeline.** A separate deploy, after the pipeline's
expected values are written (section 4) and a pipeline baseline is frozen:

```zsh
infra/eval/deploy.sh --account ${ACCOUNT} --change-target pipeline
```

It prints "THE TARGET CHANGES from v1 to pipeline" before it asks you to confirm. Both schedules
and 24 of the 26 alarms follow the target: the two scheduler alarms have no target.

**A template change with no new image.** The template reaches the stack only through `deploy.sh`,
which sends `infra/eval-template.yaml` with every change set. `schedules.sh` reuses the template
that is already deployed and never carries a change to it. With nothing else to change:

```zsh
infra/eval/deploy.sh --account ${ACCOUNT}
```

- **The bucket policy's retention** (`task/ws7-deploy-followups`: `DeletionPolicy` and
  `UpdateReplacePolicy: Retain` on `BucketPolicy`, so that a tear-down does not strip the retained
  bucket of its two denies). It is a change to a resource's attribute and to no property.
  **Unchecked: what its change set shows.** AWS's API lists `DeletionPolicy` and
  `UpdateReplacePolicy` among the values a change's `Scope` can take; no page says that a change
  to those alone is accepted, or what its row holds. Expected: one row, `Modify`, `BucketPolicy`,
  replacement `False`. Record what is seen.
- **`deploy.sh`'s "no changes" STOP can fire on it.** If CloudFormation treats the attribute alone
  as no change, the change set is not created, the script prints AWS's reason and stops with
  "there is nothing to deploy". Nothing is lost: the attribute then goes with the next deploy that
  changes something else. The first such deploy is the replacement of the alert subscription
  (section 1), which changes a resource, so the STOP cannot fire there.
- **It must be in the stack before any tear-down.** Section 10's first step checks it.

The old image stays in the repository, tagged. Delete it by hand when you no longer need it
(`aws ecr batch-delete-image`); never the one the task definition pins.

## 10. Tear down

Only if the stack is to be removed. Every step is a separate yes.

0. **The bucket's policy must be retained with the bucket.** The deployed template must say so,
   or the delete strips the retained bucket of its two denies:

```zsh
ws7_guard ${ACCOUNT} && () {
  KEPT=$(aws cloudformation get-template --region eu-west-2 --stack-name discharge-eval \
    --template-stage Original --query TemplateBody --output text \
    | LC_ALL=C grep -A 6 '^  BucketPolicy:$' | LC_ALL=C grep -c '^    DeletionPolicy: Retain$')
  [ "${KEPT}" = 1 ] || { echo "STOP: the deployed template does not retain the bucket's policy. Deploy the current template first (section 9)."; return 1; }
  echo "PASS: the deployed template retains the bucket's policy with the bucket"
}
```

1. `infra/eval/schedules.sh --account ${ACCOUNT} off`. If it stops because a live schedule is
   `ENABLED` while the stack says `DISABLED`, run `infra/eval/schedules.sh --account ${ACCOUNT}
   force-off`, which switches every live eval schedule off and enables nothing. Go on only when
   `status` shows both `DISABLED`.
2. Delete every image, or the stack delete fails on the repository:

```zsh
ws7_guard ${ACCOUNT} && () {
  DIGESTS=$(aws ecr list-images --region eu-west-2 --registry-id ${ACCOUNT} --repository-name discharge-eval \
    --query 'imageIds[].imageDigest' --output text) || { echo "STOP: the images could not be listed"; return 1; }
  [ -n "${DIGESTS}" ] && [ "${DIGESTS}" != None ] || { echo "no images: nothing to delete"; return 0; }
  print -l -- ${=DIGESTS} | LC_ALL=C sort -u
  printf 'Type DELETE to delete every image above from discharge-eval: '
  read -r ANSWER
  [ "${ANSWER}" = DELETE ] || { echo "STOP: not confirmed. Nothing was deleted."; return 1; }
  for EACH in $(print -l -- ${=DIGESTS} | LC_ALL=C sort -u); do
    aws ecr batch-delete-image --region eu-west-2 --registry-id ${ACCOUNT} --repository-name discharge-eval \
      --image-ids imageDigest=${EACH} --query '[imageIds[].imageDigest, failures[].failureCode]' --output text \
      || { echo "STOP: ${EACH} was not deleted"; return 1; }
  done
  # THE COUNT IS THE RESULT. A reply can succeed and still report a failure for one
  # image inside it, so the deletes above are not believed: what is left is counted.
  LEFT=$(aws ecr list-images --region eu-west-2 --registry-id ${ACCOUNT} --repository-name discharge-eval \
    --query 'length(imageIds)' --output text) || { echo "STOP: the images could not be counted"; return 1; }
  [ "${LEFT}" = 0 ] || { echo "STOP: ${LEFT} image(s) are still in the repository. Run the block again."; return 1; }
  echo "PASS: the repository holds no image"
}
```

   Every deletion is inside the guarded block, and names the registry by the account you typed.
   A list is deleted before the images it refers to are; if a line reports
   `ImageReferencedByManifestList`, the block ends in `STOP` with the number left: run it again.
   Pass: the last line is `PASS`.

3. Switch termination protection off and delete the stack:

```zsh
ws7_guard ${ACCOUNT} && () {
  aws cloudformation update-termination-protection --region eu-west-2 --stack-name discharge-eval --no-enable-termination-protection
  aws cloudformation delete-stack --region eu-west-2 --stack-name discharge-eval
  aws cloudformation wait stack-delete-complete --region eu-west-2 --stack-name discharge-eval
}
```

4. **Three things are retained on purpose: the bucket, its policy, and the key.** The policy
   stays on the bucket, so the two denies (insecure transport, the CI role) still hold.
   - **The retained key costs £0.80 a month until it is scheduled for deletion.**
   - **Scheduling the key for deletion makes every object in the retained bucket unreadable,
     `retained/` incident copies included.** There is no undo once the waiting period ends (7 to 30
     days; it can be cancelled inside it).
   - So decide about the bucket first. To keep the records, keep both and accept the £0.80. To
     remove both: copy out anything you need, empty the bucket (every version and delete marker:
     it is versioned), delete it, and only then schedule the key's deletion.
5. The log group is deleted with the stack. The two parameters are deleted with the stack: note
   their values first if you will deploy again.

## Known limits

- **The CI deploy role can change parts of this stack** (`infra/cicd-oidc-role.yaml`; corrected
  26, 27 and 28 Nov 2026). The bucket, the key and the topic deny that role by name. Nothing else
  here does. Only a workflow on `main` can assume it, `main` moves only by the author's own
  reviewed pushes, and its one workflow deploys `discharge-audit` only: that is a practice, not
  a permission. What a workflow on `main` could do:
  - **update the `discharge-eval` stack itself** (`cloudformation:*` in the region), its
    `ScheduleState` parameter included;
  - **create or update a schedule in the eval schedule group, `ENABLED` included.** It may pass
    `discharge-audit-canary-scheduler-role`, which EventBridge Scheduler trusts;
  - **make a schedule that starts an eval task.** It can edit the inline policies of every
    `discharge-audit-*` role, that scheduler role included, and write schedules. **Whether such a
    run is counted, capped and reported depends on what it was told to run** (corrected
    28 Nov 2026, after Codex's re-check 4 of PR #11: this said such a run "is still the job's own
    code" and "alerts as usual"). A schedule supplies the container's command. Only a task started
    with the approved `scheduled` command claims, books and settles through the ledger, so that
    its spend is counted and capped; and it reaches anyone only while the alarms and the
    subscription are intact, which a workflow on `main` could also change. A task started with
    another command runs whatever that command says, with the task role;
  - write the two expected-version parameters, delete the schedules, and disable or delete the
    alarms;
  - change the email subscription (a filter policy, or an unsubscribe), which the topic's deny
    does not cover.

  A separate pull request before slice 6 must close this (ADR-011, "Known limits of the
  stack"): denies on `stack/discharge-eval/*` and on scheduler writes outside
  `discharge-audit`'s own schedules (`schedule/discharge-eval/*` for the eval group), a
  permissions boundary or an equal control on the roles CI may edit, and a deny on the
  subscription changes. Until then:
  - `infra/eval/schedules.sh status` and `deploy.sh` both stop when a live schedule is not in
    the state the stack says, and `force-off` switches such a schedule off without switching
    anything on;
  - `deploy.sh` stops on a stack with no image whose `ScheduleState` is not `DISABLED`, and
    never executes a change set that creates a schedule in any state but `DISABLED`.
- **The base image is named by tag**, `python:3.13.13-slim-trixie`, not by digest. Two builds of
  one commit can differ in the base layers. Each pushed image is checked as built.
- **One subnet, one availability zone.** An outage there is a missed run, which the heartbeat
  reports.

## The first deploy, 28 Nov 2026

The record of the deploy from commit `b44d8ac` (the merge of PR #11). Times are UTC, which is
London time in November. The author ran every step, each on a yes at the time; Claude in Cowork
read every output file in full. The output files are the author's and are not in the repository.

| Step | What was seen |
|---|---|
| Rehearsal 1 (`push-image.sh --check-only`, no `LC_ALL`) | **A false STOP**: "a tracked path is not plain ASCII". No path among the image's was quoted or non-ASCII. In `/bin/bash` 3.2.57 with `LANG=en_GB.UTF-8`, the range from space to tilde took none of `$`, the digits or the letters; with `LC_ALL=C` it took them all |
| The decision (07:24) | Deploy with `LC_ALL=C` in front of every `infra/eval/*.sh` call; the class fixed in a later pull request (`task/ws7-deploy-followups`) |
| Rehearsal 2 (`LC_ALL=C`) | The export was the commit's 226 files, byte for byte; check 3 "3189 passed"; check 5 passed; nothing pushed |
| The checkout | `HEAD` at `b44d8ac`; the template and the five scripts byte-identical to the commit's blobs; nothing untracked or changed under `infra/` |
| The identity check | Stopped twice ("these credentials are for another account"), because the account typed was wrong: a placeholder in a block. Nothing ran on AWS but `sts:GetCallerIdentity`. Then: the right account, `eu-west-2`, an IAM user |
| Phase 1 (section 1) | Change set `ws7-20261128T073856Z`, target `v1`: 50 rows, all `Add`, matching the template's phase 1 set by logical ID. Created by 07:47, termination protection on, 14 outputs |
| The subscription | Confirmed through the email's link, between 07:47 and 07:50. **To be replaced** (section 1, "The alert subscription") |
| The push (section 2) | Finished 08:01. The image (a manifest list, an OCI index) `sha256:bfa0b69d468539d239ed0d3a8b2654edc241a2cb1050d5113fef462e7f07a3c2`; its arm64 manifest `sha256:336262adb252a4e68daf5b6dcc59bf3e5be0e7fa8ea7d01882dd53a0dd94b24a`, the same as rehearsal 2's; check 3 "3189 passed"; check 5 passed; tag `b44d8ac911b3489621b1494fdc18466003f795ca-bfa0b69d4685`; ECR's digest matched the image ID |
| Check L | Both children found in the stored index; the preview `COMPLETE`; it would expire nothing. Pass |
| Phase 2 (section 3) | Change set `ws7-20261128T080413Z`: 4 rows, all `Add` (the task definition, the scheduler's role, the two schedules); the target stayed `v1`; finished 08:09 with both live schedules `DISABLED`; task definition `discharge-eval-ws7:1`; 15 outputs |
| Section 4 | `origin/main` at `05d13da68fc3ad0a44f222f220d3df63d42de7db`; the newest `ci-cd.yml` run on `main` a push, completed and successful, at that commit; `/discharge-eval/ws7/expected/v1` written and read back: `String`, version 2, the same value |
| A1 | Pass. The window read from the raw reply (the CLI printed `None`) |
| C10 | Pass. `STOPPED`, `EssentialContainerExited`, exit code 2; one usage line in the log (08:26:48); the "WS7 eval task stopped" email at 08:27 |
| A2 | Pass. ECS reported the list's digest (the OCI index) |
| A3 | Pass. "Successfully executed action" at 08:28:59; the email at 08:29; back to OK by itself at 08:30:04, silently |
| A5 | Pass. 8 allowed, 21 implicitDeny |
| A4 | Pass. `RunOk` in `ALARM` since 07:48:19; no email for it |
| Spend | The stack's fixed cost from its creation (about £2.70 to £2.90 a month) and C10's task (under 1p). No Bedrock call. Nothing named `discharge-audit` or `discharge-web` was touched; A5 names them only as strings for the policy simulator |
| Afterwards | `docker logout` from the ECR registry |
