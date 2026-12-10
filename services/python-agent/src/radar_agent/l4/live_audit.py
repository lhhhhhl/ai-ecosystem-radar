"""Real-World Live Crawl Auditor & Bad-Case Extraction Tool.

Audits real crawled sources, HTTP 304 savings, anti-bot/SPA fallback activations,
silent empty-HTML traps, 404/TLS failures, and real L1/L2 misclassifications from
a live SQLite database — and optionally executes additional live collection rounds
over multiple days to accumulate longitudinal production Bad Cases.

Usage:
  # Audit existing live crawl snapshots in data/radar_local.db:
  PYTHONPATH=services/python-agent/src python -m radar_agent.l4.live_audit --analyze-only

  # Run a fresh live crawl round and append observations + regenerate docs/LIVE_BAD_CASES.md:
  PYTHONPATH=services/python-agent/src python -m radar_agent.l4.live_audit --collect
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from radar_agent.gateway.service import RadarGatewayEngine
from radar_agent.l4.evaluator import default_dataset_path


def _project_root() -> Path:
    return default_dataset_path().parent.parent


def audit_sqlite_db(db_path: Path) -> dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"SQLite DB not found: {db_path}")

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        sources = [dict(r) for r in cur.execute("SELECT * FROM sources ORDER BY id")]
        fetched_sources = [s for s in sources if (s.get("last_fetched_at") or "").strip()]
        failing_sources = [s for s in fetched_sources if int(s.get("consecutive_failures") or 0) > 0]
        fallback_rss = [s for s in fetched_sources if s.get("last_fetch_mode") == "fallback_rss"]
        github_atom = [s for s in fetched_sources if s.get("last_fetch_mode") == "github_atom"]
        http_304 = [s for s in fetched_sources if int(s.get("last_status") or 0) == 304]
        http_200 = [s for s in fetched_sources if int(s.get("last_status") or 0) == 200]

        snap_row = dict(
            cur.execute(
                "SELECT COUNT(*) AS total_snapshots, COUNT(DISTINCT source_id) AS unique_sources, "
                "MIN(fetched_at) AS first_fetched_at, MAX(fetched_at) AS last_fetched_at FROM snapshots"
            ).fetchone()
        )

        # Silent empty SPA shells: HTTP 200 with raw HTML bytes but 0 normalized markdown bytes
        silent_empty_shells = [
            dict(r)
            for r in cur.execute(
                "SELECT s.source_id, src.vendor, src.source_type, src.url, "
                "MAX(s.raw_bytes_len) AS max_raw_bytes, COUNT(*) AS empty_hits "
                "FROM snapshots s LEFT JOIN sources src ON src.id = s.source_id "
                "WHERE s.http_status = 200 AND s.raw_bytes_len > 0 AND length(trim(s.normalized_md)) = 0 "
                "GROUP BY s.source_id ORDER BY max_raw_bytes DESC"
            )
        ]

        # Real live diff chunks breakdown
        live_chunks_by_decision = [
            dict(r)
            for r in cur.execute(
                "SELECT l1_decision, COUNT(*) AS cnt FROM diff_chunks "
                "WHERE chunk_id LIKE 'live-%' GROUP BY l1_decision ORDER BY cnt DESC"
            )
        ]

        # Inspect real live events for suspicious patterns (heuristic misclassifications)
        live_events = [
            dict(r)
            for r in cur.execute(
                "SELECT id, vendor, severity, change_type, title, summary, provenance_json, updated_at "
                "FROM events ORDER BY updated_at DESC"
            )
        ]
        real_live_events = []
        suspicious_events: list[dict[str, Any]] = []
        for ev in live_events:
            try:
                prov = json.loads(ev.get("provenance_json") or "[]")
            except Exception:
                prov = []
            if not any(str(p.get("chunk_id") or "").startswith("live-") for p in prov):
                continue
            real_live_events.append(ev)
            blob = f"{ev.get('title', '')} {ev.get('summary', '')}".lower()
            reason = ""
            if any(k in blob for k in ("preflight checklist", "keep up with the latest releases", "usd ($) eur")):
                reason = "模板/导航/货币切换器文案漏过 L1 并被 L2 规则误判为有效信号"
            elif any(k in blob for k in ("elevated errors", "delays in the arrival", "status: resolved")) and ev.get("change_type") == "product_feature":
                reason = "上游服务状态故障通告被误分类为 P2 product_feature（新能力上线）"
            elif ev.get("severity") == "P0" and ev.get("change_type") == "deprecation" and any(k in blob for k in ("bug fixes", "lts image tag")):
                reason = "常规版本发布说明因正文偶发提及废弃词，被规则误升级为 P0 紧急下线"
            if reason:
                suspicious_events.append(
                    {
                        "event_id": ev["id"],
                        "vendor": ev["vendor"],
                        "severity": ev["severity"],
                        "change_type": ev["change_type"],
                        "title": ev["title"],
                        "summary_excerpt": (ev.get("summary") or "")[:180],
                        "diagnosis": reason,
                    }
                )
    finally:
        conn.close()

    return {
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "db_path": str(db_path),
        "summary": {
            "total_configured_sources": len(sources),
            "fetched_sources": len(fetched_sources),
            "total_snapshots": int(snap_row.get("total_snapshots") or 0),
            "unique_snapshot_sources": int(snap_row.get("unique_sources") or 0),
            "first_fetched_at": snap_row.get("first_fetched_at") or "",
            "last_fetched_at": snap_row.get("last_fetched_at") or "",
            "http_304_cached_sources": len(http_304),
            "http_200_direct_sources": len(http_200),
            "fallback_rss_degraded_sources": len(fallback_rss),
            "github_atom_degraded_sources": len(github_atom),
            "hard_failing_sources": len(failing_sources),
            "silent_empty_spa_sources": len(silent_empty_shells),
            "live_events_total": len(real_live_events),
            "suspicious_live_events": len(suspicious_events),
        },
        "failing_sources": [
            {
                "id": s["id"],
                "vendor": s["vendor"],
                "source_type": s["source_type"],
                "url": s["url"],
                "fallback_url": s.get("fallback_url") or "",
                "consecutive_failures": s["consecutive_failures"],
                "last_error": s.get("last_error") or "",
            }
            for s in failing_sources
        ],
        "fallback_rss_sources": [
            {"id": s["id"], "vendor": s["vendor"], "url": s["url"], "fallback_url": s.get("fallback_url") or "", "last_status": s["last_status"]}
            for s in fallback_rss
        ],
        "github_atom_sources": [
            {"id": s["id"], "vendor": s["vendor"], "url": s["url"], "last_status": s["last_status"]}
            for s in github_atom
        ],
        "silent_empty_shells": silent_empty_shells,
        "live_chunks_by_decision": live_chunks_by_decision,
        "suspicious_events": suspicious_events,
    }


def render_live_bad_cases_md(audit: dict[str, Any]) -> str:
    s = audit["summary"]
    lines: list[str] = [
        "# 真实外网采集审计与生产 Bad Case 复盘（Live Crawl Audit）",
        "",
        f"- **审计时间**：`{audit['audited_at']}`",
        f"- **数据来源**：真实外网采集库 `{audit['db_path']}`（观测窗口：`{s['first_fetched_at']}` ~ `{s['last_fetched_at']}`）",
        "",
        "## 1. 真实外网采集全景统计",
        "",
        "| 维度 | 实测数据 | 工程意义 |",
        "|---|---:|---|",
        f"| 实际触达信源数 / 总配置源 | **{s['fetched_sources']} / {s['total_configured_sources']}** | 覆盖模型厂商、开源推理/Agent 框架与 AI 产品 |",
        f"| 落库真实快照数 | **{s['total_snapshots']}** 份（{s['unique_snapshot_sources']} 源） | 支持跨天快照 Diff 与内容哈希比对 |",
        f"| `HTTP 304 Not Modified` 命中源 | **{s['http_304_cached_sources']}** 个 | ETag / If-Modified-Since 条件请求显著节省带宽与解析开销 |",
        f"| 反爬/SPA 自动降级 `fallback_rss` | **{s['fallback_rss_degraded_sources']}** 个 | 官网 403/JS 盾自动切到官方 SDK Release Atom，保障可用性 |",
        f"| GitHub 限流自动降级 `github_atom` | **{s['github_atom_degraded_sources']}** 个 | 无 `GITHUB_TOKEN` 触发 60/hr 限流时无缝降级 Atom 源 |",
        f"| 显性采集失败源（404 / TLS） | **{s['hard_failing_sources']}** 个 | 暴露失效文档链接与 TLS 握手异常 |",
        f"| **隐性空壳失败（HTTP 200 但 0 字节正文）** | **{s['silent_empty_spa_sources']}** 个 | 真实 SPA 前端渲染陷阱（已新增检测与告警修复） |",
        f"| 真实线上事件 / 检出可疑误报 | **{s['live_events_total']}** 条 / **{s['suspicious_live_events']}** 例 | 沉淀至 `eval/real_world_hard_cases.jsonl` 回归集 |",
        "",
        "## 2. 真实翻车 Bad Case 复盘与工程修复",
        "",
        "### Bad Case 1：HTTP 200 隐性空壳陷阱（SPA 客户端渲染「假健康」）",
        "",
        "在真实抓取中，以下信源返回了 `HTTP 200 OK` 和数 KB~上百 KB 原始 HTML，但因为核心定价表/日志完全由前端 JS 异步渲染，静态 HTML 提取后 `normalized_md` 为 **0 字节**；旧版采集器将其误判为 `HEALTHY`（`consecutive_failures = 0`）：",
        "",
    ]
    if audit["silent_empty_shells"]:
        lines.append("| 信源 ID | 厂商 | 类型 | 原始响应字节 | 提取正文 | 命中次数 |")
        lines.append("|---|---|---|---:|---:|---:|")
        for row in audit["silent_empty_shells"]:
            lines.append(
                f"| `{row['source_id']}` | {row.get('vendor') or '—'} | `{row.get('source_type') or '—'}` | "
                f"{int(row['max_raw_bytes']):,} B | **0 B** | {row['empty_hits']} |"
            )
    else:
        lines.append("_本次审计未发现空壳响应。_")

    lines.extend(
        [
            "",
            "- **根因**：仅依赖 HTTP 状态码判断健康度，忽略了「原始字节 > 0 但结构化正文为空」的 SPA 空壳现象。",
            "- **落地修复**：在 `collector.py` 的 `_fetch_source_content` 增加空壳断言——对 `html_changelog` / `pricing_table` 收到 `HTTP 200` 且原始响应 `>= 200 B` 但正文为空时主动抛出 `SPA/JS empty shell detected` 异常，触发显性降级告警或交由 Headless/备用源接管。",
            "",
            "### Bad Case 2：官网文档 URL 迁移 404 与 TLS 协议异常",
            "",
        ]
    )
    if audit["failing_sources"]:
        lines.append("| 信源 ID | 厂商 | 连续失败 | 真实报错摘要 |")
        lines.append("|---|---|---:|---|")
        for f in audit["failing_sources"]:
            err = f["last_error"].replace("\n", " ")[:120]
            lines.append(f"| `{f['id']}` | {f['vendor']} | {f['consecutive_failures']} | `{err}` |")
    else:
        lines.append("_当前无持续失败源。_")

    lines.extend(
        [
            "",
            "- **工程启示**：文档站 URL 迁移（如 Perplexity/AWS/Azure 文档路径变更）和状态页 TLS EOF 在生产中高频发生，单靠人工维护不可持续，必须用 `consecutive_failures` 熔断指标 + 可观测健康面板暴露给维护者。",
            "",
            "### Bad Case 3：反爬/SPA 与 GitHub API 限流的真实降级验证",
            "",
            f"- **Cloudflare / SPA 降级生效（{len(audit['fallback_rss_sources'])} 源）**："
            + (", ".join(f"`{x['id']}`" for x in audit["fallback_rss_sources"]) or "无"),
            f"- **GitHub 60/hr 限流降级 `github_atom`（{len(audit['github_atom_sources'])} 源）**："
            + (", ".join(f"`{x['id']}`" for x in audit["github_atom_sources"][:12]) + (" 等" if len(audit["github_atom_sources"]) > 12 else "")),
            "",
            "### Bad Case 4：真实抓取文本触发 L2 规则误报与错分（已回流 L4 回归集）",
            "",
        ]
    )
    if audit["suspicious_events"]:
        for idx, ev in enumerate(audit["suspicious_events"], start=1):
            lines.append(
                f"{idx}. **`{ev['vendor']}`**（原判 `{ev['severity']} / {ev['change_type']}`）`{ev['title']}`  \n"
                f"   - 真实摘录：{ev['summary_excerpt']}  \n"
                f"   - 复盘诊断：{ev['diagnosis']}"
            )
    else:
        lines.append("_当前库中未检出规则误报样本。_")

    lines.extend(
        [
            "",
            "- **落地修复**：",
            "  1. 在 `llm_client.py` 扩展真实噪音规则（过滤 GitHub Issue `Preflight Checklist` 模板、门户通用标语 `Keep up with the latest releases...`、纯货币切换器 `USD ($) EUR (€)` 以及 Cloudflare `Just a moment` 拦截页）；",
            "  2. 新增上游服务状态故障识别分支（`elevated errors` / `delays in the arrival` / `service outage` → `P1 / security` 可用性通告，不再误落入 `P2 product_feature`）；",
            "  3. 将 5 个真实翻车案例固化写入 `eval/real_world_hard_cases.jsonl`（`rw-011` ~ `rw-015`），纳入 L4 回归测试防止回退。",
            "",
            "## 3. 持续多天积累真实观测的运行方式",
            "",
            "```powershell",
            "# 每天在本地运行一次（或在后台跑 run_local.py 3~5 天），持续追加真实抓取快照并刷新本报告：",
            "$env:PYTHONPATH = 'services/python-agent/src'",
            "python -m radar_agent.l4.live_audit --collect --db data/radar_local.db",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit real live crawls and export production Bad Cases report")
    parser.add_argument("--db", type=Path, default=Path("data/radar_local.db"), help="Path to local SQLite DB")
    parser.add_argument("--collect", action="store_true", help="Run a fresh live collection pass before auditing")
    parser.add_argument("--analyze-only", action="store_true", help="Analyze existing DB without network calls")
    parser.add_argument("--sources", default="", help="Optional comma-separated source IDs when using --collect")
    parser.add_argument("--out-json", type=Path, default=None, help="Output audit JSON path")
    parser.add_argument("--out-md", type=Path, default=None, help="Output Markdown path (default: docs/LIVE_BAD_CASES.md)")
    args = parser.parse_args()

    if args.collect and not args.analyze_only:
        engine = RadarGatewayEngine(db_path=args.db, bootstrap=False, enable_scheduler_thread=False)
        source_ids = [s.strip() for s in args.sources.split(",") if s.strip()] or None
        res = engine.run_collection(mode="live", source_ids=source_ids, trigger="live_audit")
        print(f"Live collection completed: {json.dumps(res, ensure_ascii=False)}")

    audit = audit_sqlite_db(args.db)
    root = _project_root()
    json_path = args.out_json or (root / "eval" / "live_audit_report.json")
    md_path = args.out_md or (root / "docs" / "LIVE_BAD_CASES.md")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_live_bad_cases_md(audit), encoding="utf-8")

    # Also append compact summary to longitudinal audit history JSONL
    hist_path = root / "eval" / "live_audit_history.jsonl"
    with hist_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"audited_at": audit["audited_at"], **audit["summary"]}, ensure_ascii=False) + "\n")

    print(f"Saved live audit reports:\n  JSON: {json_path}\n  MD:   {md_path}\n  HIST: {hist_path}")


if __name__ == "__main__":
    main()
