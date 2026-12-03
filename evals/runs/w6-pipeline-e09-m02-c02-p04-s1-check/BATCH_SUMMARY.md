# Batch `w6-pipeline-e09-m02-c02-p04-s1-check` — pipeline steps-1-5b-5a-6-7

- Prompt (extract_facts): `src/generate/pipeline/prompts/extract_facts.md` — prompt_sha256 `481a6c68d94acb1949ab3f0cd694d538b019446ed6cf8e6951560394cf02366c`
- Prompt (reconcile_medications): `src/generate/pipeline/prompts/reconcile_medications.md` — prompt_sha256 `2d97dbbe65c3f264054220f9c4a13871f2345fc6813f974f92c6a1e0356e1018`
- Prompt (compose_clinical): `src/generate/pipeline/prompts/compose_clinical.md` — prompt_sha256 `48613f4d8669369039b77ffdf12828ce72445aaab0fd85f04d4d4ad0a82725fe`
- Prompt (compose_patient): `src/generate/pipeline/prompts/compose_patient.md` — prompt_sha256 `12056692f7df3d31653535d915c8cee3d41b4071820bfaeda712ea8563a7821b`
- Model: `anthropic.claude-sonnet-4-6` (eu-west-2); caching on
- Corpus sha256 `d510623686bff3fd851e69dc3943e014aad9b4aff87417fd80e030c71f604321`; runs 1; generations 1; step failures 0
- Est. cost $0.1536 (Cost Explorer is the source of truth)

Scores: `python evals/score_batch.py` on this folder.
