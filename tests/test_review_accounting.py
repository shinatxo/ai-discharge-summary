"""Synthetic regressions for the W10 edit summary. No saved generations."""
from itertools import product

from test_review import U5B, changed, gate, post, through_steps, view  # noqa: F401
import review_render as RR


def test_dense_matches_are_ordered_equal_and_maximal_with_duplicate_and_empty_lines():
    samples = [p for n in range(5) for p in product(["", "a", "b"], repeat=n)]
    for a in samples:
        for b in samples:
            # Independent, small reference table for every pair up to four lines.
            row = [0] * (len(b) + 1)
            for line in a:
                last, row = row, [0]
                for i, other in enumerate(b):
                    row.append(last[i] + 1 if line == other else max(row[-1], last[i + 1]))
            matches = list(RR._dense_matches(a, b))
            assert len(matches) == row[-1]
            assert all(a[x] == b[y] for x, y in matches)
            assert all(i < x and j < y for (i, j), (x, y) in zip(matches, matches[1:]))


def test_a_repeated_middle_uses_no_quadratic_matcher(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("dense edit entered SequenceMatcher")
    monkeypatch.setattr(RR.difflib, "SequenceMatcher", forbidden)
    a = "a\nb\n" * 9500
    b = "b\na\n" * 9500
    summary = RR.changed_document("part_a", a, b)
    assert summary["lines_added"] == summary["lines_removed"] == 1


def test_line_dense_edit_round_trips_through_review_and_audit(gate, fake_ddb):
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, U5B, "edit", {"advice": "x\n" * 1900})
    assert status == 201
    text = v["units"]["part_a"]["text"] + "\n" * 50000 + "end\n"
    status, v = post(app, v, "part_a", "edit", {"text": text})
    assert status == 201 and view(app) == v
    assert v["units"]["part_a"]["final_text"] == text
    summary = changed(fake_ddb, "part_a", 1)
    assert summary["lines_added"] == 50001 and summary["lines_removed"] == 0


def test_a_heading_inside_a_protected_box_cannot_change_the_audit_section():
    title = RR.RN.HEADINGS["adult"]["medicines"]
    lines = [title, RR.RN.HEADINGS["adult"]["safety_net"]]
    body = "\n".join(lines) + "\n\n"
    summary = RR.changed_document("part_c", body, body + "Added line\n",
                                  required=[{"start": 0, "lines": lines}])
    assert summary["sections_changed"] == ["medicines"]
