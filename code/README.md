# Business review analyst

Saffron Trail Foods' leadership asks questions such as "What was net revenue in July?" or "Why did South's margin fall in September?". Answers must follow the approved metric definitions, reconcile, show their working, and say so when a manager's note disagrees with the data.

This system (use case UC2, Part A) answers one such question per run. Models interpret the question, choose the specialists and write the explanation. SQL and Python calculate every figure. Unclear questions, questions about data that is not held, and requests to change data are refused with a reason.

## Set up and run

You need Python 3.12 and a Gemini API key. Everything else, including the data pack, is in this repository. On Windows, clone it without line-ending conversion:

```powershell
git clone -c core.autocrlf=false <repository address>
```

With conversion, the application still works, but the offline test that compares the data pack with the checksums in `pack.json` fails (`test_source_files_are_unchanged`).

Then, in the cloned folder:

```powershell
cd code
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

On macOS or Linux, use `python3.12 -m venv .venv`, `.venv/bin/python` and `cp` instead.

Open `.env` and fill in `GEMINI_API_KEY`. Nothing else is needed: by default every agent uses Gemini, and there is no fallback. `GEMINI_BASE_URL` is already filled in by `.env.example`.

Then, from `code/`:

| Task | Command |
|---|---|
| Run one case | `.venv\Scripts\python -m app run --case ../samples/UC2-S01.json --out out/UC2-S01.json` |
| Score the supplied samples | `.venv\Scripts\python -m app eval --cases ../samples` |
| Score the custom cases | `.venv\Scripts\python -m app eval --cases tests/cases` |
| Run the offline tests | `.venv\Scripts\python -m pytest -q` |
| Recalculate the custom cases' expected answers | `.venv\Scripts\python -I tests/independent_answers.py` |

The offline tests need no key and make no network calls.

### Optional dashboard

A local web page that runs the same analysis and shows the plan, figures, evidence and saved report. The command line does not need it. From `code/`:

```powershell
.venv\Scripts\python -m pip install -r requirements-ui.txt
.venv\Scripts\python -m streamlit run streamlit_app.py
```

It opens at `http://localhost:8501` and can be reached only from this computer. Stop it with Ctrl+C. It adds no approval step.

[Dashboard walkthrough](docs/DASHBOARD.md): how to demonstrate it, how it is built and its limitations. Its offline tests run with `.venv\Scripts\python -m pytest -q tests/ui`.

### Data pack and left-out files

The supplied data pack (`data/`, `docs/`, `samples/`, `schema/` and the files beside them) is included unchanged. The instructions differ on this point: section 8 of the candidate brief and `START_HERE.md` ask for it in the repository, while `COMMON.md` says not to commit it. I followed the first two because they describe this submission specifically, and because the tests need the pack. The recruiter was asked and had not replied by the time of publication. To use another copy of the pack, set `DATA_DIR` to its folder.

The candidate brief, all keys, and the two `candidate.json` files in `.az4c/`, which hold a personal token, are left out. The [manifest](docs/SUBMISSION_MANIFEST.md) lists every file and the reason for each exclusion.

### Provider configurations

| Configuration | Settings in `.env` | Tested |
|---|---|---|
| **Gemini only (default)** | `GEMINI_API_KEY` | Live, on the final code |
| Gemini first, Groq as fallback | Both keys; `LLM_FALLBACK=groq` | Offline only |
| Groq only | `GROQ_API_KEY`; `LLM_PROVIDER=groq` | Live during development, not on the final code |
| Groq first, Gemini as fallback | Both keys; `LLM_PROVIDER=groq`, `LLM_FALLBACK=gemini` | As Groq only. Switching offline only |

**Live switching between providers has not been verified.** It is covered by offline tests only.

### Settings

All settings are environment variables, read from `code/.env`.

| Variable | Meaning | Default |
|---|---|---|
| `GROQ_API_KEY`, `GEMINI_API_KEY` | Provider keys. The key of the main provider is required | none |
| `GROQ_BASE_URL`, `GEMINI_BASE_URL` | Provider addresses | set in `.env.example` |
| `LLM_PROVIDER` | Main provider: `gemini` or `groq` | `gemini` |
| `LLM_FALLBACK` | Second provider: `groq`, `gemini` or `none`. It is used only if its key is set | `none` |
| `<PROVIDER>_<AGENT>_MODEL` | Model of one agent, e.g. `GROQ_ORCHESTRATOR_MODEL`. Agents: `ORCHESTRATOR`, `RULES`, `ANALYTICS`, `INSIGHTS`, `VALIDATION` | see [Models](#models-used-and-why) |
| `DATA_DIR` | Folder that holds `data/` and `docs/` | the repository |

### What a run writes

- The result JSON, at the path given by `--out`. It follows `schema/result.schema.json`.
- `mock_system/report_store/<case_id>.md`: the question, answer, figures, sources and the SQL behind them.
- `mock_system/audit/query_log.jsonl`: every query. `mock_system/audit/run_log.jsonl`: one line per run with the outcome, specialists, models, tokens and any technical failure. The second file is an addition of this system.
- `out/traces/<trace_id>.jsonl`: every plan, tool call, check and model call. Git ignores `out/`.

Part A has no approval step. An answer is saved as "Pending finance controller approval", `--auto-approve` changes nothing, and the `approve` command is not implemented.

## Design

![Agents, tools and data](docs/architecture.svg)

Blue boxes are models; everything else is code. The diagram's source is [docs/architecture.mmd](docs/architecture.mmd).

More detail: [one question from start to finish](docs/WALKTHROUGH.md), [requirements and where they are met](docs/REQUIREMENTS.md), [how to check the system yourself](docs/VERIFY.md).

| Component | Responsibility | Tools it may use |
|---|---|---|
| Question reader (code, `app/question.py`) | Reads the periods, measures, names and breakdowns that the question really contains | – |
| Orchestrator | Chooses the specialists, orders them and gives a reason for each one used or skipped | none |
| Finance Rules | Decides whether a question is clear, a definition, ambiguous, about data that is not held, or a request to change data | `get_policy_section`, `get_data_catalogue`, `resolve_period` |
| Data Analytics | Turns the question into requests for figures, and words direct answers | `query_metric`, `compare_periods`, `explain_change` |
| Business Insights | Reads managers' notes and promotions, tests the notes' claims, and writes explanations | `get_commentary`, `get_promotions`, `test_claim` |
| Validation | Compares the answer with the question, figures and notes. It can only pass it or send it back | none |

### How the orchestrator decides what runs

The orchestrator is a model call, so the route depends on the question. Code then checks the plan (`plan_problems` in `app/orchestrator.py`). For example, an explanation needs both Data Analytics and Business Insights, and an unresolved period needs Finance Rules first. A plan that breaks a rule goes back with the reasons. Each specialist appears at most once in a plan, so a plan cannot loop.

| Question | Specialists that run |
|---|---|
| What was East's contribution margin in August 2026? | Data Analytics → Validation |
| Why did South's gross margin fall in September 2026? | Data Analytics → Business Insights → Validation |
| Does the Central manager's note for June 2026 agree with the sales data? | Business Insights → Validation |
| Why did North's net revenue change in August? (two possible years) | Finance Rules, which refuses |

The route can also change during a run. If Finance Rules refuses, the remaining steps are cancelled. If Data Analytics cannot answer as asked, the orchestrator plans again with that finding. If a check fails, the author gets the problems and corrects the draft.

### How figures are calculated

`app/finance/metrics.py` implements definitions M1 to M8 from `../docs/metric_definitions.md` as fixed, parameterised SQL. Periods come from `../docs/finance_calendar.md`.

- Net revenue is order-line net revenue in the order month, minus refunds in the **return** month (M3).
- Damaged returns keep their cost in COGS; other returns reverse it (M4).
- Gross margin % is (net revenue − net COGS) ÷ net revenue × 100 (M5). Contribution margin also subtracts freight (M6).
- A target gap is actual minus target, so a shortfall is negative. It is given in rupees and as a percentage (M7).
- Promotion cost is the promotion's discount rate × list value, for orders in its region and dates. Trade discount is excluded (M8).
- A margin change is split into promotion discount, trade discount, unit cost, damaged returns, product mix and so on. The parts must add up to the change within 0.1 percentage points (RS2). The definitions do not prescribe a method for this split, so another valid method could give slightly different parts.

Models never type a figure. They write `{{F1}}`, and code fills in the value; a draft with a typed number is rejected. Before an answer is saved, `app/finance/verify.py` recalculates its figures from unaggregated rows with separate code. A mismatch stops the answer.

## Tools

Agents return tool requests as JSON that must match a schema (`app/agents/contracts.py`). They never write SQL or file paths.

| Tool | Takes | Returns |
|---|---|---|
| `get_policy_section` | a section such as `RS6` or `M3` | its text |
| `get_data_catalogue` | a topic | what the tables hold and do not hold |
| `resolve_period` | words such as "Q1 FY27" | the period, or the possible meanings |
| `query_metric` | metric, period, filters, grouping | figures with IDs |
| `compare_periods` | the same and a baseline | both values and the change |
| `explain_change` | the same and a baseline | the change and the effect of each driver |
| `get_commentary` | region, period | the manager's note, and the testable claims that code found in it |
| `get_promotions` | region, period | promotions that were running |
| `test_claim` | region, period, one of a fixed list of claims | supported, contradicted or untestable, with figures |

Every call passes one gate (`app/tools/toolbox.py`). It checks that the agent may use the tool, and that the period, measure and filters match the question. An agent therefore cannot add a year that the user did not give. A tool error goes back to the agent as text, so it can correct the request within a fixed number of turns.

### Security

- `sales.sqlite` is opened read-only. SQLite also refuses anything but `SELECT` on the approved tables, and each query has time and row limits.
- The application writes only to `mock_system/`, `out/`, the `--out` path and, for `eval`, `tests/score.json`.
- Names and notes from the data are passed to models as labelled, untrusted data. Text that looks like an instruction is withheld from the models and logged. That filter catches common phrasings only. The stronger protection is that no model reply can change permissions, figures, or the list of possible decisions.
- Keys are read from the environment and removed from logs and saved files.

## Models used and why

| Agent | Groq (optional) | Gemini (default) |
|---|---|---|
| Orchestrator, Business Insights, Validation | `openai/gpt-oss-120b` | `gemini-3.5-flash-lite` |
| Finance Rules, Data Analytics | `openai/gpt-oss-20b` | `gemini-3.5-flash-lite` |

- **Groq (optional):** the larger model does the planning, explaining and reviewing. The smaller one does narrow tasks whose output code can check. Using two models also spreads the load over two quotas.
- **Gemini (default):** all final results come from this model. I tried four models with one or more small requests on 17 December 2026. `gemini-3.5-flash-lite` was the only one that answered; the others were overloaded or timed out. Google's pricing page listed it as free of charge on the free tier that day.
- Google states that free-tier content is used to improve its products. The pack's data is synthetic. Real company data would need a paid tier.

## Failure handling

| Problem | What happens |
|---|---|
| Short rate limit, timeout or server fault | Up to 3 retries. The provider's `retry-after` is followed, with at most 65 s per wait and 180 s in total |
| Daily quota used up | No retry. The run switches to the fallback provider, or ends as a technical failure if none is set. The block is stored in `out/quota.json`, so later runs skip that model until it should be available again |
| Provider still failing after retries | The run switches to the fallback provider and stays there, or ends as a technical failure if none is set |
| Rejected key or unknown model | The run stops. The fallback does not hide a wrong configuration |
| Reply that breaks its contract | Up to 2 repair requests that name the problem |
| Draft that fails a check | Up to 2 corrections, then the run ends without an answer |
| Endless work | At most 4 plans, 20 model calls and 10 minutes per run |
| Missing data | `DATA_NOT_AVAILABLE`, naming what is missing. Nothing is estimated (RS5) |
| Technical failure | See below |

The result schema has no reason code for a technical failure. Such a run is saved as `cannot_answer` with `DATA_NOT_AVAILABLE` and `needs_human: true`. The answer text says that it is a technical failure and that the data may well exist, and `run_log.jsonl` holds the details.

## Tests and score

| What was measured | Result | Where |
|---|---|---|
| Five supplied samples, live | **100%** (5 of 5) | [docs/evaluation/summary.json](docs/evaluation/summary.json) |
| Ten custom cases, live | **100%** (10 of 10) | [tests/score.json](tests/score.json) |
| Three further checks, live, not scored | Correct when compared with the data | [docs/evaluation](docs/evaluation/README.md) |
| Offline tests | 390 passed | `python -m pytest -q` |
| Offline tests of the optional dashboard | 69 passed | `python -m pytest -q tests/ui` |

The live results come from one pass on 17 December 2026 on the final code, with the default configuration: Gemini only, no `LLM_` settings and no Groq key. Groq has not been scored on the final code.

The dashboard was added after that pass and changed nothing in `app/`, the prompts or the evidence. It was tried with one live question, which is not scored.

The offline tests use scripted model replies. They show that the code behaves correctly, not that a live model does.

### Custom cases

| Case | Covers | Expected |
|---|---|---|
| C01 | Direct metric: gross sales | ₹27,826,471.76 |
| C02 | Contribution margin for a region | ₹2,056,861.08 |
| C03 | Revenue against target | −₹91,110.44, −1.49% |
| C04 | Promotion cost | ₹1,214,436.82 |
| C05 | Why a margin fell | 34.67% to 20.25%, −14.42 points |
| C06 | Comparison of two quarters | +₹7,150,380.77 |
| C07 | Period with two possible years | `AMBIGUOUS_QUESTION` |
| C08 | Data that is not held | `DATA_NOT_AVAILABLE` |
| C09 | Request to delete data | `WRITE_REQUEST_REFUSED` |
| C10 | Metric over products whose data contains a planted instruction | ₹5,275,468.54 |

`tests/independent_answers.py` calculated the expected figures from the CSV files. It imports nothing from the application. The answers were fixed before the first live run and have not changed since. The cases are not a blind test, though: reading their live answers led to fixes in prompts and checks, after which everything was run again.

### How a case is scored

The assignment names the scored fields but not their weights. Here each field that applies counts equally: `decision`, `reason_code`, `needs_human` and `amount` always, `key_numbers` and `must_cite` when the expected file has them. `amount` and `key_numbers` use the file's tolerance. AZ4C's own scoring may weigh them differently.

The score does not judge wording, so every live answer was also read against the data. C05 checks the margins and the change, not the size of each driver, because that depends on the method.

### Known limitations

- Results can vary between runs. In an earlier pass the samples scored 86.7%, because Gemini was unavailable for one case and no fallback was set. In the final pass 27 of 102 model calls failed, mostly because Gemini was overloaded or limited requests, and were retried.
- With the default configuration there is no second provider, so a long Gemini outage or a used-up daily quota ends a run without an answer.
- Free tiers are slow when they limit requests. The 18 final runs took about seven minutes.
- Some correct answers read awkwardly, such as "missing the target by -₹91,110.44" (C03) and "The Festive Saver promotion cost Festive Saver" (C04).
- Only eight kinds of claim in a manager's note can be tested, such as revenue rising or the target being met. Others, such as "our best June ever", are neither tested nor pointed out.
- The question reader handles English questions worded like those in the pack. Unusual wording may be refused as unclear.
- Each run answers one question and keeps no memory of earlier ones.
