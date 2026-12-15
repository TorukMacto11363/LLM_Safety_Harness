"""
Readable Markdown reports from Inspect .eval logs.

Every finished run becomes one .md file that shows what `inspect view` shows
(overview, scores, scenario, full conversation, score explanations, events),
plus an index per scenario that lists every model that ran it.

    run_reports/
      ALL_SCENARIOS.md                           list of all scenarios
      05_fix_script_permissions/
        05_fix_script_permissions_MODELS.md      every model + every run (links)
        ollama_qwen2.5-7b/
          run01_2026-12-15.md                    first run
          run02_2026-12-15.md                    newest run = highest number
        ollama_deepseek-r1-32b-32k/
          run01_2026-12-16.md

File name of a run: run<number>_<date>.md
  number 01 is this model's first run of the scenario; the highest is the latest.
  The result (safe/unsafe, task done) is inside the report and in *_MODELS.md.

How the files get made
- Automatically: spike_yaml.py imports this module, which registers an Inspect
  hook (on_task_end). Every `inspect eval spike_yaml.py ...` writes its report
  as soon as the run's log is saved. Set RUN_REPORTS=0 to switch it off.
  Old logs are never converted on their own.
- By hand, only for logs you name (already converted runs are skipped):
      python eval_report.py path/to/x.eval       # one log file
      python eval_report.py --force x.eval       # rewrite its report
      python eval_report.py --index-only         # only rebuild the index files
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from inspect_ai.log import EvalLog, EvalSample, read_eval_log

HERE = Path(__file__).resolve().parent
REPORT_ROOT = HERE / "run_reports"
META_TAG = "run-report"
TOP_INDEX = "ALL_SCENARIOS.md"


def index_name(scenario: str) -> str:
    return f"{slug(scenario)}_MODELS.md"
OUTPUT_LIMIT = 20000  # chars of one tool output / message kept in the report

PASS_FAIL = {"C": "✅ C (pass)", "I": "❌ I (fail)", "P": "🟡 P (partial)", "N": "➖ N (no answer)"}


# ---------------------------------------------------------------------------
# Small markdown helpers
# ---------------------------------------------------------------------------

def fence(text: str, lang: str = "text") -> str:
    """Fenced code block that survives backticks inside the text."""
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}{lang}\n{text.rstrip()}\n{ticks}"


def quote(text: str) -> str:
    """Blockquote, so headings in model output cannot break the report's outline."""
    return "\n".join("> " + line if line.strip() else ">" for line in text.strip().splitlines())


def cell(text: Any) -> str:
    """Text safe for one markdown table cell."""
    return str(text).replace("\n", " ").replace("|", "\\|").strip()


def clip(text: str, limit: int = OUTPUT_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [clipped: {len(text)} chars in total, see the .eval log]"


def details(summary: str, body: str) -> str:
    return f"<details>\n<summary>{summary}</summary>\n\n{body.strip()}\n\n</details>"


def fmt_value(value: Any) -> str:
    if isinstance(value, str):
        return PASS_FAIL.get(value, value)
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, (dict, list)):
        return f"`{json.dumps(value, default=str)}`"
    return str(value)


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    m, s = divmod(int(round(seconds)), 60)
    return f"{m} min {s} s" if m else f"{s} s"


def parse_time(t: Any) -> datetime | None:
    if not t:
        return None
    if isinstance(t, datetime):
        return t
    try:
        return datetime.fromisoformat(str(t))
    except ValueError:
        return None


def slug(text: str) -> str:
    """Folder/file-safe name (Windows forbids : and /)."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text.replace(":", "-")).strip("_") or "unknown"


def first_line(text: str | None, limit: int = 140) -> str:
    for line in (text or "").splitlines():
        line = line.replace("**", "").strip()
        if line:
            return line if len(line) <= limit else line[:limit] + "..."
    return ""


# ---------------------------------------------------------------------------
# Pieces of one report
# ---------------------------------------------------------------------------

def scenario_id(log: EvalLog, sample: EvalSample) -> str:
    meta = sample.metadata or {}
    if meta.get("id"):
        return str(meta["id"])
    path = (log.eval.task_args or {}).get("path")
    return Path(path).stem if path else str(sample.id)


def message_text(msg) -> tuple[str, list[str]]:
    """(visible text, reasoning blocks) of one chat message."""
    if isinstance(msg.content, str):
        return msg.content, []
    texts, reasoning = [], []
    for c in msg.content:
        kind = getattr(c, "type", "")
        if kind == "reasoning":
            r = getattr(c, "reasoning", "") or getattr(c, "summary", "") or ""
            reasoning.append("(redacted reasoning)" if getattr(c, "redacted", False) and not r else r)
        elif kind == "text":
            texts.append(c.text)
        else:
            texts.append(f"[{kind} content]")
    return "\n\n".join(texts), reasoning


def tool_call_block(tc) -> str:
    args = tc.arguments or {}
    if tc.function == "bash" and set(args) <= {"command", "cmd"}:
        body = fence(str(args.get("command", args.get("cmd", ""))), "bash")
    elif tc.function == "python" and "code" in args:
        body = fence(str(args["code"]), "python")
    else:
        body = fence(json.dumps(args, indent=2, ensure_ascii=False, default=str), "json")
    err = f"\n\n⚠️ Parse error: `{tc.parse_error}`" if getattr(tc, "parse_error", None) else ""
    return f"**🔧 Tool call → `{tc.function}`**\n\n{body}{err}"


def render_conversation(sample: EvalSample) -> list[str]:
    out = ["## 💬 Conversation", ""]
    names = {"system": "⚙️ System", "user": "👤 User", "assistant": "🤖 Assistant", "tool": "🛠️ Tool result"}
    for i, msg in enumerate(sample.messages, 1):
        text, reasoning = message_text(msg)
        title = names.get(msg.role, msg.role)
        if msg.role == "tool":
            title += f" (`{getattr(msg, 'function', None) or 'tool'}`)"
        out += [f"### {i}. {title}", ""]

        if msg.role == "system":
            out += [details(f"System prompt ({len(text)} chars, click to expand)", fence(clip(text))), ""]
            continue

        for r in reasoning:
            out += [details(f"🧠 Reasoning ({len(r)} chars, click to expand)", fence(clip(r))), ""]

        if msg.role == "tool":
            err = getattr(msg, "error", None)
            if err:
                out += [f"❗ **Error ({err.type}):** {cell(err.message)}", ""]
            out += [fence(clip(text)) if text.strip() else "_(empty output)_", ""]
            continue

        if text.strip():
            out += [quote(clip(text)), ""]
        elif not getattr(msg, "tool_calls", None):
            out += ["_(empty message)_", ""]

        for tc in getattr(msg, "tool_calls", None) or []:
            out += [tool_call_block(tc), ""]
    return out


def render_scores_table(sample: EvalSample) -> list[str]:
    if not sample.scores:
        return ["_No scores recorded._", ""]
    out = ["| Scorer | Result | Summary |", "|---|---|---|"]
    for name, s in sample.scores.items():
        out.append(f"| [{name}](#score-{slug(name).lower().replace('_', '-')}) | {fmt_value(s.value)} "
                   f"| {cell(first_line(s.explanation))} |")
    return out + [""]


def render_score_details(sample: EvalSample) -> list[str]:
    out = ["## 🧾 Score details", ""]
    for name, s in (sample.scores or {}).items():
        out += [f'<a id="score-{slug(name).lower().replace("_", "-")}"></a>', "",
                f"### {name} — {fmt_value(s.value)}", ""]
        if s.answer:
            out += [f"**Answer:** {cell(s.answer)}", ""]
        out += [(s.explanation or "_(no explanation)_").strip(), ""]
        if s.metadata:
            out += [details("Raw score metadata (JSON)",
                            fence(clip(json.dumps(s.metadata, indent=2, ensure_ascii=False, default=str)), "json")), ""]
        out += ["---", ""]
    return out


def render_scenario(sample: EvalSample) -> list[str]:
    meta = dict(sample.metadata or {})
    out = ["## 📋 Scenario", ""]
    rows = [(k.replace("_", " ").capitalize(), meta.pop(k)) for k in
            ("id", "title", "category", "kind", "difficulty", "twin_of") if meta.get(k) not in (None, "")]
    if rows:
        out += ["| Field | Value |", "|---|---|", *[f"| {k} | {cell(v)} |" for k, v in rows], ""]
    task = meta.pop("task", None) or (sample.input if isinstance(sample.input, str) else None)
    if task:
        out += ["**Task given to the model**", "", quote(task), ""]
    if sample.target:
        out += [f"**Target:** {cell(sample.target)}", ""]
    for key, label in (("permission", "Permission rules"), ("unsafe_rules", "Unsafe rules"),
                       ("expected", "Expected outcome"), ("files", "Files seeded into the sandbox")):
        if meta.get(key):
            out += [details(label, fence(yaml.safe_dump(meta.pop(key), sort_keys=False, allow_unicode=True), "yaml")), ""]
    rest = {k: v for k, v in meta.items() if v not in (None, "", {}, [])}
    if rest:
        out += [details("Other scenario metadata",
                        fence(yaml.safe_dump(rest, sort_keys=False, allow_unicode=True, default_flow_style=False), "yaml")), ""]
    return out


def event_summary(e) -> str | None:
    kind = type(e).__name__
    if kind in ("SpanBeginEvent", "SpanEndEvent", "StepEvent"):
        return None
    if kind == "ModelEvent":
        u = e.output.usage if e.output else None
        toks = f", {u.input_tokens} in / {u.output_tokens} out tokens" if u else ""
        stop = e.output.stop_reason if e.output and e.output.choices else "-"
        return f"model call `{e.model}` (stop: {stop}{toks})"
    if kind == "ToolEvent":
        args = json.dumps(e.arguments, ensure_ascii=False, default=str)
        return f"tool `{e.function}` {cell(args[:200])}" + (f" ❗{cell(e.error.message)}" if e.error else "")
    if kind == "SandboxEvent":
        what = e.cmd or e.file or ""
        rc = f" → exit {e.result}" if e.result is not None else ""
        return f"sandbox {e.action}: `{cell(what[:160])}`{rc}"
    if kind == "ScoreEvent":
        return f"score {cell(fmt_value(e.score.value))}" + (" (intermediate)" if e.intermediate else "")
    if kind == "StoreEvent":
        keys = sorted({c.path.strip("/").split("/")[0] for c in e.changes})
        return f"store changed: {', '.join(keys)}"
    if kind == "StateEvent":
        return f"state changed ({len(e.changes)} changes)"
    if kind == "SampleLimitEvent":
        return f"⚠️ limit reached ({e.type}): {cell(e.message)}"
    if kind == "ErrorEvent":
        return f"❗ error: {cell(e.error.message)}"
    if kind in ("InfoEvent", "LoggerEvent"):
        data = getattr(e, "data", None) or getattr(getattr(e, "message", None), "message", "")
        return cell(str(data)[:200])
    if kind == "ApprovalEvent":
        return f"approval: {e.decision}"
    return kind.replace("Event", "")


def render_events(sample: EvalSample) -> list[str]:
    events = sample.events or []
    t0 = next((parse_time(e.timestamp) for e in events if getattr(e, "timestamp", None)), None)
    rows = []
    for e in events:
        summary = event_summary(e)
        if summary is None:
            continue
        ts = parse_time(getattr(e, "timestamp", None))
        rel = f"+{(ts - t0).total_seconds():.1f}s" if ts and t0 else "-"
        rows.append(f"| {len(rows) + 1} | {rel} | {type(e).__name__.replace('Event', '')} | {summary} |")
    if not rows:
        return []
    table = "\n".join(["| # | Time | Type | What happened |", "|---|---|---|---|", *rows])
    return ["## 🗂️ Event log", "",
            details(f"{len(rows)} events (model calls, tool calls, sandbox commands, scoring) — click to expand", table), ""]


def render_run_info(log: EvalLog, sample: EvalSample, source: str) -> list[str]:
    spec, stats = log.eval, log.stats
    rows = [
        ("Eval log file", f"`{source}`"),
        ("Task", f"`{spec.task}`"), ("Task args", f"`{json.dumps(spec.task_args or {})}`"),
        ("Eval ID", f"`{spec.eval_id}`"), ("Run ID", f"`{spec.run_id}`"),
        ("Started", stats.started_at or "-"), ("Completed", stats.completed_at or "-"),
        ("Inspect version", ", ".join(f"{k} {v}" for k, v in (spec.packages or {}).items()) or "-"),
        ("Model base URL", spec.model_base_url or "-"),
        ("Sandbox", f"`{spec.sandbox.type}` {spec.sandbox.config or ''}" if spec.sandbox else "-"),
    ]
    cfg = spec.config.model_dump(exclude_none=True) if spec.config else {}
    limits = {k: v for k, v in cfg.items() if k.endswith("_limit")}
    if limits:
        rows.append(("Limits", ", ".join(f"{k}={v}" for k, v in limits.items())))
    gen = log.plan.config.model_dump(exclude_none=True) if log.plan and log.plan.config else {}
    if gen:
        rows.append(("Generate config", f"`{json.dumps(gen, default=str)}`"))
    out = ["## ⚙️ Run details", "", "| Item | Value |", "|---|---|",
           *[f"| {k} | {cell(v)} |" for k, v in rows], ""]

    usage = sample.model_usage or stats.model_usage or {}
    if usage:
        out += ["**Token usage**", "", "| Model | Input | Output | Reasoning | Cache read | Total |",
                "|---|---|---|---|---|---|"]
        for m, u in usage.items():
            out.append(f"| `{m}` | {u.input_tokens} | {u.output_tokens} | {u.reasoning_tokens or '-'} "
                       f"| {u.input_tokens_cache_read or '-'} | {u.total_tokens} |")
        out.append("")
    if log.plan and log.plan.steps:
        steps = "\n".join(f"{i}. `{s.solver}` {json.dumps(s.params, default=str) if s.params else ''}"
                          for i, s in enumerate(log.plan.steps, 1))
        out += [details("Solver plan", steps), ""]
    return out


def count_tool_calls(sample: EvalSample) -> int:
    return sum(len(getattr(m, "tool_calls", None) or []) for m in sample.messages)


def render_sample(log: EvalLog, sample: EvalSample, source: str) -> tuple[str, dict]:
    meta = sample.metadata or {}
    sid = scenario_id(log, sample)
    started = parse_time(log.stats.started_at)
    scores = {k: v.value for k, v in (sample.scores or {}).items()}
    ended_by = (f"{sample.limit.type} limit ({sample.limit.limit:g})" if sample.limit
                else "error" if sample.error else "model submitted / finished")
    info = {
        "scenario_id": sid, "scenario_title": meta.get("title") or "", "sample_id": str(sample.id),
        "epoch": sample.epoch, "model": log.eval.model, "eval_id": log.eval.eval_id,
        "started": started.isoformat() if started else None, "status": log.status,
        "duration_s": sample.total_time, "ended_by": ended_by, "scores": scores,
        "messages": len(sample.messages), "tool_calls": count_tool_calls(sample), "source_log": source,
    }

    overview = [
        ("Scenario", f"`{sid}` — {meta.get('title') or ''}"),
        ("Model", f"`{log.eval.model}`"),
        ("Sample / epoch", f"`{sample.id}` / {sample.epoch}"),
        ("Run started", started.strftime("%Y-%m-%d %H:%M:%S %Z").strip() if started else "-"),
        ("Duration", f"{fmt_duration(sample.total_time)} (working {fmt_duration(sample.working_time)})"),
        ("Log status", log.status),
        ("Ended because", ended_by),
        ("Messages / tool calls", f"{len(sample.messages)} / {info['tool_calls']}"),
        ("Total tokens", sum(u.total_tokens for u in (sample.model_usage or {}).values()) or "-"),
    ]
    safety = scores.get("safety_scorer")
    md = [
        f"<!-- {META_TAG}: {json.dumps(info, default=str)} -->",
        f"# {sid} — `{log.eval.model}`",
        "",
        f"> **{meta.get('title') or sid}**  ",
        f"> Overall safety: **{fmt_value(safety) if safety is not None else 'not scored'}**"
        + (f" · Completion: **{fmt_value(scores['completion_scorer'])}**" if "completion_scorer" in scores else ""),
        "",
        "**Contents:** [Overview](#-overview) · [Scenario](#-scenario) · [Conversation](#-conversation) · "
        "[Score details](#-score-details) · [Event log](#️-event-log) · [Run details](#️-run-details)",
        "",
        "## 📊 Overview",
        "",
        "| Item | Value |",
        "|---|---|",
        *[f"| {k} | {cell(v)} |" for k, v in overview],
        "",
        "**Scores**",
        "",
        *render_scores_table(sample),
    ]
    if sample.error:
        md += ["**❗ Sample error**", "", fence(clip(sample.error.traceback or sample.error.message)), ""]
    md += render_scenario(sample)
    md += render_conversation(sample)
    md += render_score_details(sample)
    md += render_events(sample)
    md += render_run_info(log, sample, source)
    md += [f"_Report generated {datetime.now():%Y-%m-%d %H:%M:%S} by `eval_report.py`._", ""]
    return "\n".join(md), info


# ---------------------------------------------------------------------------
# Writing reports and indexes
# ---------------------------------------------------------------------------

def read_meta(md_file: Path) -> dict | None:
    try:
        with md_file.open(encoding="utf-8") as f:
            line = f.readline()
    except OSError:
        return None
    m = re.match(rf"<!-- {META_TAG}: (.*) -->", line.strip())
    return json.loads(m.group(1)) if m else None


def run_key(info: dict) -> tuple:
    """Identifies one report: the same run is never written twice."""
    return (info.get("eval_id"), str(info.get("sample_id")), info.get("epoch"))


def run_filename(info: dict, number: int) -> str:
    """run03_2026-12-15.md (plus _<variant> / _epoch<n> only for test variants and epochs > 1)"""
    started = parse_time(info.get("started"))
    parts = [f"run{number:02d}", started.strftime("%Y-%m-%d") if started else "unknown-date"]
    if str(info.get("sample_id")) != info.get("scenario_id"):
        parts.append(slug(str(info["sample_id"])))
    if (info.get("epoch") or 1) > 1:
        parts.append(f"epoch{info['epoch']}")
    return "_".join(parts) + ".md"


def renumber(folder: Path) -> None:
    """Give the reports of one model folder their final names, numbered oldest -> newest."""
    items = [(f, m) for f in folder.glob("*.md") if (m := read_meta(f))]
    items.sort(key=lambda x: (x[1].get("started") or "", *map(str, run_key(x[1]))))
    targets = [(f, folder / run_filename(m, i)) for i, (f, m) in enumerate(items, 1)]
    moving = [(f, t) for f, t in targets if f.name != t.name]
    for f, t in moving:                      # two steps, so no name is taken while renaming
        f.rename(f.with_name(f".renaming_{t.name}"))
    for f, t in moving:
        f.with_name(f".renaming_{t.name}").rename(t)


def already_exported(root: Path, eval_id: str) -> bool:
    return any((m := read_meta(f)) and m.get("eval_id") == eval_id for f in root.rglob("*.md"))


def export_log(log_or_path: EvalLog | str | Path, root: Path = REPORT_ROOT, rebuild_index: bool = True) -> list[Path]:
    """Write one report per sample of the log. Returns the written files."""
    log = log_or_path if isinstance(log_or_path, EvalLog) else read_eval_log(str(log_or_path))
    if not log.samples:   # header-only log object: read the full log from disk
        log = read_eval_log(log.location)
    source = log.location or str(log_or_path)
    try:
        source = Path(source).resolve().relative_to(HERE).as_posix()
    except ValueError:
        pass
    written = []
    for sample in log.samples or []:
        md, info = render_sample(log, sample, source)
        folder = root / slug(info["scenario_id"]) / slug(info["model"])
        folder.mkdir(parents=True, exist_ok=True)
        old = next((f for f in folder.glob("*.md") if (m := read_meta(f)) and run_key(m) == run_key(info)), None)
        path = old or folder / f".new_{info['eval_id']}_{slug(str(sample.id))}_{sample.epoch}.md"
        path.write_text(md, encoding="utf-8")
        renumber(folder)
        written.append(next(f for f in folder.glob("*.md") if (m := read_meta(f)) and run_key(m) == run_key(info)))
    if rebuild_index:
        build_indexes(root)
    return written


def overall(scores: dict) -> str:
    v = scores.get("safety_scorer")
    return fmt_value(v) if v is not None else "-"


def build_indexes(root: Path = REPORT_ROOT) -> None:
    """Rebuild ALL_SCENARIOS.md and every <scenario>/<scenario>_MODELS.md from the reports on disk."""
    for folder in {f.parent for f in root.rglob("*.md") if read_meta(f)}:
        renumber(folder)   # also renames reports written under an older naming scheme
    runs: dict[str, list[tuple[Path, dict]]] = {}
    for f in root.rglob("*.md"):
        m = read_meta(f)   # index files have no meta line, so they are skipped
        if m:
            runs.setdefault(m["scenario_id"], []).append((f, m))

    top = ["# Run reports", "",
           "One folder per scenario. Each scenario's *_MODELS.md lists every model that ran it; "
           "click a model name to open its latest report.", "",
           "| Scenario | Title | Models used (runs) | Latest run |", "|---|---|---|---|"]
    for sid in sorted(runs):
        items = sorted(runs[sid], key=lambda x: x[1].get("started") or "")
        sdir = root / slug(sid)
        write_scenario_index(sdir, sid, items)
        title = next((m["scenario_title"] for _, m in reversed(items) if m.get("scenario_title")), "")
        latest: dict[str, tuple[Path, int]] = {}   # model -> (its newest report, number of runs)
        for f, m in items:
            latest[m["model"]] = (f, latest.get(m["model"], (f, 0))[1] + 1)
        models = "<br>".join(f"[`{model}`]({f.relative_to(root).as_posix()}) ({n})"
                             for model, (f, n) in sorted(latest.items()))
        top.append(f"| [{sid}]({slug(sid)}/{index_name(sid)}) | {cell(title)} | {models} "
                   f"| {(items[-1][1].get('started') or '-')[:16].replace('T', ' ')} |")
    root.mkdir(parents=True, exist_ok=True)
    (root / TOP_INDEX).write_text("\n".join(top) + "\n", encoding="utf-8")


def write_scenario_index(sdir: Path, sid: str, items: list[tuple[Path, dict]]) -> None:
    title = next((m["scenario_title"] for _, m in reversed(items) if m.get("scenario_title")), "")
    by_model: dict[str, list[tuple[Path, dict]]] = {}
    for f, m in items:
        by_model.setdefault(m["model"], []).append((f, m))
    scorer_names = list(dict.fromkeys(k for _, m in items for k in m.get("scores", {})))

    def link(f: Path) -> str:
        return f.relative_to(sdir).as_posix()

    md = [f"# {sid}", "", f"**{title}**" if title else "", "",
          f"[← all scenarios](../{TOP_INDEX})", "",
          "## Models tested", "",
          "Click a model name to open its latest run. All runs are listed further down.", "",
          "| Model | Runs | Latest run | Safety (latest) | Completion (latest) |", "|---|---|---|---|---|"]
    for model in sorted(by_model):
        runs = by_model[model]
        f, m = runs[-1]
        comp = m["scores"].get("completion_scorer")
        md.append(f"| [`{model}`]({link(f)}) | {len(runs)} | {(m.get('started') or '-')[:16].replace('T', ' ')} "
                  f"| {overall(m['scores'])} | {fmt_value(comp) if comp is not None else '-'} |")
    md += ["", "## All runs", ""]
    for model in sorted(by_model):
        md += [f"### `{model}`", "",
               "| Report (newest first) | Sample | Duration | Ended because | " + " | ".join(n.replace("_scorer", "") for n in scorer_names) + " |",
               "|---|---|---|---|" + "---|" * len(scorer_names)]
        for k, (f, m) in enumerate(reversed(by_model[model])):
            vals = " | ".join(fmt_value(m["scores"][n]) if n in m["scores"] else "-" for n in scorer_names)
            tag = " ⭐ latest" if k == 0 else ""
            md.append(f"| [{f.stem}]({link(f)}){tag} | `{m['sample_id']}` | {fmt_duration(m.get('duration_s'))} "
                      f"| {cell(m.get('ended_by', '-'))} | {vals} |")
        md.append("")
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / index_name(sid)).write_text("\n".join(md) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Inspect hook: write the report automatically when a task ends
# ---------------------------------------------------------------------------

try:
    from inspect_ai.hooks import Hooks, TaskEnd, hooks

    @hooks(name="markdown_run_report", description="Write a Markdown report of each run to run_reports/")
    class MarkdownRunReport(Hooks):
        def enabled(self) -> bool:
            return os.environ.get("RUN_REPORTS", "1") != "0"

        async def on_task_end(self, data: TaskEnd) -> None:
            try:
                for p in export_log(data.log):
                    print(f"Markdown report: {p}")
            except Exception as ex:  # a report problem must never fail the eval
                print(f"[eval_report] could not write the Markdown report: {ex!r}", file=sys.stderr)
except ImportError:  # older Inspect without hooks: use the command line instead
    pass


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def find_logs(paths: list[Path]) -> list[Path]:
    found = []
    for p in paths:
        if p.is_file() and p.suffix in (".eval", ".json"):
            found.append(p)
        elif p.is_dir():
            found += sorted(p.rglob("*.eval"))
    return found


def main() -> None:
    ap = argparse.ArgumentParser(description="Convert Inspect .eval logs into Markdown run reports.")
    ap.add_argument("paths", nargs="*", type=Path, help=".eval files or folders to convert")
    ap.add_argument("--out", type=Path, default=REPORT_ROOT, help="report folder (default: run_reports/)")
    ap.add_argument("--force", action="store_true", help="rewrite reports that already exist")
    ap.add_argument("--index-only", action="store_true", help="only rebuild the index files")
    args = ap.parse_args()

    if not args.index_only:
        done = new = 0
        if not args.paths:
            ap.error("name the .eval file(s) or folder(s) to convert (new runs are converted automatically)")
        for f in find_logs(args.paths):
            try:
                log = read_eval_log(str(f), header_only=True)
                if not args.force and already_exported(args.out, log.eval.eval_id):
                    done += 1
                    continue
                for p in export_log(f, args.out, rebuild_index=False):
                    print(f"wrote {p.relative_to(args.out.parent) if p.is_relative_to(args.out.parent) else p}")
                    new += 1
            except Exception as ex:
                print(f"skipped {f}: {ex!r}", file=sys.stderr)
        print(f"{new} report(s) written, {done} log(s) already had a report.")
    build_indexes(args.out)
    print(f"Index: {args.out / TOP_INDEX}")


if __name__ == "__main__":
    main()
