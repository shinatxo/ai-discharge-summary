"""Which block a refused document names, and where each required block stands in the view (W10 PR B2;
ADR-013, "PR B2: the view's sentences and line ranges"). S9 and S10 are Shina's (author/CSO), 13 Dec
2026; ruling a2 is of 4 Dec; rulings 1 to 4 on the plan, and D, E and F on Codex round 1, are of 14 Dec.

WHAT IS REFUSED DOES NOT CHANGE. `missing_block` refuses exactly the final texts it refused at
8730776; what changes is the block a refusal names, the detail it carries and the sentence the screen
shows.

TWO KINDS OF REVIEW (ruling D). UNCHANGED: 5a and 5b were each decided once, by accepting the draft.
There, and only there, a refusal can say more than that a block is missing or changed:

  S9      every required block stands somewhere in the text as a block of its own, and they are not
          all in the order they were rendered in. Named: the first block outside the longest run
          still in that order, with its nearest neighbours in the run. Detail `out_of_order`.
  S10     the medicines box or the safety-net block stands to the letter and no blank line follows
          it. Detail `no_blank_line_after`. Not where the line straight under the medicines box is of
          a kind the box itself prints (ruling E): that sentence points to the medicines list.
  today's every other refusal: the block is missing or changed. No `reason` in the detail.

CHANGED: either step unit was ever changed, or decided twice. Every refusal is the one 8730776 gave:
the block its two steps named, with its place in the view's list, and nothing more. What a clinician
took out through 5a or 5b may still stand in an earlier text, and no S9 or S10 leads back to it. (Today's
sentence says to put the NAMED block back. What was taken out and stands elsewhere in that text is free
text, and goes out with it: recorded, and pinned below.)

A COPY OF A BLOCK IS FREE TEXT (the residual of 4 Dec 2026), and no rule can tell which of two copies
"is" the block. So S9 is said only where it is true whichever copy is meant.

Every fixture is invented (tests/review_fixture.py). In the small texts a block is one capital letter,
in the rendered order A, B, C ...; a letter that stands twice is a pasted copy.
"""

from __future__ import annotations

import bisect
import copy
import functools
import itertools
import json
import random
import time

import pytest

import build_review_views as V
import review_fixture as F
from test_review import U5A, U5B, gate, post, snapshot, through_steps, view  # noqa: F401  (gate is a fixture)

import review_render as RR  # noqa: E402  (review_fixture put src/generate on the path)
from pipeline import assemble as AS  # noqa: E402
from pipeline import render as RN  # noqa: E402
from pipeline import route as RT  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402
from pipeline.compose import A_HEADINGS, B_HEADINGS, BOXES  # noqa: E402

MEDS, ADVICE, HELD, PINNED = "medications", "safety_net", "held_back", "pinned_line"
MOVED, NOT_ENDED = "out_of_order", "no_blank_line_after"


# =================================================================================================
# 8730776, frozen: the decision this pull request must not change
# =================================================================================================
# A copy of 8730776's `missing_block` and of every function it calls (their docstrings left out), so
# that a change to a helper in review_render.py cannot move both sides of the comparison at once.

def frozen_blank(line):
    return line.strip(" ") == ""


def frozen_occurrences(doc_lines, block_lines, *, ends=False):
    n, total = len(block_lines), len(doc_lines)
    first = block_lines[0]
    return [i for i in range(total - n + 1)
            if doc_lines[i] == first and doc_lines[i:i + n] == block_lines
            and (not ends or i + n == total or frozen_blank(doc_lines[i + n]))]


def frozen_inside(start, size, places, other_size):
    i = bisect.bisect_left(places, start + size - other_size)
    return i < len(places) and places[i] <= start


def frozen_shares_a_line(start, size, places, other_size):
    i = bisect.bisect_left(places, start + size)
    return i > 0 and places[i - 1] + other_size > start


def frozen_missing_block(doc_lines, required):
    order = sorted((b for b in required if b["block"] != "pinned_line"), key=lambda b: b["start"])
    size = [len(b["lines"]) for b in order]
    places = [frozen_occurrences(doc_lines, b["lines"], ends=b["ends"]) for b in order]
    after, unplaced = 0, None
    for k, where in enumerate(places):
        i = bisect.bisect_left(where, after)
        if i == len(where):
            unplaced = k
            break
        after = where[i] + size[k]
    if unplaced is None:
        return None

    def own_place(k):
        return any(not any(j != k and frozen_inside(s, size[k], places[j], size[j]) for j in range(len(order)))
                   for s in places[k])

    k = next((k for k in range(len(order)) if not own_place(k)), unplaced)
    block = order[k]

    def apart(start, n):
        return not any(j != k and frozen_shares_a_line(start, n, places[j], size[j]) for j in range(len(order)))

    if (block["block"] == "safety_net" and any(b["block"] == "pinned_line" for b in required)
            and not frozen_occurrences(doc_lines, block["lines"])
            and any(apart(s, size[k] - 1) for s in frozen_occurrences(doc_lines, block["lines"][:-1]))):
        return "pinned_line"
    return block["block"]


# =================================================================================================
# The drafts: the fixtures' own generations, with both step units decided
# =================================================================================================

def _confirmed(outcome, step7=None, **inputs):
    """A render whose every medicine the clinician confirmed, as a document is decided on one."""
    stored = outcome.stored
    i, rendered7 = RR.inputs_from(stored["units"], stored["templates"], stored["generated_on"])
    content = RR.generated_5a(i["reconciliation"])
    for e in content["entries"]:
        if e["marks"]:
            e.update(marks=[], clinician="confirmed")
    i = dict(i, reconciliation=RR.recon_for_render(i["reconciliation"], content), **inputs)
    return RR.render(i, step7 or rendered7)


@functools.lru_cache(maxsize=None)
def draft(name: str) -> dict:
    """`rich`: every block there is, one "Held back" pointer in PART A and one in PART B. `pointers`: the
    same with two in each. `plain`: no conflict, no language need, nothing held back."""
    if name == "rich":
        return _confirmed(F.released(**V.RICH)[0])
    if name == "pointers":
        return _confirmed(F.released(**V.POINTERS)[0])
    assert name == "plain"
    return _confirmed(F.released()[0])


DRAFTS = ("rich", "pointers", "plain")
IN_EACH_DOCUMENT = [(name, doc) for name in ("rich", "pointers") for doc in RR.DOCS]


def lines_of(name, doc):
    return RR.generated_body(doc, draft(name)).split("\n")


def rendered_order(required):
    """The places in the view's list of the blocks other than PART C's pinned line, in the order rendered."""
    return sorted((i for i, b in enumerate(required) if b["block"] != PINNED), key=lambda i: required[i]["start"])


def at_of(required, block, nth=0):
    return [i for i, b in enumerate(required) if b["block"] == block][nth]


def entry(required, i):
    return {"block": required[i]["block"], "at": i}


def place(lines, block, nth=0):
    """Where a block's lines stand, to the letter, with or without a blank line after them."""
    return frozen_occurrences(lines, block["lines"])[nth]


def cut(lines, block):
    """The text without the block, and without the blank line under it."""
    at = place(lines, block)
    end = at + len(block["lines"])
    return lines[:at] + lines[end + (1 if end < len(lines) and frozen_blank(lines[end]) else 0):]


def paste(lines, block, at):
    return lines[:at] + block["lines"] + [""] + lines[at:]


def as_at_8730776(lines, required):
    """What 8730776 said of a text: the block its two steps named, with the block's place in the list (`at`,
    correction C2); or None. The frozen function returns a name, and two "Held back" pointers share theirs,
    so each pointer is given a name of its own for the asking: the function compares no pointer's name."""
    tagged = [dict(b, block=f"{HELD} {i}") if b["block"] == HELD else b for i, b in enumerate(required)]
    said = frozen_missing_block(lines, tagged)
    if said is None:
        return None
    return entry(required, int(said.split(" ")[1]) if said.startswith(HELD) else at_of(required, said))


def told(lines, required):
    """What is said of a text in a review where neither step unit was ever changed (ruling D), or None."""
    return RR.missing_block(lines, required, unchanged=True)


def refused(lines, required):
    """The same, of a text that is refused. And every text that comes here is refused in a CHANGED review too,
    in 8730776's words: the block it named, with its place, and no more."""
    said = told(lines, required)
    assert said is not None and as_at_8730776(lines, required) is not None
    assert RR.missing_block(lines, required, unchanged=False) == as_at_8730776(lines, required)
    return said


# =================================================================================================
# The no-change test: the same texts are refused, with the same code
# =================================================================================================

def _edited(rng, name, doc):
    """A draft with one to four edits: lines moved, deleted, duplicated or typed, blank lines removed or
    added, whole blocks moved, pasted a second time or parted from their blank line."""
    required, lines = draft(name)["required"][doc], lines_of(name, doc)
    blocks = [b for b in required if b["block"] != PINNED]
    for _ in range(rng.randint(1, 4)):
        what = rng.choice(("line_moved", "line_deleted", "line_twice", "blank_removed", "blank_added", "typed",
                           "block_moved", "block_moved", "block_twice", "block_unended", "typed_under"))
        i, j = rng.randrange(len(lines)), rng.randrange(len(lines) + 1)
        if what == "line_moved":
            line = lines.pop(i)
            lines.insert(min(j, len(lines)), line)
        elif what == "line_deleted" and len(lines) > 2:
            del lines[i]
        elif what == "line_twice":
            lines.insert(j, lines[i])
        elif what == "blank_removed":
            blanks = [k for k, line in enumerate(lines[:-1]) if frozen_blank(line)]
            if blanks:
                del lines[rng.choice(blanks)]
        elif what == "blank_added":
            lines.insert(j, rng.choice(("", "", "   ", "\t")))
        elif what == "typed":
            lines.insert(j, rng.choice(("Reviewed on the ward round.", "- Ibuprofen 400mg PRN — NEW", "MEDICATIONS:")))
        else:
            block = rng.choice(blocks)
            stands = frozen_occurrences(lines, block["lines"])
            if not stands:
                continue
            end = stands[0] + len(block["lines"])
            gaps = [k for k in range(len(lines) + 1) if k == 0 or frozen_blank(lines[k - 1])]
            if what == "block_twice":
                lines = paste(lines, block, rng.choice(gaps))
            elif what == "block_moved":
                lines = cut(lines, block)
                gaps = [k for k in range(len(lines) + 1) if k == 0 or frozen_blank(lines[k - 1])]
                lines = paste(lines, block, rng.choice(gaps))
            elif what == "block_unended" and end < len(lines) and frozen_blank(lines[end]):
                del lines[end]
            elif what == "typed_under":
                lines.insert(end, "Typed straight under it.")
    return required, lines


REVIEWS = pytest.mark.parametrize("unchanged", [False, True], ids=["in_a_changed_review", "in_an_unchanged_one"])


@REVIEWS
def test_the_same_final_texts_are_refused_as_at_8730776(unchanged):
    """What is said of a text changes; never whether it is refused, in either kind of review (K6)."""
    rng, refusals, taken = random.Random(14122026), 0, 0
    for _ in range(6000):
        name, doc = rng.choice(DRAFTS), rng.choice(RR.DOCS)
        required, lines = _edited(rng, name, doc)
        was, now = frozen_missing_block(lines, required), RR.missing_block(lines, required, unchanged=unchanged)
        assert (now is None) is (was is None), (name, doc, lines, was, now)
        refusals, taken = refusals + (was is not None), taken + (was is None)
    assert refusals > 1500 and taken > 1500, (refusals, taken)


@REVIEWS
def test_final_document_gives_the_same_text_or_the_same_code_as_at_8730776(monkeypatch, unchanged):
    """The same at the function the handler calls, for every rule of a final text: the text that would be
    released, or the code of the refusal, with 8730776's decision in its place and with today's."""
    rng, codes = random.Random(20261214), {}
    now_fn = RR.missing_block

    def outcome(decide, doc, name, text):
        monkeypatch.setattr(RR, "missing_block", decide)
        try:
            return "taken", RR.final_document(doc, draft(name), text, unchanged=unchanged)
        except RR.ReviewError as exc:
            return exc.code, None
    for _ in range(4000):
        name, doc = rng.choice(DRAFTS), rng.choice(RR.DOCS)
        _required, lines = _edited(rng, name, doc)
        if rng.random() < 0.1:
            lines.insert(rng.randrange(len(lines)), rng.choice(("A note [for you].", "Take {{MEDICATIONS}}", "\x07")))
        text = "\n".join(lines)
        was = outcome(lambda found, required, **_: frozen_missing_block(found, required) and {}, doc, name, text)
        now = outcome(now_fn, doc, name, text)
        assert now == was, (name, doc, text)
        codes[now[0]] = codes.get(now[0], 0) + 1
    assert set(codes) == {"taken", "required_block_missing", "clinician_note_in_part_c", "edit_invalid"}, codes
    assert min(codes.values()) >= 20 and codes["taken"] > 800 and codes["required_block_missing"] > 800, codes


# =================================================================================================
# Ruling D, at the function: a changed review is told what 8730776 told it
# =================================================================================================

def test_ruling_d_in_a_changed_review_every_refusal_is_8730776s_block_with_its_place_and_no_more():
    """The same block by the same two steps, its place in the view's list, no reason and no neighbour: over
    generated edits of whole drafts, two pointers in one document among them, and over small texts whose
    blocks hold each other."""
    rng, named, more = random.Random(1512), {}, 0
    for n in range(12000):
        required, lines = _edited(rng, rng.choice(DRAFTS), rng.choice(RR.DOCS)) if n % 2 else _small_case(rng)
        was, now = as_at_8730776(lines, required), RR.missing_block(lines, required, unchanged=False)
        assert now == was, (required, lines, was, now)
        if was is not None:
            assert set(was) == {"block", "at"}
            named[was["block"]] = named.get(was["block"], 0) + 1
            more += "reason" in told(lines, required)
    assert set(named) == set(RR.BLOCK_NAMES) and min(named.values()) >= 5, named
    assert more > 2000, more                                   # (as many would have been told S9 or S10)


def _moved_and_unended(name, doc):
    """Two texts of a draft: one told S9 in an unchanged review, and one told S10."""
    required, lines = draft(name)["required"][doc], lines_of(name, doc)
    last = required[rendered_order(required)[-1]]
    texts = (paste(cut(lines, last), last, 0), _under(lines, required[at_of(required, MEDS)], UNDER["a_line_typed_under_it"]))
    assert [told(text, required)["reason"] for text in texts] == [MOVED, NOT_ENDED]
    return required, texts


@pytest.mark.parametrize("caller", ["missing_block", "final_document", "the_stored_final_load"])
def test_k3_a_caller_that_does_not_say_which_kind_of_review_gets_todays_sentence(caller):
    """The condition is off unless it is passed. A direct call and the check of a stored final text pass
    nothing. (The load closes the review and gives no detail: the sentence there is the review's.)"""
    for name, doc in IN_EACH_DOCUMENT:
        required, texts = _moved_and_unended(name, doc)
        for lines in texts:
            if caller == "missing_block":
                said = RR.missing_block(lines, required)
            else:
                text = "\n".join(lines).rstrip() + "\n"
                with pytest.raises(RR.ReviewError) as refusal:
                    if caller == "final_document":
                        RR.final_document(doc, draft(name), text)
                    else:
                        RR.stored_final(doc, draft(name), "edited", text)
                assert refusal.value.code == "required_block_missing"
                said = refusal.value.detail
            assert said == as_at_8730776(lines, required), (name, doc)


# =================================================================================================
# S9: a block out of the order it was rendered in
# =================================================================================================

def _moves():
    """Every block of PART A, B and C to every other place: above each block it can stand above, and at
    the end of the text. (draft, document, the block's rank in the rendered order, the rank it is put above)."""
    moves = []
    for name, doc in IN_EACH_DOCUMENT:
        n = len(rendered_order(draft(name)["required"][doc]))
        moves += [pytest.param(name, doc, k, t, id=f"{name}-{doc}-block_{k + 1}_of_{n}-" + (
            "to_the_end" if t == n else f"above_block_{t + 1}")) for k in range(n) for t in range(n + 1) if t not in (k, k + 1)]
    return moves


@pytest.mark.parametrize("name,doc,k,t", _moves())
def test_s9_every_block_moved_up_or_down_past_one_or_several_first_and_last(name, doc, k, t):
    """The expected answer is worked out here from where the block was and where it went, not by the
    code under test. Moved past two or more blocks, the moved block is the one outside the longest run.
    Moved past one, two runs are equally long: the one that keeps the draft's earlier blocks wins, so
    the lower of the two in the draft is named (as at 8730776)."""
    required = draft(name)["required"][doc]
    order = rendered_order(required)
    lines, block = lines_of(name, doc), required[order[k]]
    rest = cut(lines, block)
    moved = paste(rest, block, len(rest) if t == len(order) else place(rest, required[order[t]]))
    passed = k - t if t < k else t - k - 1                    # how many blocks it went past
    assert passed >= 1
    named = k + 1 if passed == 1 and t > k else k             # past one, downwards: the one it went past is the lower one
    want = dict(entry(required, order[named]), reason=MOVED)
    if named > 0:
        want["before"] = entry(required, order[named - 1])
    if named < len(order) - 1:
        want["after"] = entry(required, order[named + 1])
    assert refused(moved, required) == want


def test_the_two_held_back_pointers_of_a_document_are_told_apart():
    """Two pointers of one document share the block's fixed word. At 8730776 a refusal of either was the same
    detail, and the screen named the first one it found in the text. The detail gives a block's place in the
    view's list too, so the second pointer is the second pointer."""
    for doc in ("part_a", "part_b"):
        required = draft("pointers")["required"][doc]
        first, second = at_of(required, HELD, 0), at_of(required, HELD, 1)
        assert required[first]["lines"][0] != required[second]["lines"][0]
        order = rendered_order(required)
        lines = cut(lines_of("pointers", doc), required[second])
        said = refused(paste(lines, required[second], 0), required)          # the second pointer, to the top
        assert (said["block"], said["at"], said["reason"]) == (HELD, second, MOVED)
        assert said["before"] == entry(required, order[order.index(second) - 1])
        # ... and changed in place: today's sentence, of the second pointer and not the first
        changed = lines_of("pointers", doc)
        changed[place(changed, required[second]) + 1] += " Unless told otherwise."
        assert refused(changed, required) == entry(required, second)


SMALL = ("identifiers_line", "language_line", "contradictions", "resuscitation_status", "re_line", "sign_off")


def small(n):
    """n blocks of one line each, A, B, C ... in the rendered order; none of them need end."""
    return [{"block": SMALL[k], "lines": ["ABCDEF"[k]], "ends": False, "start": k} for k in range(n)]


def said_of(text, n):
    """The refusal of a small text, as letters: (the block, the one before it, the one after it, the reason)."""
    said = refused(list(text), small(n))
    letter = {i: "ABCDEF"[i] for i in range(n)}
    for e in (said, said.get("before"), said.get("after")):
        assert e is None or e["block"] == SMALL[e["at"]]
    return (letter[said["at"]], "before" in said and letter[said["before"]["at"]] or None,
            "after" in said and letter[said["after"]["at"]] or None, said.get("reason"))


S9_SMALL = {     # name: (the final text, how many blocks, the block named, the neighbour before, the neighbour after)
    "moved_down_past_two": ("BCAD", 4, "A", None, "B"),
    "moved_up_past_two": ("DABC", 4, "D", "C", None),
    "in_the_middle": ("ACDBE", 5, "B", "A", "C"),
    # TIES: two runs are equally long. The run that keeps the draft's earlier blocks wins.
    "a_tie_two_neighbours_swapped_the_lower_one_is_named": ("BAC", 3, "B", "A", "C"),
    "a_tie_of_the_last_two": ("ACB", 3, "C", "B", None),
    "a_tie_two_pairs_swapped": ("CDAB", 4, "C", "B", None),
    "a_tie_every_block_in_the_reverse_order": ("DCBA", 4, "B", "A", None),
    # The last form says nothing of the blocks after it that are out of order too (D, here).
    "the_last_form_for_a_block_that_is_not_the_last_of_the_draft": ("ADCB", 4, "C", "B", None),
    # The blocks after {block} are the MOST that still stand in order, not the first that fit: D and E, not C.
    "the_neighbour_after_is_in_the_longest_run_not_the_first_block_that_fits": ("BADEC", 5, "B", "A", "D"),
    "several_outside_the_run_the_first_is_named": ("CBADEF", 6, "B", "A", "D"),
    # A pasted copy that changes nothing: the sentence is true whichever copy is meant.
    "a_copy_of_the_moved_block": ("BCDAA", 4, "A", None, "B"),
    "a_copy_of_the_neighbour_right_under_it": ("BBCAD", 4, "A", None, "B"),
    # RULING 3: the nearest neighbour stands twice and the sentence would be untrue; the next one is named.
    "one_step_on_the_side_after": ("BCADB", 4, "A", None, "C"),             # A stands above the second B
    "one_step_on_the_side_before": ("BCAB", 3, "C", "A", None),             # C stands below the first B
    "one_step_on_both_sides": ("BCABDECD", 5, "C", "A", "E"),
    # ... and where that run's sentence is untrue even so, the next equally long run is taken.
    "another_run_as_long": ("BACB", 3, "B", "A", "C"),
    # Codex round 1 on PR #26, finding 9: another run as long that leaves the SAME block out. Of B, C, E nothing
    # true can be said of A; of B, D, E it can: no A stands above a D.
    "codex_another_run_as_long_that_leaves_the_same_block_out": ("BDCEACB", 5, "A", None, "D"),
}


@pytest.mark.parametrize("name", sorted(S9_SMALL))
def test_s9_on_small_texts_the_block_and_its_neighbours_worked_out_by_hand(name):
    text, n, block, before, after = S9_SMALL[name]
    assert said_of(text, n) == (block, before, after, MOVED)
    # S9 is literally true of it: no copy of the block stands below a copy of the one before and above a copy of the one after
    for q in (i for i, c in enumerate(text) if c == block):
        below = before is None or before in text[:q]
        above = after is None or after in text[q + 1:]
        assert not (below and above), (name, q)


def test_the_residual_two_pasted_copies_can_leave_todays_sentence():
    """RECORDED, with the residual of 4 Dec 2026 (a second copy is free text). With two copies pasted at
    once there may be no block and neighbours of which S9 is true: here every block of the draft stands
    below a copy of the one before it. Today's sentence stays, of the block 8730776 named. (How often:
    `COUNTED`, below.)"""
    assert said_of("BCADBC", 4) == ("D", None, None, None)
    assert SMALL[3] == frozen_missing_block(list("BCADBC"), small(4))


@pytest.mark.parametrize("text,named,would_be_true", [
    ("BCDACB", "C", ("A", None, "D")),                        # after A: the step goes from B to C, and no further
    ("CBDABC", "D", ("D", "A", None)),                        # before D: from C to B, and no further
], ids=["on_the_side_after", "on_the_side_before"])
def test_c5_at_most_one_step_on_each_side(text, named, would_be_true):
    """Two pasted copies again (how often: `COUNTED`, below). A second step on one side would reach a neighbour
    of which S9 is true; ruling 3 allows one, so today's sentence stays, of the block 8730776 named."""
    assert said_of(text, 4) == (named, None, None, None)
    block, before, after = would_be_true
    assert not any((before is None or before in text[:q]) and (after is None or after in text[q + 1:]) for q, c in enumerate(text) if c == block)


class Read:
    """A small text read BY TRYING EVERYTHING (correction C3). Nothing here calls the code under test.

    `ended`: the places where a block stands to the letter, ending as it must. `letters`: to the letter,
    with or without its blank line. `own`: the ended places that are not inside an ended place of another
    block. `seen`: the same of `letters`. `loose`: for the two boxes, the places with no blank line after
    them, outside every other block's letters (a quotation of a box is the text of the block that holds it)."""

    def __init__(self, text, required):
        self.order = rendered_order(required)
        blocks = [required[i] for i in self.order]
        self.size = [len(b["lines"]) for b in blocks]
        n = range(len(blocks))

        def stands(b, s, ended):
            end = s + len(b["lines"])
            return end <= len(text) and text[s:end] == b["lines"] and (
                not ended or not b["ends"] or end == len(text) or text[end].strip(" ") == "")

        def outside(k, s, places):
            return not any(j != k and any(p <= s and s + self.size[k] <= p + self.size[j] for p in places[j]) for j in n)
        self.ended = [[s for s in range(len(text)) if stands(b, s, True)] for b in blocks]
        self.letters = [[s for s in range(len(text)) if stands(b, s, False)] for b in blocks]
        self.own = [[s for s in self.ended[k] if outside(k, s, self.ended)] for k in n]
        self.seen = [[s for s in self.letters[k] if outside(k, s, self.ended)] for k in n]
        self.loose = [[s for s in self.letters[k] if s not in self.ended[k] and outside(k, s, self.letters)] for k in n]

    def longest(self, places):
        """Every longest run: the sets of blocks that can stand in the rendered order, each at one of its
        places, each starting at or after the line where the one before it ends. The run that keeps the
        draft's earlier blocks comes first: (0, 1, 3) before (0, 2, 3)."""
        for m in range(len(places), 0, -1):
            runs = [blocks for blocks in itertools.combinations(range(len(places)), m)
                    if any(all(a + self.size[k] <= b for k, a, b in zip(blocks, at, at[1:]))
                           for at in itertools.product(*(places[k] for k in blocks)))]
            if runs:
                return sorted(runs)

    def box_to_name(self):
        """The crossing case: the first box whose missing blank line keeps the run from being longer."""
        loose = [k for k, at in enumerate(self.loose) if at]
        for use in [[k] for k in loose] + [loose]:
            places = [self.own[k] + (self.loose[k] if k in use else []) for k in range(len(self.own))]
            if use and len(self.longest(places)[0]) > len(self.longest(self.own)[0]):
                return use[0]
        return None

    def s9(self, *, runs=None, steps=((0, 0), (1, 0), (0, 1), (1, 1))):
        """S9 AS RULED: the first block outside the longest run, with its nearest neighbours in it. Where a
        copy of the block stands between (or shares a line with) copies of them, ruling 3's one step on each
        side; where that run's sentence is untrue even so, the next run as long. EVERY one, whether or not
        it leaves the same block out (Codex round 1 on PR #26, finding 9). None: S9 is true of none, and
        today's sentence stays. `runs`, `steps`: with only so many of the runs, and only these steps (what
        the naming would be without the rest of the ruling: `COUNTED`)."""
        for run in self.longest(self.own)[:runs]:
            k = next(k for k in range(len(self.own)) if k not in run)
            befores, afters = [j for j in reversed(run) if j < k], [j for j in run if j > k]
            for back, on in steps:
                if back >= max(1, len(befores)) or on >= max(1, len(afters)):
                    continue
                x, y = befores[back] if befores else None, afters[on] if afters else None
                if not any((x is None or any(p <= q for p in self.seen[x])) and (y is None or any(q <= r for r in self.seen[y]))
                           for q in self.seen[k]):
                    return k, x, y
        return None


def _small_case(rng):
    """Blocks of one to three lines. `plain`: each has lines of its own, as real blocks do; moves, pasted
    copies, a blank line lost. Otherwise the lines are drawn from three letters, so that blocks hold each
    other, end as each other begin and stand in places nobody put them."""
    names = [n for n in (*SMALL[:3], MEDS, ADVICE, "sign_off") if rng.random() < 0.7][:5] or [MEDS, ADVICE]
    plain = rng.random() < 0.6
    required, at = [], 0
    for k, name in enumerate(names):
        lines = [f"{'ABCDE'[k]}{i}" for i in range(rng.randint(1, 3))] if plain else (
            [rng.choice("abc")] + [rng.choice(["a", "b", "c", ""]) for _ in range(rng.randint(0, 1))] + [rng.choice("abc")] * rng.randint(0, 1))
        while lines[-1] == "":
            lines.append(rng.choice("abc"))
        required.append({"block": name, "lines": lines, "ends": name in (MEDS, ADVICE), "start": at})
        at += len(lines) + 1
    sequence = list(range(len(names)))
    for _ in range(rng.randint(0, 2)):
        sequence.insert(rng.randrange(len(sequence)), sequence.pop(rng.randrange(len(sequence))))
    for _ in range(rng.choice((0, 0, 1, 1, 2))):
        sequence.insert(rng.randint(0, len(sequence)), rng.randrange(len(names)))
    text = []
    for k in sequence:
        text += ["x"] if rng.random() < 0.15 else []
        text += required[k]["lines"] + ([""] if rng.random() < 0.9 else [])
    return required, text


def test_s9_is_the_ruling_the_longest_run_its_tie_rule_and_ruling_3_by_trying_everything():
    """Correction C3: not only that the sentence is true, but that the computation IS the ruling, for
    every small text in which each block has a place of its own."""
    rng, met = random.Random(90), {"S9": 0, "S9 after a step or on another run": 0, "today's": 0, "a box": 0}
    for _ in range(6000):
        required, text = _small_case(rng)
        said = told(text, required)
        assert (said is None) is (frozen_missing_block(text, required) is None), (required, text, said)      # refused as at 8730776
        read = Read(text, required)
        if said is None or not all(read.own):
            continue
        box = read.box_to_name()
        if box is not None:                                   # S10's crossing case
            assert said == dict(entry(required, read.order[box]), reason=NOT_ENDED), (required, text, said)
            met["a box"] += 1
            continue
        want = read.s9()
        if want is None:
            assert said == as_at_8730776(text, required), (required, text, said)
            met["today's"] += 1
            continue
        k, x, y = want
        expected = dict(entry(required, read.order[k]), reason=MOVED)
        expected.update({"before": entry(required, read.order[x])} if x is not None else {})
        expected.update({"after": entry(required, read.order[y])} if y is not None else {})
        assert said == expected, (required, text, said, expected)
        met["S9"] += 1
        run = read.longest(read.own)[0]
        nearest = (k in run or (x, y) != (max((j for j in run if j < k), default=None), min((j for j in run if j > k), default=None)))
        met["S9 after a step or on another run"] += nearest
    assert met["S9"] > 1500 and min(met.values()) > 10, met


def _literally_true(lines, required, said):
    """S9's two claims, read from the text itself. (1) In the draft the block was between the two it is
    said to have been between. (2) It is not there now, whichever copy of each is taken for the block:
    no place of it stands below a place of the one before and above a place of the one after. A place is
    where a clinician sees the block: its lines to the letter, with or without its blank line, outside
    the places where another required block stands."""
    blocks = [required[i] for i in rendered_order(required)]
    ended = [frozen_occurrences(lines, b["lines"], ends=b["ends"]) for b in blocks]

    def seen(i):
        b = required[i]
        return [s for s in frozen_occurrences(lines, b["lines"]) if not any(
            o is not b and any(p <= s and s + len(b["lines"]) <= p + len(o["lines"]) for p in ended[j]) for j, o in enumerate(blocks))]
    at, start = said["at"], required[said["at"]]["start"]
    before, after = said.get("before"), said.get("after")
    assert before is not None or after is not None
    assert before is None or required[before["at"]]["start"] < start
    assert after is None or required[after["at"]]["start"] > start
    # the short form "before the {after}" is the draft's first block's alone
    assert (before is None) == (at == rendered_order(required)[0])
    size = len(required[at]["lines"])
    return not any((before is None or any(p + len(required[before["at"]]["lines"]) <= q for p in seen(before["at"])))
                   and (after is None or any(q + size <= r for r in seen(after["at"]))) for q in seen(at))


def test_s9_is_literally_true_of_every_edited_draft_whichever_copy_is_meant():
    rng, forms = random.Random(5), {"between": 0, "first": 0, "last": 0}
    for _ in range(12000):
        name, doc = rng.choice(("rich", "pointers")), rng.choice(RR.DOCS)
        required, lines = _edited(rng, name, doc)
        said = told(lines, required)
        if said and said.get("reason") == MOVED:
            assert _literally_true(lines, required, said), (name, doc, lines, said)
            forms["between" if "before" in said and "after" in said else "last" if "before" in said else "first"] += 1
    assert min(forms.values()) > 150, forms


@pytest.mark.parametrize("name,doc", IN_EACH_DOCUMENT)
def test_ruling_3_one_block_moved_and_one_pasted_a_second_time_s9_is_always_there_and_true(name, doc):
    """What ruling 3 was told, held: with ONE pasted copy there is always a block and neighbours of which S9
    is true. Every block moved to every other place, with every block pasted a second time in every place,
    as the required blocks of a real draft stand, one after another."""
    required = draft(name)["required"][doc]
    order = rendered_order(required)
    arrangements = set()
    for k, t in itertools.product(range(len(order)), repeat=2):
        moved = [j for j in order if j != order[k]]
        moved.insert(t, order[k])
        arrangements |= {(*moved[:h], c, *moved[h:]) for c in order for h in range(len(order) + 1)}
    refusals = 0
    for arrangement in sorted(arrangements):
        lines = [line for j in arrangement for line in (*required[j]["lines"], "")]
        said = told(lines, required)
        if said is not None:
            assert said.get("reason") == MOVED and _literally_true(lines, required, said), (arrangement, said)
            refusals += 1
    assert refusals >= (10 if doc == "part_c" else 1000), refusals


def test_ruling_3_one_pasted_copy_in_every_order_of_up_to_six_blocks_s9_is_always_there():
    """And not for one move only: blocks of one line in EVERY order, with every one of them pasted a second
    time in every place. Whatever is refused is told S9, and it is literally true of it."""
    refusals = 0
    for n in range(2, 7):
        required = small(n)
        for order in itertools.permutations(range(n)):
            for c, h in itertools.product(range(n), range(n + 1)):
                text = ["ABCDEF"[k] for k in (*order[:h], c, *order[h:])]
                said = told(text, required)
                if said is not None:
                    assert said.get("reason") == MOVED, (text, said)
                    if n < 6:                                  # (the slow half: the same check the edited drafts get)
                        assert _literally_true(text, required, said), (text, said)
                    refusals += 1
    assert refusals > 30_000, refusals


# THE TWO-COPY RESIDUAL, COUNTED (Codex re-check 1 on PR #26, finding 4; ruling G, 15 Dec 2026: a number comes
# with its population and a test). THE POPULATION is whole: every text of five different blocks of one line each
# that holds all five and so many more copies of any of them, in every order, in an unchanged review. Codex
# counted the same for two more copies. ADR-013, the docstrings and the pull request give these figures only.
# (It holds the search, and not every step of it: no text here needs the step on both sides at once. That is
# `one_step_on_both_sides`, above, with three more copies.)
COUNTED = {     # more copies: how many texts; what becomes of them (taken, told S9, left with today's sentence); and
                # how many would be left with it by the first run's nearest neighbours alone, and with ruling 3's
                # step but no other run as long
    0: {"texts": 120, "taken": 1, "S9": 119, "today's": 0, "by the nearest alone": 0, "by one run alone": 0},
    1: {"texts": 1_800, "taken": 25, "S9": 1_775, "today's": 0, "by the nearest alone": 94, "by one run alone": 31},
    2: {"texts": 16_800, "taken": 365, "S9": 16_365, "today's": 70, "by the nearest alone": 1_761, "by one run alone": 665},
}


@pytest.mark.parametrize("more", sorted(COUNTED))
def test_the_residual_counted_over_every_text_of_five_blocks_and_so_many_more_copies(more):
    """With one more copy S9 is always there; with two, 70 of the 16,435 refused texts keep today's sentence."""
    five, met = small(5), dict.fromkeys(COUNTED[more], 0)
    for text in itertools.product("ABCDE", repeat=5 + more):
        if len(set(text)) < 5:
            continue
        met["texts"] += 1
        said = told(list(text), five)
        if said is None:
            met["taken"] += 1
            continue
        met["S9" if said.get("reason") == MOVED else "today's"] += 1
        assert said.get("reason") == MOVED or said == as_at_8730776(list(text), five), (text, said)
        read = Read(list(text), five)
        met["by the nearest alone"] += read.s9(runs=1, steps=((0, 0),)) is None
        met["by one run alone"] += read.s9(runs=1) is None
    assert met == COUNTED[more]


def test_each_run_is_given_once_and_there_are_at_most_cubically_many():
    """Codex re-check 1 on PR #26, finding 6. A run is given as one, two or three of the n blocks, in order: so
    there are never more than n + n(n-1)/2 + n(n-1)(n-2)/6. `CBA` gives three, and three blocks can be chosen
    from three in one way only."""
    def runs(text, n):
        places = [[i for i, c in enumerate(text) if c == letter] for letter in "ABCDE"[:n]]
        return [(k, *after) for k, after in RR._longest_runs(places, [1] * n)]
    assert runs("CBA", 3) == [(1,), (0, 1), (0, 2)]
    for n in range(2, 6):
        for text in itertools.product("ABCDE"[:n], repeat=n + 1):
            if len(set(text)) == n and told(list(text), small(n)) is not None:
                given = runs(text, n)
                assert 1 <= len(given) <= n + n * (n - 1) // 2 + n * (n - 1) * (n - 2) // 6, (text, given)
                assert len(set(given)) == len(given) and all(list(run) == sorted(set(run)) for run in given), (text, given)


def _do_what_it_says(lines, required, said):
    """Follow the sentence to the letter, for a text with no second copy."""
    block = required[said["at"]]
    if said.get("reason") == NOT_ENDED:                      # "Leave one straight after it, before any other text."
        end = place(lines, block) + len(block["lines"])
        return lines[:end] + [""] + lines[end:]
    assert said["reason"] == MOVED                           # "Put it back there"
    lines = cut(lines, block)
    if "after" in said:
        return paste(lines, block, place(lines, required[said["after"]["at"]]))
    end = place(lines, required[said["before"]["at"]]) + len(required[said["before"]["at"]]["lines"])
    return lines[:end] + [""] + block["lines"] + [""] + lines[end:]


def test_doing_what_s9_and_s10_say_ends_in_a_text_that_is_taken():
    """Blocks moved and parted from their blank lines, none changed and none copied. Each sentence, done
    as it says, leaves one thing fewer to put right."""
    rng, most = random.Random(12), 0
    for _ in range(2500):
        name, doc = rng.choice(("rich", "pointers")), rng.choice(RR.DOCS)
        required, lines = draft(name)["required"][doc], lines_of(name, doc)
        blocks = [b for b in required if b["block"] != PINNED]
        for _edit in range(rng.randint(1, 3)):
            block = rng.choice(blocks)
            rest = cut(lines, block)
            above = rng.choice([b for b in blocks if b is not block])
            lines = paste(rest, block, rng.choice((place(rest, above), len(rest))))
            if rng.random() < 0.3:
                box = required[at_of(required, rng.choice((MEDS, ADVICE)))]
                end = place(lines, box) + len(box["lines"])
                if end < len(lines) - 1 and frozen_blank(lines[end]):
                    del lines[end]
        asked = 0
        while (said := told(lines, required)) is not None:
            lines, asked = _do_what_it_says(lines, required, said), asked + 1
            assert asked <= len(blocks) + 2, (name, doc, lines, said)
        most = max(most, asked)
    assert most >= 3, most


def test_blocks_in_order_that_share_lines_keep_todays_sentence():
    """Step 2's other case. It needs a medicine that holds a line break, and since PR B no document can be
    decided with one, so the handler no longer meets it. The unit keeps today's sentence: "is not where it
    was" would be untrue of a block whose first lines are the last lines of the one before it."""
    box = {"block": MEDS, "lines": ["M:", "- a", "S:", "s1"], "ends": True, "start": 0}
    section = {"block": ADVICE, "lines": ["S:", "s1", "", "pin"], "ends": True, "start": 5}
    fused = ["M:", "- a", "S:", "s1", "", "pin", ""]
    assert refused(fused, [box, section]) == {"block": ADVICE, "at": 1}


def test_no_two_blocks_of_a_real_draft_can_share_only_some_of_their_lines():
    """Sharing some lines needs the last lines of one block to be the first lines of another. Tried on
    typed advice that holds each other block's lines, whole and in part, at its start and at its end."""
    outcome = F.released(**V.RICH)[0]
    stored = outcome.stored["units"]["safety_net"]
    base, tried = draft("rich"), 0

    def apart(out):
        for doc in RR.DOCS:
            blocks = [b["lines"] for b in out["required"][doc] if b["block"] != PINNED]
            for a, b in itertools.permutations(blocks, 2):
                assert not any(a[-m:] == b[:m] for m in range(1, min(len(a), len(b)))), (doc, a, b)
    for name in DRAFTS:
        apart(draft(name))
    for doc, block in ((doc, b) for doc in RR.DOCS for b in base["required"][doc] if b["block"] not in (ADVICE, PINNED)):
        for part in (block["lines"], block["lines"][:1], block["lines"][-1:]):
            for advice in ("\n".join(part), "Rest.\n" + "\n".join(part), "\n".join(part) + "\nRest."):
                try:
                    out = _confirmed(outcome, safety_net=RR.safety_net_for_render(stored, RR.clean_advice(advice)))
                except RR.ReviewError:
                    continue                                  # (a bracket, or a line that reads as a heading)
                apart(out)
                tried += 1
    assert tried > 40, tried


# =================================================================================================
# S10: the medicines box or the safety-net block, with no blank line after it
# =================================================================================================

BOXES_IN = [(name, doc, box) for name, doc in IN_EACH_DOCUMENT for box in (MEDS, ADVICE)]
UNDER = {     # name: the line that stands straight under the box
    "a_line_typed_under_it": "Ring the ward on Monday.",
    "a_line_that_holds_only_a_tab": "\t",                     # recorded: it looks blank in the editor, and is not
    "a_line_that_holds_only_a_no_break_space": "\u00a0",
    "a_heading_typed_under_it": "FOLLOW UP:",
}


def _under(lines, block, line=None):
    """The text with `line` in place of the blank line under a block; None: the blank line deleted."""
    end = place(lines, block) + len(block["lines"])
    rest = lines[end + 1:] if end < len(lines) and frozen_blank(lines[end]) else lines[end:]
    return lines[:end] + ([] if line is None else [line]) + (rest if line is None else [""] + rest)


@pytest.mark.parametrize("under", sorted(UNDER))
@pytest.mark.parametrize("name,doc,box", BOXES_IN)
def test_s10_a_line_straight_under_the_box(name, doc, box, under):
    required = draft(name)["required"][doc]
    i = at_of(required, box)
    lines = _under(lines_of(name, doc), required[i], UNDER[under])
    assert refused(lines, required) == {"block": box, "at": i, "reason": NOT_ENDED}
    # "Leave one straight after it, before any other text." Done, the text is taken.
    end = place(lines, required[i]) + len(required[i]["lines"])
    assert told(lines[:end] + [""] + lines[end:], required) is None


@pytest.mark.parametrize("name,doc,box", BOXES_IN)
def test_s10_the_blank_line_deleted_and_another_block_straight_under_the_box(name, doc, box):
    required = draft(name)["required"][doc]
    i, order = at_of(required, box), rendered_order(required)
    lines = lines_of(name, doc)
    if not (doc == "part_c" and box == ADVICE):               # PART C ends with its advice section: no line follows it
        deleted = _under(lines, required[i])
        assert deleted == [line for k, line in enumerate(lines) if k != place(lines, required[i]) + len(required[i]["lines"])]
        assert refused(deleted, required) == {"block": box, "at": i, "reason": NOT_ENDED}
    # another required block moved to stand straight under the box: the box is named for its blank line first
    other = next(j for j in order if required[j]["block"] not in (MEDS, ADVICE))
    rest = cut(lines, required[other])
    end = place(rest, required[i]) + len(required[i]["lines"])
    touching = rest[:end] + required[other]["lines"] + [""] + rest[end:]
    assert refused(touching, required) == {"block": box, "at": i, "reason": NOT_ENDED}


@pytest.mark.parametrize("where", ["at_the_end", "at_the_top"])
@pytest.mark.parametrize("name,doc,box", BOXES_IN)
def test_s10_the_crossing_case_the_box_without_its_blank_line_and_a_copy_with_one_elsewhere(name, doc, box, where):
    """The box stands to the letter where it was, less its blank line, and a copy WITH a blank line stands
    out of order. Every block has a place, so 8730776 named a block that had not moved. "Is not where it
    was" is what the clinician can see is false; "must be followed by a blank line" is the true sentence."""
    required = draft(name)["required"][doc]
    i, order = at_of(required, box), rendered_order(required)
    lines = _under(lines_of(name, doc), required[i], UNDER["a_line_typed_under_it"])
    last, first = order[-1] == i, order[0] == i
    if (where == "at_the_end" and last) or (where == "at_the_top" and first):
        # the copy is then in order itself: it completes the order, and the text is taken (the 4 Dec residual)
        assert told(paste(lines, required[i], len(lines) if where == "at_the_end" else 0), required) is None
        return
    crossed = paste(lines, required[i], len(lines) if where == "at_the_end" else 0)
    assert refused(crossed, required) == {"block": box, "at": i, "reason": NOT_ENDED}
    end = place(crossed, required[i], 0 if where == "at_the_end" else 1) + len(required[i]["lines"])
    assert told(crossed[:end] + [""] + crossed[end:], required) is None


def test_s10_a_quotation_of_the_box_inside_the_advice_is_never_taken_for_the_box():
    """(The function's own rule. Typed advice is a change, so since ruling D the handler never asks it this.)
    Typed advice quotes PART C's medicines box; the real box is deleted; and a line is typed straight
    under the advice section, so that the section itself does not stand as a block. The quotation is the
    section's text all the same: the box is missing, and a blank line under the quotation would not help."""
    outcome = F.released(**V.RICH)[0]
    box = draft("rich")["required"]["part_c"][at_of(draft("rich")["required"]["part_c"], MEDS)]["lines"]
    advice = "\n".join(box) + "\nTake them with food."
    out = _confirmed(outcome, safety_net=RR.safety_net_for_render(outcome.stored["units"]["safety_net"], advice))
    required, lines = out["required"]["part_c"], RR.generated_body("part_c", out).split("\n")
    i = at_of(required, MEDS)
    assert len(frozen_occurrences(lines, box)) == 2
    without = cut(lines, required[i])
    unended = _under(without, required[at_of(required, ADVICE)], "Ring the ward on Monday.")
    assert frozen_occurrences(unended, box) and not frozen_occurrences(unended, required[at_of(required, ADVICE)]["lines"], ends=True)
    assert refused(unended, required) == {"block": MEDS, "at": i}


@pytest.mark.parametrize("doc,both_needed", [("part_a", True), ("part_b", False)])
def test_s10_both_boxes_parted_from_their_blank_lines_are_named_one_after_the_other(doc, both_needed):
    required = draft("rich")["required"][doc]
    meds, advice = at_of(required, MEDS), at_of(required, ADVICE)
    lines = _under(_under(lines_of("rich", doc), required[meds]), required[advice])
    assert refused(lines, required) == {"block": MEDS, "at": meds, "reason": NOT_ENDED}
    # ... and crossed: a copy of each, with its blank line, stands out of order. In PART A neither box alone
    # would put more blocks in order if it had its blank line; the two together would. The first is named.
    crossed = paste(paste(lines, required[advice], 0), required[meds], len(lines) + len(required[advice]["lines"]) + 1)
    read = Read(crossed, required)
    as_it_stands = len(read.longest(read.own)[0])
    alone = [len(read.longest([*read.own[:k], read.own[k] + read.loose[k], *read.own[k + 1:]])[0])
             for k in (read.order.index(meds), read.order.index(advice))]
    assert (max(alone) == as_it_stands) is both_needed and read.order[read.box_to_name()] == meds
    assert refused(crossed, required) == {"block": MEDS, "at": meds, "reason": NOT_ENDED}


# --- ruling E (14 Dec 2026, about 15:30): a line of a kind the medicines box itself prints ----------
# What stays of ruling 2. In an unchanged review, where the line straight under the medicines box is of a
# kind the box prints (a medicine, either note that the status and the list disagree, PART B's count of the
# medicines continued), the refusal keeps today's sentence, which points to the medicines list. S10 would
# leave a medicine in one document and in no list: one typed there, or one in the text of an EARLIER
# GENERATION, whose notes named a medicine more.

def _entry(drug, tag, **more):
    base = F.reconciliation()["reconciliation"][0]
    return dict(copy.deepcopy(base), entry_id=f"reconciliation.{drug}", drug=drug, tag=tag, **more)


def _medicines_boxes():
    """The medicines box of A, of B and of C for each audience, as the renderer's own functions print it,
    for every discharge status and every list of up to three of these entries in order."""
    kinds = [_entry("zyxoprine", "new"), _entry("quvalimab", "continued"), _entry("tanzorid", "stopped"),
             _entry("ebrexol", "continued", conflict=True)]
    boxes = {("part_a", None): set(), ("part_b", None): set(), **{("part_c", a): set() for a in RN.AUDIENCES}}
    for status in AS.MED_STATUSES:
        for n in range(4):
            for entries in itertools.product(kinds, repeat=n):
                recon = dict(F.reconciliation(status), reconciliation=list(entries))
                boxes[("part_a", None)].add((AS.label("medications"), *AS.meds_box_a(recon).split("\n")))
                boxes[("part_b", None)].add((AS.label("medications"), *AS.meds_box_b(recon).split("\n")))
                for audience in RN.AUDIENCES:
                    boxes[("part_c", audience)].add((RN.HEADINGS[audience]["medicines"], *RN.medicines_box(recon).split("\n")))
    return boxes


def test_c4_the_line_after_a_box_inside_a_longer_one_is_always_a_line_the_box_prints():
    """Correction C4, on the real renderer: wherever one medicines box is the first lines of another, the
    next line of the longer one is of a kind that keeps today's sentence. Every kind is met."""
    met = {}
    for (doc, audience), boxes in _medicines_boxes().items():
        assert min(map(len, boxes)) == 2                      # a heading and at least one line, so "after its first lines" is line 3 on
        for longer in boxes:
            for n in range(2, len(longer)):
                if longer[:n] in boxes:
                    line = longer[n]
                    kind = ("the disagree note" if line in (AS.NOTE_STATUS_DISAGREES, RN.NOTE_STATUS_DISAGREES)
                            else "continued unchanged" if line.startswith("Continued unchanged") else "a medicine")
                    met.setdefault((doc, kind), [0, line])[0] += 1
                    # the box alone, then the longer one's next line straight under it: not S10
                    required = [{"block": MEDS, "lines": list(longer[:n]), "ends": True, "start": 0}]
                    assert refused([*longer, ""], required) == {"block": MEDS, "at": 0}, (doc, audience, longer, n)
    assert set(met) == {("part_a", "a medicine"), ("part_b", "a medicine"), ("part_c", "a medicine"), ("part_b", "continued unchanged"),
                        ("part_a", "the disagree note"), ("part_b", "the disagree note"), ("part_c", "the disagree note")}, met
    assert met[("part_c", "the disagree note")][1] == RN.NOTE_STATUS_DISAGREES != AS.NOTE_STATUS_DISAGREES
    assert met[("part_b", "continued unchanged")][1].startswith(AS.B_CONTINUED.split("{", 1)[0])


@pytest.mark.parametrize("line,kept", [
    ("- Zyxoprine 10mg ON — CONTINUED", True), (AS.NOTE_STATUS_DISAGREES, True), (RN.NOTE_STATUS_DISAGREES, True),
    (AS.B_CONTINUED.format(n=1, s=""), True), (AS.B_CONTINUED.format(n=12, s="s"), True),
    ("Zyxoprine was stopped on the ward.", False), ("ALLERGIES:", False), ("-", False), ("[checked on the ward]", False),
    ("Continued as before.", False)])
def test_ruling_e_only_a_line_of_a_kind_the_box_prints_keeps_todays_sentence(line, kept):
    for doc in RR.DOCS:
        required = draft("rich")["required"][doc]
        i = at_of(required, MEDS)
        said = refused(_under(lines_of("rich", doc), required[i], line), required)
        assert said == ({"block": MEDS, "at": i} if kept else {"block": MEDS, "at": i, "reason": NOT_ENDED}), (doc, line)
        # ... and for the medicines box only: under the safety-net block every line is S10's
        j = at_of(required, ADVICE)
        assert refused(_under(lines_of("rich", doc), required[j], line), required) == {"block": ADVICE, "at": j, "reason": NOT_ENDED}


def test_ruling_e_holds_in_the_crossing_case_too():
    """The box where it was with a medicine typed straight under it, and a copy with a blank line out of
    order. 8730776 named a block that had not moved; here it is the box, with the sentence that points to the list."""
    for doc in RR.DOCS:
        required = draft("rich")["required"][doc]
        i = at_of(required, MEDS)
        lines = _under(lines_of("rich", doc), required[i], "- Ibuprofen 400mg PRN — NEW")
        assert refused(paste(lines, required[i], len(lines)), required) == {"block": MEDS, "at": i}


def _advice_blocks(advice_of):
    """The safety-net block of A / B and of C for each advice, as the review builds it from typed advice."""
    stored = F.released()[0].stored["units"]["safety_net"]
    blocks = {"part_ab": {}, "part_c": {}}
    for advice in advice_of:
        sn = RR.safety_net_for_render(stored, RR.clean_advice(advice))
        blocks["part_ab"][(AS.label("safety_net"), *sn["part_ab"].split("\n"))] = advice
        blocks["part_c"][(RN.HEADINGS["adult"]["safety_net"], *sn["part_c"].split("\n"))] = advice
    return blocks


def test_c4_no_safety_net_block_is_the_first_lines_of_another_unless_the_advice_holds_the_pinned_line():
    """Why ruling E is for the medicines box only. A safety-net block always ends with the pinned line, so in
    the text of another generation it is the first lines of a longer one only where the advice there holds
    that line itself, which a clinician can type. (Recorded with the residual of 4 Dec 2026.)"""
    lines = ("Rest at home.", "Drink water.", "", SN.AB_PINNED_LABEL, SN.ADULT_LINE)
    every = {"\n".join(a).strip("\n") for n in range(6) for a in itertools.product(lines, repeat=n)}
    pairs = 0
    for blocks in _advice_blocks(sorted(every)).values():
        for longer, advice in blocks.items():
            for n in range(1, len(longer)):
                if longer[:n] in blocks:
                    assert SN.ADULT_LINE in advice.split("\n"), (advice, longer[:n])
                    pairs += 1
        assert any(SN.ADULT_LINE not in advice.split("\n") for advice in blocks.values())
    assert pairs > 100, pairs


# =================================================================================================
# Ruling D, through the handler (14 Dec 2026, about 15:12; after Codex round 1 on PR #26)
# =================================================================================================
# S9 and S10 are said only while NEITHER STEP UNIT WAS EVER CHANGED in this review: as it is stored before
# the request, 5a and 5b each have a counter of exactly 1 and no stored edit. Then each was decided once, by
# accepting the draft, and every text the screen has shown carries the draft's own boxes. Within this review
# a medicine or advice is taken out through 5a or 5b only, so no S9 or S10 can lead back to it.

def body_of(v, doc):
    """A document as the editor opens it: PART C without its draft banner."""
    u = v["units"][doc]
    return u["text"][len(u["banner"]):].lstrip("\n") if u.get("banner") else u["text"]


def listed(*drugs, **values):
    """Step 5a's output: medicines with no mark, which can be accepted as drafted."""
    values = dict(dict(dose=None, route=None, frequency=None, previous=None), **values)
    return dict(F.reconciliation(), reconciliation=[
        dict(_entry(drug, "new", **values), entry_id=f"reconciliation.{k}") for k, drug in enumerate(drugs)])


def list_edit(v, change=lambda rows: rows):
    """The medicines list of a view as an edit, changed or not."""
    unit = v["units"][U5A]
    rows = [dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"]) for e in unit["entries"]]
    return {"discharge_status": unit["discharge_status"], "entries": change(rows)}


def do(app, v, *decisions):
    """Each (unit, action, edit) in turn; an edit can be a function of the view it is typed on."""
    for unit, action, edit in decisions:
        status, v = post(app, v, unit, action, edit(v) if callable(edit) else edit)
        assert status == 201, (unit, action, v)
    return v


ACCEPT_BOTH = ((U5A, "accept", None), (U5B, "accept", None))


def current(app, doc):
    """(the required blocks, the lines) of a document as the review renders it now."""
    st = app._load(F.USER, F.JOB, {})
    return st.render["required"][doc], RR.generated_body(doc, st.render).split("\n"), st


def two_texts(required, lines):
    """((a text S9 is about, S9's reason), (a text S10 is about, S10's reason))."""
    last = required[rendered_order(required)[-1]]
    return ((paste(cut(lines, last), last, 0), MOVED), (_under(lines, required[at_of(required, MEDS)], "Ring the ward on Monday."), NOT_ENDED))


def _steps(first):
    """What can be decided of the two step units, by name. `first`: the view of the draft."""
    return {"5a accepted": (U5A, "accept", None), "5a sent as the draft": (U5A, "edit", list_edit(first)),
            "5a changed": (U5A, "edit", list_edit(first, lambda rows: rows[:1])), "5a rejected": (U5A, "reject", None),
            "5b accepted": (U5B, "accept", None), "5b sent as the draft": (U5B, "edit", {"advice": first["units"][U5B]["advice_text"]}),
            "5b changed": (U5B, "edit", {"advice": "Rest at home."}), "5b rejected": (U5B, "reject", None)}


CONDITION = {     # name: (the decisions in order, whether S9 and S10 are said of a document edit after them)
    "each_accepted_once": (("5a accepted", "5b accepted"), True),
    "the_advice_first": (("5b accepted", "5a accepted"), True),
    "an_edit_equal_to_the_draft_is_an_acceptance_5a": (("5a sent as the draft", "5b accepted"), True),
    "an_edit_equal_to_the_draft_is_an_acceptance_5b": (("5a accepted", "5b sent as the draft"), True),
    # a stored edit, at a counter of 1
    "a_medicine_taken_out": (("5a changed", "5b accepted"), False),
    "the_advice_changed": (("5a accepted", "5b changed"), False),
    # no edit is stored, and the counter is 2: a document WAS rendered from another list, or other advice
    "a_change_taken_back_5a": (("5a changed", "5a sent as the draft", "5b accepted"), False),
    "a_change_taken_back_5b": (("5a accepted", "5b changed", "5b sent as the draft"), False),
    # a counter of 2 and no document was ever different: counted as changed, which is safe
    "5a_accepted_twice": (("5a accepted", "5b accepted", "5a accepted"), False),
    "5b_accepted_twice": (("5a accepted", "5b accepted", "5b accepted"), False),
    "5a_rejected_and_then_accepted": (("5a rejected", "5a accepted", "5b accepted"), False),
    "5b_rejected_and_then_accepted": (("5b rejected", "5b accepted", "5a accepted"), False),
}


@pytest.mark.parametrize("name", sorted(CONDITION))
def test_ruling_d_the_condition_at_its_edges_in_a_b_and_c(gate, fake_ddb, name):  # noqa: F811
    """The positive control and the boundary. And a decision on a document has no part in it."""
    decisions, said = CONDITION[name]
    app, _ = gate(**dict(V.RICH, recon=listed("amoxicillin", "zyxoprine")))
    first = view(app)
    v = do(app, first, *(_steps(first)[d] for d in decisions))
    for documents in ((), (("part_a", "accept", None), ("part_b", "reject", None))):
        v = do(app, v, *documents)
        for doc in RR.DOCS:
            required, lines, _st = current(app, doc)
            for text, reason in two_texts(required, lines):
                before = snapshot(fake_ddb)
                status, out = post(app, v, doc, "edit", {"text": "\n".join(text)})
                assert (status, out["error"]) == (422, "required_block_missing") and fake_ddb.items == before
                assert out["detail"] == (refused(text, required) if said else as_at_8730776(text, required))
                assert out["detail"].get("reason") == (reason if said else None)


def test_ruling_d_confirming_a_marked_medicine_is_a_change(gate, fake_ddb):  # noqa: F811
    """The confirmation takes the pipeline's mark off the medicine's line, so the box is not the draft's."""
    recon = listed("amoxicillin")
    recon["reconciliation"][0]["citation_status"] = "citation_unverified"
    app, _ = gate(recon=recon)
    first = view(app)
    assert post(app, first, U5A, "accept")[1]["error"] == "marks_unresolved"
    confirmed = list_edit(first, lambda rows: [dict(rows[0], confirmed=True)])
    do(app, first, (U5A, "edit", confirmed), (U5B, "accept", None))
    v = view(app)
    assert body_of(first, "part_a") != body_of(v, "part_a")
    required, lines, st = current(app, "part_a")
    assert st.review["recon"] is not None and st.review["seqs"] == {U5A: 1, U5B: 1}
    for text, _reason in two_texts(required, lines):
        assert post(app, v, "part_a", "edit", {"text": "\n".join(text)})[1]["detail"] == as_at_8730776(text, required)


def test_ruling_d_the_condition_is_never_true_once_a_document_was_rendered_differently(gate, fake_ddb):  # noqa: F811
    """Confirmed from the writer: every order of one, two and three step decisions. Where the condition is
    false and no document was ever different, a step unit was decided twice."""
    app, _ = gate(recon=listed("amoxicillin", "zyxoprine"))
    first, start = view(app), snapshot(fake_ddb)
    steps, drafted = _steps(first), {doc: body_of(first, doc) for doc in RR.DOCS}
    met = {"unchanged": 0, "changed": 0, "counted as changed": 0}
    for size in (2, 3):
        for names in itertools.product(steps, repeat=size):
            fake_ddb.items.clear()
            fake_ddb.items.update(copy.deepcopy(start))
            v, different = first, False
            for name in names:
                v = do(app, v, steps[name])
                different |= {doc: body_of(v, doc) for doc in RR.DOCS} != drafted
            st = app._load(F.USER, F.JOB, {})
            if not st.steps_decided():
                continue                                      # (a document edit is refused with unit_order: nothing is named)
            if st.steps_unchanged():
                assert not different, names
                met["unchanged"] += 1
            else:
                assert different or max(st.review["seqs"].values()) > 1, names
                met["changed" if different else "counted as changed"] += 1
    assert met["unchanged"] == 8 and min(met.values()) >= 8, met


# THE CLASS ruling D closes for S9 AND S10: what was taken out through 5a or 5b may still stand in an earlier
# text, with the box of now as its first lines, inside a value the model wrote, or quoted in advice that was typed
# and then replaced. The review cannot see every earlier version, so no test of the text can find every case. These are
# the eight that were found, one after another: three kinds of line that the box prints (ruling 2), the pinned
# line in the advice, a value with a line break, and Codex's three (the second one both ways).

def _the_class(doc):
    """{name: (what the generation is, the decisions before the text was shown, the decisions after it, words of
    what those took out)}. `child`: a child's notes, for the other pinned line and headings."""
    end, meds = _ending(doc), RN.HEADINGS["adult"]["medicines"] if doc == "part_c" else AS.label("medications")
    accept_5a, accept_5b = ACCEPT_BOTH
    first_kept = lambda **values: (U5A, "edit", lambda v: list_edit(v, lambda rows: [dict(rows[0], **values)]))  # noqa: E731
    label = "" if doc == "part_c" else SN.AB_PINNED_LABEL + "\n"
    out = {
        "ruling_2_a_medicine_taken_out": (
            dict(recon=listed("amoxicillin", "zyxoprine")), ACCEPT_BOTH, (first_kept(),), ("Zyxoprine",)),
        "advice_that_held_the_pinned_line": (
            dict(recon=listed("amoxicillin")), (accept_5a, (U5B, "edit", {"advice": f"Rest at home.\n\n{label}{SN.ADULT_LINE}\nTake double the dose."})),
            ((U5B, "edit", {"advice": "Rest at home."}),), ("double the dose",)),
        "a_value_with_a_line_break": (
            dict(recon=listed(f"zyxoprine{end}\nquvalimab 10 mg")), (), (first_kept(drug="zyxoprine"), accept_5b), ("quvalimab",)),
        "codex_1_a_whole_box_inside_a_value": (
            dict(recon=listed("zyxoprine", frequency=f"once\n{meds}\n- Zyxoprine{end}\nquvalimab 10 mg")), (),
            (first_kept(frequency=None), accept_5b), ("quvalimab",)),
    }
    if doc != "part_c":                                        # (PART C's note is in square brackets: that text is refused before its blocks are read)
        out["ruling_2_the_note_that_the_status_and_the_list_disagree"] = (
            dict(recon=dict(listed("zyxoprine"), discharge_status="none_required")), (),
            ((U5A, "edit", lambda v: list_edit(v, lambda rows: [])), accept_5b), ("Zyxoprine",))
    if doc == "part_b":
        two = listed("amoxicillin", "zyxoprine")
        two["reconciliation"][1]["tag"] = "continued"
        out["ruling_2_the_count_of_medicines_continued"] = (dict(recon=two), ACCEPT_BOTH, (first_kept(),), ("Continued unchanged",))
    if doc == "part_c":
        advice = RN.HEADINGS["adult"]["safety_net"]
        padded = F.patient_version()
        padded["sections"][-1]["text"] = " {{SAFETY_NET}}"                  # a space a step-7 template may carry
        shorter = ((U5B, "edit", {"advice": "Drink water."}), first_kept(drug="zyxoprine"), accept_5b)
        out.update({
            "codex_2_a_box_quoted_in_earlier_advice_no_blank_line": (
                dict(recon=listed("amoxicillin")),
                (accept_5a, (U5B, "edit", {"advice": f"{meds}\n- Zyxoprine{end}\nQuvalimab as before\n\n{advice}\nDrink water."})),
                shorter, ("Amoxicillin", "Quvalimab")),
            "codex_2_a_box_quoted_in_earlier_advice_out_of_order": (
                dict(recon=listed("amoxicillin")),
                (accept_5a, (U5B, "edit", {"advice": f"Drink water.\n\n{SN.ADULT_LINE}\n\n{meds}\n- Zyxoprine{end}\n\nTake double the dose."})),
                shorter, ("Amoxicillin", "double the dose")),
            "codex_3_a_pinned_line_with_a_space_before_it": (
                dict(recon=listed("amoxicillin"), patient=padded),
                (accept_5a, (U5B, "edit", lambda v: {"advice": v["units"][U5B]["pinned_line"] + "\nTake double the dose."})),
                ((U5B, "edit", {"advice": ""}),), ("double the dose",)),
            "codex_3_the_same_for_a_child": (
                dict(recon=listed("amoxicillin"), patient=dict(copy.deepcopy(padded), audience="parent_or_carer"), child=True),
                (accept_5a, (U5B, "edit", lambda v: {"advice": v["units"][U5B]["pinned_line"] + "\nTake double the dose."})),
                ((U5B, "edit", {"advice": ""}),), ("double the dose",)),
        })
    return out


def _ending(doc, tag="new"):
    """How a medicine's line ends in this document: the dash and the change word."""
    return f" — {RN.TAG_TEXT[tag] if doc == 'part_c' else AS.TAG_WORD[tag]}"


def _shown_and_now(gate, monkeypatch, kw, before, after):  # noqa: F811
    """(the handler, the view the text was shown in, the view of now) of a case of the class."""
    if kw.pop("child", False):
        facts = F.facts
        monkeypatch.setattr(F, "facts", lambda **more: dict(facts(**more), age_group="child"))
        kw["composition_"] = dict(F.composition(), age_group="child")
    app, _ = gate(**kw)
    shown = do(app, view(app), *before)
    return app, shown, do(app, shown, *after)


@pytest.mark.parametrize("doc,name", [(doc, name) for doc in RR.DOCS for name in sorted(_the_class(doc))])
def test_ruling_d_no_s9_or_s10_leads_back_to_what_was_taken_out(gate, fake_ddb, monkeypatch, doc, name):  # noqa: F811
    """The whole way: the text is shown, the thing is taken out, the earlier text is sent back unchanged. It gets
    8730776's refusal: no S9 and no S10. "Start this edit again" is the draft of now, and is released without what
    was taken out; so is the earlier text with BOTH boxes put back. (Today's sentence names one block. Only that
    one put back can leave some of it: the residual, next.)"""
    kw, before, after, gone = _the_class(doc)[name]
    app, shown, v = _shown_and_now(gate, monkeypatch, kw, before, after)
    required, _lines, st = current(app, doc)
    earlier = body_of(shown, doc)
    assert all(word in earlier and word not in body_of(v, doc) for word in gone)
    status, out = post(app, v, doc, "edit", {"text": earlier})
    assert (status, out["error"], out["detail"]) == (422, "required_block_missing", as_at_8730776(earlier.split("\n"), required))

    # Were the condition not asked, S9 or S10 would be said here (but where ruling E keeps today's sentence),
    # and doing what they say would end in a text that is taken with it.
    text, said = earlier.split("\n"), told(earlier.split("\n"), required)
    if name.startswith("ruling_2"):
        assert said == {"block": MEDS, "at": at_of(required, MEDS)}
    else:
        for _sentence in range(5):
            if said is None:
                break
            text = _do_what_it_says(text, required, said)
            said = told(text, required)
        assert said is None, (text, said)                      # (a sentence or two is enough; what follows is the danger)
        assert all(word in RR.final_document(doc, st.render, "\n".join(text)) for word in gone)

    # Both boxes of the earlier text put back as the draft has them now.
    sent, now = shown["units"][doc], v["units"][doc]
    lines = sent["text"].split("\n")
    ranges = {which: {b["block"]: (b["start_line"], b["end_line"]) for b in u["required_blocks"]} for which, u in (("sent", sent), ("now", now))}
    for box in (ADVICE, MEDS):                                 # (the lower one first, so that the other's lines stay where they are)
        (a, b), (c, d) = ranges["sent"][box], ranges["now"][box]
        lines[a:b] = now["text"].split("\n")[c:d]
    assert not any(word in RR.final_document(doc, st.render, "\n".join(lines)) for word in gone)
    # "... or press "Start this edit again"": the draft of now, released.
    v = do(app, v, (doc, "edit", {"text": body_of(v, doc)}), *((d, "accept", None) for d in RR.DOCS if d != doc))
    assert v["finalised"] and all(v["units"][d]["can_release"] for d in RR.DOCS)
    assert not any(word in v["units"][d]["final_text"] for word in gone for d in RR.DOCS)


# THE RESIDUAL that ruling D does not touch (Codex re-check 1 on PR #26, finding 1; ruling G, 15 Dec 2026). What was
# taken out can stand in an earlier text OUTSIDE the boxes, as free text, where no rule looks for a medicine or for
# advice (the residual of 4 Dec 2026). Today's sentence names one block. Put back that block alone, and the rest
# goes out with the text. A known issue for the hazard-log entry: recorded in ADR-013, not fixed.

def _outside_the_boxes(doc):
    """More cases, as `_the_class` gives them. What was taken out stands below a blank line in the earlier text,
    and above that line the box stands as it is now. In the last two EVERY block of now stands in that text, so it
    is not refused at all."""
    accept_5a, accept_5b = ACCEPT_BOTH
    label = "" if doc == "part_c" else SN.AB_PINNED_LABEL + "\n"
    two = dict(recon=listed("amoxicillin", "zyxoprine"))
    goes_on = (U5B, "edit", {"advice": f"Rest at home.\n\n{label}{SN.ADULT_LINE}\n\nTake double the dose."})
    shorter = (U5B, "edit", {"advice": "Rest at home."})
    first_only = (U5A, "edit", lambda v: list_edit(v, lambda rows: rows[:1]))
    return {
        "advice_that_goes_on_below_the_pinned_line_and_a_medicine": (
            two, (accept_5a, goes_on), (first_only, shorter), ("Zyxoprine", "double the dose")),
        "advice_that_goes_on_below_the_pinned_line": (two, (accept_5a, goes_on), (shorter,), ("double the dose",)),
        "a_value_that_goes_on_below_a_blank_line": (
            dict(recon=listed(f"zyxoprine{_ending(doc)}\n\nquvalimab 10 mg")), (),
            ((U5A, "edit", lambda v: list_edit(v, lambda rows: [dict(rows[0], drug="zyxoprine")])), accept_5b), ("quvalimab",)),
    }


def _block_in(unit, at):
    """The lines of the block at this place of the view's list, as this view of the document has them."""
    block = unit["required_blocks"][at]
    return unit["text"].split("\n")[block["start_line"]:block["end_line"]]


LEFT_AS_FREE_TEXT = {     # name: (the blocks named on the way, what is released with the text). Every other case: nothing
    "codex_2_a_box_quoted_in_earlier_advice_no_blank_line": ([MEDS], ["Quvalimab"]),             # Codex's reproduction
    "advice_that_goes_on_below_the_pinned_line_and_a_medicine": ([MEDS], ["double the dose"]),
    "advice_that_goes_on_below_the_pinned_line": ([], ["double the dose"]),                      # not refused at all
    "a_value_that_goes_on_below_a_blank_line": ([], ["quvalimab"]),                              # not refused at all
}


@pytest.mark.parametrize("doc,name", [(doc, name) for doc in RR.DOCS for name in sorted({**_the_class(doc), **_outside_the_boxes(doc)})])
def test_the_residual_only_the_named_block_put_back_can_release_what_was_taken_out(gate, fake_ddb, monkeypatch, doc, name):  # noqa: F811
    """It pins the residual and does not fix it. The earlier text is sent back, and each time ONLY the block the
    refusal names is replaced by the block as it is now, until the text is taken; then the review is finished and
    read again. The same at 8730776: the blocks it names, and the text it takes."""
    kw, before, after, gone = {**_the_class(doc), **_outside_the_boxes(doc)}[name]
    app, shown, v = _shown_and_now(gate, monkeypatch, kw, before, after)
    required, _lines, _st = current(app, doc)
    text, named = body_of(shown, doc).split("\n"), []
    assert all(word in "\n".join(text) and word not in body_of(v, doc) for word in gone)
    while (then := frozen_missing_block(text, required)) is not None and len(named) < 3:
        status, out = post(app, v, doc, "edit", {"text": "\n".join(text)})
        assert (status, out["error"], out["detail"]) == (422, "required_block_missing", as_at_8730776(text, required))
        assert out["detail"]["block"] == then
        named.append(then)
        was, now = (_block_in(view_then["units"][doc], out["detail"]["at"]) for view_then in (shown, v))
        i = frozen_occurrences(text, was)[0]
        text[i:i + len(was)] = now
    do(app, v, (doc, "edit", {"text": "\n".join(text)}), *((d, "accept", None) for d in RR.DOCS if d != doc))
    v = view(app)
    assert v["finalised"] and all(v["units"][d]["can_release"] for d in RR.DOCS)
    left = [word for word in gone if word in v["units"][doc]["final_text"]]
    if name in LEFT_AS_FREE_TEXT:
        assert (named, left) == LEFT_AS_FREE_TEXT[name]
    else:
        assert named and left == []
    assert not any(word in v["units"][d]["final_text"] for word in gone for d in RR.DOCS if d != doc)


@pytest.mark.parametrize("decision", ["5a accepted", "5a changed", "5b accepted", "5b changed"])
def test_k2_the_condition_is_read_when_the_text_is_sent(gate, fake_ddb, decision):  # noqa: F811
    """The same two texts of each document, sent in an unchanged review and again after a step unit was decided
    again: S9 and S10 the first time, today's sentence the second. (The screen takes the first sentence down
    when that decision is sent: blocks.test.tsx.)"""
    app, _ = gate(**dict(V.RICH, recon=listed("amoxicillin", "zyxoprine")))
    first = view(app)
    v = do(app, first, *ACCEPT_BOTH)
    texts = {doc: two_texts(*current(app, doc)[:2]) for doc in RR.DOCS}
    for doc, two in texts.items():
        for text, reason in two:
            assert post(app, v, doc, "edit", {"text": "\n".join(text)})[1]["detail"]["reason"] == reason
    v = do(app, v, _steps(first)[decision])
    if decision == "5a changed":
        assert not v["documents_open"] and v["units"][U5B]["state"] is None
        v = do(app, v, ACCEPT_BOTH[1])
    for doc, two in texts.items():
        required = current(app, doc)[0]
        for text, _reason in two:
            status, out = post(app, v, doc, "edit", {"text": "\n".join(text)})
            assert (status, out["detail"]) == (422, as_at_8730776(text, required)), doc


@pytest.mark.parametrize("doc", RR.DOCS)
def test_k4_ruling_e_through_the_handler_a_medicine_typed_there_and_an_earlier_generations_text(gate, fake_ddb, doc):  # noqa: F811
    """Two ways a medicine stands straight under the box in an UNCHANGED review, where ruling D has nothing to
    say: typed there; and in the text of an earlier generation, from notes that named one medicine more. Both
    are told to use the medicines list. The control: any other line there is S10's."""
    app, _ = gate(recon=listed("amoxicillin", "zyxoprine"))
    earlier = body_of(do(app, view(app), *ACCEPT_BOTH), doc).split("\n")
    fake_ddb.items.clear()
    app, _ = gate(recon=listed("amoxicillin"))                 # the notes corrected and generated again
    v = do(app, view(app), *ACCEPT_BOTH)
    required, lines, st = current(app, doc)
    i = at_of(required, MEDS)
    typed = _under(lines, required[i], "- Ibuprofen 400 mg")
    assert earlier[place(earlier, required[i]) + len(required[i]["lines"])] == f"- Zyxoprine{_ending(doc)}"
    for text in (typed, earlier):
        status, out = post(app, v, doc, "edit", {"text": "\n".join(text)})
        assert (status, out["detail"]) == (422, {"block": MEDS, "at": i})
        assert out["detail"] == as_at_8730776(text, required)
    ways = json.loads(V.MESSAGES.read_text(encoding="utf-8"))["blocks"]["ways"]
    assert ways[MEDS] == "To change a medicine, use the medicines list."
    # what S10 would have led to: taken, with a medicine in this document that is in no list
    end = place(earlier, required[i]) + len(required[i]["lines"])
    assert "Zyxoprine" in RR.final_document(doc, st.render, "\n".join(earlier[:end] + [""] + earlier[end:]))
    status, out = post(app, v, doc, "edit", {"text": "\n".join(_under(lines, required[i], "Ring the ward on Monday."))})
    assert (status, out["detail"]) == (422, {"block": MEDS, "at": i, "reason": NOT_ENDED})


def test_ruling_d_no_text_the_screen_has_shown_is_ever_told_s9_or_s10(gate, fake_ddb):  # noqa: F811
    """The claim about earlier texts, as ruling D gives it (Codex round 1, finding 10). Random reviews through
    the writer; after every decision, each text the screen has shown so far, sent back unchanged. While neither
    step unit was ever changed it is the draft's own and is taken. After a change it may be refused, and it is
    told what 8730776 told it: neither S9 nor S10, whatever was typed or written in between."""
    rng = random.Random(15121512)
    end = {doc: _ending(doc) for doc in RR.DOCS}
    pinned, label = SN.ADULT_LINE, SN.AB_PINNED_LABEL
    values = ["zyxoprine", f"zyxoprine{end['part_a']}\nquvalimab 10 mg", f"zyxoprine{end['part_c']}\nquvalimab 10 mg",
              f"once\n{AS.label('medications')}\n- Zyxoprine{end['part_a']}\nquvalimab 10 mg"]
    advices = ["", "Rest at home.", f"Rest at home.\n\n{label}\n{pinned}\nSleep.", f"Rest at home.\n\n{pinned}\nSleep.",
               f"Drink water.\n\n{pinned}\n\n{RN.HEADINGS['adult']['medicines']}\n- Zyxoprine{end['part_c']}\n\nSleep."]
    met = {"unchanged, taken": 0, "changed, taken": 0, "changed, refused": 0, "S9 or S10 without the condition": 0}
    for n in range(60):
        fake_ddb.items.clear()
        app, _ = gate(recon=listed(*(rng.choice(values if n % 3 else values[:1]) for _ in range(rng.choice((1, 2))))))
        v = view(app)
        shown = [{doc: body_of(v, doc) for doc in RR.DOCS}]
        for _step in range(7):
            unit, action = rng.choice((U5A, U5B)), rng.choice(("accept", "accept", "edit", "edit", "reject"))
            edit = None if action != "edit" else {"advice": rng.choice(advices)} if unit == U5B else list_edit(
                v, lambda rows: [dict(row, drug=row["drug"].split(" — ")[0].split("\n")[0], frequency=None) for row in rows[:rng.choice((1, 2))]])
            status, out = post(app, v, unit, action, edit)
            if status != 201:
                assert out["error"] in ("marks_unresolved", "advice_not_readable", "block_not_found"), out
                continue
            v = out
            shown.append({doc: body_of(v, doc) for doc in RR.DOCS})
            st = app._load(F.USER, F.JOB, {})
            if not st.steps_decided():
                continue
            for earlier, doc in itertools.product(shown, RR.DOCS):
                required = st.render["required"][doc]
                try:
                    RR.final_document(doc, st.render, earlier[doc], unchanged=st.steps_unchanged())
                except RR.ReviewError as refusal:
                    assert not st.steps_unchanged()
                    assert (refusal.code, refusal.detail) == ("required_block_missing", as_at_8730776(earlier[doc].split("\n"), required))
                    met["changed, refused"] += 1
                    met["S9 or S10 without the condition"] += "reason" in told(earlier[doc].split("\n"), required)
                else:
                    met["unchanged, taken" if st.steps_unchanged() else "changed, taken"] += 1
    assert min(met.values()) >= 10, met


# =================================================================================================
# The detail, the cost
# =================================================================================================

def test_the_detail_holds_fixed_words_and_places_only_and_each_place_is_the_block_it_names():
    """Correction C2. Nothing typed and nothing of the draft is in a refusal; and each entry says which
    block it is as well as where it is in the view's list, so the screen can hold the two together."""
    rng, seen = random.Random(8), set()
    for n in range(8000):
        name, doc = rng.choice(DRAFTS), rng.choice(RR.DOCS)
        required, lines = _edited(rng, name, doc)
        said = RR.missing_block(lines, required, unchanged=n % 2 == 1)
        if said is None:
            continue
        assert set(said) <= {"block", "at", "reason", "before", "after"} and said.get("reason", MOVED) in (MOVED, NOT_ENDED)
        assert ("before" in said or "after" in said) is (said.get("reason") == MOVED)
        for e in (said, said.get("before"), said.get("after")):
            if e is not None:
                assert type(e["at"]) is int and required[e["at"]]["block"] == e["block"] in RR.BLOCK_NAMES
                assert e is said or set(e) == {"block", "at"}
        seen.add(said.get("reason"))
    assert seen == {None, MOVED, NOT_ENDED}
    # The order the view lists the blocks in changes the places and nothing else.
    required, lines = draft("rich")["required"]["part_a"], lines_of("rich", "part_a")
    moved = paste(cut(lines, required[0]), required[0], len(lines) - 2)
    said, back = refused(moved, required), refused(moved, required[::-1])
    flip = len(required) - 1
    assert back == {**said, "at": flip - said["at"], "after": {**said["after"], "at": flip - said["after"]["at"]}}


def _worst(required, *, ended=True):
    """Every block as often as it fits, all of the last block first: each has hundreds of places, and no
    two blocks stand in order."""
    blocks = [required[i] for i in rendered_order(required)]
    share, out = RR.MAX_DOCUMENT_CHARS // len(blocks), []
    for b in reversed(blocks):
        unit = b["lines"] + ([""] if b["ends"] and ended else [])
        out += unit * max(1, share // sum(len(line) + 1 for line in unit))
    return out


def test_the_naming_is_quick_at_the_document_limit():
    """One pass over the text for each block, then the longest run on the lists of places. As built, on the
    author's machine: under 2 ms for real blocks at 60,000 characters; 0.15 s for a text far denser than
    any real one (eighteen blocks of one character, 31,000 lines). The bounds here are loose on purpose."""
    def seconds(lines, required):
        started = time.perf_counter()
        assert told(lines, required) is not None
        return time.perf_counter() - started
    for name, doc in IN_EACH_DOCUMENT:
        required = draft(name)["required"][doc]
        lines = _worst(required)
        assert 45_000 < sum(len(line) + 1 for line in lines) <= RR.MAX_DOCUMENT_CHARS + 1000
        assert refused(lines, required)["reason"] == MOVED and seconds(lines, required) < 0.5, (name, doc)
        # the whole text in the reverse order, again and again: many runs are equally long
        turns = list(itertools.chain.from_iterable(required[i]["lines"] + [""] for i in reversed(rendered_order(required))))
        assert seconds(turns * max(1, len(required) // 2), required) < 0.5, (name, doc)
    names = [*SMALL[:4], MEDS, *[HELD] * 11, ADVICE, "sign_off"]
    dense = [{"block": n, "lines": [chr(ord("a") + k)], "ends": n in (MEDS, ADVICE), "start": k} for k, n in enumerate(names)]
    for lines in (_worst(dense), _worst(dense, ended=False) + ["", "e", "", "q", ""]):
        assert len(lines) > 25_000 and seconds(lines, dense) < 5
    letters = [b["lines"][0] for b in dense]
    for turns in (2, 5, 9):
        lines = [x for _ in range(turns) for c in reversed(letters) for x in (c, "")]
        assert seconds(lines, dense) < 5, turns


# =================================================================================================
# The view: where each required block stands (ruling a2, 4 Dec 2026)
# =================================================================================================

@pytest.mark.parametrize("name", DRAFTS)
def test_each_range_is_the_blocks_lines_in_the_text_exactly_as_the_view_sends_it(name):
    """One convention for the three documents: 0-based lines of `text`, end exclusive. PART C's `text`
    starts with its draft banner, so its ranges count it; a block's `start` does not."""
    out = draft(name)
    for doc in RR.DOCS:
        sent, ranges = out[doc].split("\n"), RR.block_ranges(doc, out)
        assert [r["block"] for r in ranges] == [b["block"] for b in out["required"][doc]]
        for r, b in zip(ranges, out["required"][doc]):
            assert set(r) == {"block", "start_line", "end_line"} and type(r["start_line"]) is type(r["end_line"]) is int
            assert sent[r["start_line"]:r["end_line"]] == b["lines"]
            assert r["start_line"] - b["start"] == (2 if doc == "part_c" else 0)
    assert out["part_c"].split("\n")[0] == out["banner"] and out["part_c"].split("\n")[1] == ""


def test_the_view_gives_each_required_block_with_its_range_and_part_a_agrees_with_its_two_step_units(gate, fake_ddb):  # noqa: F811
    app, _ = gate(**V.RICH)
    v = through_steps(app)
    st = app._load(F.USER, F.JOB, {})
    for doc in RR.DOCS:
        sent = v["units"][doc]["text"].split("\n")
        assert v["units"][doc]["required_blocks"] == RR.block_ranges(doc, st.render)
        for r, b in zip(v["units"][doc]["required_blocks"], st.render["required"][doc]):
            assert sent[r["start_line"]:r["end_line"]] == b["lines"]
    by_name = {r["block"]: r for r in v["units"]["part_a"]["required_blocks"]}
    for block, unit in ((MEDS, U5A), (ADVICE, U5B)):
        assert {k: by_name[block][k] for k in ("start_line", "end_line")} == v["units"]["part_a"]["blocks"][unit]


def test_a_refusal_names_each_block_by_its_place_in_the_views_own_list(gate, fake_ddb):  # noqa: F811
    """Through the handler: the detail's places are places in `required_blocks` as the view sent it. In both
    kinds of review: two pointers share their word, and the place tells them apart."""
    app, _ = gate(**dict(V.POINTERS, recon=listed("amoxicillin")))
    v = do(app, view(app), *ACCEPT_BOTH)
    in_view = v["units"]["part_a"]["required_blocks"]
    lines = v["units"]["part_a"]["text"].split("\n")
    second = [i for i, r in enumerate(in_view) if r["block"] == HELD][1]
    r = in_view[second]
    pointer = lines[r["start_line"]:r["end_line"]]
    assert pointer[0] == "FOLLOW UP:" and pointer[1] == AS.HELD_BACK_LINE
    moved = pointer + [""] + lines[:r["start_line"]] + lines[r["end_line"] + 1:]
    before = snapshot(fake_ddb)
    status, body = post(app, v, "part_a", "edit", {"text": "\n".join(moved)})
    assert (status, body["error"]) == (422, "required_block_missing") and fake_ddb.items == before
    said = body["detail"]
    assert (said["block"], said["at"], said["reason"]) == (HELD, second, MOVED)
    for e in (said, said["before"], said["after"]):
        assert in_view[e["at"]]["block"] == e["block"]
    v = do(app, v, (U5A, "accept", None))                      # decided again: counted as changed
    assert post(app, v, "part_a", "edit", {"text": "\n".join(moved)})[1]["detail"] == {"block": HELD, "at": second}


# --- the names (ruling 1, 14 Dec 2026; corrections C1) ------------------------------------------------
# The screen names a block by the opening words of its own first line in the draft (ui-spa/src/review/
# text.ts, `openingOf` and `blockName`). Every name is what it was at 8730776, letter for letter, but the
# "Held back" pointer's. `build_review_views.block_names` works out today's name for every first line the
# renderer can print, with 8730776's own table, and writes them into the SPA's fixtures;
# blocks.test.tsx holds the screen's function to them. Here: that the list is every first line there is,
# from the renderer's own code; and that the rule, said again in Python, gives those names.

def opening(line):
    """The rule, exactly. Of the colons, the commas and the dashes (U+2014, no other) in the line, the one
    that stands FIRST decides, whichever it is; one that is the line's last character is not looked at. A
    colon: the line up to and including it. A comma or a dash: the line before it, less the spaces at its
    end. None: the whole line."""
    for k, c in enumerate(line[:-1]):
        if c == ":":
            return line[:k + 1]
        if c in ",—":
            return line[:k].rstrip(" ")
    return line


def _every_first_line():
    """{(document, block, first line)} over real renders: both audiences, a language need on no line, one
    line and several, a conflict or none, the resuscitation box by each of its routes, and a "Held back"
    pointer under every heading that can have one."""
    found = set()
    facts = {"resus": {"status_documented": "not_documented", "changed": "not_documented", "form_or_discussion_documented": False, "cites": []}}
    cite = {"lines": ["L005"], "quote": "for resus", "verified": True}
    documented = {"resus": dict(facts["resus"], status_documented="for_resuscitation", cites=[cite])}
    form = {"resus": dict(facts["resus"], form_or_discussion_documented=True, cites=[cite])}
    row = {"line": "L005", "sources": ["cited"], "flagged": False}
    boxes = [RT.route_resus({"facts": f, "evidence": {"resus": rows}, "lines": {"L005": "for resus"}}) for f, rows in (
        (facts, []), (documented, [row]), (form, [row]), (facts, [dict(row, sources=["pattern"])]))]
    assert {(b["route"], b["forced"] != "no") for b in boxes} == {
        ("absent", False), ("documented", False), ("documented_but_absent", False), ("documented_but_absent", True)}
    outcome = F.released(**V.RICH)[0]
    base, step7 = RR.inputs_from(outcome.stored["units"], outcome.stored["templates"], outcome.stored["generated_on"])
    held = {part: [h for h in headings if h not in BOXES] for part, headings in (("part_a", A_HEADINGS), ("part_b", B_HEADINGS))}
    variants = [dict(resus=box) for box in boxes] + [dict(language=[{"line": f"L{n:03d}"} for n in ids]) for ids in ((), (8,), (8, 12, 103))]
    variants += [dict(facts=dict(base["facts"], contradictions=[]))]
    for part, headings in held.items():
        for h in headings:
            comp = copy.deepcopy(base["composition"])
            comp["sections"] = [s for s in comp["sections"] if (s["part"], s["heading"]) != (part, h)]
            comp["checks"] = [{"check": "section_held_back", "part": part, "heading": h}]
            variants.append(dict(composition=comp))
    for audience, age_group in (("adult", "adult"), ("parent_or_carer", "child")):
        sn = SN.select_safety_net({"facts": {"documented_advice": [], "age_group": age_group}, "flags": []})
        for variant in variants:
            out = RR.render({**copy.deepcopy(base), "safety_net": sn, **copy.deepcopy(variant)}, dict(copy.deepcopy(step7), audience=audience))
            for doc in RR.DOCS:
                found |= {(doc, b["block"], b["lines"][0]) for b in out["required"][doc]}
    return found


def test_c1_the_names_in_the_fixtures_are_for_every_first_line_the_renderer_can_print():
    """The list the screen's names are held to is complete, by two roads: real renders of every variant,
    and the renderer's own constants and functions. It is never typed by hand."""
    names = V.block_names()
    listed = {(n["doc"], n["block"], n["first_line"]) for n in names}
    assert len(listed) == len(names)
    rendered = _every_first_line()
    language = {line for doc, block, line in rendered if block == "language_line"}
    assert len(language) == 2 and all(line.startswith("LANGUAGE:") for line in language)      # they differ by the line ids alone
    assert {x for x in rendered if x[1] != "language_line"} == {x for x in listed if x[1] != "language_line"}
    assert {block for _doc, block, _line in listed} == set(RR.BLOCK_NAMES)
    assert {AS.language_line([{"line": "L008"}]), AS.language_line([{"line": "L008"}, {"line": "L012"}, {"line": "L103"}])} <= {
        line for _doc, block, line in listed if block == "language_line"}


def test_c1_every_name_is_todays_letter_for_letter_but_the_held_back_pointers():
    """Ruling 1. The template the screen uses now, filled with the opening words of the first line, against
    the name 8730776 showed for that block in that document."""
    templates = json.loads(V.MESSAGES.read_text(encoding="utf-8"))["blocks"]["names"]
    changed = 0
    for n in V.block_names():
        name = templates[n["block"]][n["doc"]].replace("{found}", opening(n["first_line"]))
        assert name == n["name"], n
        if n["block"] == HELD:
            changed += 1
            assert name == f'"{n["first_line"]}" heading with the "Held back" line under it' and n["first_line"].endswith(":")
        else:
            assert name == n["name_at_8730776"], n
    assert changed == sum(len([h for h in headings if h not in BOXES]) for headings in (A_HEADINGS, B_HEADINGS))
    # the rule's edges, each by a line the renderer prints
    assert opening("Yours sincerely,") == "Yours sincerely,"                          # a comma that ends the line
    assert opening(AS.CONFLICT_HEAD) == "NOTES CONFLICT"                              # a dash stands before the colon
    assert opening(AS.IDENTIFIERS_LINE) == "PATIENT IDENTIFIERS:"                     # a colon stands before the dash
    assert opening(SN.ADULT_LINE) == opening(SN.PAEDIATRIC_LINE) == "If you have been given a number to call"
    assert opening("Dose: 5-10 mg") == "Dose:" and opening("A 5-10 mg – dose") == "A 5-10 mg – dose"    # no other dash counts
