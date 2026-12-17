# Walkthrough: one question from start to finish

The question is "Why did South's gross margin fall in September 2026?". Everything below is taken from the recorded run `UC2-V01`: [result](evaluation/results/UC2-V01.json), [trace](evaluation/traces/UC2-V01.jsonl). It took 24 seconds and 8 model calls; two of those failed with a server error and were retried.

| Step | Code | What happened |
|---|---|---|
| 1. Input | `app/__main__.py`, `app/runner.py` | The case file holds a `case_id` and the question. The run gets a trace ID, and a log file is opened |
| 2. Open the data | `app/data/database.py`, `app/finance/integrity.py` | The database is opened read-only, and its contents are checked for faults that would break totals |
| 3. Read the question | `app/question.py` | Code, not a model, finds the period September 2026, the measure gross margin % and the region South (R2) |
| 4. Plan | `app/orchestrator.py` | The orchestrator model receives the question and these findings. It calls the work an explanation and chooses Data Analytics, Business Insights, then Validation. It skips Finance Rules because "the period and measure are clear and valid, and no data change is requested". Code accepts the plan |
| 5. Request figures | `app/agents/data_analytics.py` | The model asks for `explain_change` on gross margin %, September 2026 against the previous month, filtered to South |
| 6. Check and run the tool | `app/tools/toolbox.py` | Code confirms that this agent may use the tool and that the request matches the question |
| 7. Calculate | `app/finance/metrics.py` | SQL adds up the sales and returns. Python works out both margins and splits the change by driver |
| 8. Gather evidence | `app/agents/business_insights.py`, `app/notes.py` | The model reads South's note and promotion PR-11, then tests the three claims that code found in the note |
| 9. Draft | `app/render.py` | The model writes "gross margin fell by `{{F3}}` from `{{F2}}`…". Code puts in the numbers |
| 10. Check the draft | `app/checks.py` | Code checks that the draft names South, gives the main driver its place, describes each direction correctly and reports the disagreement with the note. It passed first time |
| 11. Validate | `app/agents/validation.py` | A separate model call compares the finished answer with the figures and evidence. Verdict: pass |
| 12. Recalculate | `app/finance/verify.py` | Separate code recalculates the figures from unaggregated rows. All 10 checks passed |
| 13. Save | `app/checks.py`, `app/persistence.py` | The result is checked against the schema. The report, the queries and a run summary go to `mock_system/` |

## The figures

| South | August 2026 | September 2026 |
|---|---:|---:|
| Net revenue (M3) | ₹5,727,515.75 | ₹6,391,723.55 |
| Net cost of goods sold (M4) | ₹3,741,670.25 | ₹5,097,460.65 |
| Gross margin % (M5) | 34.67% | 20.25% |

Margin is (net revenue − net cost) ÷ net revenue. The change is −14.42 percentage points:

| Driver | Effect in points |
|---|---:|
| Promotion discount (Festive Saver, 15%) | −12.16 |
| Damaged returns, refunded without getting the cost back | −1.96 |
| Product mix | −0.33 |
| Trade discount | +0.04 |
| List price, unit cost, saleable returns | 0.00 |

The rounded effects add up to −14.41. The unrounded ones match the change within the limit of 0.1 points (RS2).

Sales volume rose 32.49%, but net revenue only 11.60%. The promotion sold more at a lower margin.

## Where the note is wrong

The regional manager blamed higher raw material costs. The claims found in the note were tested:

| Claim in the note | Result |
|---|---|
| Unit costs rose | Contradicted: unit cost had no effect on the margin |
| Revenue rose | Supported |
| Volumes rose | Supported |

The answer reports the disagreement, as RS4 requires.

## If something goes wrong

A draft that fails a check goes back to its author at most twice. A failed recalculation stops the answer. In every case a decision is saved, and a technical failure is labelled as one. See "Failure handling" in the [README](../README.md#failure-handling).
