# Option (c) of decision 51 (20 Dec 2026): G1's write block (its C1) for the
# three protected folders, added to ~/.claude/discharge-policy.json by
# install.sh. install.sh checks the policy's sha256 before and after, so line
# 28 is known: it closes the sandbox's denyRead list. Anything else stops.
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
{ print }
END {
    if (bad) exit bad
    if (NR < 28) exit 4
}
