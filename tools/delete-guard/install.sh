#!/bin/sh
# The delete guard's installer (decisions 51, 54, 55, 57, 64, 67, 70 and 74, Dec 2026). Shina runs
# it, never a Claude session, with the one line in the PR body, which checks this
# file's sha256 first. It changes two things:
#   1. /Library/Application Support/ClaudeCode/ (root-owned): managed-settings.json,
#      which holds the hook and nothing else, and the folder discharge-guard/;
#   2. ~/.claude/discharge-policy.json (policy-c.awk): option (c), the denyWrite
#      block for the three protected folders, and decision 53's Edit() denies
#      for the guard's interpreter. The old policy is kept beside it as
#      discharge-policy.json.pre-guard.
# It makes its checks before it changes anything, and a failed check changes nothing:
#  - no other install.sh is running (a lock on the folder that will hold the install
#    folder; it leaves no file, and ends with this script, even if that is killed);
#  - the policy and its folder must be real (not links) and Shina's, and the
#    paths it will write must not exist, not even as a link;
#  - every file it takes from this folder is checked against its pinned sha256;
#  - option (c) is written to a temp file beside the policy and checked.
# Every read or write of the policy's content runs as Shina (sudo -u), never as
# root. The checked temp file takes the policy's mode and is renamed into place.
# Then it compares the four files it installed, the kept copy and the policy with
# their pins, and only then lets go of recovery. If a step fails before that, or an
# interrupt ends the run, recover() puts the old policy back (sha256 checked) and
# removes what this run made (decision 67):
#  - an interrupt can come between a step and any record of it, so recover() looks at
#    the policy itself. One that something else had put there before this script's
#    last look is left as it is;
#  - the kept copy goes only when the policy has the same sha256 as it. Otherwise it
#    may be the last copy of the old policy: it stays, and recover() says where;
#  - the hook goes first, and its scripts only once it is gone (decision 70).
# It trusts that no other program writes the policy, or makes anything at the names it
# uses beside it, while it runs (decisions 70 and 74), so every Claude Code session is
# closed first. README.md says what can happen if one does, and what Ctrl-C can leave.
# uninstall.sh, installed with the guard, takes away only what this put there.
set -eu

GUARD_SHA=7e9d1d75f7ed90907b92dcf08f4ff58e26db06efbc9ff30d44408109cc1aaa42
DELETE_SHA=70a3a9aed23807e1a7b31f2a4afc64c0fa7821f141da45f2cec360a0a21f2ce4
UNINSTALL_SHA=afe272082d191b28a544b98b7079ce42586b055e36e74e86008ab6ff2705c478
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
file_id() { stat -f %d:%i "$1" 2>/dev/null; }     # a rename keeps it

{ [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; } || stop "run it as: sudo sh install.sh"
uid=$(id -u "$SUDO_USER")
home=$(dscl . -read "/Users/$SUDO_USER" NFSHomeDirectory | sed 's/^NFSHomeDirectory: //')
folder="$home/.claude"
policy="$folder/discharge-policy.json"
kept="$policy.pre-guard"
new="$policy.guard-new"
python="$home/.venvs/discharge-313/bin/python"

# The checks. The lock is on a file descriptor only: "lockf file command" would remove
# the file it locks, which here is a folder that holds other programs' files.
exec 9<"${dest%/*}"
lockf -s -t 0 9 || stop "another install.sh is running (or ${dest%/*} could not be locked)"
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

# All checks passed: from here on, things change. The kept copy and each folder are
# recorded once made, and recover() removes only what is recorded: a file or a folder
# that appeared here after the checks is not this run's. In a folder this run made, it
# removes the names this script installs, whether or not the copying finished. An
# interrupt between making one and recording it leaves it there, as does a kept copy that
# stops part-way, and recover() names it.
kept_made= dest_made= guard_made= ours=none
recover() {
  trap - EXIT
  set +e
  echo "install.sh: a step failed, or the run was interrupted, after the changes began; putting things back" >&2
  # This run's rename happened if the policy holds the new one, or is the very file this run
  # renamed, changed since or not. Only a kept copy that holds the old policy goes back.
  held=$(sha_as_shina "$kept")
  renamed=
  if [ -n "$kept_made" ] &&
     { [ "$(sha_as_shina "$policy")" = "$NEW_POLICY_SHA" ] || [ "$(file_id "$policy")" = "$ours" ]; }; then
    renamed=yes
    if [ "$held" = "$OLD_POLICY_SHA" ]; then
      as_shina cp -p "$kept" "$new" && as_shina mv -f "$new" "$policy"
    fi
  fi
  if [ -e "$new" ]; then as_shina rm -f "$new"; fi
  now=$(sha_as_shina "$policy")
  if [ -n "$kept_made" ] && [ -n "$now" ] && [ "$now" = "$held" ]; then as_shina rm -f "$kept"; fi
  if [ "$now" = "$OLD_POLICY_SHA" ]; then
    echo "install.sh: the old policy is put back (sha256 $OLD_POLICY_SHA, checked)" >&2
  elif [ -n "$renamed" ] || [ -z "$now" ]; then
    echo "install.sh: the old policy is NOT known to be back (the policy's sha256: ${now:-not read})" >&2
  else
    echo "install.sh: something else changed the policy after its check; this run has not changed it since" >&2
  fi
  if absent "$kept"; then :
  elif [ "$held" = "$OLD_POLICY_SHA" ]; then
    echo "install.sh: the kept copy of the old policy is at $kept (sha256 $held, checked)" >&2
  else
    echo "install.sh: $kept is still there, and is not known to be the old policy (sha256 ${held:-not read})" >&2
  fi
  # The hook goes first, and its scripts only once it is gone: a hook with no script refuses
  # every Bash and Monitor call in every Claude Code session on the Mac.
  hook="$dest/managed-settings.json"
  if [ -n "$dest_made" ]; then rm -f "$hook"; fi
  if [ -n "$guard_made" ]; then
    if absent "$hook"; then
      rm -f "$guard/bash_guard.py" "$guard/delete.py" "$guard/uninstall.sh"
      rmdir "$guard" 2>/dev/null
    else
      echo "install.sh: the hook, $hook, could not be removed, so its scripts stay; see the README's last resort" >&2
    fi
  fi
  if [ -n "$dest_made" ]; then rmdir "$dest" 2>/dev/null; fi
  if [ -e "$dest" ]; then
    echo "install.sh: $dest is still there; see what it holds before running install.sh again" >&2
  else
    echo "install.sh: nothing is left at $dest" >&2
  fi
  exit 1
}
compare() {   # one file it wrote or kept against its pin: $1 reads the sha256 of $2; $3 is the pin
  found=$("$1" "$2") || found=
  [ "$found" = "$3" ] || { echo "install.sh: $2 is not what was reviewed (sha256 ${found:-not read})" >&2; exit 1; }
  echo "$found  $2"
}
trap recover EXIT
ours=$(file_id "$new")               # noted before the rename: no interrupt can leave this behind
# The kept copy is a file of its own, so that writing into the policy never reaches it. set -C makes
# the copy fail if a file or a folder has the name, or a link to one or to nothing. It does not refuse a
# pipe or a device: the trust above covers those. The policy is not touched until the copy's sha256 matches.
as_shina sh -c 'umask 077 && set -C && cat "$1" > "$2"' sh "$policy" "$kept"
kept_made=yes
[ "$(sha_as_shina "$kept")" = "$OLD_POLICY_SHA" ]
as_shina chmod "$(stat -f %Lp "$policy")" "$kept" "$new"
[ "$(sha_as_shina "$policy")" = "$OLD_POLICY_SHA" ]      # a last look: the rename overwrites what is there
as_shina mv -f "$new" "$policy"
mkdir -m 0755 "$dest"
dest_made=yes
mkdir -m 0755 "$guard"
guard_made=yes
install -m 0644 -o root -g wheel "$here/bash_guard.py" "$here/delete.py" "$here/uninstall.sh" "$guard/"
install -m 0644 -o root -g wheel "$here/managed-settings.json" "$dest/managed-settings.json"
echo "install.sh: the sha256 of each file it wrote or kept, each compared with its pin:"
compare sha "$dest/managed-settings.json" "$MANAGED_SHA"
compare sha "$guard/bash_guard.py" "$GUARD_SHA"
compare sha "$guard/delete.py" "$DELETE_SHA"
compare sha "$guard/uninstall.sh" "$UNINSTALL_SHA"
compare sha_as_shina "$kept" "$OLD_POLICY_SHA"
compare sha_as_shina "$policy" "$NEW_POLICY_SHA"
trap - EXIT

echo "install.sh: installed. The guard is in force from the next Claude Code session. To remove it:"
echo "  sudo sh '$guard/uninstall.sh'"
