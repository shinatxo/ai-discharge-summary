#!/bin/sh
# Removes the delete guard (decision 51, 20 Dec 2026). Shina runs it:
#   sudo sh '/Library/Application Support/ClaudeCode/discharge-guard/uninstall.sh'
# It takes away only what install.sh put there, and puts the old policy back.
# Every check comes before any change, and a failed check stops it.
set -eu

MANAGED_SHA=5af43f5bf5ad538cf970ad8e04ee1d9ea198ff51a34caae4be53893143f213f8
OLD_POLICY_SHA=4c15108ca21ec09d749aff6843d2230537ad2283af42176d4cd2874a8007f242
NEW_POLICY_SHA=57a9e7f740454720b1e0f64c82a794dfdfe12aed4567e50c968058822167f4eb

dest="/Library/Application Support/ClaudeCode"
guard="/Library/Application Support/ClaudeCode/discharge-guard"

stop() { echo "uninstall.sh: stopped before changing anything: $1" >&2; exit 1; }
sha() { shasum -a 256 "$1" | cut -d ' ' -f 1; }

{ [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; } || stop "run it with sudo"
home=$(dscl . -read "/Users/$SUDO_USER" NFSHomeDirectory | sed 's/^NFSHomeDirectory: //')
policy="$home/.claude/discharge-policy.json"
kept="$policy.pre-guard"

# The checks.
if [ -e "$dest/managed-settings.json" ]; then
  [ "$(sha "$dest/managed-settings.json")" = "$MANAGED_SHA" ] ||
    stop "managed-settings.json has changed since install"
fi
if [ -e "$kept" ]; then
  [ "$(sha "$kept")" = "$OLD_POLICY_SHA" ] || stop "$kept is not the policy install.sh kept"
  [ "$(sha "$policy")" = "$NEW_POLICY_SHA" ] || stop "the policy has changed since install"
fi

# All checks passed: from here on, things change.
if [ -e "$kept" ]; then
  cat "$kept" > "$policy"
  rm -f "$kept"
fi
rm -f "$dest/managed-settings.json" "$guard/bash_guard.py" "$guard/delete.py" "$guard/uninstall.sh"
rmdir "$guard" 2>/dev/null || echo "uninstall.sh: left $guard in place: it holds other files"
rmdir "$dest" 2>/dev/null || echo "uninstall.sh: left $dest in place: it holds other files"
echo "uninstall.sh: removed. The policy is back to sha256 $(sha "$policy")."
echo "The next Claude Code session starts without the guard."
