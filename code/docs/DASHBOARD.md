# Dashboard walkthrough

The dashboard is an optional page over the same application. It starts a run through `app.runner.run_case`, as the command line does, and shows what the run recorded. To demonstrate the system without it, use the commands in the [README](../README.md#set-up-and-run) and the [command-line walkthrough](WALKTHROUGH.md).

Install and start it as described in the [README](../README.md#optional-dashboard). It opens at `http://localhost:8501`.

## Demonstration: from a question to a saved decision

1. **Overview.** Point out the purpose, the main model in the sidebar, and that only "Key is set" is shown, never the key.
2. **Question.** Under "Example questions", choose "Explanation: why a margin changed". The question is filled in, but nothing runs yet.
3. **Run.** Select **Run Analysis**. The button stays disabled until the run ends. The panel shows the orchestrator's plan and each agent as it starts and finishes. This comes from the trace file that the run is writing.

   ![Progress of a live run](dashboard/progress.jpg)

4. **Answer.** Read the validated answer, then the cards. Margins are shown in percent, and changes in margin in percentage points (pp). The chart leads from the earlier margin to the later one, one driver at a time.

   ![Answer, figures and chart of the recorded run UC2-V01](dashboard/answer.jpg)

5. **Execution plan.** Show which agents ran, in which order, for how long and why, and which were skipped.
6. **Evidence and transparency.** Show the checks, sources, the manager's claims tested against the data, unsuccessful model calls, and the SQL behind the figures.
7. **Decision and report.** Show the decision, reason code and trace ID. The report is "Pending finance controller approval". There is no approve button, because approval belongs to Part B, which is not implemented. Both files can be downloaded.

   ![Decision and report of the recorded run UC2-V01](dashboard/decision.jpg)

8. **A refusal.** Run "Refusal: request to change data". The page says that the system declined the question, and gives the reason code.
9. **History.** Open "Saved reports" and choose a case. This makes no model calls, so it also works without a key or a connection.

If the model service is unavailable, the run ends as "Technical failure: no answer was produced". Wait a minute and run it again, or show a saved report.

## What a run from the dashboard writes

The same files as a command-line run: a report in `mock_system/report_store/`, lines in the two logs in `mock_system/audit/`, and a trace in `out/traces/`. The result JSON goes to `out/ui/`. Case IDs start with `UI-`, so these runs are easy to tell from the evaluation runs, and the files in `docs/evaluation/` are never written.

## How it is built

| File | Responsibility |
|---|---|
| `streamlit_app.py` | Page layout |
| `dashboard/jobs.py` | Starts one run at a time in the background and gives it a unique case ID |
| `dashboard/runview.py` | Reads the result, trace and report, and removes prompts, model replies and keys |
| `dashboard/charts.py` | Chooses a chart if the returned figures support one |
| `.streamlit/config.toml` | Keeps the page on this computer and turns off Streamlit's usage statistics |
| `tests/ui/` | Offline tests with scripted model replies and the recorded evaluation runs |

A run starts only when the button is selected. It is held outside the page, so a page rerun, a reload or a second tab cannot repeat it.

## Limitations

- One run at a time, for all open tabs. A run cannot be cancelled; it ends by itself after at most 10 minutes or 20 model calls.
- After a reload, a finished run is opened from "Saved reports".
- A chart appears only for a margin or revenue breakdown, a comparison of periods, a target, or several groups. The cards show the figures used in the answer; the chart can use other figures that the same run calculated.
- Traces stay on the computer that made them. Without one, the report and result are shown, but not the plan or the model calls.
- There is no login. The page refuses to run on any address but this computer.
