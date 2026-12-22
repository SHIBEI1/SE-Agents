"""Offline, theme-aware projections. All user data stays in escaped text or attributes."""

from __future__ import annotations

import base64
import re
from collections import defaultdict
from html import escape

from integration.planning import STATUS_NAMES, schedule
from integration.presentation import ISSUE_STATUS
from integration.schemas import DIMENSIONS, ROLE_NAMES
from integration.secret_guard import protected_export

TEXT = "var(--se-text, currentColor)"
MUTED = "var(--se-text-muted, currentColor)"
LINE = "var(--se-border, #94a3b8)"
ACCENT = "var(--se-accent, #2563eb)"
TEAL = "var(--se-teal, #0d9488)"
WARN = "var(--se-warning, #d97706)"
DANGER = "var(--se-danger, #dc2626)"
RELATIONS = {
    "supports": "支持",
    "attacks": "质疑",
    "responds_to": "回应",
    "revises": "修订",
    "combines": "融合",
    "resolves": "复核处置",
    "derives_from": "来源",
}
ACTORS = {**ROLE_NAMES, "program": "程序", "human": "用户", "demo": "演示回答"}


def render_chart(markup):
    """Mount our escaped SVG after Streamlit sanitizes HTML and removes inline svg elements."""
    import streamlit as st

    def placeholder(match):
        payload = base64.b64encode(match[0].encode()).decode("ascii")
        return f'<span data-se-svg="{payload}"></span>'

    html = re.sub(r"<svg\b.*?</svg>", placeholder, markup, flags=re.S)
    mount = """<script>
    for (const host of document.querySelectorAll('[data-se-svg]')) {
        const bytes=Uint8Array.from(atob(host.dataset.seSvg), c=>c.charCodeAt(0));
        const svg=new DOMParser().parseFromString(new TextDecoder().decode(bytes),'image/svg+xml').documentElement;
        if (svg.localName==='svg') host.replaceWith(document.importNode(svg,true));
    }
    </script>"""
    # Install the edges before binding task selection and propagation handlers.
    content, script, tail = html.partition("<script>")
    st.html(content + mount + script + tail, unsafe_allow_javascript=True)


def _text(x, y, text, *, color=TEXT, size=13):
    return f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}">{escape(str(text))}</text>'


def _svg(label, height, body):
    return (
        f'<div style="overflow:auto;max-height:32rem"><svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 930 {height}" width="100%" role="img" aria-label="{label}" '
        'style="display:block;min-width:760px;font-family:var(--se-font-sans,system-ui)">'
        + "".join(body)
        + "</svg></div>"
    )


def _scores(board):
    values = defaultdict(dict)
    for role, card in board.scores.items():
        for item in card.assessments:
            for key in DIMENSIONS:
                value = getattr(item.scores, key)
                if value is not None:
                    values[item.option_id, item.option_version, key][role] = value
    data = {}
    if board.deliberation:
        for row in board.deliberation.score_summaries.values():
            for key, d in row.dimensions.items():
                if key in DIMENSIONS and d.mean is not None:
                    data[row.option_id, row.option_version, key] = (d.mean, d.minimum, d.maximum)
    for ref, ratings in values.items():
        grades = list(ratings.values())
        data[ref] = (sum(grades) / len(grades), min(grades), max(grades))
    return data, values


def _bar(x, y, stats, roles, highlight):
    if not stats:
        return _text(x, y, "—", color=MUTED)
    mean, low, high = stats
    title = " · ".join(f"{ACTORS.get(r, r)} {v}" for r, v in roles.items()) or f"范围 {low}–{high}"
    color = WARN if highlight else TEAL
    return (
        f"<g><title>{escape(title)}</title>"
        f'<rect x="{x}" y="{y - 11}" width="94" height="10" rx="5" fill="{LINE}"/>'
        f'<rect x="{x}" y="{y - 11}" width="{mean * 18.8:.2f}" height="10" rx="5" fill="{color}"/>'
        + _text(x + 100, y, f"{mean:.1f}", color=color)
        + _text(
            x,
            y + 17,
            f"{low}–{high} 分" if low is not None and high is not None else "范围未知",
            color=MUTED,
            size=11,
        )
        + "</g>"
    )


@protected_export
def score_chart(board):
    data, values = _scores(board)
    if not data:
        return "<p>暂无候选评分。</p>"
    entries = list(dict.fromkeys((opt, ver) for opt, ver, _ in data))
    gaps = {k: hi - lo for k, (_, lo, hi) in data.items() if hi is not None and lo is not None}
    biggest = max(gaps.values(), default=0)
    labels = {o.id: o.title for o in board.options}
    body = [_text(12, 22, "候选方案 · 版本")]
    for index, title in enumerate(DIMENSIONS.values()):
        body.append(_text(201 + index * 145, 22, title))
    for i, (opt, ver) in enumerate(entries):
        y = 55 + i * 52
        body.append(_text(12, y, f"{opt[:15]} · v{ver}"))
        body.append(_text(12, y + 18, labels.get(opt, "")[:13], color=MUTED, size=12))
        for j, key in enumerate(DIMENSIONS):
            ref = (opt, ver, key)
            body.append(
                _bar(
                    201 + j * 145,
                    y,
                    data.get(ref),
                    values.get(ref, {}),
                    biggest > 0 and gaps.get(ref) == biggest,
                )
            )
    caption = "按 5 分制展示均值和最低至最高分。悬停查看各角色评分。"
    if biggest:
        opt, ver, key = max(gaps, key=gaps.get)
        caption += f" 最大分歧 {opt}@v{ver} · {DIMENSIONS[key]}，相差 {biggest} 分（橙色）。"
    return (
        _svg("候选方案多维评分对比", 42 + len(entries) * 52, body)
        + f"<small>{escape(caption)}</small>"
    )


def _version_links(board, chosen):
    history = board.deliberation.option_history if board.deliberation else []
    links = []
    for o in [*history, *board.options]:
        if chosen not in {"全部", o.id}:
            continue
        parents = [f"{ref}@v{o.parent_versions.get(ref, '?')}" for ref in o.parent_option_ids]
        if not parents and o.version > 1:
            parents = [f"{o.id}@v{o.version - 1}"]
        if parents:
            links.append(" + ".join(parents) + f" → {o.id}@v{o.version}")
    return list(dict.fromkeys(links))


@protected_export
def debate_chart(board, chosen="全部"):
    events = board.deliberation.events if board.deliberation else []
    rows = [e for e in events if chosen in {"全部", e.option_id}]
    links = _version_links(board, chosen)
    issues = [
        f"{issue.option_id}@v{issue.option_version} · {issue.id} · {ISSUE_STATUS[issue.status]}"
        for issue in board.objections
        if chosen in {"全部", issue.option_id}
    ]
    if not rows and not links and not issues:
        return "<p>暂无辩论或版本变化。</p>"
    body = [
        _text(12, 22, "轮次 / 角色"),
        _text(190, 22, "候选版本"),
        _text(368, 22, "关系"),
        _text(493, 22, "关联对象与发言"),
    ]
    for i, e in enumerate(rows):
        y = 56 + 58 * i
        color = {"attacks": DANGER, "supports": TEAL, "revises": WARN, "combines": WARN}.get(
            e.relation, ACCENT
        )
        targets = "、".join(e.target_ids)
        body.extend(
            [
                f"<g><title>{escape(targets + ' · ' + e.content + ' · ' + e.rationale)}</title>",
                _text(12, y, f"第 {e.round_id} 轮 · {ACTORS[e.author]}"),
                _text(12, y + 17, e.id[:21], color=MUTED, size=11),
                _text(190, y, f"{e.option_id[:15]}@v{e.option_version}"),
                f'<path d="M345 {y + 7} h117 l-7 -5 m7 5 l-7 5" stroke="{color}" fill="none" stroke-width="2"/>',
                _text(373, y - 2, RELATIONS[e.relation], color=color),
                _text(493, y, targets[:31]),
                _text(493, y + 19, e.content[:32], color=MUTED, size=12),
                "</g>",
            ]
        )
    lineage = "".join(f"<li>{escape(text)}</li>" for text in links)
    states = "".join(f"<li>{escape(text)}</li>" for text in issues)
    return (
        (f"<strong>版本演化</strong><ul>{lineage}</ul>" if links else "")
        + (_svg("辩论关系与版本演化", 38 + 58 * len(rows), body) if rows else "")
        + (
            f"<details><summary>异议状态（{len(issues)}）</summary><ul>{states}</ul></details>"
            if issues
            else ""
        )
    )


def _positions(rows):
    layers = defaultdict(list)
    for row in rows:
        layers[row["batch"]].append(row["task_id"])
    width = max(1, max(map(len, layers.values()))) * 226
    positions = {}
    for index, batch in enumerate(sorted(layers)):
        layer = layers[batch]
        for j, key in enumerate(layer):
            positions[key] = ((width - len(layer) * 226) // 2 + 12 + j * 226, 16 + index * 144)
    return positions, width + 52, 144 * len(layers)


def _edges(task, positions, width):
    x, y = positions[task.id]
    for index, ref in enumerate(task.depends_on):
        a, b = positions[ref]
        start = a + 100
        end = x + 100
        lane = width - 38 + index % 4 * 7
        path = f"M{start} {b + 92} V{b + 116}"
        if y - b > 144:
            path += f" H{lane} V{y - 20}"
        path += f" H{end} V{y - 3} m-5 -6 l5 6 l5 -6"
        yield (
            f'<path data-from="{escape(ref)}" data-to="{escape(task.id)}" d="{path}" '
            f'stroke="{MUTED}" fill="none" stroke-width="1.6"/>'
        )


def _card(task, progress, row, xy):
    x, y = xy
    state = progress.status if progress else "pending"
    label = STATUS_NAMES[state]
    detail = "\n".join(
        [
            f"{task.title} · {label}",
            f"负责人　{task.owner}　·　预计 {task.estimate_hours:g} h",
            "前置任务　" + ("、".join(task.depends_on) or "无"),
            "需求　" + "、".join(task.requirement_ids),
            "模块　" + "、".join(task.module_ids),
            "完成标准",
            *["• " + text for text in task.done_criteria],
            progress.reason if progress else "",
        ]
    )
    critical = "关键路径" if row["critical"] else ""
    return (
        f'<button type="button" data-task="{escape(task.id)}" data-status="{state}" '
        f'data-critical="{int(row["critical"])}" aria-pressed="false" '
        f'style="left:{x}px;top:{y}px" data-detail="{escape(detail)}" title="{escape(task.title)}">'
        f"<b>{escape(task.id)} · {label}</b><span>{escape(task.title)}</span>"
        f"<small>批次 {row['batch']} · {task.estimate_hours:g} h　{critical}</small></button>"
    )


_STYLE = """<style>
.se-plan {color:var(--se-text,currentColor);font:14px var(--se-font-sans,system-ui)}
.se-plan .port {overflow:auto;max-height:580px;background:var(--se-bg,Canvas);border:1px solid var(--se-border,#94a3b8);border-radius:12px}
.se-plan .layer {position:relative;margin:auto}
.se-plan button {cursor:pointer;background:var(--se-surface,Canvas);color:inherit;border:1px solid var(--se-border-strong,#94a3b8);border-radius:9px;padding:7px 12px;font:inherit}
.se-plan nav {display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
.se-plan [data-task] {position:absolute;width:202px;height:92px;text-align:left;box-sizing:border-box}
.se-plan [data-task]>* {display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1.55}
.se-plan small {color:var(--se-text-muted,currentColor)}
.se-plan [data-critical="1"] {border:2px solid var(--se-teal,#0d9488)}
.se-plan [data-status="done"] b {color:var(--se-success,#059669)}
.se-plan :is([data-status="failed"],[data-status="blocked"]) b {color:var(--se-danger,#dc2626)}
.se-plan [data-status="running"] b {color:var(--se-accent,#2563eb)}
.se-plan [data-status="review"] b {color:var(--se-warning,#d97706)}
.se-plan button:is(:hover,:focus-visible,[aria-pressed="true"]) {outline:2px solid var(--se-accent,#2563eb);outline-offset:2px}
.se-plan .dim {opacity:.3}
.se-plan path.hot {stroke:var(--se-accent,#2563eb);stroke-width:3}
.se-plan .detail {white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.65;padding:10px 2px}
</style>"""

_SCRIPT = """<script>
for (const root of document.querySelectorAll('.se-plan:not([data-bound])')) {
    root.dataset.bound='1';
    const cards=[...root.querySelectorAll('[data-task]')], edges=[...root.querySelectorAll('path[data-from]')];
    const info=root.querySelector('.detail');
    const path=cards.filter(c=>c.dataset.critical==='1').map(c=>c.dataset.task);
    const successor=new Map(path.slice(1).map((id,i)=>[path[i],id]));
    function highlight(mode, selected) {
        const ids=new Set();
        if(selected) {
            ids.add(selected.dataset.task);
            for(const {dataset:e} of edges) {
                if(e.from===selected.dataset.task) ids.add(e.to);
                if(e.to===selected.dataset.task) ids.add(e.from);
            }
        } else if(mode==='critical') {
            path.forEach(id=>ids.add(id));
        } else if(mode==='blocked') {
            cards.filter(c=>['failed','blocked'].includes(c.dataset.status)).forEach(c=>ids.add(c.dataset.task));
            let count;
            do {
                count=ids.size;
                edges.forEach(({dataset:e})=>{if(ids.has(e.from)) ids.add(e.to)});
            } while(count!==ids.size);
        }
        for(const c of cards) {
            c.classList.toggle('dim',ids.size>0 && !ids.has(c.dataset.task));
            c.setAttribute('aria-pressed',String(selected===c));
        }
        for(const edge of edges) {
            const e=edge.dataset;
            const hot=selected ? [e.from,e.to].includes(selected.dataset.task) :
                mode==='critical' ? successor.get(e.from)===e.to : ids.has(e.from)&&ids.has(e.to);
            edge.classList.toggle('hot',hot);
            edge.classList.toggle('dim',ids.size>0 && !hot);
        }
        root.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(mode===b.dataset.mode)));
        info.textContent=selected ? selected.dataset.detail : mode==='blocked' ?
             (ids.size?'阻塞、失败及下游影响范围　'+[...ids].join('、'):'暂无阻塞或失败任务。') :
             mode==='critical'?'关键路径　'+[...ids].join(' → '):'选择任务查看负责人、依赖、需求和完成标准。';
    }
    root.addEventListener('click',e=>{
        const b=e.target.closest('button');
        if(b) highlight(b.dataset.mode,b.dataset.task ? b : null);
    });
    highlight('all',null);
}
</script>"""


@protected_export
def task_dag(engineering):
    if not engineering or not engineering.plan:
        return "<p>尚未生成任务计划。</p>"
    rows = schedule(engineering.plan, engineering.max_parallel)
    positions, width, height = _positions(rows)
    tasks = {t.id: t for t in engineering.plan.tasks}
    edges = "".join(edge for task in tasks.values() for edge in _edges(task, positions, width))
    cards = "".join(
        _card(tasks[key], engineering.tasks.get(key), row, positions[key])
        for row in rows
        for key in [row["task_id"]]
    )
    return (
        _STYLE + '<section class="se-plan" aria-label="交互式任务依赖图"><nav>'
        '<button type="button" data-mode="all">全部任务</button>'
        '<button type="button" data-mode="critical">关键路径</button>'
        '<button type="button" data-mode="blocked">阻塞影响</button></nav>'
        '<div class="detail" role="status"></div><div class="port">'
        f'<div class="layer" style="width:{width}px;height:{height}px">'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" aria-hidden="true">{edges}</svg>'
        + cards
        + "</div></div></section>"
        + _SCRIPT
    )
