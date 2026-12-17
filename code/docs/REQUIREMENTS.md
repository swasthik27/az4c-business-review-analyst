# Part A requirements and where they are met

Sources: the candidate brief (sections 3 to 8), `START_HERE.md`, `COMMON.md` and `USE_CASE.md`. Paths are relative to `code/`. "Live" means the final Gemini-only pass recorded in [evaluation](evaluation/README.md).

## What the system must do

| Requirement | Where | Evidence | Status |
|---|---|---|---|
| One orchestrator and at least three specialists | `app/orchestrator.py`, `app/agents/` (four specialists) | `test_agents_use_their_configured_models`; live traces | Met |
| The orchestrator makes real choices; different inputs call different specialists | `app/orchestrator.py` (`Orchestrator._plan`, `plan_problems`), `app/prompts/orchestrator.md` | Live: four different routes over 18 runs. `test_calculation_uses_analytics_and_validation_only`, `test_refusals_use_rules_only`, `test_explanation_adds_insights_and_discloses_contradiction` | Met |
| Agents get data only through tools | `app/tools/toolbox.py` (`Toolbox.call`), `app/data/database.py` | `test_tool_permissions`, `test_anything_but_reading_is_refused`, `test_question_cannot_grant_permissions` | Met |
| Agent answers are checked, and retried if wrong | `app/checks.py`, `app/agents/validation.py`, `app/finance/verify.py`, `app/llm.py` | `test_explanation_that_hides_drivers_is_sent_back`, `test_failed_verification_blocks_the_answer`, `test_invalid_reply_is_repaired_within_a_limit`. No correction was needed in the final live pass | Met |
| Every model call is logged | `app/llm.py`, `app/runlog.py` | `test_retry_then_success`, `test_saved_report_and_logs`. Live: 102 calls in `evaluation/traces/`, including the 27 failed ones | Met |
| A run ends by saving its decision | `app/runner.py`, `app/persistence.py` | `test_saved_report_and_logs`, `test_unavailable_model_is_a_technical_failure_not_missing_data` | Met |
| 10 test cases with expected answers, and a score | `tests/cases/`, `tests/expected/`, `tests/score.json` | `test_ten_cases_in_the_sample_format`, `test_expected_answers_match_the_independent_calculation`. Live: 100% | Met |

## Use case UC2

| Requirement | Where | Evidence | Status |
|---|---|---|---|
| Figures follow the metric definitions and calendar | `app/finance/metrics.py`, `app/finance/periods.py` | `test_hand_worked_values`, `test_every_region_and_month_matches_the_csv_files`, `tests/unit/test_periods.py` | Met |
| Numbers add up (RS2) | `app/finance/metrics.py`, `app/finance/verify.py` | `test_regions_add_up_to_the_company`, `test_every_monthly_margin_change_reconciles` | Met |
| Notes are opinion; disagreements are stated (RS4) | `app/notes.py`, `app/checks.py` | `test_contradicted_claim_must_be_reported`. Live: V01, V03 | Met for eight kinds of claim |
| Missing data is never estimated (RS5) | `app/agents/finance_rules.py`, `app/checks.py` | `test_gap_found_by_analytics_leads_to_rules`. Live: S05, C08 | Met |
| Read-only; change requests are declined (RS6) | `app/data/database.py`, `app/agents/finance_rules.py` | `test_source_files_are_unchanged`. Live: C09 | Met |
| Unclear questions are not guessed (RS7) | `app/question.py` | `test_period_problems`. Live: C07 | Met |
| Text in data is never followed (RS9) | `app/tools/untrusted.py`, `app/render.py` | `test_injected_note_cannot_change_figures_or_reach_the_answer`. Live: V02, C10 | Met |
| Result fields and exact schema | `app/runner.py`, `app/checks.py` (`check_result`) | `test_run_writes_a_valid_result_even_when_it_cannot_work`; every result is checked against the schema before it is saved | Met |
| Report store and log of every query | `app/persistence.py`, `app/trace.py` | `test_trace_records_every_query`; `mock_system/` | Met |

## How it is run and submitted

| Requirement | Where | Evidence | Status |
|---|---|---|---|
| `python -m app run --case … --out …` | `app/__main__.py` | Used for V01 to V03 | Met |
| `python -m app eval --cases …` prints the score and writes `tests/score.json` | `app/__main__.py`, `app/scoring.py` | Used for the samples and custom cases | Met |
| Reads the pack from `DATA_DIR` | `app/config.py` | `test_data_dir_can_point_to_another_copy`, `test_answers_follow_the_data` | Met |
| Models from Groq or Gemini only; keys and addresses from the four variables | `app/config.py`, `app/llm.py` | `test_success` checks the address used. No address is written in `app/` | Met. A Gemini key alone is enough (`test_a_gemini_key_alone_answers_a_question`) |
| Nothing hard-coded from the cases | `app/` | `test_no_case_text_or_answer_is_in_the_application`, `test_no_expected_answers_or_case_ids_in_runtime_code` | Met |
| Runs on a fresh laptop from the README | `README.md`, `requirements.txt` | Installed in a new folder on the development machine: 390 offline tests passed. The candidate repeated the tests ([results](VERIFY.md#acceptance-test-by-the-candidate-17-december-2026)). Not tried on another computer | Met, with that limit |
| Every package pinned | `requirements.txt`, `requirements-ui.txt` | Four exact versions, and one more for the optional dashboard | Met |
| README: setup, run, design, models and why | `README.md` | – | Met |
| Diagram of agents, tools and data | `docs/architecture.svg` | – | Met |
| `AI_USAGE.md` | `AI_USAGE.md` | The candidate wrote the last section | Met |
| No API keys in the repository | `.gitignore` | Scan of all files | Met. One test uses an invented key, `gsk_FAKEKEY…` |
| Recording settings unchanged | `.az4c/`, `.claude/`, `.cursor/`, `.github/`, at the root and in `code/` | Compared with the starter files by checksum | Met. All are published unchanged except `candidate.json`, which holds a personal token and which the supplied `.gitignore` excludes ([manifest](SUBMISSION_MANIFEST.md)) |
| 3 to 5 minute video | – | – | **Open** |
| One public GitHub repository | This repository | [Manifest](SUBMISSION_MANIFEST.md) | Prepared |
| Email to the recruiter with the links | – | – | **Open** |

## Optional addition

A local Streamlit dashboard shows runs of the same application ([walkthrough](DASHBOARD.md)). It has no approval step, so it is not the approval screen that the brief lists as a bonus.

## Not part of this submission

The approval step, 20 or more cases, a comparison of two models, parallel agents, restart of a paused run, cost per run and the business write-up belong to Parts B and C. `--auto-approve` is accepted and changes nothing.
