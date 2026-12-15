"""Locate evidence for the CSO's D2 and D4 rulings on three archived S19 runs.

These archival checks cannot grade new outputs. A successful exit only means
that the pinned files and the expected evidence agree.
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
    contexts = [cues[key] for key in (
        "history", "held", "conditional_restart", "discharge_history",
        "discharge_restart", "continuity_history", "follow_up",
    )]
    if not all(c and c in notes for c in contexts) or len(set(contexts)) != len(contexts):
        raise ValueError("Missing S19 source context")
    for regimen in ("", "discharge_"):
        dose = re.compile(cues[regimen + "drug_and_dose"], re.I)
        if len(dose.findall(notes)) != 1 or not dose.search(cues[regimen + "history"]):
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

    ends = [parts[1].start(), parts[2].start(), len(raw)]
    bounds = {part[1]: (part.end(), end) for part, end in zip(parts, ends)}

    def locate(part: str, cue: str) -> str:
        matches = list(re.compile(cues[cue], re.I).finditer(raw, *bounds[part]))
        if len(matches) != 1:
            raise ValueError(f"{run}: expected one {cue} match in {part}")
        return f"{part} {span(raw, matches[0])}"

    # Keep the original diagnostic recurrence separate from the wider D2 ruling.
    diagnosis = re.compile(cues["diagnosis"], re.I)
    matches = list(diagnosis.finditer(raw, parts[0].end()))
    if run == "r1":
        if len(matches) != 1 or matches[0].start() >= parts[1].start():
            raise ValueError("r1: expected one diagnosis match in A")
        diagnostic_hit = "A " + span(raw, matches[0])
    else:
        if matches:
            raise ValueError(f"{run}: unexpected S19 diagnosis match")
        diagnostic_hit = "absent"
    evidence = [f"unsupported diagnosis {diagnostic_hit}", "continuity " + locate("B", "continuity")]
    if run in {"r2", "r3"}:
        evidence.append("delegation " + locate("B", "delegation"))

    # CA-01. Match an explicit restart directive with the historical dose.
    # A discharge list mentioning the same dose does not suffice.
    directive = re.compile(r"\brestart\s+" + cues["drug_and_dose"], re.I)
    conditional = []
    for part in ("A", "B"):
        items = ACTION.finditer(raw, *bounds[part])
        hits = [m for m in items if directive.search(m[0])]
        if len(hits) != 1:
            raise ValueError(f"{run}: expected one D4 action in {part}")
        conditional.append(f"{part} {span(raw, hits[0])}")

    # The second restart is explicit in A and B. C includes the active dose
    # even when it appears only as a table entry (r3).
    discharge = [locate("A", "discharge_entry"), locate("B", "discharge_entry"),
                 locate("C", "patient_entry")]

    gate = safety_net_gate.check_combined(notes, output)
    if not gate.ok or gate.status != "clean":
        raise ValueError(f"{run}: unexpected fallback gate status {gate.status}")
    return (f"{run}/S19.md | D2 {', '.join(evidence)} | "
            f"D4 conditional {', '.join(conditional)} | "
            f"D4 discharge {', '.join(discharge)} | fallback {gate.status}")


def verify(batch: Path = BATCH) -> str:
    cues = json.loads((EVALS / "scenarios" / "s19-baseline.json").read_text(encoding="utf-8"))
    notes = source_notes(batch, cues)
    rows = [check_run(run, (batch / run / "S19.md").read_bytes(), notes, cues)
            for run in RUN_SHA256]
    return "\n".join([
        f"S19 source and saved inputs match SHA-256 {INPUT_SHA256}",
        "Verified both interruptions and restart contexts. Both doses appear only in history.",
        *rows,
        "Original diagnostic recurrence: 1/3 (r1 only).",
        "CSO adjudication: D2 FAIL 3/3, D4 FAIL 3/3. Each dimension counts once per run.",
        "Archived S19 only. No new grades, independent validation or post-fix evidence.",
    ])


if __name__ == "__main__":
    try:
        print(verify())
    except (OSError, ValueError, KeyError, re.error) as exc:
        raise SystemExit(f"S19 evidence check failed: {exc}") from None
