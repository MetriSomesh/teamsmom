"""Self-contained editorial HTML Minutes of Meeting generator (Anti-AI-Slop, no dashes)."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import AppConfig
from .lint import strip_dashes
from .transcriber import TranscriptEntry


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "meeting").lower()).strip("_")
    return cleaned[:48] or "meeting"


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _js_json(val: Any) -> str:
    """Serialize JSON safely for embedding inside an HTML <script> block."""
    return (
        json.dumps(val, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _prose(val: Any) -> str:
    return _esc(strip_dashes(str(val or ""), preserve_dates=True))


def _ts_to_seconds(ts: str) -> int:
    parts = [int(p) for p in re.findall(r"\d+", ts or "")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 1:
        return parts[0]
    return 0


def _build_plain_markdown(mom: dict[str, Any]) -> str:
    meta = mom.get("meta", {})
    lines = [
        strip_dashes(mom.get("title", "Meeting Notes")),
        f"Date: {meta.get('date', '')} {meta.get('time', '')} | Duration: {meta.get('duration', '')}",
        "",
        "Summary",
        strip_dashes(mom.get("summary", "")),
        "",
    ]
    assigned = mom.get("assigned_to_me", [])
    if assigned:
        lines.append("Assigned to me")
        for item in assigned:
            due = item.get("due_date") or "TBD"
            lines.append(f"  [ ] {strip_dashes(item.get('task', ''))} (due {due}, priority {item.get('priority', 'medium')})")
        lines.append("")
    actions = mom.get("action_items", [])
    if actions:
        lines.append("Action items")
        for a in actions:
            owner = strip_dashes(a.get("owner", "TBD"))
            due = a.get("due_date") or "TBD"
            lines.append(f"  {a.get('id', 'A')} {strip_dashes(a.get('task', ''))} | Owner: {owner} | Due: {due}")
        lines.append("")
    decisions = mom.get("decisions", [])
    if decisions:
        lines.append("Key decisions")
        for d in decisions:
            lines.append(f"  * {strip_dashes(d.get('decision', ''))}")
        lines.append("")
    questions = mom.get("open_questions", [])
    if questions:
        lines.append("Open questions")
        for q in questions:
            lines.append(f"  * {strip_dashes(q.get('question', ''))}")
    return "\n".join(lines).strip()


def _build_teams_followup(mom: dict[str, Any]) -> str:
    meta = mom.get("meta", {})
    lines = [
        f"Recap for {strip_dashes(mom.get('title', 'our meeting'))} ({meta.get('date', '')})",
        "",
        strip_dashes(mom.get("summary", "")),
        "",
    ]
    actions = mom.get("action_items", [])
    if actions:
        lines.append("Action items:")
        for a in actions:
            owner = strip_dashes(a.get("owner", "TBD"))
            due = a.get("due_date") or "TBD"
            lines.append(f"{a.get('id', '')}. {strip_dashes(a.get('task', ''))} ({owner}, due {due})")
    decisions = mom.get("decisions", [])
    if decisions:
        lines.append("")
        lines.append("Decisions:")
        for d in decisions:
            lines.append(f"• {strip_dashes(d.get('decision', ''))}")
    return "\n".join(lines).strip()


def _render_assigned_cards(assigned: list[dict[str, Any]]) -> str:
    if not assigned:
        return '<p class="empty-note">No personal tasks were explicitly detected for you in this meeting.</p>'
    items: list[str] = []
    for idx, item in enumerate(assigned):
        prio = str(item.get("priority", "medium")).lower()
        if prio not in {"high", "medium", "low"}:
            prio = "medium"
        ts = _esc(item.get("timestamp", "00:00"))
        ts_sec = _ts_to_seconds(item.get("timestamp", "00:00"))
        due = _esc(item.get("due_date") or "TBD")
        context = _prose(item.get("context", ""))
        quote = _prose(item.get("source_quote", ""))
        check_id = f"mine-{idx}"
        items.append(
            f"""
            <article class="mine-item" data-check-id="{check_id}">
              <label class="mine-check-row" for="{check_id}">
                <input type="checkbox" id="{check_id}" class="task-check" data-storage-key="{check_id}">
                <span class="mine-task">{_prose(item.get("task", ""))}</span>
              </label>
              <div class="mine-meta">
                <span class="tag prio-{prio}">{_esc(prio)} priority</span>
                <span class="meta-text">Due {due}</span>
                <button type="button" class="ts-jump" data-jump-sec="{ts_sec}" data-jump-quote="{quote}">@{ts}</button>
              </div>
              {f'<p class="mine-context">{context}</p>' if context else ''}
            </article>
            """
        )
    return "\n".join(items)


def _render_action_rows(actions: list[dict[str, Any]]) -> str:
    if not actions:
        return '<tr><td colspan="6" class="empty-cell">No action items captured.</td></tr>'
    rows: list[str] = []
    prio_rank = {"high": 1, "medium": 2, "low": 3}
    for idx, a in enumerate(actions):
        aid = _esc(a.get("id") or f"A{idx + 1}")
        task = _prose(a.get("task", ""))
        owner = _prose(a.get("owner") or "TBD")
        due_raw = str(a.get("due_date") or "TBD")
        due = _esc(due_raw)
        due_sort = due_raw if re.match(r"^\d{4}-\d{2}-\d{2}$", due_raw) else "9999-12-31"
        prio = str(a.get("priority", "medium")).lower()
        if prio not in prio_rank:
            prio = "medium"
        status = _esc(strip_dashes(str(a.get("status") or "open").lower()))
        is_mine = bool(a.get("is_mine", False))
        ts = _esc(a.get("timestamp", "00:00"))
        ts_sec = _ts_to_seconds(a.get("timestamp", "00:00"))
        quote = _prose(a.get("source_quote", ""))
        check_id = f"act-{idx}"
        row_cls = "is-mine" if is_mine else ""
        search_blob = _esc(f"{aid} {task} {owner} {due} {prio} {status}".lower())

        rows.append(
            f"""
            <tr class="{row_cls}" data-mine="{'true' if is_mine else 'false'}" data-priority="{prio}" data-status="{status}" data-search="{search_blob}">
              <th scope="row" class="col-id" data-value="{idx}">
                <label class="row-check" for="{check_id}">
                  <input type="checkbox" id="{check_id}" class="task-check" data-storage-key="{check_id}">
                  <span>{aid}</span>
                </label>
              </th>
              <td class="col-task" data-value="{task}">
                <div class="task-text">{task}</div>
                {f'<div class="task-quote">&ldquo;{quote}&rdquo;</div>' if quote else ''}
              </td>
              <td class="col-owner" data-value="{owner}">{owner}{' <span class="mine-dot">You</span>' if is_mine else ''}</td>
              <td class="col-due" data-value="{_esc(due_sort)}">{due}</td>
              <td class="col-prio" data-value="{prio_rank[prio]}"><span class="tag prio-{prio}">{_esc(prio)}</span></td>
              <td class="col-source" data-value="{ts_sec}">
                <span class="status-text">{status}</span>
                <button type="button" class="ts-jump" data-jump-sec="{ts_sec}" data-jump-quote="{quote}">@{ts}</button>
              </td>
            </tr>
            """
        )
    return "\n".join(rows)


def _render_simple_list(items: list[dict[str, Any]], kind: str) -> str:
    if not items:
        return f'<p class="empty-note">No {kind} recorded for this meeting.</p>'
    blocks: list[str] = []
    for item in items:
        ts = _esc(item.get("timestamp", "00:00"))
        ts_sec = _ts_to_seconds(item.get("timestamp", "00:00"))
        if kind == "decisions":
            heading = _prose(item.get("decision", ""))
            detail = _prose(item.get("rationale", ""))
            meta = f"Owner: {_prose(item.get('owner') or 'Team')}"
        elif kind == "open questions":
            heading = _prose(item.get("question", ""))
            detail = ""
            meta = f"Raised by: {_prose(item.get('asked_by') or 'Participant')}"
        elif kind == "risks":
            heading = _prose(item.get("item", ""))
            impact = _prose(item.get("impact", ""))
            mit = _prose(item.get("mitigation", ""))
            detail = f"Impact: {impact}. Mitigation: {mit}." if (impact or mit) else ""
            meta = "Risk watch"
        else:
            heading = _prose(item.get("topic", ""))
            detail = _prose(item.get("summary", ""))
            meta = "Discussion note"
        blocks.append(
            f"""
            <article class="ledger-item">
              <div class="ledger-top">
                <h3 class="ledger-title">{heading}</h3>
                <button type="button" class="ts-jump" data-jump-sec="{ts_sec}">@{ts}</button>
              </div>
              {f'<p class="ledger-detail">{detail}</p>' if detail else ''}
              <p class="ledger-meta">{meta}</p>
            </article>
            """
        )
    return "\n".join(blocks)


def _render_transcript(entries: list[TranscriptEntry]) -> str:
    if not entries:
        return '<p class="empty-note">No transcript lines saved.</p>'
    rows: list[str] = []
    for idx, e in enumerate(entries):
        speaker = _esc(strip_dashes(e.speaker))
        is_you = e.speaker.strip().upper() == "YOU"
        lang = _esc(e.language) if e.language and e.language != "auto" else ""
        sec = int(round(e.start))
        rows.append(
            f"""
            <div class="tr-line {'tr-you' if is_you else ''}" id="tr-{idx}" data-sec="{sec}">
              <span class="tr-ts">{_esc(e.timestamp)}</span>
              <span class="tr-speaker">{speaker}{f' <span class="tr-lang">{lang}</span>' if lang else ''}</span>
              <span class="tr-text">{_esc(e.text)}</span>
            </div>
            """
        )
    return "\n".join(rows)


def render_meeting_html(
    *,
    mom: dict[str, Any],
    entries: list[TranscriptEntry],
    output_dir: Path,
    cfg: AppConfig,
    audio_file: str | None = None,
) -> Path:
    """Render a self-contained editorial HTML page for one meeting and save its JSON sidecar."""
    output_dir.mkdir(parents=True, exist_ok=True)
    meta = mom.get("meta", {})
    date_part = str(meta.get("date") or datetime.now().strftime("%Y-%m-%d"))
    time_part = str(meta.get("time") or datetime.now().strftime("%H:%M")).replace(":", "")
    title = strip_dashes(mom.get("title", "Meeting Notes"))
    slug = f"{date_part}_{time_part}_{_slugify(title)}"
    html_path = output_dir / f"{slug}.html"
    json_path = output_dir / f"{slug}.json"

    assigned = mom.get("assigned_to_me", [])
    actions = mom.get("action_items", [])
    decisions = mom.get("decisions", [])
    questions = mom.get("open_questions", [])
    risks = mom.get("risks_and_blockers", [])
    topics = mom.get("topic_notes", [])
    participants = mom.get("participants", [])
    languages = mom.get("languages_detected", []) or ["English"]

    storage_namespace = f"teamsmom:{slug}"
    export_md_json = _js_json(_build_plain_markdown(mom))
    export_teams_json = _js_json(_build_teams_followup(mom))

    # Save structured sidecar so index.html archive can aggregate meetings cleanly.
    sidecar = {
        "slug": slug,
        "html_file": html_path.name,
        "audio_file": audio_file or "",
        "title": title,
        "summary": strip_dashes(mom.get("summary", "")),
        "date": date_part,
        "time": str(meta.get("time") or ""),
        "duration": str(meta.get("duration") or "00:00"),
        "model_label": strip_dashes(str(meta.get("model_label") or "")),
        "effort": str(meta.get("effort") or cfg.effort),
        "assigned_count": len(assigned),
        "action_count": len(actions),
        "decision_count": len(decisions),
        "languages": [strip_dashes(str(l)) for l in languages],
        "mom": mom,
    }
    json_path.write_text(json.dumps(sidecar, indent=2, ensure_ascii=False), encoding="utf-8")

    audio_bar_html = ""
    if audio_file:
        audio_bar_html = f"""
      <div class="audio-strip" aria-label="Meeting audio replay">
        <span class="meta-label">Audio replay</span>
        <audio id="meeting-audio" controls preload="metadata" src="{_esc(audio_file)}"></audio>
        <span class="progress-note" id="audio-status">Click any timestamp to jump and play</span>
      </div>
        """

    participants_str = ", ".join(strip_dashes(str(p)) for p in participants) if participants else "Captured from audio"
    languages_str = ", ".join(strip_dashes(str(l)) for l in languages)
    model_str = strip_dashes(str(meta.get("model_label") or "Antigravity"))
    effort_str = strip_dashes(str(meta.get("effort") or cfg.effort))

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <script>
    try {{
      var savedScheme = localStorage.getItem("teamsmom-color-scheme");
      if (savedScheme === "light" || savedScheme === "dark") {{
        document.querySelector('meta[name="color-scheme"]').content = savedScheme;
      }}
    }} catch (err) {{}}
  </script>
  <title>{_esc(title)} | Meeting Notes</title>
  <style>
    :root {{
      --paper-light: #f6f4ef;
      --paper-dark: #121210;
      --surface-light: #fdfcf9;
      --surface-dark: #1a1a17;
      --ink-light: #171614;
      --ink-dark: #eceae2;
      --muted-light: #5c5952;
      --muted-dark: #a29f95;
      --rule-light: #d6d2c7;
      --rule-dark: #2f2e2a;
      --accent-light: #b63a1f;
      --accent-dark: #e47458;
      --accent-tint-light: #f8ece8;
      --accent-tint-dark: #2b1a16;
      --ok-light: #2b6b45;
      --ok-dark: #74b98f;
      --warn-light: #8a5a14;
      --warn-dark: #e0b05e;

      --paper: var(--paper-light);
      --surface: var(--surface-light);
      --ink: var(--ink-light);
      --muted: var(--muted-light);
      --rule: var(--rule-light);
      --accent: var(--accent-light);
      --accent-tint: var(--accent-tint-light);
      --ok: var(--ok-light);
      --warn: var(--warn-light);

      --font-serif: "Iowan Old Style", "Palatino Linotype", Palatino, Cambria, Georgia, serif;
      --font-sans: "Segoe UI", system-ui, -apple-system, sans-serif;
      --font-mono: "Cascadia Mono", "Consolas", ui-monospace, monospace;

      color-scheme: light dark;
    }}

    @media (prefers-color-scheme: dark) {{
      :root {{
        --paper: var(--paper-dark);
        --surface: var(--surface-dark);
        --ink: var(--ink-dark);
        --muted: var(--muted-dark);
        --rule: var(--rule-dark);
        --accent: var(--accent-dark);
        --accent-tint: var(--accent-tint-dark);
        --ok: var(--ok-dark);
        --warn: var(--warn-dark);
      }}
    }}

    @supports (color: light-dark(white, black)) {{
      :root {{
        --paper: light-dark(var(--paper-light), var(--paper-dark));
        --surface: light-dark(var(--surface-light), var(--surface-dark));
        --ink: light-dark(var(--ink-light), var(--ink-dark));
        --muted: light-dark(var(--muted-light), var(--muted-dark));
        --rule: light-dark(var(--rule-light), var(--rule-dark));
        --accent: light-dark(var(--accent-light), var(--accent-dark));
        --accent-tint: light-dark(var(--accent-tint-light), var(--accent-tint-dark));
        --ok: light-dark(var(--ok-light), var(--ok-dark));
        --warn: light-dark(var(--warn-light), var(--warn-dark));
      }}
    }}

    :root:has(> head > meta[name="color-scheme"][content="dark"]) {{
      color-scheme: dark;
    }}
    :root:has(> head > meta[name="color-scheme"][content="light"]) {{
      color-scheme: light;
    }}

    * {{
      box-sizing: border-box;
    }}

    html {{
      accent-color: var(--accent);
      background: var(--paper);
      color: var(--ink);
      font-family: var(--font-sans);
      line-height: 1.55;
      scroll-behavior: smooth;
    }}

    body {{
      margin: 0;
      padding: 0;
      background: var(--paper);
      color: var(--ink);
    }}

    .sr-only {{
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
    }}

    .skip-link {{
      position: absolute;
      left: 1rem;
      top: -4rem;
      background: var(--ink);
      color: var(--paper);
      padding: 0.5rem 0.9rem;
      z-index: 40;
      text-decoration: none;
    }}
    .skip-link:focus {{
      top: 1rem;
    }}

    .shell {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 2rem clamp(1rem, 4vw, 3rem) 5rem;
    }}

    .topbar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
      padding-bottom: 1rem;
      border-bottom: 1px solid var(--rule);
      font-size: 0.875rem;
    }}

    .topbar a {{
      color: var(--muted);
      text-decoration: none;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      font-size: 0.75rem;
      font-weight: 600;
    }}
    .topbar a:hover {{
      color: var(--ink);
    }}

    .topbar-actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
    }}

    button,
    .btn {{
      font-family: var(--font-sans);
      font-size: 0.82rem;
      font-weight: 500;
      color: var(--ink);
      background: transparent;
      border: 1px solid var(--rule);
      padding: 0.42rem 0.8rem;
      cursor: pointer;
      transition: border-color 140ms ease, background 140ms ease, color 140ms ease;
    }}

    button:hover,
    .btn:hover {{
      border-color: var(--ink);
    }}

    button:focus-visible,
    a:focus-visible,
    input:focus-visible {{
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }}

    .masthead {{
      padding: 2.5rem 0 2rem;
      border-bottom: 2px solid var(--ink);
    }}

    .kicker {{
      font-family: var(--font-mono);
      font-size: 0.75rem;
      letter-spacing: 0.09em;
      text-transform: uppercase;
      color: var(--accent);
      margin: 0 0 0.75rem;
    }}

    h1 {{
      font-family: var(--font-serif);
      font-size: clamp(2rem, 4.4vw, 3.2rem);
      font-weight: 600;
      line-height: 1.12;
      letter-spacing: -0.02em;
      margin: 0 0 1rem;
      max-width: 24ch;
    }}

    .lead {{
      font-size: 1.08rem;
      color: var(--ink);
      max-width: 72ch;
      margin: 0 0 1.5rem;
    }}

    .meta-strip {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 1rem 1.5rem;
      padding-top: 1.25rem;
      border-top: 1px solid var(--rule);
      font-size: 0.85rem;
    }}

    .meta-label {{
      display: block;
      font-family: var(--font-mono);
      font-size: 0.68rem;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 0.2rem;
    }}

    .stats-row {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      border-bottom: 1px solid var(--rule);
    }}

    .stat {{
      padding: 1.25rem 1rem 1.25rem 0;
    }}

    .stat-num {{
      font-family: var(--font-serif);
      font-size: 2rem;
      line-height: 1;
      font-weight: 600;
      color: var(--ink);
      display: block;
    }}

    .stat-accent .stat-num {{
      color: var(--accent);
    }}

    .stat-label {{
      font-size: 0.78rem;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.06em;
      font-family: var(--font-mono);
    }}

    .audio-strip {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem 1.25rem;
      padding: 0.9rem 0;
      border-bottom: 1px solid var(--rule);
    }}
    .audio-strip audio {{
      flex: 1 1 280px;
      height: 36px;
      max-width: 560px;
    }}

    section {{
      padding: 2.5rem 0;
      border-bottom: 1px solid var(--rule);
    }}

    .section-head {{
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: 1rem;
      margin-bottom: 1.25rem;
    }}

    h2 {{
      font-family: var(--font-serif);
      font-size: 1.6rem;
      font-weight: 600;
      margin: 0;
      letter-spacing: -0.01em;
    }}

    .progress-note {{
      font-family: var(--font-mono);
      font-size: 0.78rem;
      color: var(--muted);
    }}

    .mine-grid {{
      display: grid;
      gap: 0.75rem;
    }}

    .mine-item {{
      background: var(--accent-tint);
      border-left: 3px solid var(--accent);
      padding: 1rem 1.2rem;
    }}

    .mine-item.is-done {{
      opacity: 0.6;
      border-left-color: var(--ok);
      background: var(--surface);
    }}

    .mine-check-row {{
      display: flex;
      align-items: flex-start;
      gap: 0.75rem;
      cursor: pointer;
    }}

    .task-check {{
      width: 1.05rem;
      height: 1.05rem;
      margin-top: 0.22rem;
      flex-shrink: 0;
      cursor: pointer;
    }}

    .mine-task {{
      font-size: 1.02rem;
      font-weight: 600;
    }}

    .is-done .mine-task,
    tr.is-checked .task-text {{
      text-decoration: line-through;
    }}

    .mine-meta {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
      margin: 0.55rem 0 0 1.8rem;
      font-size: 0.82rem;
    }}

    .mine-context {{
      margin: 0.45rem 0 0 1.8rem;
      font-size: 0.9rem;
      color: var(--muted);
    }}

    .tag {{
      font-family: var(--font-mono);
      font-size: 0.7rem;
      letter-spacing: 0.05em;
      text-transform: uppercase;
      padding: 0.16rem 0.45rem;
      border: 1px solid var(--rule);
    }}

    .prio-high {{
      color: var(--accent);
      border-color: var(--accent);
    }}
    .prio-medium {{
      color: var(--warn);
      border-color: var(--warn);
    }}
    .prio-low {{
      color: var(--ok);
      border-color: var(--ok);
    }}

    .ts-jump {{
      font-family: var(--font-mono);
      font-size: 0.74rem;
      color: var(--muted);
      border: 0;
      border-bottom: 1px dotted var(--muted);
      padding: 0.08rem 0;
      background: transparent;
    }}
    .ts-jump:hover {{
      color: var(--accent);
      border-bottom-color: var(--accent);
    }}

    .controls-bar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      margin-bottom: 1rem;
    }}

    .filter-group {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
    }}

    .filter-btn[aria-pressed="true"] {{
      background: var(--ink);
      color: var(--paper);
      border-color: var(--ink);
    }}

    .search-input {{
      font-family: var(--font-sans);
      font-size: 0.88rem;
      color: var(--ink);
      background: var(--surface);
      border: 1px solid var(--rule);
      padding: 0.45rem 0.75rem;
      min-width: 220px;
    }}

    .table-wrapper {{
      overflow: auto;
      max-inline-size: 100%;
      max-block-size: min(640px, 82vh);
      border-top: 1px solid var(--ink);
      border-bottom: 1px solid var(--rule);
      background: var(--surface);
      container-type: inline-size;
    }}

    table {{
      width: 100%;
      border-collapse: separate;
      border-spacing: 0;
      font-size: 0.9rem;
    }}

    thead {{
      position: sticky;
      inset-block-start: 0;
      z-index: 2;
      background: var(--paper);
    }}

    thead th {{
      border-bottom: 1px solid var(--ink);
      text-align: left;
      font-family: var(--font-mono);
      font-size: 0.72rem;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted);
      padding: 0.7rem 0.75rem;
      white-space: nowrap;
    }}

    thead th:has(> button) {{
      padding: 0;
    }}

    thead th > button {{
      width: 100%;
      min-height: 36px;
      display: flex;
      align-items: center;
      gap: 0.35rem;
      border: 0;
      padding: 0.7rem 0.75rem;
      font-family: var(--font-mono);
      font-size: 0.72rem;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted);
      text-align: left;
    }}

    thead th > button:hover {{
      color: var(--ink);
    }}

    .sort-indicator {{
      display: inline-block;
      font-size: 0.65rem;
      opacity: 0.35;
    }}

    th[aria-sort="ascending"] .sort-indicator::after {{
      content: "▲";
    }}
    th[aria-sort="descending"] .sort-indicator::after {{
      content: "▼";
    }}
    th:not([aria-sort]) .sort-indicator::after {{
      content: "↕";
    }}
    th[aria-sort] .sort-indicator {{
      opacity: 1;
      color: var(--accent);
    }}

    tbody th,
    tbody td {{
      padding: 0.85rem 0.75rem;
      border-bottom: 1px solid var(--rule);
      vertical-align: top;
    }}

    tbody th {{
      position: sticky;
      inset-inline-start: 0;
      z-index: 1;
      background: var(--surface);
      font-family: var(--font-mono);
      font-size: 0.8rem;
      font-weight: 600;
      white-space: nowrap;
    }}

    tr.is-mine th {{
      border-left: 3px solid var(--accent);
    }}

    tr.is-hidden {{
      display: none;
    }}

    .row-check {{
      display: flex;
      align-items: center;
      gap: 0.45rem;
      cursor: pointer;
    }}

    .task-text {{
      font-weight: 500;
    }}

    .task-quote {{
      margin-top: 0.3rem;
      font-size: 0.8rem;
      color: var(--muted);
      font-style: italic;
    }}

    .mine-dot {{
      font-family: var(--font-mono);
      font-size: 0.65rem;
      text-transform: uppercase;
      color: var(--accent);
      margin-left: 0.25rem;
      font-weight: 600;
    }}

    .status-text {{
      display: block;
      font-family: var(--font-mono);
      font-size: 0.72rem;
      color: var(--muted);
      text-transform: uppercase;
    }}

    .empty-cell,
    .empty-note {{
      color: var(--muted);
      font-style: italic;
      padding: 0.5rem 0;
    }}

    @container (width < 600px) {{
      table, thead, tbody, tr, th, td {{
        display: block;
      }}
      thead {{
        display: none;
      }}
      tbody tr {{
        border-bottom: 2px solid var(--rule);
        padding: 0.5rem 0;
      }}
      tbody th {{
        position: sticky;
        inset-block-start: 0;
        background: var(--paper);
      }}
      table {{
        --label-2: "Task";
        --label-3: "Owner";
        --label-4: "Due";
        --label-5: "Priority";
        --label-6: "Source";
      }}
      tbody td:nth-child(2)::before {{ content: var(--label-2) ": "; font-family: var(--font-mono); font-size: 0.7rem; color: var(--muted); }}
      tbody td:nth-child(3)::before {{ content: var(--label-3) ": "; font-family: var(--font-mono); font-size: 0.7rem; color: var(--muted); }}
      tbody td:nth-child(4)::before {{ content: var(--label-4) ": "; font-family: var(--font-mono); font-size: 0.7rem; color: var(--muted); }}
      tbody td:nth-child(5)::before {{ content: var(--label-5) ": "; font-family: var(--font-mono); font-size: 0.7rem; color: var(--muted); }}
      tbody td:nth-child(6)::before {{ content: var(--label-6) ": "; font-family: var(--font-mono); font-size: 0.7rem; color: var(--muted); }}
    }}

    .two-col {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
      gap: 2.5rem;
    }}

    .ledger-item {{
      padding: 0.9rem 0;
      border-bottom: 1px solid var(--rule);
    }}
    .ledger-item:last-child {{
      border-bottom: 0;
    }}

    .ledger-top {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 1rem;
    }}

    .ledger-title {{
      font-family: var(--font-sans);
      font-size: 0.98rem;
      font-weight: 600;
      margin: 0;
    }}

    .ledger-detail {{
      margin: 0.35rem 0 0;
      font-size: 0.9rem;
      color: var(--ink);
    }}

    .ledger-meta {{
      margin: 0.3rem 0 0;
      font-family: var(--font-mono);
      font-size: 0.72rem;
      color: var(--muted);
    }}

    .transcript-box {{
      max-height: 460px;
      overflow: auto;
      border: 1px solid var(--rule);
      background: var(--surface);
      padding: 0.75rem 1rem;
    }}

    .tr-line {{
      display: grid;
      grid-template-columns: 64px 92px 1fr;
      gap: 0.75rem;
      padding: 0.45rem 0.4rem;
      border-bottom: 1px solid var(--rule);
      font-size: 0.88rem;
      transition: background 220ms ease;
    }}
    .tr-line:last-child {{
      border-bottom: 0;
    }}
    .tr-line.tr-highlight {{
      background: var(--accent-tint);
      outline: 1px solid var(--accent);
    }}
    .tr-ts {{
      font-family: var(--font-mono);
      font-size: 0.76rem;
      color: var(--muted);
    }}
    .tr-speaker {{
      font-family: var(--font-mono);
      font-size: 0.74rem;
      font-weight: 600;
      text-transform: uppercase;
      color: var(--muted);
    }}
    .tr-you .tr-speaker {{
      color: var(--ok);
    }}
    .tr-lang {{
      font-weight: 400;
      opacity: 0.75;
    }}

    dialog {{
      max-width: 560px;
      width: calc(100% - 2rem);
      background: var(--surface);
      color: var(--ink);
      border: 1px solid var(--ink);
      padding: 1.5rem;
    }}
    dialog:modal {{
      overscroll-behavior: contain;
    }}
    dialog::backdrop {{
      background: rgba(0, 0, 0, 0.48);
      overflow: hidden;
      overscroll-behavior: contain;
    }}
    dialog h1 {{
      font-size: 1.4rem;
      margin: 0 0 0.75rem;
    }}
    .dialog-actions {{
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: 0.5rem;
      margin-top: 1.25rem;
    }}
    .theme-options {{
      display: flex;
      gap: 0.5rem;
      margin: 0.75rem 0 0.25rem;
    }}
    .theme-options button[aria-pressed="true"] {{
      background: var(--ink);
      color: var(--paper);
      border-color: var(--ink);
    }}
    .export-preview {{
      width: 100%;
      min-height: 210px;
      font-family: var(--font-mono);
      font-size: 0.8rem;
      padding: 0.75rem;
      border: 1px solid var(--rule);
      background: var(--paper);
      color: var(--ink);
      resize: vertical;
    }}

    footer {{
      padding-top: 2rem;
      font-family: var(--font-mono);
      font-size: 0.74rem;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 0.75rem;
    }}

    @media (max-width: 640px) {{
      .tr-line {{
        grid-template-columns: 54px 1fr;
      }}
      .tr-text {{
        grid-column: 1 / -1;
      }}
    }}

    @media print {{
      .topbar, .controls-bar, dialog, .ts-jump {{
        display: none !important;
      }}
      .shell {{
        padding: 0;
        max-width: none;
      }}
    }}
  </style>
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to meeting notes</a>
  <div class="shell">
    <nav class="topbar" aria-label="Document controls">
      <a href="index.html">Archive Index</a>
      <div class="topbar-actions">
        <button type="button" command="show-modal" commandfor="export-dialog" id="open-export">Copy or export</button>
        <button type="button" command="show-modal" commandfor="settings-dialog" id="open-settings">Appearance</button>
        <button type="button" id="print-btn">Print</button>
      </div>
    </nav>

    <main id="main-content">
      <header class="masthead">
        <p class="kicker">Minutes of Meeting · {_esc(date_part)} · {_esc(meta.get("time", ""))}</p>
        <h1>{_esc(title)}</h1>
        <p class="lead">{_prose(mom.get("summary", "No summary available."))}</p>
        <div class="meta-strip">
          <div><span class="meta-label">Duration</span>{_esc(meta.get("duration", "00:00"))}</div>
          <div><span class="meta-label">Participants</span>{_esc(participants_str)}</div>
          <div><span class="meta-label">Languages</span>{_esc(languages_str)}</div>
          <div><span class="meta-label">Generated by</span>{_esc(model_str)} ({_esc(effort_str)} effort)</div>
        </div>
      </header>

      <div class="stats-row" aria-label="Meeting summary counts">
        <div class="stat stat-accent">
          <span class="stat-num">{len(assigned)}</span>
          <span class="stat-label">Assigned to you</span>
        </div>
        <div class="stat">
          <span class="stat-num">{len(actions)}</span>
          <span class="stat-label">Action items</span>
        </div>
        <div class="stat">
          <span class="stat-num">{len(decisions)}</span>
          <span class="stat-label">Decisions</span>
        </div>
        <div class="stat">
          <span class="stat-num">{len(questions)}</span>
          <span class="stat-label">Open questions</span>
        </div>
      </div>
      {audio_bar_html}

      <section aria-labelledby="assigned-heading">
        <div class="section-head">
          <h2 id="assigned-heading">Assigned to you</h2>
          <span class="progress-note" id="mine-progress">0 of {len(assigned)} completed</span>
        </div>
        <div class="mine-grid">
          {_render_assigned_cards(assigned)}
        </div>
      </section>

      <section aria-labelledby="actions-heading">
        <div class="section-head">
          <h2 id="actions-heading">Action items</h2>
          <span class="progress-note" id="action-count">{len(actions)} shown</span>
        </div>
        <div class="controls-bar">
          <div class="filter-group" role="group" aria-label="Filter action items">
            <button type="button" class="filter-btn" data-filter="all" aria-pressed="true">All</button>
            <button type="button" class="filter-btn" data-filter="mine" aria-pressed="false">Mine only</button>
            <button type="button" class="filter-btn" data-filter="high" aria-pressed="false">High priority</button>
            <button type="button" class="filter-btn" data-filter="open" aria-pressed="false">Unchecked</button>
          </div>
          <label class="sr-only" for="action-search">Search action items</label>
          <input type="search" id="action-search" class="search-input" placeholder="Search owner or task...">
        </div>
        <div tabindex="0" role="region" aria-labelledby="actions-caption" class="table-wrapper">
          <table id="actions-table">
            <caption id="actions-caption" class="sr-only">Action items captured from the meeting</caption>
            <thead>
              <tr>
                <th scope="col" data-type="number">
                  <button type="button" commandfor="actions-table" command="--sort" aria-description="Sortable">ID <span class="sort-indicator" aria-hidden="true"></span></button>
                </th>
                <th scope="col" data-type="text">
                  <button type="button" commandfor="actions-table" command="--sort" aria-description="Sortable">Task <span class="sort-indicator" aria-hidden="true"></span></button>
                </th>
                <th scope="col" data-type="text">
                  <button type="button" commandfor="actions-table" command="--sort" aria-description="Sortable">Owner <span class="sort-indicator" aria-hidden="true"></span></button>
                </th>
                <th scope="col" data-type="text">
                  <button type="button" commandfor="actions-table" command="--sort" aria-description="Sortable">Due <span class="sort-indicator" aria-hidden="true"></span></button>
                </th>
                <th scope="col" data-type="number">
                  <button type="button" commandfor="actions-table" command="--sort" aria-description="Sortable">Priority <span class="sort-indicator" aria-hidden="true"></span></button>
                </th>
                <th scope="col" data-type="number">
                  <button type="button" commandfor="actions-table" command="--sort" aria-description="Sortable">Source <span class="sort-indicator" aria-hidden="true"></span></button>
                </th>
              </tr>
            </thead>
            <tbody>
              {_render_action_rows(actions)}
            </tbody>
          </table>
        </div>
        <div role="status" aria-live="polite" class="sr-only" id="table-status"></div>
      </section>

      <section>
        <div class="two-col">
          <div>
            <h2>Key decisions</h2>
            {_render_simple_list(decisions, "decisions")}
          </div>
          <div>
            <h2>Open questions</h2>
            {_render_simple_list(questions, "open questions")}
          </div>
        </div>
      </section>

      <section>
        <div class="two-col">
          <div>
            <h2>Topic notes</h2>
            {_render_simple_list(topics, "topic notes")}
          </div>
          <div>
            <h2>Risks and blockers</h2>
            {_render_simple_list(risks, "risks")}
          </div>
        </div>
      </section>

      <section id="transcript-section" aria-labelledby="transcript-heading">
        <div class="section-head">
          <h2 id="transcript-heading">Source transcript</h2>
          <label class="sr-only" for="tr-search">Search transcript</label>
          <input type="search" id="tr-search" class="search-input" placeholder="Search transcript...">
        </div>
        <div class="transcript-box" id="transcript-box">
          {_render_transcript(entries)}
        </div>
      </section>
    </main>

    <footer>
      <span>TeamsMoM local archive · {len(entries)} transcript segments</span>
      <span>Progress saved locally in this browser</span>
    </footer>
  </div>

  <dialog id="export-dialog" aria-labelledby="export-title" closedby="any">
    <h1 id="export-title">Copy meeting recap</h1>
    <div class="filter-group" role="group" aria-label="Choose format">
      <button type="button" id="fmt-teams" aria-pressed="true">Teams follow up</button>
      <button type="button" id="fmt-md" aria-pressed="false">Plain summary</button>
    </div>
    <p></p>
    <textarea id="export-textarea" class="export-preview" readonly aria-label="Recap text"></textarea>
    <p id="copy-feedback" class="progress-note" aria-live="polite"></p>
    <div class="dialog-actions">
      <button type="button" id="copy-export-btn">Copy text</button>
      <form method="dialog">
        <button type="submit" value="close" autofocus>Close</button>
      </form>
    </div>
  </dialog>

  <dialog id="settings-dialog" aria-labelledby="settings-title" closedby="any">
    <h1 id="settings-title">Appearance</h1>
    <p>Choose your color scheme for TeamsMoM pages.</p>
    <div class="theme-options" role="group" aria-label="Color scheme">
      <button type="button" data-theme="system" aria-pressed="true">System</button>
      <button type="button" data-theme="light" aria-pressed="false">Light</button>
      <button type="button" data-theme="dark" aria-pressed="false">Dark</button>
    </div>
    <div class="dialog-actions">
      <form method="dialog">
        <button type="submit" value="close" autofocus>Done</button>
      </form>
    </div>
  </dialog>

  <script>
    (function () {{
      var STORAGE_PREFIX = {_js_json(storage_namespace)};
      var EXPORT_TEAMS = {export_teams_json};
      var EXPORT_MD = {export_md_json};

      // Persistent checkboxes for assigned tasks and action table rows.
      function readState() {{
        try {{
          return JSON.parse(localStorage.getItem(STORAGE_PREFIX) || "{{}}");
        }} catch (err) {{
          return {{}};
        }}
      }}
      function writeState(state) {{
        try {{
          localStorage.setItem(STORAGE_PREFIX, JSON.stringify(state));
        }} catch (err) {{}}
      }}

      var state = readState();
      var checks = document.querySelectorAll(".task-check");

      function updateProgress() {{
        var mineChecks = document.querySelectorAll(".mine-item .task-check");
        var done = 0;
        mineChecks.forEach(function (box) {{
          var card = box.closest(".mine-item");
          if (box.checked) {{
            done += 1;
            if (card) card.classList.add("is-done");
          }} else if (card) {{
            card.classList.remove("is-done");
          }}
        }});
        var prog = document.getElementById("mine-progress");
        if (prog) prog.textContent = done + " of " + mineChecks.length + " completed";

        document.querySelectorAll("#actions-table tbody tr[data-search]").forEach(function (tr) {{
          var box = tr.querySelector(".task-check");
          if (box && box.checked) tr.classList.add("is-checked");
          else tr.classList.remove("is-checked");
        }});
      }}

      checks.forEach(function (box) {{
        var key = box.getAttribute("data-storage-key");
        if (key && state[key]) box.checked = true;
        box.addEventListener("change", function () {{
          if (key) state[key] = box.checked;
          writeState(state);
          updateProgress();
          applyFilters();
        }});
      }});
      updateProgress();

      // Action items search and filter.
      var activeFilter = "all";
      var searchInput = document.getElementById("action-search");
      var actionCount = document.getElementById("action-count");

      function applyFilters() {{
        var q = (searchInput ? searchInput.value : "").trim().toLowerCase();
        var shown = 0;
        document.querySelectorAll("#actions-table tbody tr[data-search]").forEach(function (tr) {{
          var match = true;
          if (activeFilter === "mine") match = tr.getAttribute("data-mine") === "true";
          else if (activeFilter === "high") match = tr.getAttribute("data-priority") === "high";
          else if (activeFilter === "open") {{
            var box = tr.querySelector(".task-check");
            match = !(box && box.checked);
          }}
          if (match && q) {{
            match = (tr.getAttribute("data-search") || "").indexOf(q) !== -1;
          }}
          tr.classList.toggle("is-hidden", !match);
          if (match) shown += 1;
        }});
        if (actionCount) actionCount.textContent = shown + " shown";
      }}

      document.querySelectorAll(".filter-btn").forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          activeFilter = btn.getAttribute("data-filter") || "all";
          document.querySelectorAll(".filter-btn").forEach(function (b) {{
            b.setAttribute("aria-pressed", b === btn ? "true" : "false");
          }});
          applyFilters();
        }});
      }});
      if (searchInput) searchInput.addEventListener("input", applyFilters);

      // Sortable table with Invoker Commands + fallback.
      var table = document.getElementById("actions-table");
      var tbody = table ? table.tBodies[0] : null;
      var tableStatus = document.getElementById("table-status");
      var collator = new Intl.Collator(undefined, {{ numeric: true, sensitivity: "base" }});

      function sortBy(button) {{
        if (!table || !tbody) return;
        var th = button.closest("th");
        if (!th) return;
        var dir = th.getAttribute("aria-sort") === "ascending" ? "descending" : "ascending";
        Array.prototype.forEach.call(table.tHead.rows[0].cells, function (cell) {{
          cell.removeAttribute("aria-sort");
        }});
        th.setAttribute("aria-sort", dir);

        var idx = th.cellIndex;
        var type = th.getAttribute("data-type") || "text";
        var factor = dir === "ascending" ? 1 : -1;
        var rows = Array.prototype.slice.call(tbody.rows).filter(function (r) {{
          return r.hasAttribute("data-search");
        }});

        rows.sort(function (a, b) {{
          var va = a.cells[idx].getAttribute("data-value") || a.cells[idx].textContent.trim();
          var vb = b.cells[idx].getAttribute("data-value") || b.cells[idx].textContent.trim();
          if (type === "number") return factor * (Number(va) - Number(vb));
          return factor * collator.compare(va, vb);
        }});

        rows.forEach(function (row) {{
          if (typeof tbody.moveBefore === "function") {{
            tbody.moveBefore(row, null);
          }} else {{
            tbody.appendChild(row);
          }}
        }});

        if (tableStatus) {{
          tableStatus.textContent = "Sorted by " + button.textContent.trim() + ", " + dir + ", " + rows.length + " rows";
        }}
      }}

      if (table) {{
        table.addEventListener("command", function (event) {{
          if (event.command === "--sort") sortBy(event.source);
        }});
        if (!("commandForElement" in HTMLButtonElement.prototype)) {{
          table.tHead.querySelectorAll('button[command="--sort"]').forEach(function (button) {{
            button.addEventListener("click", function () {{ sortBy(button); }});
          }});
        }}
      }}

      // Click to jump to nearest transcript line and replay audio moment if available.
      var audioEl = document.getElementById("meeting-audio");
      var audioStatus = document.getElementById("audio-status");
      document.querySelectorAll(".ts-jump").forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          var targetSec = Number(btn.getAttribute("data-jump-sec") || "0");
          var lines = Array.prototype.slice.call(document.querySelectorAll(".tr-line"));
          if (lines.length) {{
            var best = lines[0];
            var bestDiff = Infinity;
            lines.forEach(function (line) {{
              line.classList.remove("tr-highlight");
              var diff = Math.abs(Number(line.getAttribute("data-sec") || "0") - targetSec);
              if (diff < bestDiff) {{
                bestDiff = diff;
                best = line;
              }}
            }});
            best.classList.add("tr-highlight");
            best.scrollIntoView({{ behavior: "smooth", block: "center" }});
          }}
          if (audioEl) {{
            var seekTo = Math.max(0, targetSec - 1);
            try {{
              audioEl.currentTime = seekTo;
              var p = audioEl.play();
              if (p && typeof p.catch === "function") p.catch(function () {{}});
              if (audioStatus) audioStatus.textContent = "Playing from " + btn.textContent.replace("@", "");
            }} catch (err) {{}}
          }}
        }});
      }});

      // Transcript search.
      var trSearch = document.getElementById("tr-search");
      if (trSearch) {{
        trSearch.addEventListener("input", function () {{
          var q = trSearch.value.trim().toLowerCase();
          document.querySelectorAll(".tr-line").forEach(function (line) {{
            line.style.display = !q || line.textContent.toLowerCase().indexOf(q) !== -1 ? "" : "none";
          }});
        }});
      }}

      // Dialog fallback for invoker commands + closedby.
      if (!("commandForElement" in HTMLButtonElement.prototype)) {{
        document.querySelectorAll('button[command="show-modal"]').forEach(function (btn) {{
          btn.addEventListener("click", function () {{
            var dlg = document.getElementById(btn.getAttribute("commandfor"));
            if (dlg && typeof dlg.showModal === "function") dlg.showModal();
          }});
        }});
      }}
      if (!("closedBy" in HTMLDialogElement.prototype)) {{
        var outside = function (e, dlg) {{
          var r = dlg.getBoundingClientRect();
          return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        }};
        document.querySelectorAll('dialog[closedby="any"]').forEach(function (dlg) {{
          var pressedOutside = false;
          dlg.addEventListener("pointerdown", function (e) {{ pressedOutside = outside(e, dlg); }});
          dlg.addEventListener("pointerup", function (e) {{
            if (pressedOutside && outside(e, dlg)) dlg.close();
          }});
        }});
      }}

      // Export dialog controls.
      var exportArea = document.getElementById("export-textarea");
      var fmtTeams = document.getElementById("fmt-teams");
      var fmtMd = document.getElementById("fmt-md");
      var copyFeedback = document.getElementById("copy-feedback");

      function setExportFormat(kind) {{
        if (!exportArea) return;
        exportArea.value = kind === "md" ? EXPORT_MD : EXPORT_TEAMS;
        if (fmtTeams) fmtTeams.setAttribute("aria-pressed", kind === "teams" ? "true" : "false");
        if (fmtMd) fmtMd.setAttribute("aria-pressed", kind === "md" ? "true" : "false");
        if (copyFeedback) copyFeedback.textContent = "";
      }}
      setExportFormat("teams");
      if (fmtTeams) fmtTeams.addEventListener("click", function () {{ setExportFormat("teams"); }});
      if (fmtMd) fmtMd.addEventListener("click", function () {{ setExportFormat("md"); }});

      var copyBtn = document.getElementById("copy-export-btn");
      if (copyBtn && exportArea) {{
        copyBtn.addEventListener("click", function () {{
          navigator.clipboard.writeText(exportArea.value).then(function () {{
            if (copyFeedback) copyFeedback.textContent = "Copied to clipboard.";
          }}).catch(function () {{
            exportArea.select();
            if (copyFeedback) copyFeedback.textContent = "Selected text. Press Ctrl+C to copy.";
          }});
        }});
      }}

      // Print button.
      var printBtn = document.getElementById("print-btn");
      if (printBtn) printBtn.addEventListener("click", function () {{ window.print(); }});

      // Theme override control synced with <meta name="color-scheme">.
      var metaScheme = document.querySelector('meta[name="color-scheme"]');
      var themeBtns = document.querySelectorAll("[data-theme]");
      function applyTheme(choice) {{
        if (choice === "light" || choice === "dark") {{
          if (metaScheme) metaScheme.content = choice;
          try {{ localStorage.setItem("teamsmom-color-scheme", choice); }} catch (err) {{}}
        }} else {{
          choice = "system";
          if (metaScheme) metaScheme.content = "light dark";
          try {{ localStorage.removeItem("teamsmom-color-scheme"); }} catch (err) {{}}
        }}
        themeBtns.forEach(function (b) {{
          b.setAttribute("aria-pressed", b.getAttribute("data-theme") === choice ? "true" : "false");
        }});
      }}
      var initialChoice = "system";
      try {{ initialChoice = localStorage.getItem("teamsmom-color-scheme") || "system"; }} catch (err) {{}}
      applyTheme(initialChoice);
      themeBtns.forEach(function (b) {{
        b.addEventListener("click", function () {{ applyTheme(b.getAttribute("data-theme") || "system"); }});
      }});
      window.addEventListener("storage", function (e) {{
        if (e.key === "teamsmom-color-scheme") applyTheme(e.newValue || "system");
      }});
    }})();
  </script>
</body>
</html>
"""
    html_path.write_text(doc, encoding="utf-8")
    return html_path


def list_meetings(output_dir: Path) -> list[dict[str, Any]]:
    """Return meeting metadata records from sidecar JSON files, newest first."""
    if not output_dir.exists():
        return []
    records: list[dict[str, Any]] = []
    for sidecar in sorted(output_dir.glob("*.json"), reverse=True):
        try:
            obj = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if "html_file" in obj and (output_dir / obj["html_file"]).exists():
            records.append(obj)
    return records


def delete_meeting(output_dir: Path, slug: str) -> bool:
    """Delete a meeting's HTML, JSON sidecar, and optional replay MP3, then rebuild index.html."""
    json_path = output_dir / f"{slug}.json"
    if not json_path.exists():
        return False
    try:
        obj = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        obj = {}
    targets = [json_path]
    if obj.get("html_file"):
        targets.append(output_dir / str(obj["html_file"]))
    if obj.get("audio_file"):
        targets.append(output_dir / str(obj["audio_file"]))
    removed = False
    for path in targets:
        try:
            if path.exists() and path.is_file():
                path.unlink()
                removed = True
        except OSError:
            pass
    update_archive_index(output_dir)
    return removed


def update_archive_index(output_dir: Path) -> Path:
    """Rebuild index.html with a cross-meeting Open Tasks board and searchable archive."""
    output_dir.mkdir(parents=True, exist_ok=True)
    index_path = output_dir / "index.html"
    records = list_meetings(output_dir)

    open_tasks_html: list[str] = []
    total_assigned = 0
    for rec in records:
        slug = str(rec.get("slug") or "")
        html_file = str(rec.get("html_file") or "")
        m_title = strip_dashes(str(rec.get("title") or "Untitled meeting"))
        m_date = str(rec.get("date") or "")
        assigned = (rec.get("mom") or {}).get("assigned_to_me") or []
        for idx, item in enumerate(assigned):
            total_assigned += 1
            prio = str(item.get("priority", "medium")).lower()
            if prio not in {"high", "medium", "low"}:
                prio = "medium"
            due = str(item.get("due_date") or "TBD")
            task_txt = strip_dashes(str(item.get("task") or ""))
            ns = f"teamsmom:{slug}"
            key = f"mine-{idx}"
            cid = f"open-{slug}-{idx}"
            open_tasks_html.append(
                f"""
                <article class="task-row" data-ns="{_esc(ns)}" data-key="{_esc(key)}" data-search="{_esc((task_txt + ' ' + m_title + ' ' + due).lower())}">
                  <label class="task-label" for="{_esc(cid)}">
                    <input type="checkbox" class="agg-check" id="{_esc(cid)}">
                    <span class="task-copy">{_esc(task_txt)}</span>
                  </label>
                  <div class="task-meta">
                    <span class="tag prio-{prio}">{_esc(prio)}</span>
                    <span>Due {_esc(due)}</span>
                    <a href="{_esc(html_file)}">{_esc(m_title)} ({_esc(m_date)})</a>
                  </div>
                </article>
                """
            )

    tasks_block = (
        "\n".join(open_tasks_html)
        if open_tasks_html
        else '<p class="empty">No personal tasks recorded yet across your meetings.</p>'
    )

    cards: list[str] = []
    for rec in records:
        langs = ", ".join(rec.get("languages") or [])
        audio_badge = '<span>Audio replay</span>' if rec.get("audio_file") and (output_dir / rec["audio_file"]).exists() else ""
        cards.append(
            f"""
            <article class="entry" data-search="{_esc((rec.get('title', '') + ' ' + rec.get('summary', '') + ' ' + rec.get('date', '')).lower())}">
              <div class="entry-date">{_esc(rec.get("date", ""))} · {_esc(rec.get("time", ""))} · {_esc(rec.get("duration", ""))}</div>
              <h2><a href="{_esc(rec.get("html_file", ""))}">{_prose(rec.get("title", "Untitled meeting"))}</a></h2>
              <p>{_prose(rec.get("summary", ""))}</p>
              <div class="entry-meta">
                <span><strong>{int(rec.get("assigned_count", 0))}</strong> assigned to you</span>
                <span><strong>{int(rec.get("action_count", 0))}</strong> actions</span>
                <span><strong>{int(rec.get("decision_count", 0))}</strong> decisions</span>
                {f'<span>{_esc(langs)}</span>' if langs else ''}
                {audio_badge}
              </div>
            </article>
            """
        )

    listing = "\n".join(cards) if cards else '<p class="empty">No meetings saved yet. Run TeamsMoM to record your first session.</p>'

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <script>
    try {{
      var s = localStorage.getItem("teamsmom-color-scheme");
      if (s === "light" || s === "dark") document.querySelector('meta[name="color-scheme"]').content = s;
    }} catch (err) {{}}
  </script>
  <title>TeamsMoM Archive</title>
  <style>
    :root {{
      --paper: #f6f4ef;
      --surface: #fdfcf9;
      --ink: #171614;
      --muted: #5c5952;
      --rule: #d6d2c7;
      --accent: #b63a1f;
      --accent-tint: #f8ece8;
      --ok: #2b6b45;
      --warn: #8a5a14;
      --font-serif: "Iowan Old Style", "Palatino Linotype", Cambria, Georgia, serif;
      --font-sans: "Segoe UI", system-ui, sans-serif;
      --font-mono: "Cascadia Mono", Consolas, monospace;
      color-scheme: light dark;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --paper: #121210;
        --surface: #1a1a17;
        --ink: #eceae2;
        --muted: #a29f95;
        --rule: #2f2e2a;
        --accent: #e47458;
        --accent-tint: #2b1a16;
        --ok: #74b98f;
        --warn: #e0b05e;
      }}
    }}
    @supports (color: light-dark(white, black)) {{
      :root {{
        --paper: light-dark(#f6f4ef, #121210);
        --surface: light-dark(#fdfcf9, #1a1a17);
        --ink: light-dark(#171614, #eceae2);
        --muted: light-dark(#5c5952, #a29f95);
        --rule: light-dark(#d6d2c7, #2f2e2a);
        --accent: light-dark(#b63a1f, #e47458);
        --accent-tint: light-dark(#f8ece8, #2b1a16);
        --ok: light-dark(#2b6b45, #74b98f);
        --warn: light-dark(#8a5a14, #e0b05e);
      }}
    }}
    :root:has(> head > meta[name="color-scheme"][content="dark"]) {{ color-scheme: dark; }}
    :root:has(> head > meta[name="color-scheme"][content="light"]) {{ color-scheme: light; }}
    * {{ box-sizing: border-box; }}
    html {{ accent-color: var(--accent); }}
    body {{ margin: 0; background: var(--paper); color: var(--ink); font-family: var(--font-sans); line-height: 1.55; }}
    .shell {{ max-width: 980px; margin: 0 auto; padding: 2.5rem clamp(1rem, 4vw, 3rem) 4rem; }}
    header {{ border-bottom: 2px solid var(--ink); padding-bottom: 1.5rem; margin-bottom: 2rem; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: end; gap: 1rem; }}
    h1 {{ font-family: var(--font-serif); font-size: clamp(2rem, 4vw, 2.8rem); margin: 0; font-weight: 600; }}
    h2.sec-head {{ font-family: var(--font-serif); font-size: 1.45rem; margin: 0; font-weight: 600; }}
    .kicker {{ font-family: var(--font-mono); font-size: 0.72rem; letter-spacing: 0.08em; text-transform: uppercase; color: var(--accent); margin: 0 0 0.4rem; }}
    input[type="search"] {{ font-family: var(--font-sans); font-size: 0.9rem; padding: 0.5rem 0.75rem; border: 1px solid var(--rule); background: var(--surface); color: var(--ink); min-width: 240px; }}
    .tasks-board {{ padding-bottom: 2rem; margin-bottom: 2rem; border-bottom: 1px solid var(--rule); }}
    .board-head {{ display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 0.75rem; margin-bottom: 1rem; }}
    .board-controls {{ display: flex; align-items: center; gap: 0.75rem; font-family: var(--font-mono); font-size: 0.75rem; color: var(--muted); }}
    .toggle-btn {{ font-family: var(--font-mono); font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.05em; padding: 0.3rem 0.65rem; border: 1px solid var(--rule); background: transparent; color: var(--ink); cursor: pointer; }}
    .toggle-btn[aria-pressed="true"] {{ background: var(--ink); color: var(--paper); border-color: var(--ink); }}
    .task-row {{ background: var(--accent-tint); border-left: 3px solid var(--accent); padding: 0.8rem 1rem; margin-bottom: 0.55rem; }}
    .task-row.is-done {{ background: var(--surface); border-left-color: var(--ok); opacity: 0.62; }}
    .task-row.is-done .task-copy {{ text-decoration: line-through; }}
    .task-row.is-hidden {{ display: none; }}
    .task-label {{ display: flex; align-items: flex-start; gap: 0.65rem; cursor: pointer; font-weight: 600; }}
    .agg-check {{ margin-top: 0.25rem; width: 1rem; height: 1rem; flex-shrink: 0; cursor: pointer; }}
    .task-meta {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.75rem; margin: 0.4rem 0 0 1.65rem; font-size: 0.8rem; color: var(--muted); }}
    .task-meta a {{ color: var(--ink); text-decoration: none; border-bottom: 1px dotted var(--rule); }}
    .task-meta a:hover {{ color: var(--accent); border-bottom-color: var(--accent); }}
    .tag {{ font-family: var(--font-mono); font-size: 0.68rem; text-transform: uppercase; letter-spacing: 0.05em; padding: 0.12rem 0.4rem; border: 1px solid var(--rule); }}
    .prio-high {{ color: var(--accent); border-color: var(--accent); }}
    .prio-medium {{ color: var(--warn); border-color: var(--warn); }}
    .prio-low {{ color: var(--ok); border-color: var(--ok); }}
    .entry {{ padding: 1.4rem 0; border-bottom: 1px solid var(--rule); }}
    .entry-date {{ font-family: var(--font-mono); font-size: 0.74rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }}
    .entry h2 {{ font-family: var(--font-serif); font-size: 1.45rem; margin: 0.25rem 0 0.4rem; font-weight: 600; }}
    .entry h2 a {{ color: var(--ink); text-decoration: none; }}
    .entry h2 a:hover {{ color: var(--accent); }}
    .entry p {{ margin: 0 0 0.65rem; max-width: 72ch; color: var(--muted); }}
    .entry-meta {{ display: flex; flex-wrap: wrap; gap: 1.25rem; font-family: var(--font-mono); font-size: 0.74rem; color: var(--muted); }}
    .entry-meta strong {{ color: var(--ink); }}
    .empty {{ color: var(--muted); font-style: italic; }}
  </style>
</head>
<body>
  <div class="shell">
    <header>
      <div>
        <p class="kicker">Local Meeting Archive</p>
        <h1>TeamsMoM Notes</h1>
      </div>
      <input type="search" id="archive-search" placeholder="Search meetings or tasks..." aria-label="Search meetings and tasks">
    </header>
    <section class="tasks-board" aria-labelledby="tasks-heading">
      <div class="board-head">
        <h2 class="sec-head" id="tasks-heading">My open tasks</h2>
        <div class="board-controls">
          <span id="open-summary">{total_assigned} total</span>
          <button type="button" class="toggle-btn" id="open-only-btn" aria-pressed="true">Open only</button>
        </div>
      </div>
      <div id="tasks-list">
        {tasks_block}
      </div>
    </section>
    <main>
      <div class="board-head">
        <h2 class="sec-head">Meetings ({len(records)})</h2>
      </div>
      {listing}
    </main>
  </div>
  <script>
    (function () {{
      var openOnly = true;
      var q = document.getElementById("archive-search");
      var openBtn = document.getElementById("open-only-btn");
      var summary = document.getElementById("open-summary");

      function readNs(ns) {{
        try {{ return JSON.parse(localStorage.getItem(ns) || "{{}}"); }} catch (err) {{ return {{}}; }}
      }}
      function writeNs(ns, obj) {{
        try {{ localStorage.setItem(ns, JSON.stringify(obj)); }} catch (err) {{}}
      }}

      function refreshBoard() {{
        var term = q ? q.value.trim().toLowerCase() : "";
        var openCount = 0;
        var total = 0;
        document.querySelectorAll(".task-row").forEach(function (row) {{
          total += 1;
          var ns = row.getAttribute("data-ns");
          var key = row.getAttribute("data-key");
          var box = row.querySelector(".agg-check");
          var done = Boolean(readNs(ns)[key]);
          if (box) box.checked = done;
          row.classList.toggle("is-done", done);
          if (!done) openCount += 1;
          var matchSearch = !term || (row.getAttribute("data-search") || "").indexOf(term) !== -1;
          var visible = matchSearch && (!openOnly || !done);
          row.classList.toggle("is-hidden", !visible);
        }});
        if (summary) summary.textContent = openCount + " open of " + total;

        document.querySelectorAll(".entry").forEach(function (el) {{
          el.style.display = !term || (el.getAttribute("data-search") || "").indexOf(term) !== -1 ? "" : "none";
        }});
      }}

      document.querySelectorAll(".agg-check").forEach(function (box) {{
        box.addEventListener("change", function () {{
          var row = box.closest(".task-row");
          if (!row) return;
          var ns = row.getAttribute("data-ns");
          var key = row.getAttribute("data-key");
          var st = readNs(ns);
          st[key] = box.checked;
          writeNs(ns, st);
          refreshBoard();
        }});
      }});

      if (openBtn) {{
        openBtn.addEventListener("click", function () {{
          openOnly = !openOnly;
          openBtn.setAttribute("aria-pressed", openOnly ? "true" : "false");
          refreshBoard();
        }});
      }}
      if (q) q.addEventListener("input", refreshBoard);
      window.addEventListener("storage", refreshBoard);
      refreshBoard();
    }})();
  </script>
</body>
</html>
"""
    index_path.write_text(doc, encoding="utf-8")
    return index_path
