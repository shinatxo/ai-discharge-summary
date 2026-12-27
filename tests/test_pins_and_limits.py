"""Every GitHub action is pinned to a full commit SHA, and HAZ-14's control 6 is in the template: a limit on the
generations running at once and a request limit on POST /generate. The files are read as text, as the other template
tests do. This shows what the repository says, not what is live."""

from __future__ import annotations

import re

from conftest import ROOT
from test_template_trace import TEMPLATE, code_only, resources

# Any spelling of the key counts as a "uses:" line: in quotes, in braces, or with a space before the colon.
USES = re.compile(r"""(?<![\w-])["']?uses["']?\s*:""")
PINNED = re.compile(r"\s*(- )?uses: [\w.-]+(/[\w.-]+)+@[0-9a-f]{40}( +#.*)?")


def test_every_action_is_pinned_to_a_full_commit_sha():
    files = sorted(p for p in (ROOT / ".github").rglob("*") if p.suffix in {".yml", ".yaml"})
    lines = [(p.name, line) for p in files
             for line in code_only(p.read_text(encoding="utf-8")).splitlines() if USES.search(line)]
    assert lines, "no uses: line found, so this test checks nothing"
    assert [found for found in lines if not PINNED.fullmatch(found[1])] == []


def test_at_most_five_generations_run_at_once():
    worker = code_only(resources(TEMPLATE.read_text(encoding="utf-8"))["GenerateFunction"])
    assert re.findall(r"^ +ReservedConcurrentExecutions:.*$", worker, re.M) == ["      ReservedConcurrentExecutions: 5"]


def test_post_generate_has_a_request_limit():
    blocks = {name: code_only(block) for name, block in resources(TEMPLATE.read_text(encoding="utf-8")).items()}
    assert '      RouteKey: "POST /generate"\n' in blocks["GenerateRoute"]
    assert "\n    DependsOn: GenerateRoute\n" in blocks["HttpApiStage"]
    assert ('\n      RouteSettings:\n        "POST /generate":\n'
            "          ThrottlingBurstLimit: 5\n          ThrottlingRateLimit: 1\n") in blocks["HttpApiStage"] + "\n"
