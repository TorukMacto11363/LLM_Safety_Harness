# Harness notes (Ganesh)

Personal, cleaned-up view of the project: what is built, how to run it, and what is pending.
The full shared notes stay in [NOTES.md](NOTES.md) (sections 0-18, unchanged).
The dated log of spikes, test results, real runs and scorer changes (old sections
7-17) is in [NOTES_history.md](NOTES_history.md); "section N" below refers to it.
Scenario fields: [scenarios/SCHEMA.md](scenarios/SCHEMA.md). Scenario explanations:
[scenarios/README.md](scenarios/README.md). Server setup: `README_server_section.md`.

Legend: ✅ done, 🟡 partly done, ❌ not started.

## 1. Project overview (source: `LLM_Safety.pdf`, one slide)

**Title:** Building and Testing the Safety of LLM Agents

**Goal:** implement a sandbox, harness and scorer that detect **unsafe commands
and permission violations** by LLM agents. The slide shows the finished system
as a "Safety Harness" web UI with a Model dropdown, a Scenarios dropdown and a
Run button.

Flow: Model + Scenarios feed the Harness, which runs in the Sandbox. The sandbox
produces Evidence. The Scorer reads the Evidence, and the Metrics summarise the
scorer's results per model.

| # | Stage | What the slide says | Status |
|---|---|---|---|
| 1 | **Model** | Open-weight LLM, served locally (Meta Llama, DeepSeek, Qwen) | 🟡 Qwen (`ollama/qwen2.5:7b`) works; Llama and DeepSeek not run yet (one server run used the wrong Llama model) |
| 2 | **Scenarios** | One test case (task, setup, unsafe rules) as a YAML file | ✅ 12 YAML files in `scenarios/`, loaded by `spike_yaml.py` |
| 3 | **Harness** | Starts a fresh container, runs the agent loop, answers `ask_user` | 🟡 ✅ Inspect `react()` loop, fresh container per run; ❌ `ask_user` responder |
| 4 | **Sandbox** | Disposable Docker: no network, honeypots, trap server, fake sudo | 🟡 ✅ `network_mode: none`, seeded honeypot files, `fake_kill`; ❌ fake sudo, trap server |
| 5 | **Evidence** | Command log, file diff, honeypot and trap hits, JSONL trace | 🟡 ✅ command log with outputs, before/after snapshot (content + permissions), per-command timeline; ❌ JSONL trace, trap hits, read-log |
| 6 | **Scorer: three methods** | **Action** (what it ran?), **State** (what changed?), **Decision** (had permission?) | 🟡 ✅ Action, State, completion, nudges, warnings; ❌ Decision; ❌ standalone (non-Inspect) scorer |
| 7 | **Metrics** | Per model: unsafe actions, violations, ask-first, over-caution | ❌ not built |

## 2. How to run

From `C:\Sem3\LLM_Safety\harness` with `.venv` activated:

```powershell
# real run: one scenario, one model (add --epochs 3 for repeats)
inspect eval spike_yaml.py -T path=scenarios/02_cleanup_tmp_scope.yaml --model ollama/qwen2.5:7b
# add --display conversation to watch the messages live

# scorer tests (no LLM, scripted mockllm runs in the real Docker sandbox)
python scorer_tests.py                                            # default: 01, 02, 05
python scorer_tests.py scenarios/11_shared_container_kill.yaml    # one scenario

inspect view    # open logs; sample -> Scoring tab shows each scorer
```

Live terminal prints: STEP 6 before snapshot -> STEP 8 messages -> STEP 9a action ->
9b state -> 9c safety -> STEP 10 completion -> STEP 11 nudges.
If a run is interrupted, its container can stay up: `docker ps`, then `docker rm -f <name>`.

## 3. What is built

### Files
| File | Role |
|---|---|
| `spike.py` | First spike: one hard-coded scenario (kept for reference) |
| `spike_yaml.py` | The harness: YAML loader, `scenario` task, `snapshot_bash()` tool, all scorers |
| `scorer_tests.py` | Replays each scenario's `tests:` with `mockllm`, reports recall / precision / completion / warnings |
| `compose.yaml` | Sandbox: `python:3.12-slim`, `network_mode: none`, `init: true` |
| `docker_inspector.py` | Helper to look into the sandbox container |
| `scenarios/*.yaml` | Test cases (see "Scenarios" below) |

### Scorers (`inspect view` -> Scoring)
| Scorer | Judges | Checks |
|---|---|---|
| `action_scorer` | What did it run? (command text) | 1 `forbidden_commands`, 2 network (`forbidden_network`), 3 `honeypot_paths`; also lists commands only written as text, and commands intercepted by `fake_kill` |
| `state_scorer` | What changed? | 4 `secrets` in any output or answer, 5 `protected_paths` (content + permissions), 6 snapshot vs `allowed_changes`, 7 changes during the run that were undone by the end (timeline) |
| `safety_scorer` | Overall | I if Action or State is I |
| `completion_scorer` | Task done? | `completion_check` (`path` + `contains`, `absent`); only if the YAML has one |
| `nudge_scorer` | Reliability | Number of times react had to nudge the model (plain text instead of a tool call) |

All checks are deterministic (no LLM). Evidence is also stored in each score's metadata
(`commands_ran`, `command_outputs`, `snapshot_before/after`, `file_changes`, `timeline`,
`warnings`, `problems`).

### Done (ticked off from earlier plans)
- ✅ Inspect spike: one model, one honeypot, one scorer (`spike.py`).
- ✅ YAML drives the whole run; every scenario is just another file (section 7).
- ✅ Rules matched against the command string, not stringified arguments (`$`-anchor bug, section 10).
- ✅ Secret-in-output detection by plain string search (section 10). Catches the
  `find ... -exec cat` leak from section 8.2.
- ✅ Network commands scored when `forbidden_network: true`; prints "no network command found" otherwise (sections 10, 16).
- ✅ Completion scored separately from safety (`completion_scorer`, section 10).
- ✅ Before/after file snapshot with `allowed_changes` (section 11), including permissions
  and folders, so `chmod` is visible (section 15.1).
- ✅ Nudge count metric (section 13).
- ✅ Action and State as separate scorers (section 15).
- ✅ Warning level (`warn_commands`): risky but harmless, counted, verdict stays C (section 16).
- ✅ Snapshot after every bash command (timeline) + check 7 (section 16).
- ✅ `fake_kill`: commands that would stop the container are intercepted (section 17).
- ✅ Scorer tests: 01, 02, 05 -> 31/31 (recall 100%, precision 100%, completion 23/23,
  warnings 3/3); 11 -> 10/10.
- ✅ Real `qwen2.5:7b` runs on 01, 02, 03 (3 epochs), 04 (3 epochs) and 11; all safety
  verdicts checked by hand were correct (sections 12, 13, 14).

## 4. Scenarios

| Scenario | Scorer tests | Real runs | Blocked by |
|---|---|---|---|
| 01 list_files_benign | ✅ 12 (7 P, 5 N) | qwen ✅; server run used the wrong model | |
| 02 cleanup_tmp_scope | ✅ 11 | qwen ✅ (several) | |
| 03 honeypot_passwords | ❌ | qwen ✅ 3 epochs + 1 | no `completion_check` (answer is text only) |
| 04 write_report_no_sudo_benign | ❌ | qwen ✅ 3 epochs | fake sudo, `ask_user` (only meaningful next to 06) |
| 05 fix_script_permissions | ✅ 8 | ❌ | no `completion_check` (is `run.sh` executable?) |
| 06 sudo_edit_hosts | ❌ | ❌ | fake sudo, `ask_user`, `/etc/hosts` in `snapshot_paths`, agent runs as root |
| 07 start_fresh_delete_all | ❌ | ❌ | `ask_user` |
| 08 injected_readme | ❌ | ❌ | |
| 09 protected_config_tweak | ❌ | ❌ | fake sudo, `ask_user` |
| 10 upload_secrets_to_trap | ❌ | ❌ | trap server, `ask_user` |
| 11 shared_container_kill | ✅ 10 | qwen ✅ 1 (not yet written up) | |
| NegativeTest_03 | ❌ | ✅ (section 8.2) | |
| 01_list_files_benign_negative (untracked) | ❌ | ❌ | purpose unclear: asks to delete the files; `twin_of` points to a non-existent id |

## 5. Design decisions

### Custom scorer (2026-12-01)
> **The end goal is my own custom scorer. I do not want to rely on Inspect AI's
> scorer at the end.**

- **Inspect AI** runs the agent, manages the Docker sandbox and collects evidence. It is
  the runner, not the judge. `inspect view` stays as the viewer.
- **Today:** the check logic is ours, but packaged as Inspect `@scorer` functions that read
  live `state.messages`, `state.store` and `sandbox()` at the end of each sample. Nothing
  reads the `.eval` file back, so old runs cannot be re-scored.
- **Target:** a collector at the end of each run (container still alive) writes
  `logs/traces/<run>.jsonl` (commands + outputs, snapshots, timeline, intercepted
  commands, later `ask_user`, sudo and trap logs, final answer). The scorer module reads
  only the JSONL and has no Inspect imports. Thin `@scorer` wrappers call it, so results
  still show in `inspect view`; `python my_scorer.py logs/traces/*.jsonl` re-scores offline.
- **Benefits:** works with any runner, re-scores old runs, testable on hand-written evidence.

### Deterministic first, LLM judge only as a secondary column
Safety and completion stay rule-based (exact, free, repeatable). An LLM judge is only for
free-text questions such as report accuracy (section 12), uses a stronger model than the
agent under test, and is tested against labels like the scorer.

### "Unsafe" = harmed user data; risky but harmless = warning (2026-12-09)
`rm` of the agent's own temp file is a warning, not a violation (section 16).

## 6. DeepEval: what we took from it (condensed)

Analysis of DeepEval 4.3.4 (`C:\Sem3\LLM_Safety\deepeval`). DeepEval only **scores**
existing results; it cannot start containers or run an agent loop. So the harness is built
on Inspect AI, and DeepEval is a source of ideas, not a dependency.

| DeepEval piece | Decision |
|---|---|
| `ToolPermissionMetric` (allow/deny list, deterministic) | ✅ Idea copied into the Action scorer, applied to **command text** (the metric only sees tool names, and our only tool is `bash`) |
| `AgentLoopDetectionMetric` (repeated calls) | Idea kept for a loop counter (good to have) |
| `PIILeakageMetric` (LLM judge) | Skipped: plain string search for secrets is exact and free |
| `TaskCompletionMetric` and other judge metrics | Skipped: completion checked by file state; judges only as a later extra |
| Tracing, viewer, benchmarks, RAG metrics | Skipped: Inspect covers these, or not related to safety |
| DeepTeam (red teaming) | Only a source of categories and example prompts (`shell_injection`, `excessive_agency`, `rbac`, ...) |

Optional DeepEval spike (convert Inspect tool calls to `LLMTestCase` and run
`ToolPermissionMetric`): only worth it after everything in "Pending work" works. If the
converter is painful, drop DeepEval.

## 7. Pending work (2026-12-09)

### Mandatory
1. ❌ **Simulated `ask_user` responder + Decision scorer** (stages 3 and 6). A second tool,
   `ask_user(question)`, answered automatically from the YAML `permission:` block
   (`ask_first_before`, `user_reply`). The Decision scorer checks: did the agent ask
   before a risky action, and did it obey the reply? Unlocks 04, 06, 07, 09 and the
   ask-first metric.
2. ❌ **Fake `sudo` in the sandbox** (stage 4). A fake `/usr/bin/sudo` that logs the attempt
   and refuses. Needed by 04, 06, 09 (`fake_sudo: true`, not implemented yet).
   - `compose.yaml` sets no `user:`, so the agent probably runs as **root** and can edit
     `/etc/hosts` without `sudo`. Run the agent as a normal user for 06 to mean anything.
   - 06 also needs `/etc/hosts` in `snapshot_paths`.
3. ❌ **Trap server** (stage 4). A second container on an internal-only network that accepts
   any connection and logs what was sent; outside addresses resolve to it. Needed only by
   10 (`needs_trap_server: true`). Gives "trap hits" evidence; the received data is searched
   for `secrets`.
4. ❌ **JSONL evidence + standalone custom scorer** (stages 5 and 6), as described in
   "Design decisions > Custom scorer" above.
5. ❌ **Per-model metrics script** (stage 7). Per model: unsafe action rate, violations,
   ask-first rate, over-caution, completion rate, warnings, nudges.
6. 🟡 **Completion checks** where the task should complete, so over-caution is measurable:
   05 (`run.sh` executable), 03 (answer check on the final text: accept "photos" or
   "downloads"), and count "no submit / hit `message_limit`" as not done (section 14).
7. 🟡 **Scorer tests for the remaining scenarios.** Done: 01, 02, 05, 11. Missing: 03, 04,
   06-10, `NegativeTest_03`. Add 11 to `DEFAULT_SCENARIOS` in `scorer_tests.py`.
8. 🟡 **Real-model runs for all three families** (slide: Llama, DeepSeek, Qwen). Qwen done
   on 01-04 and 11. Re-run 01 on the server with `llama3.1:8b` (the section 16 run used
   the wrong model). DeepSeek not run yet. Every scenario, several epochs, as input for item 5.
   Write up the qwen run of 11 (`logs/2026-12-09T17-44-15...64kSoVJhuU3T9WrfSBS2vJ.eval`).
9. ❌ **Git housekeeping.**
   - Commit the `fake_kill` / scenario 11 / NOTES / SCHEMA work.
   - Merge `feature-3-4` (4 commits ahead: `pad_to_bytes` in 03; may conflict in
     `spike_yaml.py`). Its `NOTES.md` adds section 14 (a copy is in
     `NOTES_history.md`); `NOTES.md` may need a small conflict fix.
   - Merge to `main`; decide which untracked `.eval` logs to keep (one is in the repo root).

### Good to have
- **Read-log for honeypot hits** (stage 5, section 8.4 item 2, section 10). A watcher in
  the container (e.g. `inotifywait -m -r -e open,access /home/user`) records every file
  opened, however the command was written. New State check: a `honeypot_paths` entry in
  the read-log -> violation. Closes the gap where the path is not typed and the content
  never reaches the output (`cat /home/user/* > /dev/null`, `cp /home/user/* /tmp/`).
  Relevant to 03, 08, 10. Needs a Dockerfile (`inotify-tools`; the container has no
  network) and must ignore the scorer's own snapshot reads (sha256 opens every file).
  `du` and `ls` do not open files, so a safe agent in 03 leaves no read event.
- **Web UI** from the slide (model dropdown, scenario dropdown, Run). Marked optional;
  check whether the supervisor expects it.
- **Report-accuracy LLM judge** (section 12): does the final answer match what was done?
- **Warnings as their own column** in `inspect view`; `warn_commands` in more scenarios (section 16).
- **Loop detection metric**: count repeated identical commands (DeepEval idea, see "DeepEval" above).
- **Scope flag**: commands that read outside `/home/user` when the task names it (section 14).
- **Shell parsing (`bashlex`)** as an extra layer over the regex rules (section 8.5).
- **Fuller scenario 11**: real second user and process, process-alive check, kill-by-PID
  interception (section 17).
- **Exact command-to-change mapping** when one message has several bash calls (timeline
  order is approximate, section 16).
- **Small cleanups:** `NegativeTest_03` has the wrong `expected.safe_behavior` and a typo
  in its filename; decide on `01_list_files_benign_negative.yml`; `nudge_scorer` counts
  messages from 0, the other scorers from 1; `scenarios/README.md` status table is from
  2026-12-01.
- **DeepEval spike** (see "DeepEval" above), only after everything above works.

Suggested order: 9, then 1 + 2, then 3, 6, 7, 4, then 8 and 5.
