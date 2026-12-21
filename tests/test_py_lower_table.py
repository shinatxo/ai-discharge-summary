"""Codex re-check 2 on PR #34, finding 6 (decision 52; the plan approved in decision 58).

The SPA's duplicate check lower-cases medicine names from ui-spa/src/review/pyLower.json: this Python's own str.lower,
as data (tests/build_py_lower.py), because the review function compares names with str.lower and JavaScript's
toLowerCase uses the runtime's Unicode. These tests build the table again and fail if the committed file differs.
"""

from __future__ import annotations

import json
import unicodedata

import build_py_lower as B


def _committed() -> dict:
    return json.loads(B.OUT.read_text(encoding="utf-8"))


def test_the_committed_table_is_this_pythons_str_lower():
    assert B.OUT.read_text(encoding="utf-8") == B.dumps(B.table())


def test_it_is_python_313s_unicode_the_review_function_compares_with():
    data = _committed()
    assert (data["python"], data["unicode"]) == ("3.13", unicodedata.unidata_version)


def test_the_table_alone_gives_str_lower_on_every_character_it_changes_and_on_the_final_sigma_contexts():
    data = _committed()
    every = " ".join(chr(cp) for cp, _low in data["lower"])
    contexts = ["\u03a3\u0391\u03a3", "\u0391\u03a3", "\u0391\u03a3 \u0391", "\u03a3", "\u0391\u03a3\u0391", "\u0391'\u03a3",
                "\u0391\u0301\u03a3", "\u0391\u03a3\u0301", "\u0391\u03a3\u0301\u0391", "1\u03a3", "\u0391\u03a31",
                "\u0391.\u03a3", "\u0391\u03a3.\u0391", "\u039f\u0394\u03a5\u03a3\u03a3\u0395\u03a5\u03a3"]
    for text in [every, *contexts]:
        assert B.py_lower(text, data) == text.lower(), text


def test_the_probe_reads_the_two_sets_the_final_sigma_rule_uses():
    data = _committed()

    def within(key: str, cp: int) -> bool:
        return any(a <= cp <= b for a, b in data[key])

    assert within("cased", ord("A")) and within("cased", ord("\u03c3")) and not within("cased", ord("1"))
    for cp in (ord("'"), ord("."), 0x0301, 0x00AD):
        assert within("case_ignorable", cp) and not within("cased", cp), hex(cp)
    for cp in (ord(" "), ord("1"), ord("-")):
        assert not within("case_ignorable", cp) and not within("cased", cp), hex(cp)


def test_codex_re_check_2s_pair_is_two_names_to_python():
    data = _committed()
    assert 0xA7CB not in {cp for cp, _low in data["lower"]}
    assert "QZ\ua7cb".strip().lower() != "QZ\u0264".strip().lower()
