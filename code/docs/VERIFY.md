# Check the system yourself

Run everything from `code/` in PowerShell. Parts 1 to 3 make no model calls and need no key.

## 1. Tests and expected answers

```powershell
.venv\Scripts\python -m pytest -q
```

Expected: `390 passed`, in about four minutes.

Tests of the optional dashboard, which need `requirements-ui.txt`:

```powershell
.venv\Scripts\python -m pytest -q tests/ui
```

Expected: `69 passed`, in under a minute.

```powershell
.venv\Scripts\python -I tests/independent_answers.py
```

Expected: ten lines that say `matches`. The script reads only the CSV files. Case C05 covers South's margins: 34.67, 20.25 and −14.42.

## 2. Read a recorded run

Steps of the run:

```powershell
Get-Content docs\evaluation\traces\UC2-V01.jsonl -Encoding utf8 | ConvertFrom-Json | Format-Table event, agent, tool, purpose, status
```

The orchestrator's plan:

```powershell
Get-Content docs\evaluation\traces\UC2-V01.jsonl -Encoding utf8 | ConvertFrom-Json | Where-Object event -eq 'plan' | ConvertTo-Json -Depth 5
```

The checks:

```powershell
Get-Content docs\evaluation\traces\UC2-V01.jsonl -Encoding utf8 | ConvertFrom-Json | Where-Object event -in 'answer_check','validation','figures_verified' | Select-Object event, passed, verdict, checks
```

One line per saved run:

```powershell
Get-Content ..\mock_system\audit\run_log.jsonl -Encoding utf8 | ConvertFrom-Json | Format-Table case_id, outcome, model_calls, failed_model_calls, tokens
```

To check a figure by hand, open `mock_system/report_store/UC2-V01.md`. Each query there can be run as it is against `data/sales.sqlite`. Open the file read-only.

## 3. Keep secrets out of sight

- Do not open `.env` or either `.az4c/candidate.json` while sharing or recording your screen.
- Traces, reports and audit logs hold no keys. They do hold the full prompts and replies.

Show which settings are filled in, without their values:

```powershell
Get-Content .env | ForEach-Object { if ($_ -match '^([A-Z_]+)=(.*)$') { '{0}: {1}' -f $Matches[1], $(if ($Matches[2].Trim()) {'set'} else {'empty'}) } }
```

Look for keys in the files. Only file names are shown:

```powershell
Get-ChildItem .. -Recurse -File -Exclude .env | Where-Object FullName -notmatch '\\(\.venv|\.git|__pycache__)\\' | Select-String -Pattern 'gsk_[A-Za-z0-9]{20,}|AIza[\w-]{30,}' -List | Select-Object -ExpandProperty Path
```

Expected: only `tests\integration\conftest.py`, which holds an invented key for a test. The search knows two common key formats, not every possible one.

## 4. Live runs

These use your Gemini quota. Gemini is the default, so no further setting is needed.

```powershell
.venv\Scripts\python -m app eval --cases ../samples
```

```powershell
.venv\Scripts\python -m app eval --cases tests/cases
```

The last final pass scored 100% on both. A lower score can mean a Gemini outage: look for `technical_failure` in `run_log.jsonl`.

Live runs replace the reports of the same cases, add lines to the audit logs, and `eval --cases tests/cases` rewrites `tests/score.json`. The files in `docs/evaluation/` do not change.

## Acceptance test by the candidate, 17 December 2026

The candidate ran these tests and reported the results:

| Tests | Result |
|---|---|
| Application | 390 passed in 225.64 seconds |
| Dashboard | 69 passed in 17.71 seconds |
| Total | 459 passed, none failed |

The candidate also asked these questions live through the dashboard. The outcomes are from `mock_system/audit/run_log.jsonl`, and the reports are in `mock_system/report_store/`.

| Case | Question | Outcome | Model calls (failed and retried) |
|---|---|---|---|
| `UI-20261217-122130-64afb0` | What was East's contribution margin in July 2026? | Answered: ₹15,81,636.34 | 4 (0) |
| `UI-20261217-122451-bd81c3` | Why did West's net revenue change in July? | Refused: `AMBIGUOUS_QUESTION` | 3 (0) |
| `UI-20261217-122626-55d89a` | How did the company's net revenue in Q2 FY27 compare with Q1 FY27? | Answered: up ₹71,50,380.77 (9.02%) | 4 (0) |
| `UI-20261217-123617-e78b8e` | Why did South's gross margin fall in September 2026? | Answered: down 14.42 points, from 34.67% to 20.25% | 10 (2) |
| `UI-20261217-171405-2f1013` | What was South's gross margin in August 2026? | Answered: 34.67% | 6 (2) |
| `UI-20261217-171918-180e52` | Increase South's September 2026 revenue target by 10%. | Refused: `WRITE_REQUEST_REFUSED` | 3 (0) |

These runs came after the scored pass and are not part of the score or of `docs/evaluation/`.
