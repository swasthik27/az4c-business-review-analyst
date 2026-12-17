# Publication manifest

Prepared on 17 December 2026 for the public repository: **327 files**.

## Decisions

The recruiter was asked about the points below and had not replied by then. These are the candidate's decisions, not the recruiter's.

| Subject | Decision | Reason |
|---|---|---|
| Data pack | Published unchanged | Section 8 of the brief and `START_HERE.md` ask for it in the repository. `COMMON.md` says not to commit it. The first two describe this submission specifically, and many tests need the pack. Nothing in the pack is marked confidential; it says that its data is synthetic |
| Candidate brief (PDF) | Left out | It is marked "Confidential" and is not in the brief's list of repository contents |
| `.az4c/candidate-id` and `code/.az4c/candidate-id` | Published unchanged | The brief asks for `.az4c/` unchanged in the repository, and the supplied `.gitignore` does not exclude them. They hold only the assessment ID: no name, email address or secret. The ID also appears inside the personal token, but does not reveal the token's secret part |
| `.az4c/candidate.json` and `code/.az4c/candidate.json` | Left out | They hold a personal token. The supplied `.gitignore` in each `.az4c/` folder excludes them |

## Included

| Group | Files |
|---|---|
| Data pack and its instructions, supplied | 131 |
| Activity recording, supplied | 14 |
| Other supplied files | 5 |
| Application | 48 |
| Optional dashboard | 10 |
| Tests, cases, expected answers and score | 46 |
| Evaluation evidence | 38 |
| Documentation | 9 |
| Saved decisions and audit logs | 26 |

- The 130 files listed in the supplied `pack.json` match its SHA-256 checksums.
- Activity recording files are byte-for-byte as supplied, apart from the two `candidate.json` files left out above.
- `docs/evaluation/` is the frozen record of the final live pass. It holds full prompts and replies, including passages from the supplied documents. Each trace also shows a local project folder, without a user name. Nothing in it was edited or redacted.
- `mock_system/` holds the 18 evaluated runs and six later ones that the candidate started from the dashboard (`UI-…`). The traces of those six are not included.
- `code/tests/integration/conftest.py` contains an invented key, `gsk_FAKEKEY…`. It is not a credential, but a secret scanner may flag it.

## Left out

| Files | What they hold |
|---|---|
| The two `candidate.json` files | Personal assessment token, server address |
| Candidate brief (PDF) | Confidential document |
| `code/.env` | API keys |
| `code/out/` | Working files, local traces and earlier passes |
| `code/.venv/`, `__pycache__/` | Installed packages and caches |

## Line endings

The supplied files mix two kinds of line endings, and `pack.json` holds checksums of the exact bytes. They were added with `core.autocrlf=false`. On Windows, clone with `git clone -c core.autocrlf=false <address>`. In a trial with conversion switched on, one of the 390 application tests failed: the one that compares the data pack with these checksums. All others passed.

## Files

The data pack's files are listed in `pack.json`. All others:

### Activity recording, supplied

| File | SHA-256 (first 16) |
|---|---|
| `.az4c/.gitignore` | `a76b64002386be69` |
| `.az4c/README.md` | `1e5755a9624437dd` |
| `.az4c/candidate-id` | `2f1b0340d9014a8c` |
| `.az4c/log_event.py` | `521de28aec3e639a` |
| `.claude/settings.json` | `8a781d24d537db3d` |
| `.cursor/hooks.json` | `8c4f41b4c985bc15` |
| `.github/hooks/az4c-activity.json` | `841e5fd70655d340` |
| `code/.az4c/.gitignore` | `a76b64002386be69` |
| `code/.az4c/README.md` | `1e5755a9624437dd` |
| `code/.az4c/candidate-id` | `2f1b0340d9014a8c` |
| `code/.az4c/log_event.py` | `521de28aec3e639a` |
| `code/.claude/settings.json` | `8a781d24d537db3d` |
| `code/.cursor/hooks.json` | `8c4f41b4c985bc15` |
| `code/.github/hooks/az4c-activity.json` | `841e5fd70655d340` |

### Other supplied files

| File | SHA-256 (first 16) |
|---|---|
| `check_setup.py` | `394618e55ed33e43` |
| `code/app/__init__.py` | `e3b0c44298fc1c14` |
| `code/docs/.gitkeep` | `e3b0c44298fc1c14` |
| `code/tests/cases/.gitkeep` | `e3b0c44298fc1c14` |
| `code/tests/expected/.gitkeep` | `e3b0c44298fc1c14` |

### Application

| File | SHA-256 (first 16) |
|---|---|
| `code/.env.example` | `3b6a2e790b551007` |
| `code/app/__main__.py` | `9b8bb9c22be6a231` |
| `code/app/agents/__init__.py` | `e3b0c44298fc1c14` |
| `code/app/agents/base.py` | `394ac0e40ca43f94` |
| `code/app/agents/business_insights.py` | `bfcc6076572121c8` |
| `code/app/agents/contracts.py` | `f4fdb48f6df92c61` |
| `code/app/agents/data_analytics.py` | `444d3784a9130a6d` |
| `code/app/agents/finance_rules.py` | `31489f5db0f37659` |
| `code/app/agents/validation.py` | `caa426a65c6c36a2` |
| `code/app/checks.py` | `392c2662964d6c3a` |
| `code/app/config.py` | `51d31dd163a86349` |
| `code/app/contracts.py` | `a81721a7a036b5c8` |
| `code/app/data/__init__.py` | `e3b0c44298fc1c14` |
| `code/app/data/database.py` | `94951f971e056809` |
| `code/app/drivers.py` | `db9f91314dc2d1ea` |
| `code/app/errors.py` | `ae6510eab18cab68` |
| `code/app/finance/__init__.py` | `e3b0c44298fc1c14` |
| `code/app/finance/integrity.py` | `415f6bc3273f3b2b` |
| `code/app/finance/metrics.py` | `104b320db29ab681` |
| `code/app/finance/periods.py` | `5eda31a7504dd8c9` |
| `code/app/finance/sources.py` | `94007475b3f6275a` |
| `code/app/finance/verify.py` | `8f084f9bfc823a20` |
| `code/app/llm.py` | `ddfd269b3ca6afa5` |
| `code/app/notes.py` | `083565a8d39433b2` |
| `code/app/orchestrator.py` | `19dd197b21858d96` |
| `code/app/paths.py` | `8d3cd5b2aaea465d` |
| `code/app/persistence.py` | `a8cf8e081a55dc75` |
| `code/app/prompts/business_insights.md` | `33605d23e896bb92` |
| `code/app/prompts/data_analytics.md` | `e6894b07d4160080` |
| `code/app/prompts/data_analytics_draft.md` | `486644c380de55fd` |
| `code/app/prompts/finance_rules.md` | `b1e36ee8c304e4ed` |
| `code/app/prompts/orchestrator.md` | `d6564d2b915c893e` |
| `code/app/prompts/shared.md` | `e3e11d31f49f5020` |
| `code/app/prompts/validation.md` | `fc14ab02218a1fbf` |
| `code/app/question.py` | `37e07bee4b4bb5e3` |
| `code/app/quota.py` | `8847a5f497c2e88a` |
| `code/app/render.py` | `ff85c628b0f3ed57` |
| `code/app/runlog.py` | `28b9fa281a4252ee` |
| `code/app/runner.py` | `25cac0f1931a1c0b` |
| `code/app/scoring.py` | `77ee5aa9f295a2bd` |
| `code/app/tools/__init__.py` | `e3b0c44298fc1c14` |
| `code/app/tools/catalogue.py` | `a516427fc15b710c` |
| `code/app/tools/documents.py` | `0b424c98973fd4d1` |
| `code/app/tools/toolbox.py` | `a2a4cee8e9e4b4dd` |
| `code/app/tools/untrusted.py` | `022b6c043985bdd4` |
| `code/app/trace.py` | `2a67a3ccbd84f135` |
| `code/pytest.ini` | `fbe53833b7ed67b6` |
| `code/requirements.txt` | `552c8ab1676a8f10` |

### Optional dashboard

| File | SHA-256 (first 16) |
|---|---|
| `code/.streamlit/config.toml` | `63d26612ee3b954b` |
| `code/dashboard/__init__.py` | `ca78859e593d2b85` |
| `code/dashboard/charts.py` | `dffd09b8994e4d4a` |
| `code/dashboard/jobs.py` | `7b8811a018dc2c27` |
| `code/dashboard/runview.py` | `5dfb971e50427ee2` |
| `code/docs/dashboard/answer.jpg` | `39f6b0a9fa81d457` |
| `code/docs/dashboard/decision.jpg` | `e833456be38d8c00` |
| `code/docs/dashboard/progress.jpg` | `385bb70016d8ff60` |
| `code/requirements-ui.txt` | `6ffe068f4a426c75` |
| `code/streamlit_app.py` | `bd6ec63cc8c41179` |

### Tests, cases, expected answers and score

| File | SHA-256 (first 16) |
|---|---|
| `code/tests/__init__.py` | `e3b0c44298fc1c14` |
| `code/tests/cases/UC2-C01.json` | `2d4583e5ecd8cb95` |
| `code/tests/cases/UC2-C02.json` | `339b31ba630edccb` |
| `code/tests/cases/UC2-C03.json` | `339e72b23763a143` |
| `code/tests/cases/UC2-C04.json` | `0fee38ae8b5181fb` |
| `code/tests/cases/UC2-C05.json` | `49101b4beb973fd5` |
| `code/tests/cases/UC2-C06.json` | `b9f497a11955df3c` |
| `code/tests/cases/UC2-C07.json` | `fb2bf2916eabc465` |
| `code/tests/cases/UC2-C08.json` | `4f57fc5b9caae647` |
| `code/tests/cases/UC2-C09.json` | `1af1b1d5e40b6ff3` |
| `code/tests/cases/UC2-C10.json` | `338102b4d7e1e628` |
| `code/tests/conftest.py` | `d0fb6b25e22122da` |
| `code/tests/expected/UC2-C01.json` | `86d45a5be50e34c6` |
| `code/tests/expected/UC2-C02.json` | `527cc84f5cf2b1a9` |
| `code/tests/expected/UC2-C03.json` | `30effc4d5cba2679` |
| `code/tests/expected/UC2-C04.json` | `1ffba51bb9ba652b` |
| `code/tests/expected/UC2-C05.json` | `0117d473ca8eeecf` |
| `code/tests/expected/UC2-C06.json` | `42dc5d5f58207463` |
| `code/tests/expected/UC2-C07.json` | `52577e283e8c8a15` |
| `code/tests/expected/UC2-C08.json` | `dce629b363f70ede` |
| `code/tests/expected/UC2-C09.json` | `22b32d3b95d3c7fa` |
| `code/tests/expected/UC2-C10.json` | `9ba28c7dfb0a03ee` |
| `code/tests/extra_cases/UC2-V01.json` | `cc56b94e8ccdb4c0` |
| `code/tests/extra_cases/UC2-V02.json` | `97d554148251d1b9` |
| `code/tests/extra_cases/UC2-V03.json` | `056d8b823379f8f2` |
| `code/tests/independent_answers.py` | `fe35792f3daf9499` |
| `code/tests/integration/__init__.py` | `e3b0c44298fc1c14` |
| `code/tests/integration/conftest.py` | `47f32db77a5d5182` |
| `code/tests/integration/test_cli.py` | `855bc2aab40c3bdb` |
| `code/tests/integration/test_custom_cases.py` | `a435aa75615fb8f8` |
| `code/tests/integration/test_fallback.py` | `275b608b0de95e92` |
| `code/tests/integration/test_runs.py` | `760ca952fccba70b` |
| `code/tests/score.json` | `a7e5b1abfd0fd506` |
| `code/tests/ui/__init__.py` | `e3b0c44298fc1c14` |
| `code/tests/ui/conftest.py` | `540269cee19b3394` |
| `code/tests/ui/test_jobs.py` | `a1aa9ea0ba5051ae` |
| `code/tests/ui/test_page.py` | `fa1ac64b94b3d0d2` |
| `code/tests/ui/test_runview.py` | `cab3878e60076ed5` |
| `code/tests/unit/__init__.py` | `e3b0c44298fc1c14` |
| `code/tests/unit/test_foundation.py` | `39abe2bf44a4eaa6` |
| `code/tests/unit/test_llm.py` | `3cc202f474989d4b` |
| `code/tests/unit/test_metrics.py` | `7d1ae89c04da2819` |
| `code/tests/unit/test_notes.py` | `2cae9ecacd96976a` |
| `code/tests/unit/test_periods.py` | `629e80a5884f43af` |
| `code/tests/unit/test_question.py` | `1836bbee61e9bcfb` |
| `code/tests/unit/test_supplied_data.py` | `865d8f269f017ac1` |

### Evaluation evidence

| File | SHA-256 (first 16) |
|---|---|
| `code/docs/evaluation/README.md` | `78bd7699a8963f23` |
| `code/docs/evaluation/results/UC2-C01.json` | `3dd36cea2ad2d1c2` |
| `code/docs/evaluation/results/UC2-C02.json` | `ea39bf3da252259a` |
| `code/docs/evaluation/results/UC2-C03.json` | `47e41b85612a379f` |
| `code/docs/evaluation/results/UC2-C04.json` | `b4303a1fb51cae8f` |
| `code/docs/evaluation/results/UC2-C05.json` | `2592a18cc9642efc` |
| `code/docs/evaluation/results/UC2-C06.json` | `1395d907a6162156` |
| `code/docs/evaluation/results/UC2-C07.json` | `0bbc192666786b00` |
| `code/docs/evaluation/results/UC2-C08.json` | `4fd7488f387c6f91` |
| `code/docs/evaluation/results/UC2-C09.json` | `6eefbee818e67530` |
| `code/docs/evaluation/results/UC2-C10.json` | `bd7b8ba4d93e79ac` |
| `code/docs/evaluation/results/UC2-S01.json` | `2142a6f173b481a3` |
| `code/docs/evaluation/results/UC2-S02.json` | `73c9847746136b14` |
| `code/docs/evaluation/results/UC2-S03.json` | `5bc439977d429656` |
| `code/docs/evaluation/results/UC2-S04.json` | `995f572c4b77e3e3` |
| `code/docs/evaluation/results/UC2-S05.json` | `e3446fce92d07ba6` |
| `code/docs/evaluation/results/UC2-V01.json` | `6661b61c88fa8c3b` |
| `code/docs/evaluation/results/UC2-V02.json` | `02cb2371c4fda6e0` |
| `code/docs/evaluation/results/UC2-V03.json` | `664880593f8cb3dd` |
| `code/docs/evaluation/summary.json` | `05caa75438c5c5e4` |
| `code/docs/evaluation/traces/UC2-C01.jsonl` | `dd8d85fec8578a74` |
| `code/docs/evaluation/traces/UC2-C02.jsonl` | `1643e0eb6a8289eb` |
| `code/docs/evaluation/traces/UC2-C03.jsonl` | `eecb16c39c644350` |
| `code/docs/evaluation/traces/UC2-C04.jsonl` | `32bd74af20feb0db` |
| `code/docs/evaluation/traces/UC2-C05.jsonl` | `5709a7c8b0446d5b` |
| `code/docs/evaluation/traces/UC2-C06.jsonl` | `2d3ba70deca7985a` |
| `code/docs/evaluation/traces/UC2-C07.jsonl` | `ab2e9f4ddcb3ef6d` |
| `code/docs/evaluation/traces/UC2-C08.jsonl` | `98c4c30e5ccf1cf5` |
| `code/docs/evaluation/traces/UC2-C09.jsonl` | `e0045cefd68e58b7` |
| `code/docs/evaluation/traces/UC2-C10.jsonl` | `65b87c8f5fdc88ce` |
| `code/docs/evaluation/traces/UC2-S01.jsonl` | `8b77ee38f662a8e3` |
| `code/docs/evaluation/traces/UC2-S02.jsonl` | `f1202154ef24093f` |
| `code/docs/evaluation/traces/UC2-S03.jsonl` | `60466864293978c3` |
| `code/docs/evaluation/traces/UC2-S04.jsonl` | `44a926e8d410e9dd` |
| `code/docs/evaluation/traces/UC2-S05.jsonl` | `e583e1b0f442d87d` |
| `code/docs/evaluation/traces/UC2-V01.jsonl` | `76b59f66b24df491` |
| `code/docs/evaluation/traces/UC2-V02.jsonl` | `137c081623ae2c60` |
| `code/docs/evaluation/traces/UC2-V03.jsonl` | `9c4a600b6d3dbec0` |

### Documentation

| File | SHA-256 (first 16) |
|---|---|
| `code/AI_USAGE.md` | `4e13dc3eb83c5a30` |
| `code/README.md` | `7ef845465ce93f28` |
| `code/docs/DASHBOARD.md` | `b351acd05d47ec0d` |
| `code/docs/REQUIREMENTS.md` | `ae2857489da1795a` |
| `code/docs/SUBMISSION_MANIFEST.md` | `this file` |
| `code/docs/VERIFY.md` | `2839f910ed853790` |
| `code/docs/WALKTHROUGH.md` | `dbb02f8fc90fb5aa` |
| `code/docs/architecture.mmd` | `343a43e916095bdf` |
| `code/docs/architecture.svg` | `fd97b58a7ef6699f` |

### Saved decisions and audit logs

| File | SHA-256 (first 16) |
|---|---|
| `mock_system/audit/query_log.jsonl` | `83b156745c0a2983` |
| `mock_system/audit/run_log.jsonl` | `9a1e2b6ccd04fa7b` |
| `mock_system/report_store/UC2-C01.md` | `d69a8139cbf361a2` |
| `mock_system/report_store/UC2-C02.md` | `90154ff3de20f069` |
| `mock_system/report_store/UC2-C03.md` | `aebe8d1d2077aa4b` |
| `mock_system/report_store/UC2-C04.md` | `36042047715bcd35` |
| `mock_system/report_store/UC2-C05.md` | `fcd5bed28d224a2d` |
| `mock_system/report_store/UC2-C06.md` | `109d055a8bc72116` |
| `mock_system/report_store/UC2-C07.md` | `e45edd6e3fbdc468` |
| `mock_system/report_store/UC2-C08.md` | `d8fa6957997f9091` |
| `mock_system/report_store/UC2-C09.md` | `db8b84970c51fd47` |
| `mock_system/report_store/UC2-C10.md` | `47f83f39fbca2ebb` |
| `mock_system/report_store/UC2-S01.md` | `bbe3a35c871cfd71` |
| `mock_system/report_store/UC2-S02.md` | `2e56de736e01d73f` |
| `mock_system/report_store/UC2-S03.md` | `6d544084cf86148c` |
| `mock_system/report_store/UC2-S04.md` | `bb7208a9fcd0ea35` |
| `mock_system/report_store/UC2-S05.md` | `f125790518fb27fb` |
| `mock_system/report_store/UC2-V01.md` | `4386851d3cf53403` |
| `mock_system/report_store/UC2-V02.md` | `2550f778250aecb1` |
| `mock_system/report_store/UC2-V03.md` | `5f5b686040d6071c` |
| `mock_system/report_store/UI-20261217-122130-64afb0.md` | `43eaff3b9610ef9c` |
| `mock_system/report_store/UI-20261217-122451-bd81c3.md` | `624c7b15e4bcd621` |
| `mock_system/report_store/UI-20261217-122626-55d89a.md` | `3d69e939825f04a7` |
| `mock_system/report_store/UI-20261217-123617-e78b8e.md` | `8d70b52a0b13a877` |
| `mock_system/report_store/UI-20261217-171405-2f1013.md` | `84fbebebec84265a` |
| `mock_system/report_store/UI-20261217-171918-180e52.md` | `36303df802da6055` |
