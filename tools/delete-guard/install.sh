#!/bin/sh
# The delete guard's installer (decisions 51, 54 and 55, 20 Dec 2026). Shina runs
# it, never a Claude session, with the one line in the PR body, which checks this
# file's sha256 first. It changes two things:
#   1. /Library/Application Support/ClaudeCode/ (root-owned): managed-settings.json,
#      which holds the hook and nothing else, and the folder discharge-guard/;
#   2. ~/.claude/discharge-policy.json (policy-c.awk): option (c), the denyWrite
#      block for the three protected folders, and decision 53's Edit() denies
#      for the guard's interpreter. The old policy is kept beside it as
#      discharge-policy.json.pre-guard.
# Every check comes before any change, and a failed check changes nothing:
#  - the policy and its folder must be real (not links) and Shina's, and the
#    paths it will write must not exist, not even as a link;
#  - every file it installs or runs is checked against its pinned sha256;
#  - option (c) is written to a temp file beside the policy and checked.
# Every read or write of the policy runs as Shina (sudo -u), never as root. The
# checked temp file takes the policy's mode and is renamed into place. If a later
# step fails, recover() puts the old policy back (sha256 checked) and removes what
# was installed. uninstall.sh, installed with the guard, takes away only what this
# put there.
set -eu

GUARD_SHA=1aa5053d0d64dd9bd0949f6732e2057aeec0cb3798086017c21d259cdd3a2cf3
DELETE_SHA=62d740c123ec2f205cdf62cb41ba21c7a3552343e3b95f9ffe6d2686a83fa670
UNINSTALL_SHA=56037d54b79e6b5a4a2bfb72a6d3ca5a0d9e7637597beffadfc2249a450645cf
MANAGED_SHA=5af43f5bf5ad538cf970ad8e04ee1d9ea198ff51a34caae4be53893143f213f8
POLICY_C_SHA=4b5e8331e879dc07c0186671872879e25745418b0f7ba9f0558c372c96893f15
OLD_POLICY_SHA=4c15108ca21ec09d749aff6843d2230537ad2283af42176d4cd2874a8007f242
NEW_POLICY_SHA=11ed1f4cbcfd4316a42117125bf792a558d4d42ce66f9798b13205ea5cccc74c

here=$(cd "$(dirname "$0")" && pwd)
dest="/Library/Application Support/ClaudeCode"
guard="/Library/Application Support/ClaudeCode/discharge-guard"

stop() { echo "install.sh: stopped before changing anything: $1" >&2; exit 1; }
as_shina() { sudo -u "$SUDO_USER" "$@"; }
sha() { shasum -a 256 "$1" | cut -d ' ' -f 1; }
sha_as_shina() { as_shina shasum -a 256 "$1" 2>/dev/null | cut -d ' ' -f 1; }
real_file() { [ -f "$1" ] && [ ! -L "$1" ]; }
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }

{ [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; } || stop "run it as: sudo sh install.sh"
uid=$(id -u "$SUDO_USER")
home=$(dscl . -read "/Users/$SUDO_USER" NFSHomeDirectory | sed 's/^NFSHomeDirectory: //')
folder="$home/.claude"
policy="$folder/discharge-policy.json"
kept="$policy.pre-guard"
new="$policy.guard-new"
python="$home/.venvs/discharge-313/bin/python"

# The checks.
absent "$dest" || stop "$dest already exists"
{ [ -d "$folder" ] && [ ! -L "$folder" ]; } || stop "$folder is not a real folder"
real_file "$policy" || stop "$policy is not a real file"
absent "$kept" || stop "$kept already exists"
absent "$new" || stop "$new already exists"
for path in "$folder" "$policy"; do
  [ "$(stat -f %u "$path")" = "$uid" ] || stop "$path is not owned by $SUDO_USER"
done
[ "$(sha_as_shina "$policy")" = "$OLD_POLICY_SHA" ] || stop "the policy is not the reviewed one"
for pair in "bash_guard.py $GUARD_SHA" "delete.py $DELETE_SHA" "uninstall.sh $UNINSTALL_SHA" \
            "managed-settings.json $MANAGED_SHA" "policy-c.awk $POLICY_C_SHA"; do
  file=${pair% *}
  [ "$(sha "$here/$file")" = "${pair#* }" ] || stop "$file is not the reviewed one"
done
[ -x "$python" ] || stop "no interpreter at $python"
probe() {   # the guard's exit code for one command, run as Shina with the venv
  printf '{"cwd": "%s/Projects/ai-discharge-summary", "tool_name": "Bash", "tool_input": {"command": "%s"}}' \
    "$home" "$1" | as_shina env HOME="$home" "$python" -I -S "$here/bash_guard.py" 2>/dev/null &&
    echo 0 || echo $?
}
[ "$(probe 'rm -rf x')" = 2 ] || stop "the guard did not refuse: rm -rf x"
[ "$(probe 'git log --oneline -1')" = 0 ] || stop "the guard did not let through: git log --oneline -1"
# Option (c), written as Shina to a temp file beside the policy. The live policy
# is not touched; a temp file that comes out different is removed.
as_shina sh -c 'umask 077 && awk -f "$1" "$2" > "$3"' sh "$here/policy-c.awk" "$policy" "$new" || true
if [ "$(sha_as_shina "$new")" != "$NEW_POLICY_SHA" ]; then
  if [ -e "$new" ]; then as_shina rm -f "$new"; fi
  stop "option (c) would not give the reviewed policy"
fi

# All checks passed: from here on, things change. If a step fails, recover()
# puts back what changed.
state=checked
recover() {
  trap - EXIT
  set +e
  echo "install.sh: a step failed after the changes began; putting things back" >&2
  if [ "$state" = moved ] || [ "$state" = installing ]; then
    as_shina cp -p "$kept" "$new" && as_shina mv -f "$new" "$policy"
  fi
  if [ -e "$new" ]; then as_shina rm -f "$new"; fi
  if [ "$(sha_as_shina "$policy")" = "$OLD_POLICY_SHA" ]; then
    if [ -e "$kept" ]; then as_shina rm -f "$kept"; fi
    echo "install.sh: the old policy is put back (sha256 $OLD_POLICY_SHA, checked)" >&2
  else
    echo "install.sh: the policy could NOT be put back; the old one is at $kept" >&2
  fi
  if [ "$state" = installing ]; then
    rm -f "$dest/managed-settings.json" "$guard/bash_guard.py" "$guard/delete.py" "$guard/uninstall.sh"
    rmdir "$guard" 2>/dev/null
    rmdir "$dest" 2>/dev/null
  fi
  if [ -e "$dest" ]; then
    echo "install.sh: $dest is still there; see what it holds before running install.sh again" >&2
  else
    echo "install.sh: nothing it installed is left" >&2
  fi
  exit 1
}
trap recover EXIT
as_shina cp -p "$policy" "$kept"
state=kept
[ "$(sha_as_shina "$kept")" = "$OLD_POLICY_SHA" ]
as_shina chmod "$(stat -f %Lp "$policy")" "$new"
as_shina mv -f "$new" "$policy"
state=moved
[ "$(sha_as_shina "$policy")" = "$NEW_POLICY_SHA" ]
state=installing
mkdir -m 0755 "$dest" "$guard"
install -m 0644 -o root -g wheel "$here/bash_guard.py" "$here/delete.py" "$here/uninstall.sh" "$guard/"
install -m 0644 -o root -g wheel "$here/managed-settings.json" "$dest/managed-settings.json"
trap - EXIT

echo "install.sh: installed. The sha256 of each file it wrote or kept:"
shasum -a 256 "$dest/managed-settings.json" "$guard/bash_guard.py" "$guard/delete.py" "$guard/uninstall.sh"
as_shina shasum -a 256 "$kept" "$policy"
echo "The guard is in force from the next Claude Code session. To remove it:"
echo "  sudo sh '$guard/uninstall.sh'"
