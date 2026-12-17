"""The plan as a human reads it before approving the build: hard-to-change decisions first, then the task graph
(Mermaid, so GitHub and Obsidian draw it) and one table row per task. Rendered from the controller's records, not
written by an agent."""

from __future__ import annotations

import re


def _cell(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "\\|").strip()


def _short(text: str, n: int) -> str:
    text = _cell(text)
    return text if len(text) <= n else text[: n - 1] + "…"


def task_title(task: dict) -> str:
    """The planner's title, else the start of the acceptance (older plans have no titles)."""
    return _cell(task.get("title")) or _short(task.get("acceptance", ""), 60)


def mermaid(tasks: list[dict], hard_ids: set[str]) -> str:
    lines = ["```mermaid", "flowchart LR"]
    for t in tasks:
        node = t["task_id"].replace("-", "_")
        label = _short(task_title(t), 40).replace('"', "'")
        lines.append(f'  {node}["{t["task_id"]}: {label}"]' + (":::hard" if t["task_id"] in hard_ids else ""))
    for t in tasks:
        lines += [f"  {d.replace('-', '_')} --> {t['task_id'].replace('-', '_')}" for d in t.get("depends_on", [])]
    if hard_ids:
        lines.append("  classDef hard stroke:#c0392b,stroke-width:3px")
    lines.append("```")
    return "\n".join(lines)


def markdown(job_id: str, goal: str, tasks: list[dict], hard_to_change: list[dict], estimate: dict | None,
             difficulty: dict[str, str]) -> str:
    hard_ids = {tid for item in hard_to_change for tid in item.get("task_ids", [])}
    out = [f"# Plan of {job_id}", ""]
    if goal:
        out += [f"Goal: {_cell(goal)}", ""]
    if estimate:
        out += [f"Estimate ${estimate['estimate_usd']} for {estimate['tasks']} tasks ({estimate['basis']}); "
                f"suggested budget ${estimate['suggested_limit_usd']:.0f}.", ""]
    out += ["## Hard to change later", ""]
    if not hard_to_change:
        out += ["Nothing in this plan is costly to reverse: no schema, migration, published contract or other one-way "
                "decision was named or detected. A mistake costs a follow-up task.", ""]
    for item in hard_to_change:
        out.append(f"- **{_cell(item['what'])}** ({item['kind'].replace('_', ' ')}; {', '.join(item.get('task_ids', []))})")
        out.append(f"  - why it is costly later: {_cell(item.get('why'))}")
        if item.get("chosen"):
            out.append(f"  - chosen: {_cell(item['chosen'])}")
        out += [f"  - considered: {_cell(a)}" for a in item.get("alternatives", [])]
        if not item.get("alternatives") and item.get("why") != "detected by the controller":
            out.append("  - considered: no alternative named")
    out += ["", "## Tasks", "", mermaid(tasks, hard_ids), "",
            "| Task | What it delivers | Difficulty | Risk | Depends on | Files |", "|---|---|---|---|---|---|"]
    for t in tasks:
        files = t.get("file_scope", [])
        shown = ", ".join(f"`{f}`" for f in files[:4]) + (f" +{len(files) - 4}" if len(files) > 4 else "")
        mark = " ⚠" if t["task_id"] in hard_ids else ""
        out.append(f"| {t['task_id']}{mark} | {task_title(t)} | {difficulty.get(t['task_id']) or t.get('difficulty') or '?'} | "
                   f"{t.get('risk', '')} | {', '.join(t.get('depends_on', [])) or '-'} | {shown} |")
    out += ["", "⚠ = the task makes a hard-to-change decision above.", ""]
    return "\n".join(out)
