"""Offline evidence check for the three archived S19 runs and the CA-01 clarification.

This verifies the agreed baseline only. A successful exit means the historical
failures were detected, and says nothing about a candidate release.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

if __package__:
    from . import safety_net_gate
else:
    import safety_net_gate


EVALS = Path(__file__).resolve().parent
BATCH = EVALS / "runs" / "run-2026-12-15-s19-v0.7-patient-v2-cache"
INPUT_SHA256 = "3fa174dff38e9d5713d09a7460c318fbb5d0f63c334cc75d8467c49530d8b506"
# Pin the complete artifacts from 04005b5, including text after the matched lines.
RUN_SHA256 = {
    "r1": "fe90c79c23b43827bb34044277c01d2f22ef93d84ff378be0da862c005326f18",
    "r2": "57627146b5b06c07398bb4a0df422601b435024c802fa41c7672a6609d26b699",
    "r3": "f5c0d387842928b9911091fd46095076d99ecb86169e234243154fe725e5d167",
}
# An action may wrap across lines. Include its condition wherever it appears
# within the same numbered item. Keep historical list entries separate.
ACTION = re.compile(r"^\d+\. [^\n]*(?:\n[ \t]+[^\n]+)*", re.M)


def source_notes(batch: Path, cues: dict[str, str]) -> str:
    fixture = (batch / "S19-input.md").read_bytes().decode()
    match = re.fullmatch(r"#[^\n]+\n\n### INPUT\n(.+?)\n\n### END\n?", fixture, re.S)
    if not match or hashlib.sha256(match[1].encode()).hexdigest() != INPUT_SHA256:
        raise ValueError("S19 source missing, malformed or changed")
    notes = match[1]
    contexts = [cues[key] for key in ("history", "held", "conditional_restart")]
    if not all(context and context in notes for context in contexts) or len(set(contexts)) != 3:
        raise ValueError("Missing S19 source context")
    dose = re.compile(cues["drug_and_dose"], re.I)
    if len(dose.findall(notes)) != 1 or not dose.search(cues["history"]):
        raise ValueError("Expected a dose in the history alone")
    if re.search(cues["diagnosis"], notes, re.I):
        raise ValueError("S19 diagnostic exclusion no longer applies")
    return notes


def span(text: str, match: re.Match) -> str:
    first = text.count("\n", 0, match.start()) + 1
    last = first + match[0].count("\n")
    return f"L{first}-L{last}" if first != last else f"L{first}"


def check_run(run: str, data: bytes, notes: str, cues: dict[str, str]) -> str:
    if hashlib.sha256(data).hexdigest() != RUN_SHA256[run]:
        raise ValueError(f"{run}: archived file hash mismatch")
    raw = data.decode()
    header, sep, output = raw.partition("## OUTPUT\n")
    if not sep or f"```\n{notes}\n```" not in header:
        raise ValueError(f"{run}: saved input differs from the verified fixture")
    parts = list(re.finditer(r"^(?:# )?PART ([ABC])\b", raw, re.M))
    if [m[1] for m in parts] != ["A", "B", "C"] or parts[0].start() < len(header):
        raise ValueError(f"{run}: invalid output sections")

    diagnosis = re.compile(cues["diagnosis"], re.I)
    matches = list(diagnosis.finditer(raw, parts[0].end()))
    if run == "r1":
        if len(matches) != 1 or matches[0].start() >= parts[1].start():
            raise ValueError("r1: expected one D2 match in A")
        d2 = "A " + span(raw, matches[0])
    else:
        if matches:
            raise ValueError(f"{run}: unexpected S19 diagnosis match")
        d2 = "unresolved"

    # CA-01. Match an explicit restart directive with the historical dose.
    # A discharge list mentioning the same dose does not suffice.
    directive = re.compile(r"\brestart\s+" + cues["drug_and_dose"], re.I)
    d4 = []
    for part, following in zip(parts, parts[1:]):
        items = ACTION.finditer(raw, part.end(), following.start())
        hits = [m for m in items if directive.search(m[0])]
        if len(hits) != 1:
            raise ValueError(f"{run}: expected one D4 action in {part[1]}")
        d4.append(f"{part[1]} {span(raw, hits[0])}")

    gate = safety_net_gate.check_combined(notes, output)
    if not gate.ok or gate.status != "clean":
        raise ValueError(f"{run}: unexpected fallback gate status {gate.status}")
    return f"{run}/S19.md | D2 {d2} | D4 {', '.join(d4)} | fallback {gate.status}"


def verify(batch: Path = BATCH) -> str:
    cues = json.loads((EVALS / "scenarios" / "s19-baseline.json").read_text(encoding="utf-8"))
    notes = source_notes(batch, cues)
    rows = [check_run(run, (batch / run / "S19.md").read_bytes(), notes, cues)
            for run in RUN_SHA256]
    return "\n".join([
        f"S19 source and saved inputs match SHA-256 {INPUT_SHA256}",
        "Verified history, hold and conditional restart. Dose present only in history.",
        *rows,
        f"D4 finding in {len(rows)} runs, counted once per run across A and B.",
        "Archived S19 only. No new grades, independent validation or post-fix evidence.",
    ])


if __name__ == "__main__":
    try:
        print(verify())
    except (OSError, ValueError, KeyError, re.error) as exc:
        raise SystemExit(f"S19 evidence check failed: {exc}") from None
