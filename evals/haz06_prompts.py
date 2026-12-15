"""Build the evaluation-only HAZ-06 candidate. No files or live settings change."""

from hashlib import sha256

import run_cold_eval as cold


# Hash the two strings actually sent to Converse, after the runner strips headers.
BASE_HASHES = (
    "de46dda1e90bdb1380e077bf7119a2d0d537b7f1f53199b3aeaa2c41aa645ee6",
    "7fea4b502d0b9a8b983bcbcac353bc7763845ed0a3eaf0d39edfd80650d23435",
)

TRACE = """### Source evidence for the reviewer

In the DIAGNOSIS section put one assertion per line. Start each line with
Primary:, Secondary: or Background:. End it with one short, exact supporting
excerpt that occurs exactly once in the notes, in double square brackets
[[like this]]. Include enough text to disambiguate repeated words. Keep
each assertion and excerpt on the same line. Use separate lines for separate
assertions. Do not copy those brackets or excerpts into the other sections,
the letter or the leaflet. If no diagnosis is supported, use the corresponding
label with "Not documented" and no excerpt. Retain documented observations.

Check each assertion against the original source for identity, timing,
certainty, negation and context. Preserve documented history. A measurement,
a treatment, a family history or a typical association alone cannot establish
a diagnosis or a prior condition. Do not interpret a baseline value as normal
or abnormal without evidence. Do not invent a rationale for a documented task.
Check every action and its reason in B against the original notes independently
of A. Omit unsupported claims from all three parts. Never make them the reason
for an action or attribute them to the author.
"""

RECONCILE = """- Account for each pre-admission drug. When the discharge decision is missing,
  label the history as history and request reconciliation. Silence cannot
  establish continuation, discontinuation, route or uninterrupted use.
- For each interruption separate the historical dose, status at discharge,
  and any future restart instruction. An order to restart does not supply a
  dose. Use a restart dose or frequency only when the source explicitly
  assigns it to that restart, including an explicit instruction to resume
  the previous regimen. Preserve documented changes. Put historical amounts
  only in clearly labelled history, never beside future instructions.
- Keep a conditional hold separate from an actual restart. Preserve the
  exact condition in all three parts. If restart dose, frequency or prescriber
  is unspecified, explicitly flag the gap for confirmation in A and B.
  Do not invent a threshold, alternative plan or clinician responsible."""

OWNERS = """- Flag all pending results. For each result and follow-up, preserve the
  documented interval and distinguish responsibility
  for arranging it from responsibility for reviewing the result. Name each
  owner only where explicitly assigned to that task. If either is missing,
  explicitly request confirmation for that role in A and B. Do not infer an
  owner from the next task, the letter's audience or a normal care pathway.
  Put unresolved tasks in a separate clarification section, outside GP
  ACTIONS and Actions for you. A request to arrange or refer still assigns
  work, even with a caveat. Keep any missing review owner explicit.
  Do not say a task has been arranged unless the notes establish that."""

FIDELITY = """Preserve every conditional instruction and the current status separately.
Repeat the original test name, comparison symbol, numerical value, units
where supplied, timing and confirmation requirement exactly where applicable.
Explain the condition in plain language without replacing it with a different
test, recovery milestone, deadline or assurance. An unconfirmed plan must
remain unconfirmed. Never present a historical amount as a current or future
instruction. Leave out historical doses from the leaflet. Where a recorded
plan needs confirmation, retain that fact without guessing a dose, an owner
or an instruction. Keep source annotations in PART A only. Keep the fallback
rule unchanged."""


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _replace(text, start, end, replacement):
    """Replace a bounded prompt section without maintaining a second full prompt."""
    if text.count(start) != 1:
        raise ValueError(f"Non-unique prompt anchor: {start}")
    i = text.index(start)
    j = text.index(end, i + len(start))
    return text[:i] + replacement + text[j:]


def build():
    combined = cold.load_system_prompt(cold.DEFAULT_PROMPT_PATH)
    patient = cold.load_system_prompt(cold.DEFAULT_PATIENT_PROMPT_PATH)
    if (digest(combined), digest(patient)) != BASE_HASHES:
        raise ValueError("Base prompts changed. Review the candidate against the new versions.")

    combined = combined.replace("### OUTPUT — THREE PARTS", TRACE + "\n### OUTPUT — THREE PARTS")
    combined = _replace(combined, "- Do not silently drop a pre-admission drug",
                        "\n- Distinguish two different empty cases", RECONCILE)
    combined = _replace(combined, "- Flag any pending results and state who",
                        "\n- Keep it to roughly half a page.", OWNERS)
    combined = _replace(combined, 'If something is "Not documented" in\nPart A',
                        "\n\n---", "Never fill in missing facts. Preserve explicit requests for confirmation.")
    combined = _replace(combined, '  "Not documented" items stay out', "\n- **No model-added",
                        "  Preserve any uncertainty about a documented plan.")
    combined = combined.replace("## REMINDER", FIDELITY + "\n\n## REMINDER")

    patient = patient.replace("an already-approved clinician discharge summary",
                              "an unreviewed draft summary")
    patient = _replace(patient, '- If the summary marks something as "Not documented"',
                       "\n\n### Safety-net", "- Leave unspecified facts out. Retain unresolved plans as such.")
    patient = _replace(patient, "- **A caution about your only input.", "\n\n### Output format",
                       "\n### Preserve meaning across versions\n\n" + FIDELITY)
    return combined, patient
