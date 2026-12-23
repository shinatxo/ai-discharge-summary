#!/bin/sh
# Removes the delete guard (decisions 51, 54, 55, 57, 64 and 70, Dec 2026). Shina runs it:
#   sudo sh '/Library/Application Support/ClaudeCode/discharge-guard/uninstall.sh'
# It takes away only what install.sh put there, and puts the old policy back.
# Every check comes before any change, and a failed check changes nothing:
#  - it needs the kept copy, and the policy, the kept copy and their folder must
#    be real (not links) and Shina's;
#  - every file it removes is checked against its pinned sha256 (this file is
#    the one running, pinned by install.sh).
# The policy is put back as Shina (sudo -u), through a temp file beside it and a
# rename, and success is reported only after the restored policy's sha256
# matches. Without the kept copy, the README gives the last resort. This script trusts
# that no other program writes the policy while it runs (decision 70), so every Claude
# Code session is closed first; README.md says what can be overwritten if one does.
# The hook goes before the scripts it runs, and they go only once it is gone.
# A folder that holds other files is reported as left. Any other failure to remove
# one is an error, with a non-zero exit. By then this script has removed itself, so
# the error says what holds and gives the command that removes the folder.
set -eu

MANAGED_SHA=5af43f5bf5ad538cf970ad8e04ee1d9ea198ff51a34caae4be53893143f213f8
GUARD_SHA=7e9d1d75f7ed90907b92dcf08f4ff58e26db06efbc9ff30d44408109cc1aaa42
DELETE_SHA=70a3a9aed23807e1a7b31f2a4afc64c0fa7821f141da45f2cec360a0a21f2ce4
OLD_POLICY_SHA=4c15108ca21ec09d749aff6843d2230537ad2283af42176d4cd2874a8007f242
NEW_POLICY_SHA=11ed1f4cbcfd4316a42117125bf792a558d4d42ce66f9798b13205ea5cccc74c

dest="/Library/Application Support/ClaudeCode"
guard="/Library/Application Support/ClaudeCode/discharge-guard"

stop() { echo "uninstall.sh: stopped before changing anything: $1" >&2; exit 1; }
fail() { echo "uninstall.sh: stopped: $1" >&2; exit 1; }
as_shina() { sudo -u "$SUDO_USER" "$@"; }
sha() { shasum -a 256 "$1" | cut -d ' ' -f 1; }
sha_as_shina() { as_shina shasum -a 256 "$1" | cut -d ' ' -f 1; }
real_file() { [ -f "$1" ] && [ ! -L "$1" ]; }
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }

{ [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; } || stop "run it with sudo"
uid=$(id -u "$SUDO_USER")
home=$(dscl . -read "/Users/$SUDO_USER" NFSHomeDirectory | sed 's/^NFSHomeDirectory: //')
folder="$home/.claude"
policy="$folder/discharge-policy.json"
kept="$policy.pre-guard"
new="$policy.guard-new"

# The checks.
{ [ -d "$folder" ] && [ ! -L "$folder" ]; } || stop "$folder is not a real folder"
real_file "$kept" || stop "no kept copy at $kept (or it is a link): see the README's last resort"
real_file "$policy" || stop "$policy is not a real file"
absent "$new" || stop "$new already exists"
for path in "$folder" "$policy" "$kept"; do
  [ "$(stat -f %u "$path")" = "$uid" ] || stop "$path is not owned by $SUDO_USER"
done
[ "$(sha_as_shina "$kept")" = "$OLD_POLICY_SHA" ] || stop "$kept is not the policy install.sh kept"
[ "$(sha_as_shina "$policy")" = "$NEW_POLICY_SHA" ] || stop "the policy has changed since install"
for pair in "$dest/managed-settings.json $MANAGED_SHA" "$guard/bash_guard.py $GUARD_SHA" \
            "$guard/delete.py $DELETE_SHA"; do
  file=${pair% *}
  real_file "$file" || stop "$file is missing, or is a link"
  [ "$(sha "$file")" = "${pair##* }" ] || stop "$file has changed since install"
done

# All checks passed: from here on, things change. The policy goes back first.
as_shina cp -p "$kept" "$new" ||
  fail "the kept policy could not be copied beside the policy; nothing changed"
[ "$(sha_as_shina "$new")" = "$OLD_POLICY_SHA" ] ||
  { as_shina rm -f "$new"; fail "the copy of the kept policy came out different; nothing changed"; }
as_shina mv -f "$new" "$policy" ||
  fail "the policy could not be put back; the guard is still installed, and the old policy is at $kept"
[ "$(sha_as_shina "$policy")" = "$OLD_POLICY_SHA" ] ||
  fail "the policy is not back to sha256 $OLD_POLICY_SHA; the guard is still installed, and the old policy is at $kept"
as_shina rm -f "$kept"
# The hook goes first, and its scripts only once it is gone: a hook with no script refuses
# every Bash and Monitor call in every Claude Code session on the Mac.
hook="$dest/managed-settings.json"
{ rm -f "$hook" && absent "$hook"; } ||
  fail "the policy is back to sha256 $OLD_POLICY_SHA (checked), but the hook, $hook, could not be removed. Its scripts stay, and the guard is still in force; see the README's last resort"
rm -f "$guard/bash_guard.py" "$guard/delete.py" "$guard/uninstall.sh"
stuck=
for path in "$guard" "$dest"; do
  if rmdir "$path" 2>/dev/null; then continue; fi
  holds=$(ls -A "$path" 2>/dev/null) || holds=
  # A guard folder that would not go is all that $dest may hold: that is not another file.
  if [ "$path" = "$dest" ] && [ -n "$stuck" ] && [ "$holds" = "${guard##*/}" ]; then holds=; fi
  if [ -n "$holds" ]; then
    echo "uninstall.sh: left $path in place: it holds other files"
  else
    stuck="$stuck '$path'"
  fi
done
if [ -n "$stuck" ]; then
  echo "uninstall.sh: the guard is off, and the policy is back to sha256 $OLD_POLICY_SHA (checked)." >&2
  echo "uninstall.sh: ERROR: could not remove, or could not list, what is left of the install folder:$stuck" >&2
  echo "This script has removed itself. install.sh will not run while $dest exists. To remove what is left:" >&2
  echo "  sudo rmdir$stuck" >&2
  exit 1
fi
echo "uninstall.sh: removed. The policy is back to sha256 $OLD_POLICY_SHA (checked)."
echo "The next Claude Code session starts without the guard."
