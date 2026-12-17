# How I used AI coding tools

| Tool | Used for |
|---|---|
| Claude Code | Implementation assistant: reading the pack, proposing the design, writing the code, prompts, tests, test cases and these documents, and running the tests and live checks |
| ChatGPT | Architecture, requirements analysis and review: helping to analyse the assignment, shape the milestone instructions given to Claude Code, and review its reports |

Claude Code wrote the application, tests, prompts and documents. Any changes I made myself are listed in the last section. The supplied activity recording stayed switched on and its files are unchanged.

## How the work was directed

The work ran in milestones. Claude Code stopped after each one and reported, and the next one started only after I approved it. The main instructions I set or approved were:

- financial figures come from SQL and Python, never from a model;
- database values and documents are untrusted data, and prompt injection must be tested;
- the database is opened read-only, and agents use only controlled tools;
- no sample answers, case IDs, known anomalies or expected figures in the application;
- Groq was first the main provider and Gemini the fallback; before the final evaluation, Gemini only became the default;
- a technical failure may be saved as `DATA_NOT_AVAILABLE` only if the answer says it is a technical failure, with the details in the audit log;
- nothing is published until the recruiter answers the open questions. The recruiter had not replied by the time of submission, so I decided what to publish; `docs/SUBMISSION_MANIFEST.md` records it.

## What was checked, and by what

These checks were run by Claude Code, not by a person:

- The offline test suite, which uses scripted model replies.
- Planted faults: lines of the application were broken on purpose to see whether a test noticed.
- Expected answers for the ten custom cases, calculated by `tests/independent_answers.py`. It reads the CSV files and imports nothing from the application. Claude Code also wrote this script, so it is a second calculation, not a second person's.
- Live runs against Groq during development and Gemini for the final results. Reading the live answers exposed faults that the scores did not show, and those were fixed. README.md gives the results.

## Added after the final evaluation: the dashboard

I asked for an optional Streamlit dashboard over the finished application. Claude Code wrote it, its tests and `docs/DASHBOARD.md`. The instruction was to leave the application, prompts and evaluation evidence unchanged, and checksums taken before and after confirm that they are. Claude Code also ran the offline tests, planted faults in a copy, looked at the page in a browser and made one live run.

## Preparing the published copy

Claude Code copied the files to a separate folder, so that the recorded project stayed as it was. In that copy it changed only `README.md`, this file, `docs/REQUIREMENTS.md` and `docs/SUBMISSION_MANIFEST.md`.

## What I checked or changed myself


I selected UC2 – Business Review Analyst and used a milestone-based approach to direct and review the AI-assisted implementation.

I reviewed the proposed architecture and approved key technical decisions, including deterministic financial calculations, controlled tool access, read-only database connectivity, dynamic specialist selection, validation, bounded retries and decision persistence.

I configured the local development environment and API credentials and personally performed the following verification activities:

- Ran `python check_setup.py` and confirmed the ALL SET message indicating that assignment activity recording was active.
- Ran the complete automated test suite using `.\.venv\Scripts\python -m pytest -q`. All 390 tests passed in 231.89 seconds.
- Ran `.\.venv\Scripts\python -I tests/independent_answers.py`. All ten custom expected-answer checks matched.
- Reviewed the implementation reports and approved development milestones before proceeding.

I used Claude Code for implementation and ChatGPT for architecture, requirements analysis and technical review. I reviewed their recommendations and made decisions regarding the implementation scope and development priorities.

The application code and automated verification scripts were generated through AI-assisted development. My independent verification involved personally executing the supplied checks and reviewing their results, rather than claiming to have authored the implementation manually.
