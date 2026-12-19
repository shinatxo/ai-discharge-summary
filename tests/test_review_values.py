"""A value the draft wrote, at the review boundary (W10 PR B; ADR-013, "PR B: a value the draft
wrote"). The rules R1-R6 and the nine rulings on the plan are Shina's (author/CSO), 13 Dec 2026.

THE CLASS. The model writes values (a medicine's six text fields, the quotes that become the
safety-net advice) and prose. A value it wrote can hold what a clinician could never have typed
into the same box: a square bracket, a brace, a tab, a line break, another hidden character, too
many characters, or the pipeline's own wording for a note to the clinician. Before this, such a
value could be confirmed as written and reach PART A, B and C.

  R1  one function decides what can be typed (`typed_faults`); the typed check and the check on a
      generated value are the same call.
  R2  a generated 5a entry that fails gets a review mark (`not_typable`): never confirmed, only
      changed or removed. The draft's advice that fails cannot be accepted (`advice_not_typable`).
  R3  the flag wording is one list, built from the pipeline's constants; a drift test.
  R4  PART C's final text holds no square bracket and none of the flag wording.
  R5  a document edit may keep a tab anywhere, and another control character only where the draft
      of that document already holds that character.
  R6  the medicines box and the safety-net block each stand exactly once in every document, counted
      outside the other of the two; a draft whose model prose copies one is closed at load.

Every fixture is invented (tests/review_fixture.py).
"""

from __future__ import annotations

import ast
import copy
import json
import unicodedata
from pathlib import Path

import pytest

import review_fixture as F
from test_review import (  # noqa: F401  (gate is a fixture)
    FLIP_TIME, U5A, U5B, _body_of, _clean_entries, _recon, _refused_everywhere, _review, _same_on_the_next_read,
    _store_review, _with_lines_inside, call, changed, confirm_all, gate, post, snapshot, through_steps, view)

import review_render as RR  # noqa: E402  (review_fixture put src/generate on the path)
from pipeline import assemble as AS  # noqa: E402
from pipeline import compose as CP  # noqa: E402
from pipeline import render as RN  # noqa: E402
from pipeline import route as RT  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PIPELINE = ROOT / "src" / "generate" / "pipeline"
FIELDS = ("drug", "dose", "route", "frequency", "previous_dose", "previous_frequency")
MARK = "not_typable"
CLOSED = "These drafts cannot be reviewed or released. Start a new generation, or write the documents by hand."


def code(fn, *a, **k):
    with pytest.raises(RR.ReviewError) as e:
        fn(*a, **k)
    return e.value.code


def refusal(fn, *a, **k):
    with pytest.raises(RR.ReviewError) as e:
        fn(*a, **k)
    return e.value.code, e.value.detail


def laid_out(**kw):
    """(8a's input, step 7's output, the outcome) of an invented generation, as the review reads them."""
    outcome, _notes, _trace = F.released(**kw)
    s = outcome.stored
    i, step7 = RR.inputs_from(s["units"], s["templates"], s["generated_on"])
    return copy.deepcopy(i), copy.deepcopy(step7), outcome


# =================================================================================================
# R3: the flag wording
# =================================================================================================
# The list as ruled: Cowork's seventeen, and the four the plan named and the author took in (ruling
# 4). Written out here from the pipeline's own constants, so the list in review_render.py is held to
# the ruling and not to itself.

def bare(note: str) -> str:
    """A note with its outer bracket or parenthesis removed."""
    note = note.strip()
    if note[:1] in "[(":
        note = note[1:]
    if note[-1:] in "])":
        note = note[:-1]
    return note


WORDING = {
    "render.NOTE_CONFLICT": RN.NOTE_CONFLICT,
    "render.NOTE_INFERRED": RN.NOTE_INFERRED,
    "render.NOTE_UNVERIFIED": RN.NOTE_UNVERIFIED,
    "render.NOTE_FAILSAFE": RN.NOTE_FAILSAFE,
    "render.NOTE_STATUS_DISAGREES": RN.NOTE_STATUS_DISAGREES,
    "render.STATUS_LINES.not_documented": RN.STATUS_LINES["not_documented"],
    "render.STATUS_LINES.referenced_not_listed": RN.STATUS_LINES["referenced_not_listed"],
    "render.REVIEW_STATUS_LINES.not_documented": RN.REVIEW_STATUS_LINES["not_documented"],
    "render.REVIEW_STATUS_LINES.referenced_not_listed": RN.REVIEW_STATUS_LINES["referenced_not_listed"],
    "assemble.INFERRED_MARK": AS.INFERRED_MARK,
    "assemble.STATUS_INCONSISTENT": AS.STATUS_INCONSISTENT,
    "assemble.UNVERIFIED_MARK": AS.UNVERIFIED_MARK,
    "assemble.FAILSAFE_MARK": AS.FAILSAFE_MARK,
    "assemble.NOT_EXTRACTED": AS.NOT_EXTRACTED,
    "assemble.NOTE_CONFLICT": AS.NOTE_CONFLICT,
    "assemble.NOTE_INFERRED": AS.NOTE_INFERRED,
    "assemble.NOTE_STATUS_DISAGREES": AS.NOTE_STATUS_DISAGREES,
    "assemble.C_UNVERIFIED_NOTE": AS.C_UNVERIFIED_NOTE,
    "assemble.C_BANNER": AS.C_BANNER.split("{", 1)[0],          # the banner's opening: before its first placeholder
    "assemble.MED_STATUS.not_documented": AS.MED_STATUS["not_documented"],
    "assemble.MED_STATUS.referenced_not_listed": AS.MED_STATUS["referenced_not_listed"],
    "assemble.REVIEW_MED_STATUS.not_documented": AS.REVIEW_MED_STATUS["not_documented"],
    "assemble.REVIEW_MED_STATUS.referenced_not_listed": AS.REVIEW_MED_STATUS["referenced_not_listed"],
    "route.FLAGGED_NOT_QUOTED": RT.FLAGGED_NOT_QUOTED,
    "compose.HELD_MARK": CP.HELD_MARK,
}
# THE MATCH (the author's ruling 2 on Codex round 1, as revised on 13 Dec 2026 at about 18:00):
# LETTERS AND DIGITS ONLY. A text and each entry of the list are put in one form - Unicode NFKC,
# then casefold, then only the characters for which str.isalnum() is true, in order - and a text
# holds a note when the note's form is a substring of the text's form. Every other character is
# ignored, inside a word or between words: a space, a punctuation mark, a dash, a control character,
# a format character. (What is kept is said of the characters AFTER NFKC and casefold: "™" is kept as
# "tm", and U+0345, a combining mark, as the Greek iota casefold makes of it.) Why the design changed and not the patch: the first rule listed seven dashes and missed
# U+2011; the second (1f2c043) removed format characters and folded Unicode's dashes and white
# space, and still let "veri\x1ffied" through, because Python counts U+001F as white space.
DASHES = [c for c in map(chr, range(0x110000)) if unicodedata.category(c) == "Pd"] + ["\u2212"]
CONTROLS_ALL = [chr(c) for c in range(0x110000) if unicodedata.category(chr(c)) == "Cc"]
FORMAT_CHARACTERS = {"a_zero_width_space": "\u200b", "a_soft_hyphen": "\u00ad", "a_word_joiner": "\u2060",
                     "a_zero_width_joiner": "\u200d", "a_byte_order_mark": "\ufeff"}
DASH_LOOKALIKES = {"a_box_drawing_line": "\u2500", "a_hyphen_bullet": "\u2043", "a_heavy_minus": "\u2796",
                   "a_modifier_minus": "\u02d7", "an_underscore": "_", "a_tilde": "~", "a_bullet": "\u2022"}
OTHER_PUNCTUATION = [",", ".", ":", ";", "/", "|", "...", "\u2026", "\u00b7", "*", "=", "->", "(", ")", "'", '"', "!"]


def wide(text: str) -> str:
    """`text` in full-width forms: each ASCII character but the space as its full-width twin, and
    the space as the ideographic space."""
    return "".join(chr(ord(c) + 0xFEE0) if 0x21 <= ord(c) <= 0x7E else "\u3000" if c == " " else c for c in text)


def letters_and_digits(text: str) -> str:
    """The form, written again here from the ruling's words."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def test_the_flag_wording_list_is_the_ruled_constants_each_without_its_outer_brackets():
    assert len(WORDING) == 25
    assert dict(RR.FLAG_WORDING) == {name: bare(text) for name, text in WORDING.items()}
    assert len(RR.FLAG_WORDING) == 25 and len({text for _name, text in RR.FLAG_WORDING}) == 25
    for _name, text in RR.FLAG_WORDING:
        assert text == text.strip() and text[0] not in "[(" and text[-1] not in "])"
    # none is short enough to be met in ordinary words: the shortest is "notes disagree — confirm",
    # twenty letters in the form the match reads; and no two entries have the same form
    forms = [letters_and_digits(text) for _name, text in RR.FLAG_WORDING]
    assert min(forms, key=len) == "notesdisagreeconfirm" and len(set(forms)) == 25
    assert all(form.isascii() and form.isalnum() and form == form.lower() for form in forms)


def test_the_match_reads_letters_and_digits_only_and_the_list_is_put_in_the_same_form():
    assert RR.match_form("  (Source\u00a0NOT\tveri\u00adfied \u2014\u200b check\n the  notes) ") == "sourcenotverifiedcheckthenotes"
    assert RR.match_form(wide("Source not verified - check the notes")) == "sourcenotverifiedcheckthenotes"
    assert RR.match_form("Dose: 2.5 mg, twice-daily [x3] \u00bd") == "dose25mgtwicedailyx312"
    assert RR.match_form("") == RR.match_form(" \t\n-\u2014[]{}()") == ""
    for text in ("A\u2011B  \u00adc", "Stra\u00dfe", "\ufb01ne", "x" * 50):
        assert RR.match_form(RR.match_form(text)) == RR.match_form(text) == letters_and_digits(text)
    for name, note in RR.FLAG_WORDING:
        assert RR.flag_wording_in(note) and name in RR.flag_wording_in(note)
        assert name in RR.flag_wording_in(RR.match_form(note))            # the form of a note holds the note


def _forms(note: str) -> dict:
    """The ways a value can hold a note and still hold it."""
    text = bare(note)
    forms = {
        "bare": text,
        "as_printed": note,
        "inside_a_value": "Take as before " + text + " daily",
        "in_capitals": text.upper(),
        "in_small_letters": text.lower(),
        "with_wide_spaces": text.replace(" ", "   "),
        "with_other_white_space": text.replace(" ", " \u00a0\u2003"),
        "across_a_line_break": text.replace(" ", "\n", 2),
        "with_no_space_at_all": text.replace(" ", ""),
        "in_full_width_forms": wide(text),
        "in_full_width_capitals": wide(text.upper()),
    }
    for dash in DASHES:                                            # in place of the note's own dash, if it has one
        forms[f"with_dash_U+{ord(dash):04X}"] = text.replace("\u2014", dash)
    for name, c in DASH_LOOKALIKES.items():
        forms["with_" + name] = text.replace("\u2014", c) if "\u2014" in text else text.replace(" ", f" {c} ", 1)
    for n, mark in enumerate(OTHER_PUNCTUATION):                   # other punctuation in place of the note's own
        forms[f"with_other_punctuation_{n}"] = "".join(mark if not c.isalnum() and not c.isspace() else c for c in text) + mark
        forms[f"with_punctuation_between_the_words_{n}"] = text.replace(" ", f" {mark} ")
    return forms


@pytest.mark.parametrize("name", sorted(WORDING))
def test_a_value_holds_a_note_whatever_its_case_its_width_its_spacing_its_dashes_and_its_punctuation(name):
    forms = _forms(WORDING[name])
    assert len(forms) == 11 + len(DASHES) + len(DASH_LOOKALIKES) + 2 * len(OTHER_PUNCTUATION)
    for form, value in forms.items():
        assert name in RR.flag_wording_in(value), (name, form)


def test_every_unicode_dash_and_the_minus_sign_is_ignored_and_so_is_no_dash_at_all():
    assert len(DASHES) == 27 and len(set(DASHES)) == 27
    assert {"-", "\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015", "\u2212", "\ufe58", "\uff0d"} <= set(DASHES)
    for dash in DASHES + list(DASH_LOOKALIKES.values()) + ["", " ", "  "]:
        assert "assemble.UNVERIFIED_MARK" in RR.flag_wording_in(f"source not verified {dash} check the notes"), repr(dash)
        assert "assemble.UNVERIFIED_MARK" in RR.flag_wording_in(f"source not verified{dash}check the notes"), repr(dash)
    assert RR.flag_wording_in("to be confirmed - source not verified") == ["render.NOTE_UNVERIFIED"]


@pytest.mark.parametrize("name", sorted(WORDING))
def test_no_control_character_hides_a_note_inside_a_word_or_between_two_words(name):
    """Every control character (category Cc), the ones Python counts as white space among them:
    U+001C to U+001F, U+0085, the vertical tab and the form feed. At 1f2c043 one of those inside a
    word made two words of it, and the note was not matched."""
    assert len(CONTROLS_ALL) == 65 and {"\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x1f", "\x85", "\x00", "\x7f"} <= set(CONTROLS_ALL)
    text = bare(WORDING[name])
    first, rest = text.split(" ", 1)
    for c in CONTROLS_ALL:
        inside = text[:3] + c + text[3:]                      # inside the first word
        last = text[:-2] + c + text[-2:]                      # inside the last
        beside = first + c + " " + rest                       # between two words, beside the space
        instead = first + c + rest                            # between two words, in place of the space
        every = c.join(text)                                  # after every character
        for form in (inside, last, beside, instead, every):
            assert name in RR.flag_wording_in(form), (name, hex(ord(c)))


@pytest.mark.parametrize("name", sorted(WORDING))
def test_no_format_character_hides_a_note_inside_a_word_or_in_place_of_a_space(name):
    text = bare(WORDING[name])
    first, rest = text.split(" ", 1)
    for label, c in FORMAT_CHARACTERS.items():
        assert unicodedata.category(c) == "Cf"
        forms = (text[:3] + c + text[3:], first + c + " " + rest, first + c + rest, text.replace(" ", c), c.join(text))
        for form in forms:
            assert name in RR.flag_wording_in(form), (name, label)


def test_codex_a_tab_and_a_non_breaking_hyphen_inside_the_note():
    """Codex round 1 on PR #25, P1 2: "(source not verified\t‑ check the notes)", with a real tab
    and U+2011. The head at 9abdca6 took it as PART C's text and released it."""
    value = "(source not verified\t\u2011 check the notes)"
    assert RR.flag_wording_in(value) == ["assemble.UNVERIFIED_MARK"]
    _i, _step7, out = _clean_render()
    typed = out["c_body"].replace(PROSE_C, PROSE_C + " " + value)
    assert code(RR.final_document, "part_c", out, typed) == "clinician_note_in_part_c"
    assert "flag_wording" in RR.typed_faults(value, max_chars=120, newline=False)


@pytest.mark.parametrize("c", ["\x1f", "\x1c", "\x85", "\x0b", "\x0c", "\x07", "\x00", "\x7f"])
def test_the_leak_at_1f2c043_a_control_character_inside_a_word_of_a_note_in_part_cs_text(c):
    """"source not veri<U+001F>fied — check the notes" in PART C's final text was not matched at
    1f2c043. A typed document may keep a control character its draft holds (R5), so it could be
    typed there; and model prose that holds it could be accepted as rendered."""
    note = "source not veri" + c + "fied \u2014 check the notes"
    assert RR.flag_wording_in(note) == ["assemble.UNVERIFIED_MARK"]
    i, step7, _ = laid_out(**_with_a_hidden_character(c))
    out = RR.render(i, step7)
    assert c in out["c_body"]
    typed = out["c_body"].replace(PROSE_C, PROSE_C + " " + note)
    assert code(RR.final_document, "part_c", out, typed) == "clinician_note_in_part_c"
    # ... and written by the model into PART C's prose, it stops the accept
    step7["sections"][1]["text"] = PROSE_C + " " + note
    out = RR.render(i, step7)
    assert code(RR.final_document, "part_c", out, None) == "clinician_note_in_part_c"


# THE RESIDUAL, as one class (the author's ruling 4 on Codex re-check 1 on PR #25, 13 Dec 2026, about
# 18:50; recorded in ADR-013 and the pull request, and not fixed). The match keeps the characters for
# which str.isalnum() is true after NFKC and casefold. So it does not see through a character that is
# KEPT - a letter or a digit, or one that NFKC or casefold turns into letters or digits - inserted into
# a note's wording or put in place of its letters. Closing it needs Unicode's confusable-skeleton data
# (UTS #39), for later. (Worded again after Codex re-check 2 on PR #25, P3 3: casefold too.)
RESIDUALS = {
    # in place of a note's letters
    "a_cyrillic_letter_that_looks_latin": "sоurce not verified — check the notes",
    "a_greek_letter_that_looks_latin": "source not verified — check the nοtes",
    "a_digit_standing_for_a_letter": "s0urce not verified — check the notes",
    "the_digit_one_standing_for_a_letter": "source not ver1f1ed — check the notes",
    "a_latin_letter_with_an_accent": "sóurce not verified — check the notes",
    # inserted into a note's wording: letters that look like a dash
    "a_letter_that_looks_like_a_dash_the_katakana_long_mark": "source not verified ー check the notes",
    "a_letter_that_looks_like_a_dash_the_cjk_one": "source not verified 一 check the notes",
    # inserted: a symbol NFKC expands into letters or digits (Codex's first example)
    "codex_a_trade_mark_sign_which_nfkc_makes_tm": "source not verified ™ check the notes",
    "a_circled_digit_which_nfkc_makes_a_digit": "source not verified ① check the notes",
    "a_unit_sign_which_nfkc_makes_letters": "source not verified ㎎ check the notes",
    # inserted: blank letters, the Hangul fillers (Codex's second example is U+1160)
    "codex_a_hangul_filler_inside_a_word": "source not veriᅠfied — check the notes",
    "a_hangul_filler_between_two_words": "source notᅠ verified — check the notes",
    "the_hangul_choseong_filler": "source not veriᅟfied — check the notes",
    "the_hangul_filler_of_the_compatibility_block": "source not veriㅤfied — check the notes",
    "the_half_width_hangul_filler": "source not veriﾠfied — check the notes",
    # inserted: the two characters that only CASEFOLD makes letters (Codex re-check 2 on PR #25, P3 3). Neither
    # is kept by NFKC alone: U+0345 is a combining mark, and NFKC takes U+037A apart into a space and U+0345.
    "codex_a_combining_mark_that_casefold_makes_an_iota": "source not veri\u0345fied — check the notes",
    "a_spacing_mark_that_nfkc_and_casefold_make_an_iota": "source not veri\u037afied — check the notes",
}


@pytest.mark.parametrize("name", sorted(RESIDUALS))
def test_recorded_and_not_fixed_what_the_match_does_not_see(name):
    value = RESIDUALS[name]
    assert RR.flag_wording_in(value) == []
    # each is of the one class: the form the match reads holds something the note's form does not
    assert RR.match_form(value) != RR.match_form("source not verified — check the notes")
    assert all(c.isalnum() for c in RR.match_form(value))


def test_the_match_keeps_exactly_the_characters_isalnum_is_true_of_after_nfkc_and_casefold():
    """What the docstring, ADR-013 and the README claim, to the letter. NOT "ignores every symbol": a
    symbol that NFKC turns into letters or digits is kept as those letters or digits. And not "after
    NFKC" alone: casefold makes a letter of two characters NFKC does not."""
    only_by_casefold = []
    kept, ignored, expanded = 0, 0, 0
    for cp in range(0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        c = chr(cp)
        want = "".join(x for x in unicodedata.normalize("NFKC", c).casefold() if x.isalnum())
        assert RR.match_form(c) == want, hex(cp)
        after_nfkc = any(x.isalnum() for x in unicodedata.normalize("NFKC", c))
        assert want or not after_nfkc, hex(cp)                     # casefold takes nothing away that NFKC leaves
        only_by_casefold += [cp] if want and not after_nfkc else []
        kept, ignored = kept + bool(want), ignored + (not want)
        expanded += bool(want) and not c.isalnum()
    assert kept > 130_000 and ignored > 900_000
    assert expanded > 100                                         # symbols and marks that NFKC makes letters or digits of
    assert only_by_casefold == [0x345, 0x37A] and RR.match_form("\u0345") == RR.match_form("\u037a") == "\u03b9"
    assert RR.match_form("™") == "tm" and not "™".isalnum()
    for filler in "ᅟᅠㅤﾠ":
        assert RR.match_form(filler) != "" and filler.isalnum()


def test_every_place_that_says_what_the_match_keeps_says_it_of_nfkc_and_casefold():
    """Codex re-check 2 on PR #25, P3 3: the docstring, the README and ADR-013 said "after NFKC", and of two
    characters that was untrue. The three are held to one wording, and to none of the old ones."""
    texts = {"match_form": RR.match_form.__doc__, "README": (PIPELINE.parent / "README.md").read_text(encoding="utf-8"),
             "ADR-013": (ROOT / "docs" / "adr" / "ADR-013-review-gate.md").read_text(encoding="utf-8")}
    for name, text in texts.items():
        flat = " ".join(text.split())
        assert "for which `str.isalnum()` is true after NFKC and casefold" in flat, name
        for old in ("neither a letter nor a digit after NFKC", "NEITHER A LETTER NOR A DIGIT AFTER NFKC", "or that NFKC turns into letters or digits"):
            assert old not in flat, (name, old)


NOT_A_NOTE = [     # ordinary clinical text that shares some of a note's words, but not the whole sequence
    "", "500mg", "TDS", "one tablet twice a day \u2014 with food", "Not documented", "check the notes", "source not verified",
    "to be confirmed", "confirm", "inferred", "notes disagree", "held back", "as required (max 8 in 24 hours)",
    "Source of the infection not verified on imaging; check the wound daily.",
    "The notes were checked and the source of the bleeding was verified at endoscopy.",
    "Dose to be confirmed by the renal team once the level is back.",
    "The patient disagrees with the notes; confirmed with her daughter.",
    "Inferred from the history; not documented in the ED notes, later confirmed by the GP.",
    "Check before handing over to the night team: part of this plan depends on the scan.",
    "Discharge medicines: paracetamol 1g QDS; not documented: any allergy.",
    "Not extracted \u2014 the tooth was left in place; check with the dental notes.",
    "Flagged by the ward pharmacist, not by an automatic check.",
    "Held back from discharge until shown how to use the inhaler.",
    "The line above the drip site and the medicines below it were checked.",
    "Medicines: recorded in these notes. Add them to the leaflet before it is given? Done.",
    "DRAFT FOR CLINICIAN REVIEW", "notes disagreed \u2014 confirm", "to be confirmed \u2014 source verified",
    SN.ADULT_LINE, SN.PAEDIATRIC_LINE, SN.AB_PINNED_LABEL,
]


@pytest.mark.parametrize("value", NOT_A_NOTE)
def test_ordinary_clinical_text_that_shares_some_of_a_notes_words_is_not_matched(value):
    assert RR.flag_wording_in(value) == []
    assert RR.typed_faults(value, max_chars=RR.MAX_ADVICE_CHARS, newline=True) == []


@pytest.mark.parametrize("value,name", [
    ("The notes disagree. Confirm the dose with the GP.", "assemble.NOTE_CONFLICT"),
    ("Source not verified; check the notes on the ward.", "assemble.UNVERIFIED_MARK"),
    ("source not verified check the notes", "assemble.UNVERIFIED_MARK"),
    ("source not verified \u2014check the notes", "assemble.UNVERIFIED_MARK"),
    ("See the footnotes: disagree? Confirm with the pharmacist.", "assemble.NOTE_CONFLICT"),
    ("Not extracted. Check the notes.", "assemble.NOT_EXTRACTED"),
    ("notes disagree \u2014 confirmed", "assemble.NOTE_CONFLICT"),          # the note, and more letters after it
])
def test_the_cost_a_text_that_repeats_a_notes_words_in_order_is_refused(value, name):
    """Recorded in ADR-013 and the pull request. With only characters that the match does not keep
    between them - and even where the sequence starts inside a longer word - a note's words in
    order are the note. S4, S5 and S7 stay true of the refusal: each says "wording this system adds
    to flag something for you"."""
    assert RR.flag_wording_in(value) == [name]
    assert RR.typed_faults(value, max_chars=120, newline=False) == ["flag_wording"]
    assert code(RR.clean_advice, value) == "edit_invalid"
    _i, _step7, out = _clean_render()
    typed = out["c_body"].replace(PROSE_C, PROSE_C + " " + value)
    assert code(RR.final_document, "part_c", out, typed) == "clinician_note_in_part_c"


WIDE_BRACKETS = {"a_full_width_opening_square_bracket": "\uff3b", "a_full_width_closing_square_bracket": "\uff3d",
                 "a_full_width_opening_brace": "\uff5b", "a_full_width_closing_brace": "\uff5d",
                 "a_vertical_opening_square_bracket": "\ufe47", "a_small_closing_brace": "\ufe5c"}


@pytest.mark.parametrize("name", sorted(WIDE_BRACKETS))
def test_a_bracket_or_a_brace_in_another_width_is_one_in_a_field_and_in_the_advice(name):
    """Ruling 2: the bracket and brace check of the typed check reads the NFKC form."""
    c = WIDE_BRACKETS[name]
    assert unicodedata.normalize("NFKC", c) in "[]{}"
    assert RR.typed_faults("5mg " + c + "check", max_chars=120, newline=False) == ["bracket_or_brace"]
    assert refusal(RR._text_field, "5mg " + c, 2, "dose", False) == ("edit_invalid", {"entry": 2, "field": "dose"})
    assert RR.advice_faults("See " + c + " the leaflet") == ["bracket_or_brace"]
    assert code(RR.clean_advice, "See " + c + " the leaflet") == "edit_invalid"
    # and so a value the draft wrote with one carries the review's mark
    g = RR.generated_5a(recon_with("dose", "5mg " + c, marked=False))
    assert g["entries"][0]["marks"] == [MARK]


@pytest.mark.parametrize("c", ["\uff3b", "\uff3d", "\ufe47", "\ufe48"])
def test_s7_a_square_bracket_in_another_width_in_part_cs_final_text(c):
    """Ruling 2: PART C's bracket check reads the NFKC form. (A brace is not refused in a document,
    in any width: the document rule is double braces, and it is unchanged.)"""
    _i, _step7, out = _clean_render()
    typed = out["c_body"].replace(PROSE_C, PROSE_C + " " + c + "checked")
    assert code(RR.final_document, "part_c", out, typed) == "clinician_note_in_part_c"
    for doc in ("part_a", "part_b"):                               # never asked of PART A or PART B
        text = out[doc].replace("1 week", "1 week " + c)
        assert RR.final_document(doc, out, text) == text
    wide_braces = out["c_body"].replace(PROSE_C, PROSE_C + " \uff5bx\uff5d")
    assert RR.final_document("part_c", out, wide_braces) == wide_braces


def test_no_list_entry_is_in_the_fixed_text_of_a_part_c_required_block():
    """Ruling 4: the list holds no text that a released PART C must keep. It is checked against
    values and against PART C's final text only, never against PART A or PART B."""
    fixed = [SN.ADULT_LINE, SN.PAEDIATRIC_LINE, RN.STATUS_LINES["none_required"], RN.REVIEW_STATUS_LINES["none_required"]]
    for audience in RN.AUDIENCES:
        fixed += [RN.TRANSLATION_HEADER[audience], RN.TITLES[audience]] + list(RN.HEADINGS[audience].values())
    fixed += list(RN.TAG_TEXT.values()) + list(RN.FREQUENCY.values()) + list(RN.ROUTE.values())
    assert len(fixed) > 30
    for text in fixed:
        assert RR.flag_wording_in(text) == [], text
    assert RR.flag_wording_in("\n".join(fixed)) == []


# --- the drift test ---------------------------------------------------------------------------------
# CRITERION (the author's ruling on the plan; tightened by his ruling 4 on Codex round 1; and by his
# ruling 2 on Codex re-check 1, 13 Dec 2026, about 18:50). EVERY module-level string of render.py
# and assemble.py - by itself, or as a key or a value inside a tuple, a list, a set or a dict at any
# depth, or one the file imports by name - is either
#   on the list:    a constant FLAG_WORDING was built from, to the letter; or
#   excluded:       written down in review_render.FLAG_WORDING_EXCLUDED BY ITS PLACE AND ITS EXACT
#                   VALUE, a table's members one by one, under its constant's reason.
# There is no filter on spaces or length, and NO EXCLUSION BY RULE: a lower-case word may be an
# identifier or an instruction ("confirm"), and no rule tells them apart. So a new string, a new
# member of an excluded table, or a changed value fails here until someone classifies it.
# "Module-level" is every name the file binds in the module: at the top, or in an `if`, a `for`, a
# `while`, a `try`, a `with` or a `match`, at any depth (Codex re-check 2 on PR #25); and in whatever
# Python evaluates when the module RUNS A DEFINITION: a default, a decorator, a class's bases and
# keywords, an annotation unless the file postpones them (Codex round 1 on PR #26, finding 8). Never in
# the body of a function, a class or a lambda. In a definition a string is read where it is written, too,
# whether or not a name holds it. A name bound only in a branch that did not run has no value to read:
# the name itself fails the test.
# Outside the test, and recorded: a note written inline in a function body; a compiled pattern; a
# docstring.

MODULES = {"render": (RN, PIPELINE / "render.py"), "assemble": (AS, PIPELINE / "assemble.py")}


_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)          # what their bodies bind is not the module's
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)          # nor is a comprehension's loop name


def _run_with_the_definition(node, postponed: bool) -> list[ast.AST]:
    """The expressions Python evaluates when the module runs a definition: never its body. `postponed`: the
    file has `from __future__ import annotations`, and evaluates no annotation."""
    if isinstance(node, ast.ClassDef):
        return [*node.decorator_list, *node.bases, *(k.value for k in node.keywords)]
    a = node.args
    run = [d for d in (*a.defaults, *a.kw_defaults) if d is not None]
    if isinstance(node, ast.Lambda):
        return run
    given = [x.annotation for x in (*a.posonlyargs, *a.args, a.vararg, *a.kwonlyargs, a.kwarg) if x is not None]
    return [*node.decorator_list, *run, *(() if postponed else (x for x in (*given, node.returns) if x is not None))]


def run_by_the_module(path: Path):
    """(a node, is it inside a comprehension, the name of the definition it is run with, or None) for every
    node Python runs when it imports the file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    postponed = any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names)
                    for n in tree.body)

    def walk(node, comprehension, definition):
        if isinstance(node, _DEFINITIONS):
            for expression in _run_with_the_definition(node, postponed):
                yield from walk(expression, comprehension, definition or getattr(node, "name", "lambda"))
            return
        yield node, comprehension, definition
        for child in ast.iter_child_nodes(node):
            if not (postponed and isinstance(node, ast.AnnAssign) and child is node.annotation):
                yield from walk(child, comprehension or isinstance(node, _COMPREHENSIONS), definition)
    yield from walk(tree, False, None)


def module_level_names(path: Path) -> list[str]:
    """Every name the file binds in the module (not the modules it imports whole), once each."""
    names = []
    for node, comprehension, _definition in run_by_the_module(path):
        if isinstance(node, ast.ImportFrom):
            names.extend(a.asname or a.name for a in node.names)
        elif isinstance(node, ast.NamedExpr):                  # `:=` binds in the module even inside a comprehension
            names.append(node.target.id)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and not comprehension:
            names.append(node.id)                              # an assignment of any kind, a `for` or a `with` target
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            names.append(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.append(node.rest)
    return list(dict.fromkeys(names))


def written_in_definitions(label: str, path: Path) -> dict:
    """{"<file>.<<definition>>.<n>": text} for every string written in what a definition is run with. No name
    need hold it: a default is kept by the function, and a decorator's argument by whoever took it."""
    found: dict = {}
    for node, _comprehension, definition in run_by_the_module(path):
        if definition and isinstance(node, ast.Constant) and isinstance(node.value, str):
            n = sum(place.startswith(f"{label}.<{definition}>.") for place in found)
            found[f"{label}.<{definition}>.{n}"] = node.value
    return found


def strings_in(value, place: str):
    """(place, string) for every string, each at a place of its own: the value itself; a value of
    a dict at "<place>.<key>" and its key at "<place>.<key>:key", a string inside a key below that; a
    member of a tuple or a list at "<place>.<index>"; a member of a set at "<place>.<member>"."""
    if isinstance(value, str):
        yield place, value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from strings_in(key, f"{place}.{key}:key")
            yield from strings_in(inner, f"{place}.{key}")
    elif isinstance(value, (tuple, list)):
        for n, inner in enumerate(value):
            yield from strings_in(inner, f"{place}.{n}")
    elif isinstance(value, (set, frozenset)):
        for inner in sorted(value, key=repr):
            yield from strings_in(inner, f"{place}.{inner}")


def strings_of(label: str, names, namespace: dict) -> dict:
    found = {}
    for name in names:
        for place, text in strings_in(namespace.get(name), f"{label}.{name}"):
            assert place not in found, place                   # each string has a place of its own
            found[place] = text
    return found


def on_the_list(text: str) -> bool:
    """Is this string a constant the list was built from, to the letter? (The banner is on the list
    by its opening: the text before its first placeholder.)"""
    listed = {note for _name, note in RR.FLAG_WORDING}
    return bare(text) in listed or bare(text.split("{", 1)[0]) in listed


def unclassified(label: str, names, namespace: dict, written: dict | None = None) -> list[str]:
    """The places of the strings nobody has classified. `written`: the strings of `written_in_definitions`."""
    excluded = RR.excluded_strings()
    unread = [f"{label}.{name}" for name in names if name not in namespace]        # bound in a branch that did not run
    return unread + [place for place, text in {**strings_of(label, names, namespace), **(written or {})}.items()
                     if not on_the_list(text) and excluded.get(place, (None, ""))[0] != text]


@pytest.mark.parametrize("label", sorted(MODULES))
def test_every_string_constant_of_the_two_files_is_on_the_list_or_excluded_by_its_place_and_its_value(label):
    module, path = MODULES[label]
    names = module_level_names(path)
    assert len(names) > 20
    assert unclassified(label, names, vars(module), written_in_definitions(label, path)) == []


PROBES = {     # each a new constant that escaped the test at one head or another, and others of the kind
    # Codex re-check 1 on PR #25 (f0501a8): a lower-case word passed the identifier rule
    "NOTE_ONE_LOWER_CASE_WORD": "unverified",
    "NOTE_ONE_LOWER_CASE_INSTRUCTION": "confirm",
    "NOTE_AN_IDENTIFIER_BY_ITS_LOOKS": "check_notes",
    # Codex round 1 (9abdca6): a string without a space was not looked at
    "NOTE_ONE_WORD_IN_BRACKETS": "[confirm]",
    "NOTE_ONE_WORD_IN_PARENTHESES": "(unverified)",
    "NOTE_TWO_WORDS_AND_A_LINE_BREAK": "source\nunverified",
    "NOTE_WITH_A_SPACE": "[dose not checked — ask the pharmacist]",
    "NOTE_ONE_WORD_IN_CAPITALS": "UNVERIFIED",
    "NOTE_ONE_WORD_WITH_A_CAPITAL": "Unverified",
    "NOTE_ONE_WORD_AND_A_FULL_STOP": "unverified.",
    "NOTE_TWO_WORDS_AND_A_HYPHEN": "not-verified",
    "NOTE_TWO_WORDS_AND_A_TAB": "check\tnotes",
    "NOTE_EMPTY": "",
    # a string that HOLDS a note's wording, with more round it, is not the note: it is classified too
    "NOTE_THAT_HOLDS_ONE_ON_THE_LIST": "(source not verified — check the notes, then sign)",
}


@pytest.mark.parametrize("label", sorted(MODULES))
@pytest.mark.parametrize("probe", sorted(PROBES))
def test_the_drift_test_fires_on_each_new_constant_until_it_is_classified(label, probe):
    module, path = MODULES[label]
    names = module_level_names(path) + [probe]
    assert unclassified(label, names, dict(vars(module), **{probe: PROBES[probe]})) == [f"{label}.{probe}"]


def _with(module, name, change):
    """The module's namespace with one of its tables changed (a deep copy of it)."""
    table = copy.deepcopy(getattr(module, name))
    return dict(vars(module), **{name: change(table)})


TABLE_CHANGES = {     # name: (the file, the table, the change, the places that must then fail)
    # Codex re-check 1: a new "[confirm]" inside render.TAG_TEXT passed under the table's exclusion
    "codex_a_new_member_of_an_excluded_table": (
        "render", "TAG_TEXT", lambda t: dict(t, checked="[confirm]"), ["render.TAG_TEXT.checked:key", "render.TAG_TEXT.checked"]),
    "a_new_member_whose_value_is_one_lower_case_word": (
        "render", "TAG_TEXT", lambda t: dict(t, checked="confirm"), ["render.TAG_TEXT.checked:key", "render.TAG_TEXT.checked"]),
    "a_changed_value_of_an_excluded_member": (
        "render", "TAG_TEXT", lambda t: dict(t, new="new medicine [confirm]"), ["render.TAG_TEXT.new"]),
    "a_changed_value_that_is_still_one_word": (
        "assemble", "TAG_WORD", lambda t: dict(t, new="UNVERIFIED"), ["assemble.TAG_WORD.new"]),
    "a_new_member_of_a_tuple": (
        "render", "ROUTE_OMIT", lambda t: t + ("confirm",), ["render.ROUTE_OMIT.3"]),
    "a_changed_member_of_a_tuple": (
        "assemble", "B_SIGN_OFF", lambda t: (t[0], "[check the notes before signing]"), ["assemble.B_SIGN_OFF.1"]),
    "a_new_member_of_a_set": (
        "assemble", "INPUT_KEYS_8A", lambda t: t | {"confirm"}, ["assemble.INPUT_KEYS_8A.confirm"]),
    "a_new_key_of_a_nested_table": (
        "render", "HEADINGS", lambda t: dict(t, adult=dict(t["adult"], notes="Check the notes")),
        ["render.HEADINGS.adult.notes:key", "render.HEADINGS.adult.notes"]),
    "a_changed_status_line_that_was_excluded": (
        "assemble", "MED_STATUS", lambda t: dict(t, none_required="No medicines required — confirm"),
        ["assemble.MED_STATUS.none_required"]),
}


@pytest.mark.parametrize("name", sorted(TABLE_CHANGES))
def test_the_drift_test_fires_on_a_new_member_or_a_changed_value_of_an_excluded_table(name):
    label, table, change, places = TABLE_CHANGES[name]
    module, path = MODULES[label]
    assert unclassified(label, module_level_names(path), _with(module, table, change)) == places


# Codex re-check 2 on PR #25, P2 1 (W10 PR B2). The collector read the module's top-level statements and
# no further, and a dict's key only where the key was a string. A module binds a name in many more
# places, and a key can hold strings at any depth. Each probe is written at the end of the real file,
# and run in a copy of that module's own namespace: the drift test then reads the two as it reads the file.
BINDINGS = {
    "codex_a_string_in_a_tuple_used_as_a_key": 'NEW = {("adult", "[confirm]"): 1}',
    "codex_an_assignment_in_a_module_level_if": 'if True:\n    NEW = "[confirm]"',
    "codex_an_import_by_name_in_a_module_level_if": "if True:\n    from pipeline.safety_net import AB_PINNED_LABEL as NEW",
    "a_string_two_deep_in_a_key": 'NEW = {("a", ("b", "[confirm]")): 1}',
    "a_string_in_a_frozen_set_used_as_a_key": 'NEW = {frozenset({"[confirm]"}): 1}',
    "else": 'if False:\n    pass\nelse:\n    NEW = "[confirm]"',
    "elif": 'if False:\n    pass\nelif True:\n    NEW = "[confirm]"',
    "try": 'try:\n    NEW = "[confirm]"\nexcept ValueError:\n    pass',
    "except": 'try:\n    raise ValueError\nexcept ValueError:\n    NEW = "[confirm]"',
    "finally": 'try:\n    pass\nfinally:\n    NEW = "[confirm]"',
    "inside_a_for": 'for _ in (1,):\n    NEW = "[confirm]"',
    "the_name_a_for_binds": 'for NEW in ("[confirm]",):\n    pass',
    "inside_a_while": 'while True:\n    NEW = "[confirm]"\n    break',
    "inside_a_with": 'import contextlib\nwith contextlib.nullcontext():\n    NEW = "[confirm]"',
    "the_name_a_with_binds": 'import contextlib\nwith contextlib.nullcontext("[confirm]") as NEW:\n    pass',
    "inside_a_match": 'match 1:\n    case 1:\n        NEW = "[confirm]"',
    "the_name_a_match_binds": 'match "[confirm]":\n    case NEW:\n        pass',
    "two_blocks_deep": 'if True:\n    for _ in (1,):\n        NEW = "[confirm]"',
    "an_assignment_expression": 'if (NEW := "[confirm]"):\n    pass',
    "added_to_a_name_in_a_block": 'NEW = ""\nif True:\n    NEW += "[confirm]"',
    # A branch that does not run binds nothing to read. The name alone fails the test, until somebody looks.
    "a_branch_that_is_not_taken": 'if False:\n    NEW = "[confirm]"',
    # Codex round 1 on PR #26, finding 8. What Python evaluates when the module RUNS A DEFINITION binds in the
    # module: a default, a decorator, a class's bases and keywords. (Annotations: the test after these.)
    "codex_a_default_of_a_function": 'def f(a=(NEW := "[check]")): pass',
    "a_keyword_default_of_a_function": 'def f(*, a=(NEW := "[confirm]")):\n    pass',
    "a_default_of_an_async_function": 'async def f(a=(NEW := "[confirm]")):\n    pass',
    "a_default_of_a_lambda": '_ = lambda a=(NEW := "[confirm]"): a',
    "a_keyword_default_of_a_lambda": '_ = lambda *, a=(NEW := "[confirm]"): a',
    "a_decorator_of_a_function": 'def keep(note):\n    return lambda thing: thing\n@keep(NEW := "[confirm]")\ndef f():\n    pass',
    "a_decorator_of_a_class": 'def keep(note):\n    return lambda thing: thing\n@keep(NEW := "[confirm]")\nclass C:\n    pass',
    "a_base_of_a_class": 'class C((NEW := "[confirm]") and object):\n    pass',
    "a_keyword_of_a_class": 'class C(metaclass=(NEW := "[confirm]") and type):\n    pass',
    "a_comprehension_in_a_default": 'def f(a=[NEW := "[confirm]" for _ in (1,)]):\n    pass',
    "a_default_of_a_lambda_that_is_itself_a_default": 'def f(a=lambda b=(NEW := "[confirm]"): b):\n    pass',
    "a_default_of_a_function_in_an_if": 'if True:\n    def f(a=(NEW := "[confirm]")):\n        pass',
}
WRITTEN_IN_A_DEFINITION = {     # the same expressions, with a string that no name holds: it is read where it is written
    "a_default": 'def f(mark="[confirm]"):\n    pass',
    "a_keyword_default": 'def f(*, mark="[confirm]"):\n    pass',
    "a_default_of_a_lambda": '_ = lambda mark="[confirm]": mark',
    "a_decorators_argument": 'def keep(note):\n    return lambda thing: thing\n@keep("[confirm]")\ndef f():\n    pass',
    "a_keyword_of_a_class": 'class B:\n    def __init_subclass__(cls, mark=None):\n        pass\nclass C(B, mark="[confirm]"):\n    pass',
    "one_lower_case_word": 'def f(mark="confirm"):\n    pass',
}
NOT_THE_MODULES = {     # outside the test, and recorded: the body of a function, a class or a lambda, and a comprehension's own names
    "inside_a_function": 'def f():\n    NEW = "[confirm]"',
    "inside_a_class": 'class C:\n    NEW = "[confirm]"',
    "inside_a_function_in_an_if": 'if True:\n    def f():\n        NEW = "[confirm]"',
    "inside_a_lambda": '_ = lambda: (NEW := "[confirm]")',
    "a_default_inside_a_class": 'class C:\n    def f(self, a=(NEW := "[confirm]")):\n        pass',
    "a_default_inside_a_function": 'def g():\n    def f(a=(NEW := "[confirm]")):\n        pass',
    "inside_a_lambda_that_is_a_default": 'def f(a=lambda: (NEW := "[confirm]")):\n    pass',
    "a_comprehensions_own_name": '_ = [NEW for NEW in (1, 2)]',
}
ANNOTATIONS = {     # {}: what is written in the annotation
    "of_a_parameter": "def f(a: {}):\n    pass",
    "of_a_keyword_parameter": "def f(*, a: {}):\n    pass",
    "of_the_rest_of_the_parameters": "def f(*a: {}):\n    pass",
    "of_what_is_returned": "def f() -> {}:\n    pass",
    "of_a_name": "x: {} = 1",
}


def _probed(label, probe, tmp_path):
    """What the drift test says of the real file with `probe` written at its end."""
    module, path = MODULES[label]
    changed = tmp_path / path.name
    changed.write_text(path.read_text(encoding="utf-8") + "\n\n" + probe + "\n", encoding="utf-8")
    namespace = dict(vars(module))
    exec(compile(probe, str(changed), "exec"), namespace)                        # noqa: S102 (this file's own probes)
    return unclassified(label, module_level_names(changed), namespace, written_in_definitions(label, changed))


@pytest.mark.parametrize("label", sorted(MODULES))
@pytest.mark.parametrize("name", sorted(BINDINGS))
def test_the_drift_test_sees_a_string_wherever_the_module_binds_it(name, label, tmp_path):
    places = _probed(label, BINDINGS[name], tmp_path)
    assert any(place.startswith(f"{label}.NEW") for place in places), places
    assert all(place.startswith((f"{label}.NEW", f"{label}.<")) for place in places), places


@pytest.mark.parametrize("label", sorted(MODULES))
@pytest.mark.parametrize("name", sorted(WRITTEN_IN_A_DEFINITION))
def test_the_drift_test_sees_a_string_no_name_holds_where_a_definition_is_run(name, label, tmp_path):
    [place] = _probed(label, WRITTEN_IN_A_DEFINITION[name], tmp_path)
    assert place.startswith(f"{label}.<")


@pytest.mark.parametrize("name", sorted(ANNOTATIONS))
def test_the_drift_test_reads_an_annotation_where_the_file_evaluates_it(name, tmp_path):
    """Unless the file postpones its annotations, as both pipeline files do. Python then lets no name be bound in
    one, and evaluates no string in one: there is nothing to read."""
    path, postponed = tmp_path / "file.py", "from __future__ import annotations\n"

    def places(source):
        path.write_text(source, encoding="utf-8")
        namespace: dict = {}
        exec(compile(source, str(path), "exec", dont_inherit=True), namespace)                                  # noqa: S102
        return unclassified("file", module_level_names(path), namespace, written_in_definitions("file", path))
    assert "file.NEW" in places(ANNOTATIONS[name].format('(NEW := "[confirm]")'))
    assert places(ANNOTATIONS[name].format('"[confirm]"')) == ([] if name == "of_a_name" else ["file.<f>.0"])     # (a name's own annotation is run with no definition)
    with pytest.raises(SyntaxError):
        compile(postponed + ANNOTATIONS[name].format('(NEW := "[confirm]")'), str(path), "exec", dont_inherit=True)
    assert places(postponed + ANNOTATIONS[name].format('"[confirm]"')) == []
    assert all(postponed in file.read_text(encoding="utf-8") for _module, file in MODULES.values())


@pytest.mark.parametrize("label", sorted(MODULES))
@pytest.mark.parametrize("name", sorted(NOT_THE_MODULES))
def test_the_drift_test_stops_at_a_function_a_class_and_a_comprehension(name, label, tmp_path):
    assert _probed(label, NOT_THE_MODULES[name], tmp_path) == []


def test_every_exclusion_names_a_string_that_exists_to_the_letter_has_a_reason_and_none_is_spare():
    found = {}
    for label, (module, path) in MODULES.items():
        found.update(strings_of(label, module_level_names(path), vars(module)))
        assert written_in_definitions(label, path) == {}       # (the two files' definitions are run with no string)
    excluded = RR.excluded_strings()
    # 268 since Codex round 1 on PR #34, finding 2: assemble.CONTRADICTION_KINDS adds four keys. 269 since
    # re-check 3: assemble.KINDS_KEY, 8a's and 8b's optional input key for the decided map (decision 48, R-A).
    assert len(found) == 269 and sum(on_the_list(text) for text in found.values()) == 25
    assert len(excluded) == 269 - 25
    for place, (value, reason) in excluded.items():
        assert isinstance(reason, str) and len(reason) >= 20, place
        assert found.get(place) == value, f"an exclusion for no string, or not to the letter: {place}"
        assert not on_the_list(value), f"an exclusion that hides a string on the list: {place}"
    # every constant the list was built from is found in the two files, at a place of its own
    assert sorted(bare(text.split("{", 1)[0]) for text in found.values() if on_the_list(text)) == sorted(
        note for _name, note in RR.FLAG_WORDING)
    # and there is no rule left that excludes a string by its shape
    assert not hasattr(RR, "NOT_WORDING_RULES") and not hasattr(RR, "not_wording")


def test_the_required_block_texts_of_part_a_and_part_b_are_exclusions_each_with_its_reason():
    """Ruling 4 on the plan, the second half. These must stay in the documents; none is checked for
    anywhere (the list is never held against PART A or PART B), and each is written down as excluded."""
    excluded = RR.excluded_strings()
    for place in ("assemble.IDENTIFIERS_LINE", "assemble.B_RE", "assemble.B_SIGN_OFF.0", "assemble.B_SIGN_OFF.1",
                  "assemble.LANGUAGE_LINE", "assemble.CONFLICT_HEAD", "assemble.HELD_BACK_LINE",
                  "assemble.RESUS_CONFLICT_TEXT", "render.TRANSLATION_HEADER.adult",
                  "render.TRANSLATION_HEADER.parent_or_carer"):
        assert "required block" in excluded[place][1], place


# =================================================================================================
# R1: one function decides what can be typed
# =================================================================================================

CONTROLS = {"a_tab": "\t", "a_line_break": "\n", "a_carriage_return": "\r", "a_vertical_tab": "\x0b",
            "a_form_feed": "\x0c", "a_nul": "\x00", "a_bell": "\x07", "a_unit_separator": "\x1f", "a_delete": "\x7f"}
KIND_OF_CONTROL = {"\t": "tab", "\n": "line_break"}


def field_triggers() -> dict:
    """name -> (a value no clinician could type into a medicines box, the fixed word for why)."""
    out = {
        "an_opening_square_bracket": ("5mg [check", "bracket_or_brace"),
        "a_closing_square_bracket": ("5mg ] daily", "bracket_or_brace"),
        "an_opening_brace": ("5mg { daily", "bracket_or_brace"),
        "a_closing_brace": ("} 5mg", "bracket_or_brace"),
        "one_character_too_many": ("x" * (RR.MAX_FIELD_CHARS + 1), "too_long"),
        "the_finding_itself": ("5mg " + AS.UNVERIFIED_MARK, "flag_wording"),
    }
    for name, c in CONTROLS.items():
        out[name] = ("5mg" + c + "daily", KIND_OF_CONTROL.get(c, "other_control"))
    for name, note in WORDING.items():
        out["wording_of_" + name] = ("as " + bare(note), "flag_wording")
    return out


TRIGGERS = field_triggers()
assert len(TRIGGERS) == 6 + 9 + 25


@pytest.mark.parametrize("name", sorted(TRIGGERS))
def test_each_trigger_is_a_fault_of_a_typed_field_with_its_fixed_word(name):
    value, kind = TRIGGERS[name]
    faults = RR.typed_faults(value, max_chars=RR.MAX_FIELD_CHARS, newline=False)
    assert kind in faults and set(faults) <= set(RR.FAULTS)
    # ... and so the typed check refuses it, with the field's own name
    assert refusal(RR._text_field, value, 3, "dose", False) == ("edit_invalid", {"entry": 3, "field": "dose"})


def test_every_control_character_is_a_fault_and_only_the_line_break_can_be_allowed():
    for cp in list(range(32)) + [127]:
        c = chr(cp)
        kind = KIND_OF_CONTROL.get(c, "other_control")
        assert RR.typed_faults("a" + c + "b", max_chars=120, newline=False) == [kind], cp
        allowed = RR.typed_faults("a" + c + "b", max_chars=120, newline=True)
        assert allowed == ([] if c == "\n" else [kind]), cp
    # Recorded, not fixed here (correction B): these three are not control characters to the check.
    for c in ("\u0085", " ", " "):
        assert RR.typed_faults("a" + c + "b", max_chars=120, newline=False) == []


@pytest.mark.parametrize("value", ["500mg", "  500mg  ", "", "   ", "café — \U0001F600", "1–2 tablets (max 8 in 24 hours)",
                                   "x" * 120, "as required", "Not documented"])
def test_what_a_clinician_can_type_has_no_fault(value):
    assert RR.typed_faults(value, max_chars=RR.MAX_FIELD_CHARS, newline=False) == []
    assert RR.typed_faults(value, max_chars=RR.MAX_ADVICE_CHARS, newline=True) == []


def test_the_faults_of_a_value_that_is_not_text_and_of_one_utf_8_cannot_encode():
    for value in (5, None, ["500mg"], {"dose": "500mg"}, True):
        assert RR.typed_faults(value, max_chars=120, newline=False) == ["not_text"]
    assert RR.typed_faults("5\ud83dmg", max_chars=120, newline=False) == ["not_encodable"]
    assert RR.typed_faults("x" * 121 + "[\t", max_chars=120, newline=False) == ["too_long", "tab", "bracket_or_brace"]


def test_the_advice_has_the_same_faults_with_its_own_limits():
    assert RR.advice_faults("Rest.\n\nDrink fluids.") == []
    assert RR.advice_faults("x" * RR.MAX_ADVICE_CHARS) == []
    assert RR.advice_faults("x" * (RR.MAX_ADVICE_CHARS + 1)) == ["too_long"]
    assert RR.advice_faults("Rest\tat home.") == ["tab"]
    assert RR.advice_faults("Rest\x07 at home.") == ["other_control"]
    assert RR.advice_faults("See [the] leaflet") == ["bracket_or_brace"]
    assert RR.advice_faults("Take {{MEDICATIONS}}") == ["bracket_or_brace"]
    assert RR.advice_faults(7) == ["not_text"]
    for name, note in WORDING.items():
        assert RR.advice_faults("Come back if worse.\n" + bare(note)) == ["flag_wording"], name
        assert code(RR.clean_advice, "Come back if worse. " + bare(note)) == "edit_invalid", name


def test_the_typed_check_and_the_generated_check_are_one_function(monkeypatch):
    """R1: one function decides both, so the two cannot drift apart. Every caller is seen to ask it:
    the typed field, the typed advice, the generated entry and the draft's advice."""
    asked = []
    real = RR.typed_faults

    def spy(raw, *, max_chars, newline):
        asked.append((raw, max_chars, newline))
        return real(raw, max_chars=max_chars, newline=newline)
    monkeypatch.setattr(RR, "typed_faults", spy)
    RR._text_field("500mg", 0, "dose", False)
    assert asked == [("500mg", RR.MAX_FIELD_CHARS, False)]
    del asked[:]
    RR.clean_advice("Rest.")
    RR.advice_faults("Rest again.")
    assert asked == [("Rest.", RR.MAX_ADVICE_CHARS, True), ("Rest again.", RR.MAX_ADVICE_CHARS, True)]
    del asked[:]
    entry = _clean_entries("amoxicillin")[0]
    entry["previous"] = {"dose": "250mg", "frequency": None}
    assert RR.not_typable_fields(entry) == []
    assert asked == [("amoxicillin", 120, False), ("500mg", 120, False), ("TDS", 120, False), ("250mg", 120, False)]
    # and a fault the one function reports is a fault everywhere at once
    monkeypatch.setattr(RR, "typed_faults", lambda raw, *, max_chars, newline: ["too_long"] if raw == "TDS" else [])
    assert RR.not_typable_fields(entry) == ["frequency"]
    assert code(RR._text_field, "TDS", 0, "frequency", False) == "edit_invalid"
    assert code(RR.clean_advice, "TDS") == "edit_invalid" and RR.advice_faults("TDS") == ["too_long"]


# =================================================================================================
# R2, 5a: the mark
# =================================================================================================

def recon_with(field: str, value, *, marked: bool) -> dict:
    """Two medicines the model wrote. The first holds `value` in `field`; `marked`: its citation
    did not verify, so it carries a mark of 8a's as well."""
    entries = _clean_entries("amoxicillin", "ramipril")
    target = entries[0]
    if field.startswith("previous_"):
        target["previous"] = {"dose": None, "frequency": None, field[len("previous_"):]: value}
    else:
        target[field] = value
    if marked:
        target["citation_status"] = "citation_unverified"
    return _recon("listed", entries)


def rows_as_shown(content: dict, confirmed=True) -> list[dict]:
    return [dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"], confirmed=confirmed)
            for e in content["entries"]]


def edit_of(content: dict, rows=None) -> dict:
    return {"discharge_status": content["discharge_status"], "entries": rows_as_shown(content) if rows is None else rows}


@pytest.mark.parametrize("marked", [False, True], ids=["unmarked", "marked"])
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("name", sorted(TRIGGERS))
def test_s1_every_trigger_in_every_field_marked_or_not_through_accept_and_through_edit(name, field, marked):
    """S1's conditions, all of them (the 10 Dec rule). The entry gets the mark and names the field;
    the view's value is the draft's own; it cannot be accepted; it cannot be sent back as written,
    ticked or not; changed, it is the clinician's and the mark is gone; and it can be removed."""
    value, _kind = TRIGGERS[name]
    recon = recon_with(field, value, marked=marked)
    assert RR.not_typable_fields(recon["reconciliation"][0]) == [field]
    assert RR.not_typable_fields(recon["reconciliation"][1]) == []
    g = RR.generated_5a(recon)
    held, other = g["entries"]
    assert held["marks"] == (["unverified"] if marked else []) + [MARK]
    assert held[field] == value                                    # as the draft wrote it
    assert other["marks"] == [] and RR.unresolved(g) == [0]
    # the accept path
    assert refusal(RR.check_5a, g) == ("marks_unresolved", {"entries": [0], MARK: [0]})
    # the edit path: sent back as the view gives it, with the tick and without
    for ticked in (True, False):
        assert refusal(RR.apply_5a_edit, g, edit_of(g, rows_as_shown(g, ticked))) == (
            "edit_invalid", {"entry": 0, "field": field})
    # changed: the clinician's own value
    rows = rows_as_shown(g)
    rows[0][field] = "typed by hand"
    content = RR.apply_5a_edit(g, edit_of(g, rows))
    assert content["entries"][0] == dict(g["entries"][0], **{field: "typed by hand"}, marks=[], clinician="edited")
    assert RR.changed_5a(g, content)["edited"] == [{"entry": 0, "fields": [field]}]
    assert RR.stored_5a(g, content) == content
    # removed
    content = RR.apply_5a_edit(g, edit_of(g, rows_as_shown(g)[1:]))
    assert [e["entry_id"] for e in content["entries"]] == ["reconciliation.1"]
    assert RR.changed_5a(g, content)["removed"] == [0]


ENDS = {"a_tab_after": "5mg\t", "a_line_break_after": "5mg\n", "a_tab_before": "\t5mg", "a_line_break_before": "\n5mg",
        "another_hidden_character_after": "5mg\x0b", "a_unit_separator_before_and_spaces": " \x1f5mg  "}


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("name", sorted(ENDS))
def test_a_hidden_character_at_the_end_of_a_value_is_shown_and_retyping_the_value_is_a_change(name, field):
    """Ruling 9. Python's strip removes these from the ends, so the view used to give "5mg" and the
    same text retyped was read as unchanged: the entry could be kept or confirmed with the character
    still in what PART C prints, and under the mark it could never have been fixed. Now the view
    gives the held field as the draft wrote it, and a value that passes the typed check is a change
    of it - true by construction, because the value as written fails the check."""
    value = ENDS[name]
    g = RR.generated_5a(recon_with(field, value, marked=False))
    assert g["entries"][0]["marks"] == [MARK] and g["entries"][0][field] == value
    rows = rows_as_shown(g)
    rows[0][field] = "5mg"                                         # what retyping it gives
    content = RR.apply_5a_edit(g, edit_of(g, rows))
    assert content["entries"][0]["clinician"] == "edited" and content["entries"][0]["marks"] == []
    assert content["entries"][0][field] == "5mg"
    assert RR.changed_5a(g, content)["edited"] == [{"entry": 0, "fields": [field]}]       # the held field is named
    assert RR.stored_5a(g, content) == content                                             # and the edit reads back
    RR.check_5a(content)


@pytest.mark.parametrize("field", FIELDS)
def test_a_value_over_the_limit_only_by_the_spaces_at_its_ends_is_held_and_the_same_text_without_them_is_a_change(field):
    """Ruling 9, where no hidden character is involved: 119 characters and two spaces. The typed
    check counts what was written, so the entry is held; the view gives the value with its spaces;
    and the text without them passes the check, so it is a change. (The screen must then send an
    edit, not an accept: ui-spa/src/review/values.test.tsx.)"""
    text = "x" * (RR.MAX_FIELD_CHARS - 1)
    g = RR.generated_5a(recon_with(field, text + "  ", marked=False))
    assert g["entries"][0]["marks"] == [MARK] and g["entries"][0][field] == text + "  "
    rows = rows_as_shown(g)
    rows[0][field] = text
    content = RR.apply_5a_edit(g, edit_of(g, rows))
    assert content["entries"][0]["clinician"] == "edited" and content["entries"][0][field] == text
    assert RR.changed_5a(g, content)["edited"] == [{"entry": 0, "fields": [field]}]
    assert RR.stored_5a(g, content) == content


@pytest.mark.parametrize("field", FIELDS)
def test_a_value_the_clinician_could_have_typed_is_shown_stripped_and_carries_no_mark(field):
    """The control: spaces at the ends are what a clinician can type. Nothing changes for them."""
    g = RR.generated_5a(recon_with(field, "  5mg  ", marked=False))
    assert g["entries"][0]["marks"] == [] and g["entries"][0][field] == "5mg"
    assert RR.not_typable_fields(recon_with(field, "  5mg ", marked=False)["reconciliation"][0]) == []
    RR.check_5a(g)
    assert RR.apply_5a_edit(g, edit_of(g)) == g


def test_two_held_fields_are_named_in_the_order_of_the_fields():
    recon = recon_with("frequency", "TDS\tdaily", marked=False)
    recon["reconciliation"][0]["drug"] = "amoxicillin [check]"
    recon["reconciliation"][0]["previous"] = {"dose": "250mg " + AS.UNVERIFIED_MARK, "frequency": None}
    assert RR.not_typable_fields(recon["reconciliation"][0]) == ["drug", "frequency", "previous_dose"]


def test_an_entry_that_carries_the_mark_is_never_confirmed_whatever_its_values():
    """The guard behind the construction: an entry with the mark that reaches the comparison
    unchanged is refused even with its tick."""
    g = RR.generated_5a(_recon("listed", _clean_entries("amoxicillin", "ramipril")))
    g["entries"][1]["marks"] = ["unverified", MARK]
    assert refusal(RR.apply_5a_edit, g, edit_of(g)) == ("marks_unresolved", {"entries": [1], MARK: [1]})
    g["entries"][1]["marks"] = ["unverified"]
    assert RR.apply_5a_edit(g, edit_of(g))["entries"][1]["clinician"] == "confirmed"       # the control


S3_CASES = {   # name: (the entries that hold the mark, the entries marked otherwise, the detail)
    "none_holds_it_and_the_detail_is_as_before": ((), (0, 2), {"entries": [0, 2]}),
    "a_one_entry_and_it_holds_it": ((1,), (), {"entries": [1], MARK: [1]}),
    "b_several_and_all_hold_it": ((0, 2), (), {"entries": [0, 2], MARK: [0, 2]}),
    "c_several_and_some_hold_it": ((2,), (0, 1), {"entries": [0, 1, 2], MARK: [2]}),
    "c_an_entry_marked_both_ways": ((1,), (1, 2), {"entries": [1, 2], MARK: [1]}),
}


def _s3_recon(held, marked):
    entries = _clean_entries("amoxicillin", "ramipril", "paracetamol")
    for i in held:
        entries[i]["dose"] = "500mg\tstat"
    for i in marked:
        entries[i]["citation_status"] = "citation_unverified"
    return _recon("listed", entries)


@pytest.mark.parametrize("name", sorted(S3_CASES))
def test_s3_the_still_marked_refusal_says_which_entries_cannot_be_confirmed_by_index_only(name):
    held, marked, detail = S3_CASES[name]
    assert refusal(RR.check_5a, RR.generated_5a(_s3_recon(held, marked))) == ("marks_unresolved", detail)


# --- through the handler -----------------------------------------------------------------------------

HANDLER_TRIGGERS = {     # name: (the frequency the model wrote, what must be gone from the documents once it is changed)
    "a_square_bracket": ("TDS [check]", "[check]"),
    "a_brace": ("TDS {x", "{x"),
    "a_tab": ("TDS\tdaily", "\t"),
    "a_line_break": ("TDS\ndaily", "TDS\ndaily"),
    "another_hidden_character": ("TDS\x0bdaily", "\x0b"),
    "one_character_too_many": ("TDS " + "x" * 117, "x" * 117),
    "the_wording_in_parentheses": ("TDS " + AS.UNVERIFIED_MARK, AS.UNVERIFIED_MARK),
    "the_wording_without_them": ("TDS source not verified - check the notes", "source not verified"),
    "a_tab_at_the_end": ("TDS\t", "\t"),
}


def _held_gate(gate, value, marked):
    entries = _clean_entries("amoxicillin", "ramipril")
    entries[0]["frequency"] = value
    if marked:
        entries[0]["citation_status"] = "citation_unverified"
    return gate(recon=_recon("listed", entries))


@pytest.mark.parametrize("marked", [False, True], ids=["unmarked", "marked"])
@pytest.mark.parametrize("name", sorted(HANDLER_TRIGGERS))
def test_an_entry_the_draft_wrote_with_what_cannot_be_typed_is_changed_or_removed_never_confirmed(
        gate, fake_ddb, name, marked):
    value, gone = HANDLER_TRIGGERS[name]
    app, _ = _held_gate(gate, value, marked)
    v = view(app)
    held, other = v["units"][U5A]["entries"]
    assert held["marks"] == (["unverified"] if marked else []) + [MARK]
    assert held["not_typable_fields"] == ["frequency"] and held["frequency"] == value
    assert other["marks"] == [] and other["not_typable_fields"] == []
    assert v["units"][U5A]["unresolved"] == [0]
    before = snapshot(fake_ddb)
    assert post(app, v, U5A, "accept") == (409, {"ok": False, "error": "marks_unresolved",
                                                 "detail": {"entries": [0], MARK: [0]}})
    assert post(app, v, U5A, "edit", confirm_all(v)) == (422, {"ok": False, "error": "edit_invalid",
                                                               "detail": {"entry": 0, "field": "frequency"}})
    assert post(app, v, "part_a", "accept") == (409, {"ok": False, "error": "unit_order"})
    assert fake_ddb.items == before
    edit = confirm_all(v)
    edit["entries"][0]["frequency"] = "TDS"
    status, v2 = post(app, v, U5A, "edit", edit)
    assert status == 201, v2
    fixed = v2["units"][U5A]["entries"][0]
    assert (fixed["clinician"], fixed["marks"], fixed["not_typable_fields"], fixed["frequency"]) == ("edited", [], [], "TDS")
    assert v2["units"][U5A]["unresolved"] == [] and v2["units"][U5A]["state"] == {"action": "edited", "seq": 1}
    assert changed(fake_ddb, U5A, 1)["edited"] == [{"entry": 0, "fields": ["frequency"]}]
    assert all(gone not in v2["units"][d]["text"] for d in RR.DOCS)
    _same_on_the_next_read(app, v2)                                # the stored edit is read back by the rules in force


@pytest.mark.parametrize("name", ["a_tab", "the_wording_in_parentheses", "a_tab_at_the_end"])
def test_an_entry_that_cannot_be_confirmed_can_be_removed(gate, fake_ddb, name):
    app, _ = _held_gate(gate, HANDLER_TRIGGERS[name][0], False)
    v = view(app)
    edit = confirm_all(v)
    del edit["entries"][0]
    status, v2 = post(app, v, U5A, "edit", edit)
    assert status == 201 and [e["drug"] for e in v2["units"][U5A]["entries"]] == ["ramipril"]
    assert changed(fake_ddb, U5A, 1)["removed"] == [0]
    _same_on_the_next_read(app, v2)


def test_the_finding_a_parenthesised_note_in_a_value_no_longer_survives_confirmation_into_part_c(gate, fake_ddb):
    """PR #23, Codex round 1, P1 2, as ruled. A marked entry whose dose holds the pipeline's own
    "(source not verified — check the notes)": the confirmation used to drop the pipeline's mark and
    leave the model's copy in A, B and C."""
    entries = _clean_entries("amoxicillin", "ramipril")
    entries[0].update(dose="500mg " + AS.UNVERIFIED_MARK, citation_status="citation_unverified")
    app, outcome = gate(recon=_recon("listed", entries))
    assert outcome.bundle["part_a"].count(AS.UNVERIFIED_MARK) == 2          # printed twice: the model's and the pipeline's
    assert AS.UNVERIFIED_MARK in outcome.bundle["part_c"]
    v = view(app)
    assert v["units"][U5A]["entries"][0]["not_typable_fields"] == ["dose"]
    status, body = post(app, v, U5A, "edit", confirm_all(v))                 # the confirmation
    assert (status, body["error"], body["detail"]) == (422, "edit_invalid", {"entry": 0, "field": "dose"})
    edit = confirm_all(v)
    edit["entries"][0]["dose"] = "500mg"
    status, v = post(app, v, U5A, "edit", edit)
    assert status == 201
    status, v = post(app, v, U5B, "accept")
    assert status == 201
    for doc in RR.DOCS:
        assert not RR.flag_wording_in(_body_of(v, doc)), doc
        status, v = post(app, v, doc, "accept")
        assert status == 201
    assert v["finalised"] is True and not RR.flag_wording_in(v["units"]["part_c"]["final_text"])


@pytest.mark.parametrize("name", sorted(S3_CASES))
def test_s3_through_the_handler(gate, fake_ddb, name):
    held, marked, detail = S3_CASES[name]
    app, _ = gate(recon=_s3_recon(held, marked))
    v = view(app)
    assert v["units"][U5A]["unresolved"] == detail["entries"]
    assert [i for i, e in enumerate(v["units"][U5A]["entries"]) if e["not_typable_fields"]] == detail.get(MARK, [])
    assert post(app, v, U5A, "accept") == (409, {"ok": False, "error": "marks_unresolved", "detail": detail})


def _patch_stored_units(fake_ddb, change):
    row = F.res_row(fake_ddb)
    units = json.loads(row["units_json"]["S"])
    change(units)
    row["units_json"] = {"S": json.dumps(units)}                   # JSON carries a lone surrogate as an escape


def test_a_stored_value_utf_8_cannot_encode_closes_the_review_and_is_never_a_500(gate, fake_ddb):
    """Ruling 6. The value is in a field no document prints (an earlier dose under "new"), so the
    worker stored it; every hash of stored content on the load is taken where a failure closes the
    review. Before: 500 review_error, on every request."""
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")))
    assert view(app)["units"][U5A]["entries"][0]["previous_dose"] is None

    def change(units):
        units["reconciliation"]["reconciliation"][0]["previous"] = {"dose": "5\ud83dmg", "frequency": None}
    _patch_stored_units(fake_ddb, change)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


# =================================================================================================
# R2, 5b: the draft's advice
# =================================================================================================

ADVICE_TRIGGERS = {      # name: the quote(s) the notes hold
    "a_square_bracket": "return [see the leaflet] if breathing gets worse",
    "a_brace": "return {today} if breathing gets worse",
    "another_hidden_character": "return\x07 if breathing gets worse",
    "the_wording_in_parentheses": "come back if worse " + AS.UNVERIFIED_MARK,
    "the_wording_without_them": "come back if worse, source not verified – check the notes",
    "more_characters_than_the_limit": [f"quote {n:02d} " + "x" * 190 for n in range(21)],
}


@pytest.mark.parametrize("name", sorted(ADVICE_TRIGGERS))
def test_s6_the_drafts_advice_that_could_not_have_been_typed_is_edited_or_rejected_never_accepted(gate, fake_ddb, name):
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")), advice=ADVICE_TRIGGERS[name])
    v = view(app)
    unit = v["units"][U5B]
    assert unit["can_confirm"] is False and unit["edited"] is False and RR.advice_faults(unit["advice_text"])
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "advice_not_typable"})
    assert post(app, v, U5B, "edit", {"advice": unit["advice_text"]}) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"field": "advice"}})
    assert fake_ddb.items == before
    status, v = post(app, v, U5A, "accept")
    assert status == 201 and post(app, v, "part_a", "accept") == (409, {"ok": False, "error": "unit_order"})
    status, v2 = post(app, v, U5B, "edit", {"advice": "Come back if your breathing gets worse."})
    assert status == 201, v2
    assert v2["units"][U5B]["can_confirm"] is True and v2["units"][U5B]["state"] == {"action": "edited", "seq": 1}
    status, v3 = post(app, v2, U5B, "accept")                       # the clinician's own advice, confirmed again
    assert status == 201 and v3["units"][U5B]["state"] == {"action": "edited", "seq": 2}
    _same_on_the_next_read(app, v3)


def test_the_drafts_advice_that_cannot_be_confirmed_can_be_rejected(gate, fake_ddb):
    app, _ = gate(advice=ADVICE_TRIGGERS["a_square_bracket"])
    v = view(app)
    status, v = post(app, v, U5B, "reject")
    assert status == 201 and v["units"][U5B]["state"] == {"action": "rejected", "seq": 1}
    assert v["units"][U5B]["can_confirm"] is False


@pytest.mark.parametrize("advice", [False, True, "return to the ward if worse", ["rest at home", "drink fluids"]])
def test_advice_a_clinician_could_have_typed_is_confirmed_as_before(gate, fake_ddb, advice):
    app, _ = gate(advice=advice)
    v = view(app)
    assert v["units"][U5B]["can_confirm"] is True
    status, v = post(app, v, U5B, "accept")
    assert status == 201 and v["units"][U5B]["state"] == {"action": "accepted_unchanged", "seq": 1}


def _rewrite_stored(fake_ddb, change):
    """Change the stored step units and write the documents and hashes the worker would have
    stored for them: a draft that is consistent, and holds what the real 5b never writes."""
    row = F.res_row(fake_ddb)
    units, templates = json.loads(row["units_json"]["S"]), json.loads(row["templates_json"]["S"])
    change(units)
    inputs, step7 = RR.inputs_from(units, templates, row["generated_on"]["S"])
    out = RR.render(inputs, step7)
    row["units_json"] = {"S": json.dumps(units, ensure_ascii=False)}
    for doc in RR.DOCS:
        row[RR.DOC_ATTRIBUTE[doc]] = {"S": out[doc]}
    row["output_sha256_json"] = {"S": json.dumps({d: RR.sha256_text(out[d]) for d in RR.DOCS})}


def test_s6_a_tab_in_the_drafts_advice(gate, fake_ddb):
    """5b itself makes every run of white space one space, so a tab can reach the advice only in a
    stored unit. S6 names the tab; here is the stored unit that holds one."""
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")), advice=True)

    def change(units):
        sn = units["safety_net"]
        quote = "return to A&E\tif breathing gets worse"
        sn["advice"][0]["quote"] = quote
        sn["part_ab"] = f'- "{quote}" [L007]\n\n{SN.AB_PINNED_LABEL}\n{sn["pinned_line"]}'
        sn["part_c"] = quote + "\n\n" + sn["pinned_line"]
    _rewrite_stored(fake_ddb, change)
    v = view(app)
    assert "\t" in v["units"][U5B]["advice_text"] and v["units"][U5B]["can_confirm"] is False
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "advice_not_typable"})


def test_a_stored_acceptance_of_advice_that_cannot_be_confirmed_closes_the_review(gate, fake_ddb):
    """ADR-013, "Stored decisions": a decision the rules in force refuse does not stand because it
    was stored. 5b's hash does not change with this rule, so the stored acceptance is still current."""
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")), advice=ADVICE_TRIGGERS["a_square_bracket"])
    v = view(app)
    status, v = post(app, v, U5A, "accept")
    assert status == 201
    review = _review(fake_ddb)
    review["seqs"][U5B] = 1
    bound = RR.sha256_json({"advice": v["units"][U5B]["sha256"], "medicines": v["units"][U5A]["sha256"]})
    review["units"][U5B] = {"seq": 1, "action": "accepted_unchanged", "bound": bound}
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


# --- ruling 5: a finalised review -------------------------------------------------------------------

def _hash_of_5a_before_this_rule(recon: dict) -> str:
    """5a's content hash as the base computed it: every value stripped, 8a's marks only."""
    return RR.sha256_json({"discharge_status": recon["discharge_status"], "entries": [
        dict(RR.entry_values(e), entry_id=e["entry_id"], marks=RR.entry_marks(e), clinician=None)
        for e in recon["reconciliation"]]})


def _store_finalised(fake_ddb, v, *, bound_5a=None, bound_5b=None):
    """A finalised review as the function stores one: all five units accepted as they stand."""
    steps = [bound_5a or v["units"][U5A]["sha256"], bound_5b or v["units"][U5B]["sha256"]]
    advice_bound = (RR.sha256_json({"advice": steps[1], "medicines": steps[0]})
                    if v["units"][U5B]["advice_text"] else steps[1])
    units = {U5A: {"seq": 1, "action": "accepted_unchanged", "bound": steps[0]},
             U5B: {"seq": 1, "action": "accepted_unchanged", "bound": advice_bound}}
    for doc in RR.DOCS:
        units[doc] = {"seq": 1, "action": "accepted_unchanged", "bound": v["units"][doc]["sha256"], "steps": steps}
    _store_review(fake_ddb, {"v": 1, "recon": None, "advice": None, "seqs": {u: 1 for u in RR.UNITS}, "units": units,
                             "finals": {doc: _body_of(v, doc) for doc in RR.DOCS}, "finalised_at": FLIP_TIME})


@pytest.mark.parametrize("marked_reviewed", [False, True], ids=["the_row_a_draft", "the_row_marked_reviewed"])
def test_a_review_finalised_with_an_entry_that_now_holds_the_mark_closes(gate, fake_ddb, marked_reviewed):
    """Ruling 5. The review was finalised before this rule, with a medicine the model wrote with a
    tab accepted as written. The mark changes 5a's hash, so the stored acceptance is out of date and
    would only be dropped: the review would stay released. It is judged before anything is dropped."""
    recon = _recon("listed", _clean_entries("amoxicillin"))
    recon["reconciliation"][0]["frequency"] = "TDS\tdaily"
    app, _ = gate(recon=recon)
    v = view(app)
    old = _hash_of_5a_before_this_rule(recon)
    assert old != v["units"][U5A]["sha256"]
    _store_finalised(fake_ddb, v, bound_5a=old)
    F.gen_row(fake_ddb)["draft"] = {"BOOL": not marked_reviewed}
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


def test_a_review_finalised_with_advice_that_cannot_be_confirmed_closes_even_when_its_decision_is_out_of_date(gate, fake_ddb):
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")), advice=ADVICE_TRIGGERS["another_hidden_character"])
    v = view(app)
    _store_finalised(fake_ddb, v, bound_5b="0" * 64)
    F.gen_row(fake_ddb)["draft"] = {"BOOL": False}
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


def test_a_review_finalised_properly_is_still_read(gate, fake_ddb):
    """The control: the same stored shape over a draft every value of which could have been typed."""
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")), advice=True)
    v = view(app)
    _store_finalised(fake_ddb, v)
    F.gen_row(fake_ddb)["draft"] = {"BOOL": False}
    v = view(app)
    assert v["finalised"] is True and all(v["units"][d]["can_release"] for d in RR.DOCS)


# =================================================================================================
# R4: PART C's final text
# =================================================================================================

def _clean_render(**kw):
    """A render whose PART C holds no note: one medicine, no mark."""
    i, step7, _ = laid_out(recon=_recon("listed", _clean_entries("amoxicillin")), **kw)
    return i, step7, RR.render(i, step7)


PROSE_C = "We gave you antibiotic tablets."


@pytest.mark.parametrize("name", sorted(WORDING))
def test_s7_part_cs_final_text_holds_none_of_the_flag_wording(name):
    _i, _step7, out = _clean_render()
    c = out["c_body"]
    assert c.count(PROSE_C) == 1 and "[" not in c and RR.final_document("part_c", out, None) == c
    for form, value in _forms(WORDING[name]).items():
        if "[" in value or "]" in value:
            continue                                               # the bracket has its own row, below
        typed = c.replace(PROSE_C, PROSE_C + " " + value)
        assert code(RR.final_document, "part_c", out, typed) == "clinician_note_in_part_c", (name, form)
        # with its banner sent back too: the check is on the text that would be released
        assert code(RR.final_document, "part_c", out, out["banner"] + "\n\n" + typed) == "clinician_note_in_part_c"


@pytest.mark.parametrize("bracket", ["[", "]", "[checked]", "see ]"])
def test_s7_part_cs_final_text_holds_no_square_bracket(bracket):
    _i, _step7, out = _clean_render()
    typed = out["c_body"].replace(PROSE_C, PROSE_C + " " + bracket)
    assert code(RR.final_document, "part_c", out, typed) == "clinician_note_in_part_c"


@pytest.mark.parametrize("name", ["assemble.UNVERIFIED_MARK", "assemble.INFERRED_MARK", "compose.HELD_MARK",
                                  "assemble.MED_STATUS.not_documented"])
def test_s7_wording_the_model_wrote_into_part_cs_prose_stops_the_accept_too(name):
    i, step7, _ = laid_out(recon=_recon("listed", _clean_entries("amoxicillin")))
    step7["sections"][1]["text"] = PROSE_C + " " + bare(WORDING[name])
    out = RR.render(i, step7)
    assert "[" not in out["c_body"]
    assert code(RR.final_document, "part_c", out, None) == "clinician_note_in_part_c"
    assert code(RR.stored_final, "part_c", out, "accepted_unchanged", out["c_body"]) == "clinician_note_in_part_c"
    fixed = out["c_body"].replace(" " + bare(WORDING[name]), "")
    assert RR.final_document("part_c", out, fixed) == fixed


@pytest.mark.parametrize("doc", ["part_a", "part_b"])
def test_the_list_is_never_held_against_part_a_or_part_b(doc):
    """Their marks are what the review exists to resolve, and their required blocks hold some of
    this wording. A clinician may type any of it there."""
    _i, _step7, out = _clean_render()
    text = out[doc].rstrip("\n") + "\n\n" + "\n".join(bare(note) for note in WORDING.values()) + "\n"
    assert RR.final_document(doc, out, text) == text


def test_s7_through_the_handler_on_an_edit_and_on_an_accept(gate, fake_ddb):
    pv = F.patient_version()
    pv["sections"][1]["text"] = PROSE_C + " " + AS.UNVERIFIED_MARK
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")), patient=pv)
    v = view(app)
    for unit in (U5A, U5B):
        status, v = post(app, v, unit, "accept")
        assert status == 201, v
    c = _body_of(v, "part_c")
    assert "[" not in c and AS.UNVERIFIED_MARK in c
    before = snapshot(fake_ddb)
    assert post(app, v, "part_c", "accept") == (422, {"ok": False, "error": "clinician_note_in_part_c"})
    hyphens = c.replace(AS.UNVERIFIED_MARK, "source not verified - CHECK the notes")
    assert post(app, v, "part_c", "edit", {"text": hyphens}) == (422, {"ok": False, "error": "clinician_note_in_part_c"})
    assert fake_ddb.items == before
    status, v2 = post(app, v, "part_c", "edit", {"text": c.replace(" " + AS.UNVERIFIED_MARK, "")})
    assert status == 201 and v2["units"]["part_c"]["state"] == {"action": "edited", "seq": 1}
    _same_on_the_next_read(app, v2)
    # the same wording stays in PART A, where the clinician may keep it
    a = v2["units"]["part_a"]["text"].replace("Cough and fever.", "Cough and fever " + AS.UNVERIFIED_MARK)
    status, v3 = post(app, v2, "part_a", "edit", {"text": a})
    assert status == 201 and AS.UNVERIFIED_MARK in v3["units"]["part_a"]["final_text"]


# =================================================================================================
# R5: the control characters of a document edit
# =================================================================================================

OTHER_CONTROLS = [chr(c) for c in list(range(32)) + [127] if chr(c) not in "\t\n"]
A_PROSE, C_PROSE = "GP to recheck U&E in 1 week.", "Your GP will check your blood test in 1 week."


def _with_a_hidden_character(character="\x0b"):
    """Model prose with a hidden character in PART A and in PART C; none in PART B."""
    comp = F.composition()
    section = next(s for s in comp["sections"] if s["part"] == "part_a" and s["heading"] == "follow_up")
    assert section["text"] == A_PROSE
    section["text"] = A_PROSE.replace("recheck", "recheck" + character)
    pv = F.patient_version()
    assert pv["sections"][3]["text"] == C_PROSE
    pv["sections"][3]["text"] = C_PROSE.replace("check", "check" + character)
    return dict(recon=_recon("listed", _clean_entries("amoxicillin")), composition_=comp, patient=pv)


def test_the_hidden_characters_of_each_draft_are_counted_by_document():
    i, step7, _ = laid_out(**_with_a_hidden_character())
    assert RR.draft_controls(i, step7) == {"part_a": [0x0b], "part_b": [], "part_c": [0x0b]}
    i, step7, _ = laid_out()
    assert RR.draft_controls(i, step7) == {"part_a": [], "part_b": [], "part_c": []}
    assert RR.other_controls("a\tb\nc\x0bd\x7fe\x0b") == frozenset("\x0b\x7f")


@pytest.mark.parametrize("doc", RR.DOCS)
def test_r5_a_document_edit_may_keep_a_tab_anywhere(doc):
    _i, _step7, out = _clean_render()
    body = RR.generated_body(doc, out)
    assert "\t" not in body
    # (a blank line first: PART C ends with its advice section, which must end where it ended)
    typed = body.replace("1 week", "1\tweek") + "\n\tA line the clinician added.\n"
    assert RR.final_document(doc, out, typed) == typed
    assert RR.stored_final(doc, out, "edited", typed) == typed


@pytest.mark.parametrize("doc", RR.DOCS)
def test_s8_a_document_edit_holds_no_other_control_character_that_its_draft_does_not(doc):
    _i, _step7, out = _clean_render()
    body = RR.generated_body(doc, out)
    for c in OTHER_CONTROLS:
        typed = body.replace("1 week", "1" + c + "week")
        assert refusal(RR.final_document, doc, out, typed) == ("edit_invalid", {"field": "text"}), ord(c)


def test_r5_a_document_edit_may_keep_a_character_its_own_draft_holds_and_no_other():
    i, step7, _ = laid_out(**_with_a_hidden_character("\x0b"))
    out = RR.render(i, step7)
    a, b, c = (RR.generated_body(doc, out) for doc in RR.DOCS)
    assert "\x0b" in a and "\x0b" not in b and "\x0b" in c
    # kept where it stands, with a word changed beside it; and kept after being moved or repeated
    for doc, body in (("part_a", a), ("part_c", c)):
        kept = body.replace("1 week", "7 days")
        assert "\x0b" in kept and RR.final_document(doc, out, kept) == kept
        assert RR.stored_final(doc, out, "edited", kept) == kept
        repeated = body.replace("1 week", "1\x0bweek")
        assert RR.final_document(doc, out, repeated) == repeated          # per character, not per place
        # another character: the draft does not hold it
        assert refusal(RR.final_document, doc, out, body.replace("1 week", "1\x07week")) == (
            "edit_invalid", {"field": "text"})
    # "the draft of that document": PART B's draft holds none, so PART B's edit may hold none
    assert refusal(RR.final_document, "part_b", out, b.replace("1 week", "1\x0bweek")) == ("edit_invalid", {"field": "text"})


S8_REASONS = {     # name: what is sent for PART A in place of its text
    "not_text": lambda body: 5,
    "a_list": lambda body: [body],
    "empty": lambda body: "",
    "only_white_space": lambda body: " \n\t \n",
    "one_character_over_the_limit": lambda body: body + "x" * (RR.MAX_DOCUMENT_CHARS + 1 - len(body)),
    "double_braces": lambda body: body + "{{MEDICATIONS}}\n",
    "empty_double_braces": lambda body: body + "{{}}\n",
    "a_character_utf_8_cannot_encode": lambda body: body + "\ud800\n",
    "a_hidden_character_that_was_typed_or_pasted": lambda body: body + "bell\x07\n",
    "a_carriage_return_that_was_pasted": lambda body: body.replace("\n", "\r\n"),
}


@pytest.mark.parametrize("name", sorted(S8_REASONS))
def test_s8_every_reason_a_document_edit_is_refused_for(name):
    _i, _step7, out = _clean_render()
    sent = S8_REASONS[name](out["part_a"])
    assert refusal(RR.final_document, "part_a", out, sent) == ("edit_invalid", {"field": "text"})


def test_r5_through_the_handler(gate, fake_ddb):
    app, _ = gate(**_with_a_hidden_character("\x0b"))
    v = view(app)
    for unit in (U5A, U5B):
        status, v = post(app, v, unit, "accept")
        assert status == 201, v
    a, b = v["units"]["part_a"]["text"], v["units"]["part_b"]["text"]
    before = snapshot(fake_ddb)
    assert post(app, v, "part_b", "edit", {"text": b.replace("1 week", "1\x0bweek")}) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"field": "text"}})
    assert post(app, v, "part_a", "edit", {"text": a.replace("1 week", "1\x07week")}) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"field": "text"}})
    assert fake_ddb.items == before
    status, v = post(app, v, "part_a", "edit", {"text": a.replace("1 week", "7\tdays")})
    assert status == 201 and "\x0b" in v["units"]["part_a"]["final_text"] and "7\tdays" in v["units"]["part_a"]["final_text"]
    _same_on_the_next_read(app, v)


# =================================================================================================
# R6: the two blocks stand once in every document
# =================================================================================================

def block_texts(i: dict) -> dict:
    """The medicines box and the safety-net block of each document, as the renderer builds them
    (review_render.render: `meds_block`, `advice_lines`, `meds_b`, `meds_c`, `advice_c`)."""
    recon, sn = i["reconciliation"], i["safety_net"]
    return {
        ("part_a", "medications"): "MEDICATIONS:\n" + AS.meds_box_a(recon),
        ("part_a", "safety_net"): "SAFETY NET:\n" + sn["part_ab"],
        ("part_b", "medications"): "MEDICATIONS:\n" + AS.meds_box_b(recon),
        ("part_b", "safety_net"): "SAFETY NET:\n" + sn["part_ab"],
        ("part_c", "medications"): "Your medicines\n" + RN.medicines_box(recon),
        ("part_c", "safety_net"): "Advice and getting help\n" + sn["part_c"],
    }


COPIES = {     # how model prose holds a block -> (the prose, does the draft stay open)
    "the_block_to_the_letter_after_a_sentence": (lambda block: "Seen today.\n" + block, False),
    "the_block_and_nothing_else": (lambda block: block, False),
    "the_block_then_more_prose": (lambda block: block + "\nNothing else.", False),
    "the_block_without_its_heading": (lambda block: "Seen today.\n" + block.split("\n", 1)[1], True),
    "the_block_with_its_lines_indented": (lambda block: "Seen today.\n " + block.replace("\n", "\n "), True),
    "the_block_with_a_word_after_its_heading": (lambda block: "Seen today.\n" + block.replace("\n", " x\n", 1), True),
}
WHERE = {      # the prose section a copy is put in: above the real block, and below it or between the two
    "part_a": ("presenting_complaint", "follow_up"), "part_b": ("admission_summary", "follow_up"),
    "part_c": (0, 3),
}
SIX = [(doc, block) for doc in RR.DOCS for block in ("medications", "safety_net")]
# PART A's safety-net block cannot be copied into a draft that completes: a second "SAFETY NET:"
# heading fails the worker's own check (gate_cannot_read_a), and the review's (advice_not_readable).
FIVE = [pair for pair in SIX if pair != ("part_a", "safety_net")]


def _put_in_prose(i, step7, doc, place, text):
    if doc == "part_c":
        assert step7["sections"][place]["heading"] not in ("medicines", "safety_net")
        step7["sections"][place]["text"] = text
    else:
        section = next(s for s in i["composition"]["sections"] if s["part"] == doc and s["heading"] == place)
        section["text"] = text


@pytest.mark.parametrize("place", [0, 1], ids=["above", "below"])
@pytest.mark.parametrize("name", sorted(COPIES))
@pytest.mark.parametrize("doc,block", FIVE, ids=[f"{d}_{b}" for d, b in FIVE])
def test_r6_a_copy_of_either_block_in_model_prose_closes_the_draft_in_every_document(doc, block, name, place):
    make, stays_open = COPIES[name]
    i, step7, outcome = laid_out(advice=True)
    plain = RR.render(copy.deepcopy(i), copy.deepcopy(step7))
    text = block_texts(i)[(doc, block)]
    assert text.count("\n") >= 1
    _put_in_prose(i, step7, doc, WHERE[doc][place], make(text))
    if stays_open:
        out = RR.render(i, step7)
        assert RR.block_copies(i, step7) == []
        assert [b["block"] for b in out["required"][doc]] == [b["block"] for b in plain["required"][doc]]
        return
    assert code(RR.render, i, step7) == "block_not_found"
    assert RR.block_copies(i, step7) == [{"doc": doc, "block": block, "places": 2}]
    stored = copy.deepcopy(outcome.stored)
    stored["templates"]["composition"], stored["templates"]["patient"] = i["composition"], step7
    assert code(RR.generated, {}, {}, stored["units"], stored["templates"], stored["generated_on"]) == "rerender_mismatch"


def test_r6_part_as_safety_net_block_copied_into_prose_is_closed_by_the_heading_count_as_before():
    i, step7, _ = laid_out(advice=True)
    _put_in_prose(i, step7, "part_a", "follow_up", "Seen today.\n" + block_texts(i)[("part_a", "safety_net")])
    assert code(RR.render, i, step7) == "advice_not_readable"


def test_r6_a_draft_with_no_copy_reports_none_and_every_real_render_passes():
    for kw in ({}, {"advice": True}, {"advice": True, "held": True, "language": True}, {"status": "none_required"}):
        i, step7, _ = laid_out(**kw)
        assert RR.block_copies(i, step7) == [], kw
        RR.render(i, step7)


def test_r6_a_copy_inside_the_other_of_the_two_blocks_is_that_blocks_text_and_the_draft_stays_open():
    """Ruling 3 (the two cases of 12 Dec 2026). A copy of PART C's advice section inside a medicine
    the model wrote with line breaks is the medicines box's text: R2 marks that entry, so no decided
    document can hold the copy. A quotation of PART C's medicines box inside typed advice is the
    advice's text."""
    i, step7, outcome = laid_out(recon=_with_lines_inside("Advice and getting help", SN.ADULT_LINE, indent=""))
    out = RR.render(i, step7)
    assert out["c_body"].count("Advice and getting help\n" + SN.ADULT_LINE + "\n") == 2
    assert RR.block_copies(i, step7) == []
    g = RR.generated_5a(outcome.stored["units"]["reconciliation"])
    assert g["entries"][0]["marks"] == [MARK] and code(RR.check_5a, g) == "marks_unresolved"
    # typed advice that quotes PART C's medicines box, heading and all
    i, step7, _ = laid_out(recon=_recon("listed", _clean_entries("amoxicillin")))
    box = "Your medicines\n" + RN.medicines_box(i["reconciliation"])
    typed = dict(i, safety_net=RR.safety_net_for_render(i["safety_net"], box))
    out = RR.render(typed, step7)
    assert out["c_body"].count(box + "\n") == 2 and RR.block_copies(typed, step7) == []


def test_r6_in_part_a_the_exclusion_opens_no_draft_the_base_closed():
    """A medicine the model wrote with line breaks that copies PART A's safety-net block: the copy
    is inside the medicines box, so R6 does not count it. The draft is closed all the same, as at
    the base: PART A then has two "SAFETY NET:" headings (advice_not_readable). The worker's own
    check refuses such a generation before any review."""
    i, step7, _ = laid_out(advice=True)
    block = block_texts(i)[("part_a", "safety_net")]
    i["reconciliation"]["reconciliation"][0]["frequency"] = "TDS\n" + block + "\ndaily"
    assert AS.assemble_clinical(copy.deepcopy(i))["part_a"].count(block + "\n") == 2
    assert code(RR.render, i, step7) == "advice_not_readable"


@pytest.mark.parametrize("doc,block", [p for p in FIVE if p[0] != "part_a"], ids=lambda v: v)
def test_r6_through_the_handler_the_draft_is_closed_at_load_with_the_closed_sentence(gate, fake_ddb, doc, block):
    """The worker releases such a draft; the review does not open it. At load the caller gets 409
    rerender_mismatch (the render's block_not_found is folded into it), whose sentence is the one
    for every draft that cannot be reviewed."""
    i, step7, _ = laid_out(advice=True)
    text = "Seen today.\n" + block_texts(i)[(doc, block)]
    comp, pv = F.composition(), F.patient_version()
    if doc == "part_c":
        pv["sections"][3]["text"] = text
    else:
        next(s for s in comp["sections"] if s["part"] == doc and s["heading"] == "follow_up")["text"] = text
    app, outcome = gate(advice=True, composition_=comp, patient=pv)
    assert outcome.bundle[doc].count(block_texts(i)[(doc, block)] + "\n") == 2
    _refused_everywhere(app, fake_ddb, 409, "rerender_mismatch")
    messages = json.loads((ROOT / "ui-spa" / "src" / "review" / "messages.json").read_text(encoding="utf-8"))
    assert messages["review"]["by_status"]["409"]["rerender_mismatch"] == {"text": CLOSED, "after": "closed"}


# =================================================================================================
# Codex round 1 on PR #25 (at 9abdca6), 13 Dec 2026. The author's rulings of the same day, about 17:30.
# =================================================================================================
# P1 2 (the match) and P2 (the drift test) are held above, where the list is. Here: what the
# server answers when the screen sends a value exactly (P1 1), and what a refusal's indices mean (P1 3).

# --- P1 1: a value that holds a control character, sent exactly, is refused and nothing is recorded ----
# The screen's part is in ui-spa/src/review/values.test.tsx: it never empties, trims or normalises
# such a value, and always sends it as an edit. This is the server's part, and that S4 and S5 are
# true of each refusal: both name tabs, a line break ("on one line", for a field) and a character
# that cannot be sent.

SENT_EXACTLY = {     # name: (the field, the value the screen sends, the words of S4 that say why)
    "a_tab_alone_in_place_of_the_dose": ("dose", "\t", "no tabs"),
    "a_tab_after_an_unchanged_dose": ("dose", "500mg\t", "no tabs"),
    "a_tab_after_an_unchanged_medicine": ("drug", "amoxicillin\t", "no tabs"),
    "a_line_break_alone_in_an_empty_route": ("route", "\n", "on one line"),
    "a_line_break_after_the_frequency": ("frequency", "TDS\n", "on one line"),
    "another_hidden_character_alone": ("previous_dose", "\x0b", "no character that cannot be sent"),
    "a_delete_after_the_dose": ("dose", "500mg\x7f", "no character that cannot be sent"),
}


@pytest.mark.parametrize("name", sorted(SENT_EXACTLY))
def test_codex_a_field_that_holds_a_control_character_is_refused_with_s4_and_nothing_is_recorded(gate, fake_ddb, name):
    field, value, words = SENT_EXACTLY[name]
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin", "ramipril")))
    v = view(app)
    before = snapshot(fake_ddb)
    edit = confirm_all(v)
    edit["entries"][0][field] = value
    assert post(app, v, U5A, "edit", edit) == (422, {"ok": False, "error": "edit_invalid",
                                                    "detail": {"entry": 0, "field": field}})
    assert fake_ddb.items == before and view(app) == v              # the dose is where it was
    messages = json.loads((ROOT / "ui-spa" / "src" / "review" / "messages.json").read_text(encoding="utf-8"))
    assert words in messages["review"]["edit_invalid"]["entry_field"]


@pytest.mark.parametrize("value,words", [("\t", "no tabs"), ("return to A&E if breathing gets worse\t", "no tabs"),
                                         ("Rest at home.\x07", "no character that cannot be sent"),
                                         ("Rest\x0bat home.", "no character that cannot be sent")])
def test_codex_advice_that_holds_a_control_character_is_refused_with_s5_and_nothing_is_recorded(gate, fake_ddb, value, words):
    app, _ = gate(advice=True)
    v = view(app)
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "edit", {"advice": value}) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"field": "advice"}})
    assert fake_ddb.items == before
    messages = json.loads((ROOT / "ui-spa" / "src" / "review" / "messages.json").read_text(encoding="utf-8"))
    assert words in messages["review"]["edit_invalid"]["advice"]


# --- P1 3: the indices a refusal names are places in the list it was asked about --------------------
# The screen names each entry "{name} (entry {n})", with n the number in the entry's heading. For
# that to be the right entry, an index must be a place in the list as the screen counts it: the
# view's list on the accept path, and the list AS SENT on the edit path - which leaves out a
# removed entry, as the screen's headings do.

def test_codex_the_indices_of_a_refusal_are_places_in_the_views_list_or_in_the_list_as_sent(gate, fake_ddb):
    app, _ = gate()                                       # amoxicillin (no mark), then three marked entries
    v = view(app)
    rows = [dict(r, confirmed=False) for r in confirm_all(v)["entries"]]
    assert [r["drug"] for r in rows] == ["amoxicillin", "ramipril", F.SENTINEL_DRUG, "paracetamol"]

    def refused(entries, status="listed"):
        return post(app, v, U5A, "edit", {"discharge_status": status, "entries": entries})

    # the accept path: places in the view's list
    assert post(app, v, U5A, "accept") == (409, {"ok": False, "error": "marks_unresolved", "detail": {"entries": [1, 2, 3]}})
    # the edit path, nothing removed: the same places
    assert refused(rows)[1]["detail"] == {"entries": [1, 2, 3]}
    # the first entry removed: every later entry is one place earlier, as its heading is one number lower
    assert refused(rows[1:])[1]["detail"] == {"entries": [0, 1, 2]}
    # a marked entry in the middle removed
    assert refused([rows[0], rows[1], rows[3]])[1]["detail"] == {"entries": [1, 2]}
    # an entry added at the top: every generated entry is one place later
    added = {"entry_id": None, "drug": F.SENTINEL_EDIT, "tag": "new", "dose": "40mg"}
    assert refused([added] + rows)[1]["detail"] == {"entries": [2, 3, 4]}
    # the status reason names places in the list as sent too
    ticked = [dict(r, confirmed=True) for r in rows]
    assert refused(ticked[1:], "none_required") == (409, {"ok": False, "error": "status_contradicts_entries", "detail": {
        "reason": "active_entry_under_no_list", "entries": [0, 1, 2]}})
    assert refused(ticked, "none_required")[1]["detail"]["entries"] == [0, 1, 2, 3]


def test_codex_two_entries_whose_names_differ_only_by_a_tab_are_two_places_and_only_the_second_is_held(gate, fake_ddb):
    """Codex's case: "Example SR" and "Example\\tSR", both marked by 8a, only the second held."""
    entries = _clean_entries("Example SR", "Example\tSR")
    for e in entries:
        e["citation_status"] = "citation_unverified"
    app, _ = gate(recon=_recon("listed", entries))
    v = view(app)
    assert [e["drug"] for e in v["units"][U5A]["entries"]] == ["Example SR", "Example\tSR"]
    assert post(app, v, U5A, "accept") == (409, {"ok": False, "error": "marks_unresolved",
                                                 "detail": {"entries": [0, 1], MARK: [1]}})


# =================================================================================================
# The follow-on rulings of 13 Dec 2026, about 18:00: the match reads letters and digits only
# =================================================================================================
# The tests of the match itself are above, where the list is. Here: the false-match count the
# ruling asks for, as counts only. `flag_wording_in` is run over every synthetic text the
# repository may be read for, outside text the pipeline itself printed as a note, and outside the
# values this pull request's own fixtures plant to be refused. Expected: none.

FIXTURES_JSON = ROOT / "ui-spa" / "src" / "test" / "fixtures" / "review-views.json"
SENTINEL = " zqxj "                # letters, so that taking a note out never joins the text on either side of it


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def synthetic_texts() -> dict:
    """source -> the texts: the canary scenarios' notes; every document, advice and field value of
    the review fixtures (and the notes and the normalising cases they carry); every string value of
    tests/fixtures/*.json. Never evals/runs/, evals/calibration/ or docs/_local/."""
    scenarios = json.loads((ROOT / "src" / "canary" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    fixtures = json.loads(FIXTURES_JSON.read_text(encoding="utf-8"))
    out = {"canary_notes": [sc["notes"] for sc in scenarios],
           "review_fixture_notes": [i["notes"] for i in fixtures["inputs"].values()],
           "review_fixture_documents": [], "review_fixture_advice": [], "review_fixture_fields": [],
           "review_fixture_citations": [], "review_fixture_normalising_cases": list(_strings(fixtures["normal_cases"]))}
    for view in fixtures["views"].values():
        units = view["units"]
        for doc in RR.DOCS:
            out["review_fixture_documents"] += [t for t in (units[doc]["text"], units[doc]["final_text"]) if t]
        out["review_fixture_advice"].append(units[U5B]["advice_text"])
        for entry in units[U5A]["entries"]:
            out["review_fixture_fields"] += [entry[f] for f in FIELDS if entry[f]]
            out["review_fixture_citations"] += [c["quote"] for c in entry["cites"] if c["quote"]]
    for path in sorted((ROOT / "tests" / "fixtures").glob("*.json")):
        out["tests_fixtures_" + path.stem] = list(_strings(json.loads(path.read_text(encoding="utf-8"))))
    return out


def _banner_pattern():
    import re
    opening, rest = AS.C_BANNER.split("{n}")
    return re.compile(re.escape(opening) + r"\d+" + re.escape(rest).replace(re.escape("{s}"), "s?"))


def count_matches(texts: list[str], planted: list[str]) -> dict:
    """Counts only. `printed`: notes the pipeline itself printed, to the letter, taken out first.
    `planted`: values this pull request's fixtures plant to be refused, taken out before them.
    `matched`: texts in which the match still finds a note: a false match."""
    printed_as = sorted({note for note in WORDING.values() if note != WORDING["assemble.C_BANNER"]}, key=len, reverse=True)
    banner = _banner_pattern()
    counts = {"texts": len(texts), "characters": sum(len(t) for t in texts), "planted": 0, "printed": 0, "matched": 0}
    for text in texts:
        for value in planted:
            counts["planted"] += text.count(value)
            text = text.replace(value, SENTINEL)
        text, n = banner.subn(SENTINEL, text)
        counts["printed"] += n
        for note in printed_as:
            counts["printed"] += text.count(note)
            text = text.replace(note, SENTINEL)
        counts["matched"] += bool(RR.flag_wording_in(text))
    return counts


def false_match_counts() -> dict:
    import build_review_views as B
    return {source: count_matches(texts, [B.HELD_DOSE]) for source, texts in synthetic_texts().items()}


def test_the_match_finds_no_note_in_the_repositorys_synthetic_texts_outside_what_the_pipeline_printed():
    counts = false_match_counts()
    assert len(counts) == 10 and all(c["texts"] > 0 for c in counts.values()), counts
    assert sum(c["texts"] for c in counts.values()) > 1000
    assert counts["canary_notes"]["texts"] == 18 and counts["review_fixture_documents"]["printed"] > 50
    assert counts["review_fixture_fields"]["planted"] >= 1               # the control: the planted value is seen
    assert {source: c["matched"] for source, c in counts.items() if c["matched"]} == {}


def test_the_false_match_count_can_fire_positive_control():
    plain = "Seen today.\nSource not verified; check the notes.\nHome tomorrow."
    assert count_matches([plain], [])["matched"] == 1
    printed = "- Amoxicillin 500mg TDS \u2014 NEW " + AS.UNVERIFIED_MARK + "\n" + AS.C_BANNER.format(n=3, s="s")
    assert count_matches([printed], []) == {"texts": 1, "characters": len(printed), "planted": 0, "printed": 2, "matched": 0}
    # taking a printed note out never joins what stood on either side of it into a note
    joined = "source not verified " + RN.NOTE_UNVERIFIED + " check the notes"
    assert count_matches([joined], [])["matched"] == 0
