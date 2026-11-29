# locale.sh - the self-test that the C locale took in the shell that sources this file.
# (docs/WS7-RUNBOOK.md; docs/WS7-ENTRYPOINT.md, "Slice 3, PR 2", "The C locale".)
# Sourced, never run, and only by the bash scripts in this folder. It defines two
# functions and calls nothing.
#
# WHY. In a UTF-8 locale, bash 3.2 (macOS's /bin/bash) compares a bracket RANGE by the
# locale's collation order, not by byte. Under en_GB.UTF-8 the range from space to
# tilde held 32 punctuation marks and no letter, digit or dollar sign, so
# push-image.sh refused every tracked path (found on the deploy day, 28 Nov 2026);
# and the range 0-9a-f also took A to E and accented letters. The class: any pattern,
# length or tool whose answer depends on the caller's locale.
#
# THE RULE. Every executable script in this folder begins, straight after `set -u`:
#
#     LC_ALL=C; export LC_ALL
#
# The assignment changes this shell's own matching (bash applies it at once), and the
# export gives every child the same locale: sort, tr, grep, cut, wc, python3, aws and
# docker. LC_ALL is the one variable that wins over LANG and every other LC_ name;
# setting LC_COLLATE or LANG does nothing when the caller exports LC_ALL. The script
# then sources this file and runs:
#
#     ws7_locale_selftest || { echo "STOP: ..." >&2; exit 1; }
#
# THE CALL IS CHECKED, NOT THE SOURCE LINE: in bash a failed `.` does not stop a
# script, so with this file missing the function is not found, the call fails, and
# the script stops there.
#
# guard.sh is not covered by this file: it is also sourced into the operator's own
# zsh, whose locale must not be changed, so its one pattern is written with no range.

ws7_plain() {   # is $1 made only of bytes from space to tilde?
  case "$1" in *[!\ -~]*) return 1 ;; esac
  return 0
}

ws7_locale_selftest() {   # the controls: this shell matches as these scripts need
  local two
  # Check 5's two controls, and the path the deploy day's rehearsal refused.
  if ! ws7_plain "requirements-eval.txt ~"; then return 1; fi
  if ws7_plain "runſ"; then return 1; fi
  if ! ws7_plain 'tests/test_eval_scripts.py $0123456789 AZ az'; then return 1; fi
  # A hex range takes lower-case hex and nothing else: not A, and not a letter with
  # an accent.
  case "0123456789abcdef" in *[!0-9a-f]*) return 1 ;; esac
  case "A" in [0-9a-f]) return 1 ;; esac
  case "é" in [0-9a-f]) return 1 ;; esac
  case "7" in [0-9]) ;; *) return 1 ;; esac
  case "٣" in [0-9]) return 1 ;; esac
  # A length is a count of bytes: the long s is two.
  two="ſ"
  if [ "${#two}" -ne 2 ]; then return 1; fi
  return 0
}
