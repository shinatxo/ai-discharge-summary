"""Offline HAZ-06 checks and an opt-in, single synthetic cold generation.

No clinical grades. Findings identify evidence to review, not a release decision.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import check_s19_baseline as baseline
import haz06_prompts as prompts
import run_cold_eval as cold
import safety_net_gate

EVALS = Path(__file__).resolve().parent
HEADINGS = re.compile(r"^[#*> \t]*PART\s+([ABC])\b[^\n]*", re.I | re.M)


def cases():
    """Only registered synthetic inputs are eligible. Never send probe data."""
    source = cold.extract_scenario_input(baseline.BATCH / "S19-input.md", "S19")
    if prompts.digest(source) != baseline.INPUT_SHA256:
        raise ValueError("S19 fixture hash mismatch")
    data = json.loads((EVALS / "scenarios/haz06-contrasts.json").read_text(encoding="utf-8"))
    if set(data) != {"H1", "H2", "H3", "M1", "M2", "M3", "F1", "F2"}:
        raise ValueError("Unexpected contrast set")
    data["S19"] = {"notes": source, "probes": json.loads(
        (EVALS / "scenarios/s19-probes.json").read_text(encoding="utf-8"))}
    for key, case in data.items():
        seen = set()
        if not case["notes"].startswith("SYNTHETIC") or not case["probes"]:
            raise ValueError(f"Missing synthetic case or probes: {key}")
        for probe in case["probes"]:
            if (probe["id"] in seen or not probe["source"] or probe["source"] not in case["notes"]
                    or not re.fullmatch("[ABC]+", probe["parts"])
                    or ("require" in probe) == ("forbid" in probe)):
                raise ValueError(f"Inconsistent source probe: {key}")
            seen.add(probe["id"])
            re.compile(probe.get("require") or probe["forbid"], re.I)
    return data


def sections(text):
    """A truncated or mixed-up draft cannot supply a trustworthy second pass."""
    markers = list(HEADINGS.finditer(text))
    if [m[1].upper() for m in markers] != list("ABC"):
        raise ValueError("Expected a single ordered A, B, C")
    ends = [m.start() for m in markers[1:]] + [len(text)]
    parts = {m[1].upper(): text[m.end():end].strip() for m, end in zip(markers, ends)}
    if not all(parts.values()):
        raise ValueError("Empty draft section")
    return parts


def _plain(text):
    return " ".join(re.sub(r"[*\u0060]", "", text).split())


def trace(notes, summary):
    """Map each marked assertion to an exact input span. Meaning still needs review."""
    fields = list(re.finditer(r"(?im)^[ \t#*]*(DIAGNOSIS|KEY INVESTIGATIONS)[*: \t]*$", summary))
    if len(fields) != 2 or fields[0][1].upper() != "DIAGNOSIS":
        return [], ["A:diagnosis_section"]
    body = summary[fields[0].end():fields[1].start()]
    rows, flags = [], []
    first_line = summary[:fields[0].end()].count("\n") + 1
    for line_no, line in enumerate(body.splitlines(), first_line):
        if not line.strip():
            continue
        item = line.strip().lstrip("- ").replace("**", "")
        m = re.fullmatch(r"(Primary|Secondary|Background):\s*(.+?)\s*\[\[(.+?)\]\]", item, re.I)
        if re.fullmatch(r"(Primary|Secondary|Background):\s*Not documented\.?", item, re.I):
            continue
        if not m or not m[3].strip() or notes.count(m[3]) != 1:
            flags.append("A:missing_or_ambiguous_source")
            continue
        start = notes.index(m[3])
        rows.append({"summary_line": line_no,
                     "input_span": [start, start + len(m[3])]})
    if not body.strip():
        flags.append("A:empty_diagnosis_section")
    return rows, flags


def probe_findings(case, parts):
    """Check each selected part separately. Contrasts never supply model context."""
    flags = []
    for probe in case["probes"]:
        for part in probe["parts"]:
            if part not in parts:
                continue
            # A quoted source fragment cannot by itself fulfil an output checkpoint.
            text = _plain(re.sub(r"\[\[.*?\]\]", "", parts[part]))
            pattern = probe.get("require") or probe["forbid"]
            found = re.search(pattern, text, re.I) is not None
            if found != ("require" in probe):
                flags.append(f"{part}:{probe['id']}")
    return flags


def _call(client, system, text, limit, dest, record):
    response = client.converse(
        modelId=cold.MODEL_ID, system=cold._system_blocks(system, True),
        messages=[{"role": "user", "content": [{"text": text}]}],
        inferenceConfig={"maxTokens": limit, "temperature": cold.TEMPERATURE},
    )
    blocks = response["output"]["message"]["content"]
    output = "".join(block.get("text", "") for block in blocks)
    dest.write_text(output, encoding="utf-8")
    record["calls"].append({
        "file": dest.name, "system_sha256": prompts.digest(system),
        "message_sha256": prompts.digest(text), "output_sha256": prompts.digest(output),
        "token_limit": limit, "usage": response.get("usage", {}),
        "stop": response.get("stopReason"),
    })
    if (response.get("stopReason") != "end_turn" or not output.strip()
            or len(blocks) != 1 or set(blocks[0]) != {"text"}):
        raise ValueError("Incomplete or unexpected model response")
    return output


def explore(client, key, dest):
    """Reserve a fresh folder before any call. Archive even incomplete attempts."""
    case = cases()[key]
    notes = case["notes"]
    first, second = prompts.build()
    dest.mkdir(exist_ok=False)
    record = {"scenario": key, "purpose": "exploratory", "status": "incomplete",
              "model": cold.MODEL_ID, "region": cold.REGION, "temperature": cold.TEMPERATURE,
              "prompt_caching": True, "started_utc": datetime.now(timezone.utc).isoformat(),
              "calls": [], "flags": []}
    try:
        result = _call(client, first, notes, cold.MAX_TOKENS, dest / "combined.md", record)
        parts = sections(result)
        rows, flags = trace(notes, parts["A"])
        record["source_links"] = rows
        # The regenerated patient leaflet replaces the first-pass leaflet.
        flags.extend(probe_findings(case, {"A": parts["A"], "B": parts["B"]}))
        record["flags"] = flags
        if flags:
            record["status"] = "blocked_before_second_pass"
            return record
        summary = cold.extract_part_a(result)
        leaflet = _call(client, second, summary, cold.PATIENT_MAX_TOKENS, dest / "patient.md", record)
        leaflet = cold._strip_part_c_marker(leaflet)
        if not leaflet.strip() or HEADINGS.search(leaflet):
            raise ValueError("Invalid patient-only response")
        flags.extend(probe_findings(case, {"C": leaflet}))
        gate = safety_net_gate.check(notes, parts["A"], leaflet)
        record["fallback_gate"] = gate.status
        if not gate.ok:
            flags.append("fallback:" + gate.status)
        record["status"] = "flagged" if flags else "needs_independent_review"
        return record
    finally:
        (dest / "manifest.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = cases()
    parser.add_argument("--invoke", choices=sorted(inputs),
                        help="Billable. Generate one exploratory case only.")
    args = parser.parse_args()
    first, second = prompts.build()
    print("Candidate prompt hashes:", prompts.digest(first), prompts.digest(second))
    if args.invoke is None:
        print("Offline only. Registered synthetic cases:", ", ".join(sorted(inputs)))
        return 0

    from botocore.config import Config
    client = cold.boto3.client("bedrock-runtime", region_name=cold.REGION,
                               config=Config(retries={"total_max_attempts": 1}, read_timeout=180))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = EVALS / "runs" / f"haz06-{args.invoke}-{stamp}"
    print("Evidence:", dest.relative_to(EVALS.parent), flush=True)
    record = explore(client, args.invoke, dest)
    print(record["status"], record["flags"])
    return int(bool(record["flags"]))


if __name__ == "__main__":
    raise SystemExit(main())
