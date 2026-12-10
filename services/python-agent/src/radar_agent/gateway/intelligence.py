"""Ecosystem Intelligence Asset Engines (5 Data Utilization Modes).

1. Model Horizontal Comparison & Alternative Selection (model_catalog)
2. Dependency Deprecation & Deadline Watchdog Calendar (events + catalog)
3. Persisted Timeline Trends & Industry Review Material Generator
4. Role-Based Smart Routing (R&D / PM / Ops channels)
5. Grounded Ecosystem Knowledge Base Q&A (RAG over events, catalog, timelines, snapshots)
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

import httpx


def _monthly_cost_usd(
    model: dict[str, Any],
    in_mtok: float,
    out_mtok: float,
    cache_hit_ratio: float = 0.0,
) -> float:
    ratio = max(0.0, min(0.95, float(cache_hit_ratio)))
    in_price = float(model.get("input_per_mtok") or 0.0)
    out_price = float(model.get("output_per_mtok") or 0.0)
    cache_price = model.get("cache_read_per_mtok")
    if cache_price is not None and ratio > 0:
        eff_in = in_price * (1.0 - ratio) + float(cache_price) * ratio
    else:
        eff_in = in_price
    return round(eff_in * in_mtok + out_price * out_mtok, 2)


# ------------------------------------------------------------------
# Mode 1: Horizontal Model Price Comparison & Alternative Selection
# ------------------------------------------------------------------
def compare_model_alternatives(
    catalog: list[dict[str, Any]],
    target_model_id: str,
    *,
    in_mtok: float = 200.0,
    out_mtok: float = 50.0,
    cache_hit_ratio: float = 0.0,
    same_tier_only: bool = False,
) -> dict[str, Any]:
    if not catalog:
        return {"target": None, "alternatives": [], "usage": {"in_mtok": in_mtok, "out_mtok": out_mtok, "cache_hit_ratio": cache_hit_ratio}}

    q = (target_model_id or "").strip().lower()
    target = next((m for m in catalog if m["model_id"].lower() == q), None)
    if target is None and q:
        target = next((m for m in catalog if q in m["model_id"].lower() or q in m["display_name"].lower()), None)
    if target is None:
        target = catalog[0]

    target_cost = _monthly_cost_usd(target, in_mtok, out_mtok, cache_hit_ratio)
    target_out = {**target, "est_monthly_cost_usd": target_cost}

    alternatives: list[dict[str, Any]] = []
    for m in catalog:
        if m["model_id"] == target["model_id"]:
            continue
        if m.get("status") == "deprecated":
            continue
        if same_tier_only and m.get("tier_class") != target.get("tier_class"):
            continue
        alt_cost = _monthly_cost_usd(m, in_mtok, out_mtok, cache_hit_ratio)
        savings = round(target_cost - alt_cost, 2)
        savings_pct = round((savings / target_cost) * 100.0, 1) if target_cost > 0 else 0.0
        alternatives.append(
            {
                **m,
                "same_tier": m.get("tier_class") == target.get("tier_class"),
                "est_monthly_cost_usd": alt_cost,
                "monthly_savings_usd": savings,
                "savings_pct": savings_pct,
                "context_delta": int(m.get("context_window") or 0) - int(target.get("context_window") or 0),
            }
        )

    alternatives.sort(key=lambda x: (0 if x["same_tier"] else 1, x["est_monthly_cost_usd"]))
    return {
        "target": target_out,
        "alternatives": alternatives,
        "usage": {
            "in_mtok": in_mtok,
            "out_mtok": out_mtok,
            "cache_hit_ratio": cache_hit_ratio,
        },
    }


# ------------------------------------------------------------------
# Mode 2: Dependency Deprecation & Deadline Watchdog Calendar
# ------------------------------------------------------------------
def _parse_date_ymd(raw: str) -> date | None:
    m = re.search(r"\b(202\d-\d{2}-\d{2})\b", raw or "")
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        return None


def build_deprecation_calendar(
    annotated_events: list[dict[str, Any]],
    catalog: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    ref_day = today or datetime.now(timezone.utc).date()
    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for ev in annotated_events:
        if ev.get("change_type") not in ("deprecation", "breaking_change") and not ev.get("action_deadline"):
            continue
        deadline_str = str(ev.get("action_deadline") or "").strip()
        if not deadline_str:
            dt_guess = _parse_date_ymd(f"{ev.get('title', '')} {ev.get('summary', '')}")
            deadline_str = dt_guess.isoformat() if dt_guess else ""
        if not deadline_str and ev.get("change_type") != "deprecation":
            continue

        parsed_dt = _parse_date_ymd(deadline_str)
        days_left = (parsed_dt - ref_day).days if parsed_dt else None
        if days_left is None:
            traffic = "YELLOW"
        elif days_left <= 30:
            traffic = "RED"
        elif days_left <= 90:
            traffic = "YELLOW"
        else:
            traffic = "GREEN"

        entities = ev.get("entities") or []
        primary = entities[0] if entities else ev.get("vendor", "")
        key = f"{ev.get('vendor', '').lower()}:{str(primary).lower()}:{deadline_str}"
        seen_keys.add(key)
        items.append(
            {
                "event_id": ev["id"],
                "vendor": ev.get("vendor", ""),
                "entity": primary,
                "title": ev.get("title", ""),
                "change_type": ev.get("change_type", "deprecation"),
                "severity": ev.get("severity", "P0"),
                "deadline": deadline_str or "待厂商明确",
                "days_remaining": days_left,
                "traffic_light": traffic,
                "matched_stack": bool(ev.get("relevance", {}).get("matched")),
                "status": ev.get("status", "OPEN"),
                "assignee": ev.get("assignee", ""),
                "migration_hint": (ev.get("rd_impact", {}).get("migration_steps") or [""])[0],
            }
        )

    for m in catalog:
        if m.get("status") != "deprecated" and not m.get("deprecation_date"):
            continue
        deadline_str = str(m.get("deprecation_date") or "")
        key = f"{m.get('vendor', '').lower()}:{m.get('model_id', '').lower()}:{deadline_str}"
        if key in seen_keys:
            continue
        parsed_dt = _parse_date_ymd(deadline_str)
        days_left = (parsed_dt - ref_day).days if parsed_dt else None
        traffic = "RED" if (days_left is not None and days_left <= 30) else ("YELLOW" if (days_left is None or days_left <= 90) else "GREEN")
        items.append(
            {
                "event_id": None,
                "vendor": m.get("vendor", ""),
                "entity": m.get("model_id", ""),
                "title": f"{m.get('display_name', m['model_id'])} 已标记为 Legacy/Deprecated",
                "change_type": "deprecation",
                "severity": "P0",
                "deadline": deadline_str or "待厂商明确",
                "days_remaining": days_left,
                "traffic_light": traffic,
                "matched_stack": False,
                "status": "OPEN",
                "assignee": "",
                "migration_hint": "前往「横向比价与替代选型」选择同梯队替代模型",
            }
        )

    items.sort(
        key=lambda x: (
            0 if x["matched_stack"] else 1,
            x["days_remaining"] if x["days_remaining"] is not None else 9999,
        )
    )
    summary = {
        "total": len(items),
        "red_count": sum(1 for i in items if i["traffic_light"] == "RED"),
        "yellow_count": sum(1 for i in items if i["traffic_light"] == "YELLOW"),
        "green_count": sum(1 for i in items if i["traffic_light"] == "GREEN"),
        "stack_affected": sum(1 for i in items if i["matched_stack"]),
    }
    return {"summary": summary, "items": items}


# ------------------------------------------------------------------
# Mode 3: Persisted Timeline Trends & Industry Review Generator
# ------------------------------------------------------------------
def build_timeline_trends(
    timeline_points: list[dict[str, Any]],
    *,
    vendor: str = "",
    limit: int = 30,
) -> dict[str, Any]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    vendor_q = (vendor or "").strip().lower()
    for pt in timeline_points:
        v = str(pt.get("vendor") or "")
        e = str(pt.get("entity") or "")
        if vendor_q and vendor_q != "all" and vendor_q not in v.lower():
            continue
        grouped.setdefault((v, e), []).append(pt)

    series: list[dict[str, Any]] = []
    for (v, e), pts in grouped.items():
        pts_sorted = sorted(pts, key=lambda x: str(x.get("event_date") or ""))
        latest = pts_sorted[-1]
        series.append(
            {
                "vendor": v,
                "entity": e,
                "point_count": len(pts_sorted),
                "latest_date": latest.get("event_date", ""),
                "latest_label": latest.get("label", ""),
                "latest_metric": latest.get("metric_value", ""),
                "points": pts_sorted[-8:],
            }
        )
    series.sort(key=lambda s: (-s["point_count"], s["latest_date"]), reverse=False)
    series.sort(key=lambda s: s["latest_date"], reverse=True)
    series = series[:limit]

    md_lines = ["# AI 生态演进与价格趋势复盘", ""]
    for s in series[:12]:
        md_lines.append(f"## {s['vendor'].upper()} · {s['entity']}（共 {s['point_count']} 个关键节点）")
        for pt in s["points"]:
            mv = f" — `{pt['metric_value']}`" if pt.get("metric_value") else ""
            md_lines.append(f"- **{pt.get('event_date', '')}**：{pt.get('label', '')}{mv}")
        md_lines.append("")

    return {
        "total_series": len(series),
        "total_points": sum(s["point_count"] for s in series),
        "series": series,
        "markdown_report": "\n".join(md_lines).strip(),
    }


# ------------------------------------------------------------------
# Mode 4: Role-Based Smart Routing (R&D / PM / Ops)
# ------------------------------------------------------------------
_SEV_RANK = {"P0": 3, "P1": 2, "P2": 1, "Noise": 0}


def match_role_channels(event: dict[str, Any], channels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    ev_sev = _SEV_RANK.get(str(event.get("severity") or "P2"), 1)
    ev_ctype = str(event.get("change_type") or "")
    ev_vendor = str(event.get("vendor") or "").lower()
    ev_entities = {str(e).lower() for e in (event.get("entities") or [])}

    for ch in channels:
        if not ch.get("enabled", True):
            continue
        min_sev = _SEV_RANK.get(str(ch.get("min_severity") or "P1"), 2)
        if ev_sev < min_sev:
            continue
        ctypes = set(ch.get("change_types") or [])
        if ctypes and ev_ctype not in ctypes:
            continue
        watched_v = {str(v).lower() for v in (ch.get("watched_vendors") or [])}
        watched_e = {str(e).lower() for e in (ch.get("watched_entities") or [])}
        if watched_v and ev_vendor not in watched_v and not (ev_entities & watched_e):
            continue
        matched.append(ch)
    return matched


# ------------------------------------------------------------------
# Mode 5: Grounded Ecosystem Knowledge Base Q&A (RAG)
# ------------------------------------------------------------------
def _tokenize_rag(text: str) -> set[str]:
    low = (text or "").lower()
    tokens = set(re.findall(r"[a-z0-9][a-z0-9._-]{1,}", low))
    for zh in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(zh) == 1:
            tokens.add(zh)
        else:
            for i in range(len(zh) - 1):
                tokens.add(zh[i : i + 2])
    return tokens


def answer_grounded_question(
    question: str,
    *,
    events: list[dict[str, Any]],
    catalog: list[dict[str, Any]],
    timeline_points: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
    llm_client: Any | None = None,
    top_k: int = 6,
) -> dict[str, Any]:
    q = (question or "").strip()
    if not q:
        return {"question": "", "answer": "请输入你想查询的 AI 生态问题。", "citations": [], "mode": "empty"}

    q_tokens = _tokenize_rag(q)
    docs: list[dict[str, Any]] = []

    for ev in events:
        prov = (ev.get("provenance") or [{}])[0]
        body = (
            f"{ev.get('title', '')} | {ev.get('vendor', '')} | {ev.get('summary', '')} | "
            f"研发: {ev.get('rd_impact', {}).get('summary', '')} | "
            f"产品: {ev.get('pm_impact', {}).get('summary', '')} | "
            f"运营: {ev.get('ops_impact', {}).get('summary', '')}"
        )
        docs.append(
            {
                "kind": "event",
                "title": ev.get("title", ""),
                "vendor": ev.get("vendor", ""),
                "source_name": prov.get("source_name") or ev.get("vendor", ""),
                "source_url": prov.get("source_url") or "",
                "event_id": ev.get("id"),
                "date": str(ev.get("first_seen_at") or "")[:10],
                "text": body,
                "excerpt": ev.get("summary", "")[:240],
            }
        )

    for m in catalog:
        cache_s = f", 缓存读取 ${m['cache_read_per_mtok']}/1M" if m.get("cache_read_per_mtok") is not None else ""
        dep_s = f", 废弃日期 {m['deprecation_date']}" if m.get("deprecation_date") else ""
        body = (
            f"模型 {m['display_name']} ({m['model_id']}, {m['vendor']}) 档位 {m['tier_class']}："
            f"输入 ${m['input_per_mtok']}/1M，输出 ${m['output_per_mtok']}/1M{cache_s}，"
            f"上下文 {m['context_window']} tokens，状态 {m['status']}{dep_s}。"
        )
        docs.append(
            {
                "kind": "catalog",
                "title": f"{m['vendor']} {m['display_name']} 定价与规格",
                "vendor": m["vendor"],
                "source_name": f"结构化模型库 ({m.get('source_id', 'catalog')})",
                "source_url": "",
                "event_id": None,
                "date": str(m.get("updated_at") or "")[:10],
                "text": body,
                "excerpt": body,
            }
        )

    for pt in timeline_points:
        body = f"{pt.get('event_date', '')} {pt.get('vendor', '')} {pt.get('entity', '')}：{pt.get('label', '')} ({pt.get('metric_value', '')})"
        docs.append(
            {
                "kind": "timeline",
                "title": f"{pt.get('vendor', '')} / {pt.get('entity', '')} 历史节点",
                "vendor": pt.get("vendor", ""),
                "source_name": "时间线记忆库",
                "source_url": "",
                "event_id": pt.get("event_id") or None,
                "date": pt.get("event_date", ""),
                "text": body,
                "excerpt": body[:240],
            }
        )

    for snap in snapshots:
        md = str(snap.get("normalized_md") or "")[:1800]
        if not md.strip():
            continue
        docs.append(
            {
                "kind": "snapshot",
                "title": f"{snap.get('source_name') or snap.get('source_id')} 实时抓取快照",
                "vendor": snap.get("vendor") or "",
                "source_name": snap.get("source_name") or snap.get("source_id") or "快照",
                "source_url": snap.get("source_url") or "",
                "event_id": None,
                "date": str(snap.get("fetched_at") or "")[:10],
                "text": f"{snap.get('source_name', '')} {snap.get('vendor', '')} {md}",
                "excerpt": md[:240].replace("\n", " "),
            }
        )

    scored: list[tuple[float, dict[str, Any]]] = []
    for d in docs:
        d_tokens = _tokenize_rag(f"{d['title']} {d['vendor']} {d['text']}")
        overlap = q_tokens & d_tokens
        if not overlap:
            continue
        score = len(overlap) / (len(q_tokens) ** 0.5 + 1.0)
        if d["kind"] in ("event", "catalog"):
            score *= 1.15
        scored.append((round(score, 4), d))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_docs = [d for _sc, d in scored[:top_k]]

    citations = [
        {
            "index": idx,
            "kind": d["kind"],
            "title": d["title"],
            "source_name": d["source_name"],
            "source_url": d["source_url"],
            "event_id": d["event_id"],
            "date": d["date"],
            "excerpt": d["excerpt"],
        }
        for idx, d in enumerate(top_docs, start=1)
    ]

    if not citations:
        return {
            "question": q,
            "answer": "当前已抓取的生态快照、事件与模型库中未检索到与该问题直接相关的记录。建议在「监控来源」添加对应官网/仓库并执行一次实时检查后再试。",
            "citations": [],
            "mode": "grounded_empty",
        }

    # Optional Live LLM grounded synthesis
    if llm_client is not None and getattr(llm_client, "live_llm_enabled", False):
        try:
            ctx_block = "\n".join(
                f"[{c['index']}] ({c['date']} · {c['source_name']}) {c['title']}: {c['excerpt']}"
                for c in citations
            )
            prompt = (
                "你是 AI 生态雷达的严谨分析师。仅根据以下已抓取的真实证据回答用户问题，严禁编造未出现的价格或日期，"
                "每条关键结论后用 [1][2] 标明证据编号，用简洁中文作答。\n\n"
                f"用户问题：{q}\n\n已抓取证据：\n{ctx_block}"
            )
            headers = {"Authorization": f"Bearer {llm_client.api_key}", "Content-Type": "application/json"}
            payload = {
                "model": llm_client.light_model,
                "temperature": 0.1,
                "messages": [{"role": "user", "content": prompt}],
            }
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(f"{llm_client.base_url}/chat/completions", headers=headers, json=payload)
                resp.raise_for_status()
                answer_text = resp.json()["choices"][0]["message"]["content"].strip()
            return {
                "question": q,
                "answer": answer_text,
                "citations": citations,
                "mode": f"live_llm:{llm_client.light_model}",
            }
        except Exception:
            pass

    # Deterministic grounded synthesis (always strictly backed by retrieved citations)
    lines = [f"基于雷达已沉淀的 **{len(citations)}** 条真实证据，针对「{q}」的核心结论如下：", ""]
    for c in citations:
        dt = f"（{c['date']}）" if c["date"] else ""
        lines.append(f"- **[{c['index']}] {c['title']}**{dt}：{c['excerpt']}")
    return {
        "question": q,
        "answer": "\n".join(lines),
        "citations": citations,
        "mode": "grounded_extractive",
    }


# ------------------------------------------------------------------
# Point 6: Action Loop — Deadline Watchdog (T-30/T-14/T-7/T-1) & Migration Ticket
# ------------------------------------------------------------------
WATCHDOG_MILESTONES: tuple[tuple[int, str], ...] = (
    (0, "OVERDUE"),
    (1, "T-1"),
    (7, "T-7"),
    (14, "T-14"),
    (30, "T-30"),
)


def evaluate_deadline_watchdog(
    annotated_events: list[dict[str, Any]],
    sent_registry: dict[str, list[str]],
    *,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Finds unresolved events crossing T-30/T-14/T-7/T-1/OVERDUE milestones not yet alerted."""
    ref_day = today or datetime.now(timezone.utc).date()
    due_alerts: list[dict[str, Any]] = []

    for ev in annotated_events:
        if ev.get("status") in ("RESOLVED", "DISMISSED"):
            continue
        deadline_str = str(ev.get("action_deadline") or "").strip()
        if not deadline_str and ev.get("change_type") == "deprecation":
            dt_guess = _parse_date_ymd(f"{ev.get('title', '')} {ev.get('summary', '')}")
            deadline_str = dt_guess.isoformat() if dt_guess else ""
        parsed_dt = _parse_date_ymd(deadline_str)
        if parsed_dt is None:
            continue

        days_left = (parsed_dt - ref_day).days
        if days_left > 30:
            continue

        milestone = "T-30"
        for threshold, label in WATCHDOG_MILESTONES:
            if days_left <= threshold:
                milestone = label
                break

        ev_id = str(ev["id"])
        already_sent = set(sent_registry.get(ev_id) or [])
        if milestone in already_sent:
            continue

        due_alerts.append(
            {
                "event_id": ev_id,
                "title": ev.get("title", ""),
                "vendor": ev.get("vendor", ""),
                "deadline": deadline_str,
                "days_remaining": days_left,
                "milestone": milestone,
                "assignee": ev.get("assignee", ""),
                "severity": ev.get("severity", "P0"),
            }
        )

    due_alerts.sort(key=lambda x: x["days_remaining"])
    return due_alerts


def build_migration_ticket(event: dict[str, Any]) -> dict[str, Any]:
    """Generates a ready-to-file GitHub/Jira/Feishu migration issue Markdown + repo grep commands."""
    sev = event.get("severity", "P1")
    title = event.get("title", "AI 生态变更迁移任务")
    deadline = str(event.get("action_deadline") or "").strip()
    issue_title = f"[AI Radar][{sev}] {title}" + (f" (截止 {deadline})" if deadline else "")

    rd = event.get("rd_impact") or {}
    pm = event.get("pm_impact") or {}
    ops = event.get("ops_impact") or {}
    entities = [str(e).strip() for e in (event.get("entities") or []) if str(e).strip()]
    prov = (event.get("provenance") or [{}])[0]

    steps = rd.get("migration_steps") or ["核对官方变更文档并在测试环境验证兼容性", "更新线上配置并观察监控指标"]
    checklist = "\n".join(f"- [ ] {s}" for s in steps)
    components = "、".join(rd.get("affected_components") or entities or [event.get("vendor", "")])
    grep_pattern = "|".join(re.escape(e) for e in entities[:6]) if entities else re.escape(str(event.get("vendor") or ""))
    rg_cmd = f'rg -n -i "{grep_pattern}" .'
    git_grep_cmd = f'git grep -n -i -E "{grep_pattern}"'

    md_lines = [
        f"# {issue_title}",
        "",
        f"- **厂商 / 涉及实体**：{event.get('vendor', '')} / {', '.join(entities) or '—'}",
        f"- **严重级别**：{sev} | **截止日期**：{deadline or '待确认'} | **负责人**：{event.get('assignee') or '待认领'}",
        f"- **受影响组件**：{components}",
        "",
        "## 变更摘要",
        event.get("summary") or "无",
        "",
        "## 研发迁移 Checklist",
        checklist,
        "",
        "## 快速排查我司代码库引用",
        "```bash",
        rg_cmd,
        "```",
        "",
        "## 产品与运营协同提示",
        f"- **产品侧**：{pm.get('recommended_action') or pm.get('summary') or '评估业务影响'}",
        f"- **运营侧**：{ops.get('comms_draft_angle') or ops.get('summary') or '关注客户影响'}",
        "",
        "## 官方原文溯源",
        f"- 来源：{prov.get('source_name') or event.get('vendor', '')} ({prov.get('source_url') or '—'})",
        f"- 变更片段：`{str(prov.get('after_excerpt') or '')[:260]}`",
    ]

    return {
        "event_id": event.get("id", ""),
        "issue_title": issue_title,
        "issue_markdown": "\n".join(md_lines),
        "grep_commands": {
            "ripgrep": rg_cmd,
            "git_grep": git_grep_cmd,
        },
        "entities": entities,
        "deadline": deadline,
    }
