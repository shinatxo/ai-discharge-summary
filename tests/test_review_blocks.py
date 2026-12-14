"""Which block a refused document names, and where each required block stands in the view (W10 PR B2;
ADR-013, "PR B2: the view's sentences and line ranges"). S9 and S10 are Shina's (author/CSO), 13 Dec
2026; ruling a2 is of 4 Dec; rulings 1 to 4 on the plan are of 14 Dec 2026.

WHAT IS REFUSED DOES NOT CHANGE. `missing_block` refuses exactly the final texts it refused at
8730776; what changes is the block a refusal names, the detail it carries and the sentence the screen
shows. THE CLASSES:

  S9      every required block stands somewhere in the text as a block of its own, and they are not
          all in the order they were rendered in. Named: the first block outside the longest run
          still in that order, with its nearest neighbours in the run. Detail `out_of_order`.
  S10     the medicines box or the safety-net block stands to the letter and no blank line follows
          it. Detail `no_blank_line_after`.
  today's every other refusal: the block is missing or changed. No `reason` in the detail.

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


def refused(lines, required):
    """What a refusal says of a text, asserted to be one the frozen function refuses."""
    said = RR.missing_block(lines, required)
    assert frozen_missing_block(lines, required) is not None and said is not None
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


def test_the_same_final_texts_are_refused_as_at_8730776():
    """Items 1 to 3 change which block is named and what is said of it; never whether a text is refused."""
    rng, refusals, taken = random.Random(14122026), 0, 0
    for _ in range(6000):
        name, doc = rng.choice(DRAFTS), rng.choice(RR.DOCS)
        required, lines = _edited(rng, name, doc)
        was, now = frozen_missing_block(lines, required), RR.missing_block(lines, required)
        assert (now is None) is (was is None), (name, doc, lines, was, now)
        refusals, taken = refusals + (was is not None), taken + (was is None)
    assert refusals > 1500 and taken > 1500, (refusals, taken)


def test_final_document_gives_the_same_text_or_the_same_code_as_at_8730776(monkeypatch):
    """The same at the function the handler calls, for every rule of a final text: the text that would be
    released, or the code of the refusal, with 8730776's decision in its place and with today's."""
    rng, codes = random.Random(20261214), {}
    now_fn = RR.missing_block

    def outcome(decide, doc, name, text):
        monkeypatch.setattr(RR, "missing_block", decide)
        try:
            return "taken", RR.final_document(doc, draft(name), text)
        except RR.ReviewError as exc:
            return exc.code, None
    for _ in range(4000):
        name, doc = rng.choice(DRAFTS), rng.choice(RR.DOCS)
        _required, lines = _edited(rng, name, doc)
        if rng.random() < 0.1:
            lines.insert(rng.randrange(len(lines)), rng.choice(("A note [for you].", "Take {{MEDICATIONS}}", "\x07")))
        text = "\n".join(lines)
        was = outcome(lambda found, required, *_: frozen_missing_block(found, required) and {}, doc, name, text)
        now = outcome(now_fn, doc, name, text)
        assert now == was, (name, doc, text)
        codes[now[0]] = codes.get(now[0], 0) + 1
    assert set(codes) == {"taken", "required_block_missing", "clinician_note_in_part_c", "edit_invalid"}, codes
    assert min(codes.values()) >= 20 and codes["taken"] > 800 and codes["required_block_missing"] > 800, codes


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
    below a copy of the one before it. Today's sentence stays, of the block 8730776 named."""
    assert said_of("BCADBC", 4) == ("D", None, None, None)
    assert SMALL[3] == frozen_missing_block(list("BCADBC"), small(4))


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

    def s9(self):
        """S9 AS RULED: the first block outside the longest run, with its nearest neighbours in it. Where a
        copy of the block stands between (or shares a line with) copies of them, ruling 3's one step on each
        side; where that run's sentence is untrue even so, the next longest run that names another block.
        None: S9 is true of none, and today's sentence stays."""
        tried = set()
        for run in self.longest(self.own):
            k = next(k for k in range(len(self.own)) if k not in run)
            if k in tried:
                continue
            tried.add(k)
            befores, afters = [j for j in reversed(run) if j < k], [j for j in run if j > k]
            for back, on in ((0, 0), (1, 0), (0, 1), (1, 1)):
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
        said = RR.missing_block(text, required)
        assert (said is None) is (frozen_missing_block(text, required) is None), (required, text, said)      # refused as at 8730776
        read = Read(text, required)
        if said is None or not all(read.own):
            continue
        box = read.box_to_name()
        if box is not None:                                   # S10's crossing case
            assert said["at"] == read.order[box] and said.get("reason", NOT_ENDED) == NOT_ENDED, (required, text, said)
            met["a box"] += 1
            continue
        want = read.s9()
        if want is None:
            assert said == {"block": frozen_missing_block(text, required), "at": said["at"]}, (required, text, said)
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
        said = RR.missing_block(lines, required)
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
        said = RR.missing_block(lines, required)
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
                said = RR.missing_block(text, required)
                if said is not None:
                    assert said.get("reason") == MOVED, (text, said)
                    if n < 6:                                  # (the slow half: the same check the edited drafts get)
                        assert _literally_true(text, required, said), (text, said)
                    refusals += 1
    assert refusals > 30_000, refusals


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
        while (said := RR.missing_block(lines, required)) is not None:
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
    assert RR.missing_block(lines[:end] + [""] + lines[end:], required) is None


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
        assert RR.missing_block(paste(lines, required[i], len(lines) if where == "at_the_end" else 0), required) is None
        return
    crossed = paste(lines, required[i], len(lines) if where == "at_the_end" else 0)
    assert refused(crossed, required) == {"block": box, "at": i, "reason": NOT_ENDED}
    end = place(crossed, required[i], 0 if where == "at_the_end" else 1) + len(required[i]["lines"])
    assert RR.missing_block(crossed[:end] + [""] + crossed[end:], required) is None


def test_s10_a_quotation_of_the_box_inside_the_advice_is_never_taken_for_the_box():
    """Typed advice quotes PART C's medicines box; the real box is deleted; and a line is typed straight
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


# --- ruling 2 (14 Dec 2026): the box may be the first lines of a longer, earlier one ----------------
# The clinician takes a medicine out in the medicines list, and sends the document's earlier text. The
# new box is the first lines of the old one, with the removed medicine straight under it. S10 would tell
# them to leave a blank line there, and the document would be taken with the removed medicine in it. So
# there the refusal keeps today's sentence, which points to the medicines list.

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
def test_ruling_2_only_a_line_the_box_itself_prints_keeps_todays_sentence(line, kept):
    for doc in RR.DOCS:
        required = draft("rich")["required"][doc]
        i = at_of(required, MEDS)
        said = refused(_under(lines_of("rich", doc), required[i], line), required)
        assert said == ({"block": MEDS, "at": i} if kept else {"block": MEDS, "at": i, "reason": NOT_ENDED}), (doc, line)


def test_ruling_2_holds_in_the_crossing_case_too():
    """The box where it was with a medicine typed straight under it, and a copy with a blank line out of
    order. 8730776 named a block that had not moved; now it is the box, with the sentence that points to the list."""
    for doc in RR.DOCS:
        required = draft("rich")["required"][doc]
        i = at_of(required, MEDS)
        lines = _under(lines_of("rich", doc), required[i], "- Ibuprofen 400mg PRN — NEW")
        assert refused(paste(lines, required[i], len(lines)), required) == {"block": MEDS, "at": i}


# THE DRAFT'S OWN BOX. A value the model wrote can hold a line break (W10 PR B: that entry is never confirmed
# as written, only changed or removed). Its line in the box is then two lines, and the second is of no fixed
# kind. Where the first of them ends as a medicine's line ends, the box of a list the clinician shortened is the
# first lines of the draft's. No typed value holds a line break, so no box but the draft's can be like that, and
# the review function holds the draft's box: it is compared, not guessed at.

def _ending(doc, tag="new"):
    """How a medicine's line ends in this document: the dash and the change word."""
    return f" — {RN.TAG_TEXT[tag] if doc == 'part_c' else AS.TAG_WORD[tag]}"


@pytest.mark.parametrize("field,first", [("drug", "zyxoprine"), ("frequency", "once daily")])
@pytest.mark.parametrize("doc", RR.DOCS)
def test_ruling_2_the_drafts_own_box_where_a_value_held_a_line_break(gate, fake_ddb, doc, field, first):  # noqa: F811
    """Through the handler. The model wrote two medicines into one value, the code's own line ending between
    them. The clinician keeps the first, then sends the draft's text: the second stands straight under the box."""
    written = {"drug": "zyxoprine", "dose": None, "route": None, "frequency": None, field: f"{first}{_ending(doc)}\nquvalimab 10 mg"}
    app, _ = gate(recon=dict(F.reconciliation(), reconciliation=[dict(_entry("zyxoprine", "new"), **written)]))
    v = view(app)
    e, unit = v["units"][U5A]["entries"][0], v["units"][doc]
    assert e["not_typable_fields"] == [field]
    drafted = unit["text"].split("\n")[unit["text"].count("\n") - (unit["text"][len(unit.get("banner") or ""):].lstrip("\n")).count("\n"):]
    row = dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"], **{field: first})
    for u, action, edit in ((U5A, "edit", {"discharge_status": "listed", "entries": [row]}), (U5B, "accept", None)):
        status, v = post(app, v, u, action, edit)
        assert status == 201, v
    required = draft_blocks = v["units"][doc]["required_blocks"]
    i = [b["block"] for b in required].index(MEDS)
    box = v["units"][doc]["text"].split("\n")[draft_blocks[i]["start_line"]:draft_blocks[i]["end_line"]]
    end = frozen_occurrences(drafted, box)[0] + len(box)
    assert drafted[end] == f"quvalimab 10 mg{_ending(doc)}" and not any("uvalimab" in line for line in box)
    status, out = post(app, v, doc, "edit", {"text": "\n".join(drafted)})
    assert (status, out["error"], out["detail"]) == (422, "required_block_missing", {"block": MEDS, "at": i})
    # any other line there is not the draft's: what is missing is the blank line (S10)
    typed = drafted[:end] + ["Quvalimab was stopped on the ward."] + drafted[end + 1:]
    status, out = post(app, v, doc, "edit", {"text": "\n".join(typed)})
    assert (status, out["detail"]) == (422, {"block": MEDS, "at": i, "reason": NOT_ENDED})
    # what S10 would have led to: taken, with the second medicine in it (text below the blank line is free text)
    status, out = post(app, v, doc, "edit", {"text": "\n".join(drafted[:end] + [""] + drafted[end:])})
    assert status == 201 and "quvalimab 10 mg" in out["units"][doc]["final_text"]


def test_c4_every_box_of_a_typed_list_that_is_the_first_lines_of_a_drafts_box_keeps_todays_sentence():
    """Correction C4 again, for a draft's box in which one value holds the line ending and a line break: for
    every change word, in A, B and C, wherever in the list that entry stands."""
    met = 0
    for doc, box_of, heading in (("part_a", AS.meds_box_a, AS.label("medications")), ("part_b", AS.meds_box_b, AS.label("medications")),
                                 *(("part_c", RN.medicines_box, RN.HEADINGS[a]["medicines"]) for a in RN.AUDIENCES)):
        def box(entries):
            return [heading, *box_of(dict(F.reconciliation(), reconciliation=entries)).split("\n")]
        plain = [_entry(drug, tag, dose=None, route=None, frequency=None, previous=None) for drug in ("zyxoprine", "quvalimab") for tag in AS.TAG_WORD]
        typed = {tuple(box(list(some))) for n in range(1, 4) for some in itertools.product(plain[:3] + plain[7:9], repeat=n)} | {tuple(box([e])) for e in plain}
        for tag in AS.TAG_WORD:
            broken = _entry(f"zyxoprine{_ending(doc, tag)}\nstop after 5 days", tag, dose=None, route=None, frequency=None, previous=None)
            for before, after in itertools.product(([], plain[:1], plain[7:9]), ([], plain[:1])):
                longer = box([*before, broken, *after])
                drafted = [{"block": MEDS, "lines": longer, "ends": True, "start": 0}]
                for n in range(2, len(longer)):
                    if tuple(longer[:n]) in typed:
                        required = [{"block": MEDS, "lines": longer[:n], "ends": True, "start": 0}]
                        assert RR.missing_block([*longer, ""], required, drafted) == {"block": MEDS, "at": 0}, (doc, longer, n)
                        met += longer[n].startswith("stop after 5 days")
    assert met >= 4 * len(AS.TAG_WORD), met


def _second_medicine_removed():
    """(the render before, the render after) a 5a edit that takes the second of two medicines out."""
    recon = dict(F.reconciliation(), reconciliation=[_entry("amoxicillin", "new"), _entry("zyxoprine", "new")])
    outcome = F.released(recon=recon)[0]
    generated = RR.generated_5a(outcome.stored["units"]["reconciliation"])
    first = generated["entries"][0]
    content = RR.apply_5a_edit(generated, {"discharge_status": "listed", "entries": [
        dict({f: first[f] for f in RR.VALUE_FIELDS}, entry_id=first["entry_id"])]})
    renders = []
    for c in (generated, content):
        i, step7 = RR.inputs_from(outcome.stored["units"], outcome.stored["templates"], outcome.stored["generated_on"])
        renders.append(RR.render(dict(i, reconciliation=RR.recon_for_render(i["reconciliation"], c)), step7))
    return renders


@pytest.mark.parametrize("doc", RR.DOCS)
def test_ruling_2_the_case_an_earlier_text_with_a_medicine_since_removed(doc):
    """What S10 would have led to: a blank line left under the box, and the document taken with the
    removed medicine still in it. That half is as it was (the residual of 4 Dec 2026: text below the
    blank line is free text); the sentence no longer points there."""
    before, after = _second_medicine_removed()
    earlier, required = RR.generated_body(doc, before).split("\n"), after["required"][doc]
    i = at_of(required, MEDS)
    assert "Zyxoprine" in "\n".join(earlier) and "Zyxoprine" not in RR.generated_body(doc, after)
    assert refused(earlier, required) == {"block": MEDS, "at": i}
    end = place(earlier, required[i]) + len(required[i]["lines"])
    assert earlier[end].startswith("- Zyxoprine")
    as_s10_says = "\n".join(earlier[:end] + [""] + earlier[end:])
    assert "Zyxoprine" in RR.final_document(doc, after, as_s10_says)


# THE SAFETY-NET BLOCK. Ruling 2 gives it no exception, because a longer, earlier block could never have
# it as its first lines: it always ends with the pinned line. That holds of every advice but one kind.
# Advice the clinician typed can hold the pinned line itself (tests/test_review.py, LONGER_ADVICE; the
# author's ruling of 11 Dec 2026 closed the same door for a whole document). There the shorter block IS
# the first lines of the longer one, and S10 would lead to removed advice staying in the document. So
# there, and only there, the block keeps today's sentence. (The build's reading of ruling 2, put to the
# author in the pull request.)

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


LONGER = {     # the advice before it was shortened: each holds the pinned line, so the shorter block is its first lines
    "the_label_and_the_pinned_line_then_more": f"Rest at home.\n\n{SN.AB_PINNED_LABEL}\n{SN.ADULT_LINE}\nTake double the dose if it hurts.",
    "the_pinned_line_then_more": f"Rest at home.\n\n{SN.ADULT_LINE}\nTake double the dose if it hurts.",
}


@pytest.mark.parametrize("doc,longer", [("part_a", "the_label_and_the_pinned_line_then_more"),
                                        ("part_b", "the_label_and_the_pinned_line_then_more"), ("part_c", "the_pinned_line_then_more")])
def test_the_one_safety_net_block_that_is_the_first_lines_of_a_longer_one_keeps_todays_sentence(doc, longer):
    outcome = F.released()[0]
    stored = outcome.stored["units"]["safety_net"]
    before, after = (_confirmed(outcome, safety_net=RR.safety_net_for_render(stored, a)) for a in (LONGER[longer], "Rest at home."))
    earlier, required = RR.generated_body(doc, before).split("\n"), after["required"][doc]
    i = at_of(required, ADVICE)
    assert frozen_occurrences(earlier, required[i]["lines"]) and not frozen_occurrences(earlier, required[i]["lines"], ends=True)
    assert refused(earlier, required) == {"block": ADVICE, "at": i}
    # what S10 would have led to: taken, with the removed advice in it
    end = place(earlier, required[i]) + len(required[i]["lines"])
    assert "double the dose" in RR.final_document(doc, after, "\n".join(earlier[:end] + [""] + earlier[end:]))
    # ... and a line typed under the block, in a text that holds the pinned line nowhere else, is S10's
    typed = _under(RR.generated_body(doc, after).split("\n"), required[i], "Take double the dose if it hurts.")
    assert refused(typed, required) == {"block": ADVICE, "at": i, "reason": NOT_ENDED}


def test_ruling_2_s10_is_never_said_of_an_earlier_text_sent_back_unchanged():
    """The property ruling 2 is for. In every text the screen has shown both boxes end (a blank line, or the
    end of the text). So where a box stands in an earlier one with a line straight under it, it is the first
    lines of a longer one, and that line is what the clinician has taken out since: "leave a blank line there"
    would keep it.

    Drafts with values a model could write (the code's own line ending, a line break, a heading); lists cut
    down, some to the first line of such a value; advice cut down to its first lines. The text of each state
    against the blocks of every later one, in A, B and C."""
    rng = random.Random(20261214)
    stored = F.released()[0].stored
    inputs, step7 = RR.inputs_from(stored["units"], stored["templates"], stored["generated_on"])
    advices = [a + more for a in ("Rest at home.", "Rest at home.\nDrink water.", "")
               for more in ("", f"\n\n{SN.AB_PINNED_LABEL}\n{SN.ADULT_LINE}\nSleep.", f"\n\n{SN.ADULT_LINE}\nSleep.", f"\n{SN.ADULT_LINE}")]

    def written(tag):
        return "\n".join(rng.choice(("zyxoprine", "once daily", "- tanzorid", "SAFETY NET:")) + rng.choice(("", _ending("part_a", tag), _ending("part_c", tag)))
                         for _ in range(rng.choice((1, 2, 2))))

    def cut_down(value, tag):
        first = value.split("\n")[0]
        ending = next((e for e in (_ending("part_a", tag), _ending("part_c", tag)) if first.endswith(e)), "")
        return first[:len(first) - len(ending)] if rng.random() < 0.8 else "zyxoprine"

    met = {"the draft's own line": 0, "a line the box prints": 0, "advice that holds the pinned line": 0, "taken": 0, "refused": 0}
    for _ in range(1200):
        tags = [rng.choice(list(AS.TAG_WORD)) for _ in range(rng.choice((1, 2, 3)))]
        recon = dict(F.reconciliation(), reconciliation=[
            dict(_entry(written(tag), tag, dose=None, route=None, frequency=rng.choice((None, None, written(tag))), previous=None),
                 entry_id=f"reconciliation.{k}") for k, tag in enumerate(tags)])
        generated = content = RR.generated_5a(recon)
        advice, states = None, []
        for _edit in range(4):
            sn = inputs["safety_net"] if advice is None else RR.safety_net_for_render(inputs["safety_net"], advice)
            try:
                states.append(RR.render(dict(inputs, reconciliation=RR.recon_for_render(recon, content), safety_net=sn), step7))
            except RR.ReviewError:
                break                                      # (the draft, or the typed advice, reads as two blocks: no such state)
            if rng.random() < 0.6:
                rows = [dict({f: cut_down(e[f], e["tag"]) if f in ("drug", "frequency") and e[f] else e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"])
                        for n, e in enumerate(content["entries"]) if n == 0 or rng.random() < 0.7]
                content = RR.apply_5a_edit(generated, {"discharge_status": "listed", "entries": rows})
            else:
                advice = RR.clean_advice(rng.choice(advices))
        for (earlier, now), doc in itertools.product(itertools.combinations(states, 2), RR.DOCS):
            lines, required, drafted = RR.generated_body(doc, earlier).split("\n"), now["required"][doc], states[0]["required"][doc]
            said = RR.missing_block(lines, required, drafted)
            assert said is None or said.get("reason") != NOT_ENDED, (doc, lines, said, required[said["at"]])
            met["taken" if said is None else "refused"] += 1
            for b in required:
                if b["ends"] and frozen_occurrences(lines, b["lines"]) and not frozen_occurrences(lines, b["lines"], ends=True):
                    under = lines[place(lines, b) + len(b["lines"])]
                    of_a_kind = under.startswith(("- ", "Continued unchanged: ")) or under in (AS.NOTE_STATUS_DISAGREES, RN.NOTE_STATUS_DISAGREES)
                    met["advice that holds the pinned line" if b["block"] == ADVICE else
                        "a line the box prints" if of_a_kind else "the draft's own line"] += 1
    assert min(met.values()) >= 10, met


# =================================================================================================
# The detail, the cost
# =================================================================================================

def test_the_detail_holds_fixed_words_and_places_only_and_each_place_is_the_block_it_names():
    """Correction C2. Nothing typed and nothing of the draft is in a refusal; and each entry says which
    block it is as well as where it is in the view's list, so the screen can hold the two together."""
    rng, seen = random.Random(8), set()
    for _ in range(5000):
        name, doc = rng.choice(DRAFTS), rng.choice(RR.DOCS)
        required, lines = _edited(rng, name, doc)
        said = RR.missing_block(lines, required)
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
        assert RR.missing_block(lines, required) is not None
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
    """Through the handler: the detail's places are places in `required_blocks` as the view sent it."""
    app, _ = gate(**V.POINTERS)
    v = through_steps(app)
    listed = v["units"]["part_a"]["required_blocks"]
    lines = v["units"]["part_a"]["text"].split("\n")
    second = [i for i, r in enumerate(listed) if r["block"] == HELD][1]
    r = listed[second]
    pointer = lines[r["start_line"]:r["end_line"]]
    assert pointer[0] == "FOLLOW UP:" and pointer[1] == AS.HELD_BACK_LINE
    moved = pointer + [""] + lines[:r["start_line"]] + lines[r["end_line"] + 1:]
    before = snapshot(fake_ddb)
    status, body = post(app, v, "part_a", "edit", {"text": "\n".join(moved)})
    assert (status, body["error"]) == (422, "required_block_missing") and fake_ddb.items == before
    said = body["detail"]
    assert (said["block"], said["at"], said["reason"]) == (HELD, second, MOVED)
    for e in (said, said["before"], said["after"]):
        assert listed[e["at"]]["block"] == e["block"]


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
