# The policy change of decisions 51 and 53 (20 Dec 2026), applied to
# ~/.claude/discharge-policy.json by install.sh. install.sh checks the policy's
# sha256 before and after, so lines 28 and 41 are known. Anything else stops.
#  - Line 28 closes the sandbox's denyRead list. After it: option (c), G1's
#    write block (its C1), denyWrite for the three protected folders.
#  - Line 41 is the last Edit() deny for the protected folders. After it:
#    decision 53's Edit() denies for the guard's interpreter, the venv (G1's C7)
#    and the Homebrew Python 3.13 its link resolves into (the opt link and the
#    Cellar folder). "~/" is the home folder; "//" is an absolute path.
NR == 28 {
    if ($0 != "      ]") { bad = 3; exit 3 }
    print "      ],"
    print "      \"denyWrite\": ["
    print "        \"~/Projects/ai-discharge-summary/evals/runs\","
    print "        \"~/Projects/ai-discharge-summary/evals/calibration\","
    print "        \"~/Projects/ai-discharge-summary/docs/_local\""
    print "      ]"
    next
}
NR == 41 {
    if ($0 != "      \"Edit(~/Projects/ai-discharge-summary/docs/_local/**)\",") { bad = 3; exit 3 }
    print
    print "      \"Edit(~/.venvs/discharge-313/**)\","
    print "      \"Edit(//opt/homebrew/opt/python@3.13/**)\","
    print "      \"Edit(//opt/homebrew/Cellar/python@3.13/**)\","
    next
}
{ print }
END {
    if (bad) exit bad
    if (NR < 41) exit 4
}
