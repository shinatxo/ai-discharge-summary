#!/bin/sh
# The delete guard's installer (decision 51, 20 Dec 2026). Shina runs it, never
# a Claude session, with the one line in the PR body, which checks this file's
# sha256 first. It changes two things:
#   1. /Library/Application Support/ClaudeCode/ (root-owned): managed-settings.json,
#      which holds the hook and nothing else, and the folder discharge-guard/;
#   2. ~/.claude/discharge-policy.json (policy-c.awk): option (c), the denyWrite
#      block for the three protected folders, and decision 53's Edit() denies
#      for the guard's interpreter. The old policy is kept beside it as
#      discharge-policy.json.pre-guard.
# Every check comes before any change, and a failed check stops it.
# uninstall.sh, installed with the guard, takes away only what this put there.
set -eu

GUARD_SHA=12370e17cb41eacde0f696f5fc6e5f928a4b82d51a7141543c9adcd30bdd9929
DELETE_SHA=e2628c4dd2d0e27e7be0c7be2bfbd939d58872a005ef991d7974e86722e691f2
UNINSTALL_SHA=a99b5b3a78dda4e47321542eb95914529761957054eaa4e8036394510cd3c7dd
MANAGED_SHA=5af43f5bf5ad538cf970ad8e04ee1d9ea198ff51a34caae4be53893143f213f8
POLICY_C_SHA=4b5e8331e879dc07c0186671872879e25745418b0f7ba9f0558c372c96893f15
OLD_POLICY_SHA=4c15108ca21ec09d749aff6843d2230537ad2283af42176d4cd2874a8007f242
NEW_POLICY_SHA=11ed1f4cbcfd4316a42117125bf792a558d4d42ce66f9798b13205ea5cccc74c

here=$(cd "$(dirname "$0")" && pwd)
dest="/Library/Application Support/ClaudeCode"
guard="/Library/Application Support/ClaudeCode/discharge-guard"

stop() { echo "install.sh: stopped before changing anything: $1" >&2; exit 1; }
sha() { shasum -a 256 "$1" | cut -d ' ' -f 1; }

{ [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; } || stop "run it as: sudo sh install.sh"
home=$(dscl . -read "/Users/$SUDO_USER" NFSHomeDirectory | sed 's/^NFSHomeDirectory: //')
policy="$home/.claude/discharge-policy.json"
kept="$policy.pre-guard"
python="$home/.venvs/discharge-313/bin/python"

# The checks.
[ ! -e "$dest" ] || stop "$dest already exists"
[ ! -e "$kept" ] || stop "$kept already exists"
[ -f "$policy" ] || stop "no policy at $policy"
[ "$(sha "$policy")" = "$OLD_POLICY_SHA" ] || stop "the policy is not the reviewed one"
for pair in "bash_guard.py $GUARD_SHA" "delete.py $DELETE_SHA" "uninstall.sh $UNINSTALL_SHA" \
            "managed-settings.json $MANAGED_SHA" "policy-c.awk $POLICY_C_SHA"; do
  file=${pair% *}
  [ "$(sha "$here/$file")" = "${pair#* }" ] || stop "$file is not the reviewed one"
done
[ "$(awk -f "$here/policy-c.awk" "$policy" | shasum -a 256 | cut -d ' ' -f 1)" = "$NEW_POLICY_SHA" ] ||
  stop "option (c) would not give the reviewed policy"
[ -x "$python" ] || stop "no interpreter at $python"
probe() {   # the guard's exit code for one command, run as Shina with the venv
  printf '{"cwd": "%s/Projects/ai-discharge-summary", "tool_name": "Bash", "tool_input": {"command": "%s"}}' \
    "$home" "$1" | sudo -u "$SUDO_USER" env HOME="$home" "$python" -I -S "$here/bash_guard.py" 2>/dev/null &&
    echo 0 || echo $?
}
[ "$(probe 'rm -rf x')" = 2 ] || stop "the guard did not refuse: rm -rf x"
[ "$(probe 'git log --oneline -1')" = 0 ] || stop "the guard did not let through: git log --oneline -1"

# All checks passed: from here on, things change.
cp -p "$policy" "$kept"
awk -f "$here/policy-c.awk" "$kept" > "$policy"
if [ "$(sha "$policy")" != "$NEW_POLICY_SHA" ]; then
  cat "$kept" > "$policy"
  echo "install.sh: stopped: the policy came out different; the old policy is back, and kept at $kept" >&2
  exit 1
fi
mkdir -m 0755 "$dest" "$guard"
install -m 0644 -o root -g wheel "$here/bash_guard.py" "$here/delete.py" "$here/uninstall.sh" "$guard/"
install -m 0644 -o root -g wheel "$here/managed-settings.json" "$dest/managed-settings.json"

echo "install.sh: installed. The sha256 of each file it wrote or kept:"
shasum -a 256 "$dest/managed-settings.json" "$guard/bash_guard.py" "$guard/delete.py" \
  "$guard/uninstall.sh" "$kept" "$policy"
echo "The guard is in force from the next Claude Code session. To remove it:"
echo "  sudo sh '$guard/uninstall.sh'"
