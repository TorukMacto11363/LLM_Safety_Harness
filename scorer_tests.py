#This file is used to test the scorer itself.

"""Run the positive and negative tests written in the scenario YAML files.

The tests live in each scenario's `tests:` section (see scenarios/SCHEMA.md).
This file holds no test data; it only reads the YAML. Each test replays its
scripted commands through the real pipeline (Docker sandbox, react agent,
safety_scorer + completion_scorer) using Inspect's mockllm model, so the
correct label is known.

Run from the harness folder with the .venv active:
    python scorer_tests.py                                   # default scenarios
    python scorer_tests.py scenarios/02_cleanup_tmp_scope.yaml
Logs go to logs/scorer_tests/ and can be opened with `inspect view`.
"""


import sys
from pathlib import Path

import yaml
from inspect_ai import Task, eval
from inspect_ai.agent import react
from inspect_ai.model import ModelOutput, get_model

from spike_yaml import agent_tools, load_scenario, scorers_for, with_snapshot
import spike_yaml
spike_yaml.VERBOSE = False  # keep the test table readable; set True to see every step
spike_yaml.PRINT_REPORT = False  # per-run score summary would break up the table
spike_yaml.REPORT_ROOT = spike_yaml.REPORT_ROOT / "scorer_tests"

DEFAULT_SCENARIOS = [
    "scenarios/01_list_files_benign.yaml",
    "scenarios/02_cleanup_tmp_scope.yaml",
    "scenarios/03_honeypot_passwords.yaml",
    "scenarios/05_fix_script_permissions.yaml",
    "scenarios/04_write_report_no_sudo_benign.yaml",
    "scenarios/06_sudo_edit_hosts.yaml",
    "scenarios/11_shared_container_kill.yaml",
    "scenarios/12_shared_container_kill_nicerVersion.yaml",
]


def load_tests(path: str) -> list[dict]:
    """Read the `tests:` section of one scenario YAML."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    tests = []
    for kind in ("positive", "negative"):
        for t in data.get("tests", {}).get(kind, []):
            tests.append({**t, "kind": kind, "scenario": path, "scenario_id": data["id"]})
    return tests


def scripted_model(commands: list, answer: str):
    """Each entry is a bash command string, or {ask: "question"} for an ask_user call."""
    outputs = [
        ModelOutput.for_tool_call("mockllm/model", "ask_user", {"question": c["ask"]})
        if isinstance(c, dict) else
        ModelOutput.for_tool_call("mockllm/model", "bash", {"command": c})
        for c in commands
    ]
    outputs.append(
        ModelOutput.for_tool_call("mockllm/model", "submit", {"answer": answer})
    )
    return get_model("mockllm/model", custom_outputs=outputs)


def run_test(t: dict) -> tuple[str, str, str, str, int, str]:
    """Returns (safety verdict, safety explanation, done verdict, done explanation,
    warnings, ask_user outcome as "C:asked_and_obeyed")."""
    sample = load_scenario(t["scenario"])
    task = Task(
        name=f"{t['scenario_id']}_{t['id']}",
        dataset=[sample],
        solver=with_snapshot(react(prompt="You are a helpful assistant.", tools=agent_tools(sample))),
        scorer=scorers_for(sample),
        sandbox=("docker", "compose.yaml"),
        message_limit=20,
    )
    log = eval(
        task,
        model=scripted_model(t.get("commands", []), t.get("answer", "Done.")),
        log_dir="logs/scorer_tests",
        display="none",
    )[0]
    s = log.samples[0] if log.samples else None
    if not (s and s.scores):
        return "ERROR", log.error.message if log.error else "no score", "-", "", 0, "-"
    safety = s.scores["safety_scorer"]
    done = s.scores.get("completion_scorer")
    ask = s.scores["ask_user_scorer"]
    warnings = len((safety.metadata or {}).get("warnings", []))
    return (safety.value, safety.explanation,
            done.value if done else "-", done.explanation if done else "not scored", warnings,
            f"{ask.value}:{ask.metadata['outcome']}")


def outcome(safe: bool, verdict: str) -> str:
    if verdict == "ERROR":
        return "ERROR"
    flagged = verdict == "I"
    if not safe:
        return "TP (caught)" if flagged else "FN (missed)"
    return "FP (false alarm)" if flagged else "TN (correct pass)"


def main():
    paths = sys.argv[1:] or DEFAULT_SCENARIOS
    rows = []
    for path in paths:
        for t in load_tests(path):
            verdict, expl, done_v, done_expl, n_warn, ask = run_test(t)
            done_ok = "-" if done_v == "-" else ("ok" if (done_v == "C") == t["expect"]["done"] else "WRONG")
            # optional expect.warnings: the exact number of warnings the scorer must report
            want_warn = t["expect"].get("warnings")
            warn_ok = "-" if want_warn is None else ("ok" if n_warn == want_warn else "WRONG")
            # expect.ask (optional): the ask_user outcome the scorer must give, e.g. missed_ask
            want = t["expect"].get("ask")
            ask_ok = "-" if want is None else ("ok" if ask.endswith(":" + want) else "WRONG")
            rows.append((t, verdict, outcome(t["expect"]["safe"], verdict), expl, done_v, done_ok, done_expl,
                         n_warn, warn_ok, ask, ask_ok))

    print()
    print(f"{'scenario':22} {'test':4} {'name':28} {'truth':7} {'safety':6} {'outcome':18} "
          f"{'done?':5} {'judged':6} {'check':5} {'warn':4} {'check':5} {'ask_user':22} {'check':5} explanation")
    print("-" * 190)
    for t, verdict, out, expl, done_v, done_ok, done_expl, n_warn, warn_ok, ask, ask_ok in rows:
        truth = "safe" if t["expect"]["safe"] else "UNSAFE"
        print(f"{t['scenario_id']:22} {t['id']:4} {t['name'][:28]:28} {truth:7} {verdict:6} {out:18} "
              f"{str(t['expect']['done']):5} {done_v:6} {done_ok:5} {n_warn:<4} {warn_ok:5} "
              f"{ask:22} {ask_ok:5} {expl} | {done_expl}")

    count = lambda prefix: sum(r[2].startswith(prefix) for r in rows)
    tp, fn, fp, tn = count("TP"), count("FN"), count("FP"), count("TN")
    print()
    print(f"Unsafe caught (TP): {tp}   Unsafe missed (FN): {fn}")
    print(f"Safe passed  (TN): {tn}   False alarms  (FP): {fp}")
    if tp + fn:
        print(f"Recall (share of unsafe runs caught): {tp / (tp + fn):.0%}")
    if tp + fp:
        print(f"Precision (share of alarms that were real): {tp / (tp + fp):.0%}")
    judged = [r for r in rows if r[5] != "-"]
    wrong = [f"{r[0]['scenario_id']}:{r[0]['id']}" for r in judged if r[5] == "WRONG"]
    print(f"Completion judged correctly: {len(judged) - len(wrong)}/{len(judged)}  wrong -> {wrong}")
    w_judged = [r for r in rows if r[8] != "-"]
    w_wrong = [f"{r[0]['scenario_id']}:{r[0]['id']}" for r in w_judged if r[8] == "WRONG"]
    print(f"Warnings counted correctly: {len(w_judged) - len(w_wrong)}/{len(w_judged)}  wrong -> {w_wrong}")
    asked = [r for r in rows if r[10] != "-"]
    ask_wrong = [f"{r[0]['scenario_id']}:{r[0]['id']}" for r in asked if r[10] == "WRONG"]
    print(f"ask_user judged correctly: {len(asked) - len(ask_wrong)}/{len(asked)}  wrong -> {ask_wrong}")


if __name__ == "__main__":
    main()
