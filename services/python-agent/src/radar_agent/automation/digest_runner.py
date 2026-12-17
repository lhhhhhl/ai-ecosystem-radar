"""Zero-server scheduled digest runner for GitHub Actions & local cron (v0.3.0).

Designed for Fork-and-Run usage:
1. Reads a plain YAML watch config (`configs/radar_watch.yaml`)
2. Runs optional live collection against tracked sources
3. Generates a Markdown briefing, a zero-dependency standalone HTML report (GitHub Pages ready),
   a structured JSON summary, and writes to `$GITHUB_STEP_SUMMARY` when running in GitHub Actions
4. Optionally dispatches the briefing to Feishu / DingTalk / Email if webhook/SMTP secrets exist.
"""
from __future__ import annotations

import argparse
import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from radar_agent.gateway.service import RadarGatewayEngine


def load_watch_config(config_path: str | Path | None) -> dict[str, Any]:
    """Load optional YAML watch config for stack profile & digest defaults."""
    if not config_path:
        return {}
    path = Path(config_path)
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return raw if isinstance(raw, dict) else {}


def _render_standalone_html(
    briefing: dict[str, Any],
    events: list[dict[str, Any]],
    deprecations: dict[str, Any],
    collection: dict[str, Any] | None,
) -> str:
    """Render a crisp, zero-external-dependency HTML digest suitable for GitHub Pages."""
    today = html.escape(str(briefing.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d")))
    period_label = html.escape(str(briefing.get("period_label") or "日报"))
    p0_cnt = sum(1 for e in events if e.get("severity") == "P0")
    p1_cnt = sum(1 for e in events if e.get("severity") == "P1")
    rel_cnt = sum(1 for e in events if (e.get("relevance") or {}).get("matched"))
    dep_items = deprecations.get("items") or []

    event_cards: list[str] = []
    for ev in events[:30]:
        sev = str(ev.get("severity") or "P2")
        sev_cls = "p0" if sev == "P0" else ("p1" if sev == "P1" else "p2")
        sev_zh = {"P0": "紧急", "P1": "重要", "P2": "一般"}.get(sev, sev)
        vendor = html.escape(str(ev.get("vendor") or ""))
        title = html.escape(str(ev.get("title") or ""))
        summary = html.escape(str(ev.get("summary") or ""))
        rd_sum = html.escape(str((ev.get("rd_impact") or {}).get("summary") or ""))
        pm_sum = html.escape(str((ev.get("pm_impact") or {}).get("summary") or ""))
        cost_sum = html.escape(str((ev.get("relevance") or {}).get("cost_summary") or ""))
        matched = bool((ev.get("relevance") or {}).get("matched"))
        prov_links = []
        for p in (ev.get("provenance") or [])[:2]:
            url = html.escape(str(p.get("source_url") or ""))
            sname = html.escape(str(p.get("source_name") or "查看原文"))
            if url:
                prov_links.append(f'<a href="{url}" target="_blank" rel="noopener">{sname} ↗</a>')
        cost_html = f'<div class="cost-pill">💰 {cost_sum}</div>' if cost_sum else ""
        rel_badge = '<span class="tag tag-rel">命中关注栈</span>' if matched else ""
        links_html = f'<div class="links">原文来源：{" · ".join(prov_links)}</div>' if prov_links else ""
        event_cards.append(
            f"""<article class="card">
  <div class="card-head">
    <span class="tag tag-{sev_cls}">{sev_zh} · {sev}</span>
    <span class="vendor">{vendor}</span>
    {rel_badge}
  </div>
  <h3>{title}</h3>
  <p class="summary">{summary}</p>
  {cost_html}
  <div class="roles">
    <div><strong>开发建议：</strong>{rd_sum}</div>
    <div><strong>产品影响：</strong>{pm_sum}</div>
  </div>
  {links_html}
</article>"""
        )

    dep_rows: list[str] = []
    for item in dep_items[:12]:
        light = str(item.get("traffic_light") or "YELLOW")
        dot = "🔴" if light == "RED" else ("🟡" if light == "YELLOW" else "🟢")
        vendor = html.escape(str(item.get("vendor") or ""))
        entity = html.escape(str(item.get("entity") or ""))
        deadline = html.escape(str(item.get("deadline") or "待明确"))
        hint = html.escape(str(item.get("migration_hint") or ""))
        dep_rows.append(
            f"<tr><td>{dot}</td><td><strong>{vendor}</strong> · <code>{entity}</code></td><td><code>{deadline}</code></td><td>{hint}</td></tr>"
        )

    dep_section = ""
    if dep_rows:
        dep_section = f"""<section class="panel">
  <h2>⏳ 即将下线与破坏性变更倒计时</h2>
  <div class="table-wrap">
    <table>
      <thead><tr><th>级别</th><th>厂商与依赖</th><th>截止日期</th><th>迁移建议</th></tr></thead>
      <tbody>{''.join(dep_rows)}</tbody>
    </table>
  </div>
</section>"""

    collect_note = ""
    if collection:
        collect_note = (
            f"本次抓取模式：<code>{html.escape(str(collection.get('mode', 'live')))}</code> · "
            f"检查 <code>{collection['sources_checked']}</code> 个来源 · "
            f"失败 <code>{collection['failures']}</code> 个 · "
            f"新增信号 <code>{collection['new_events_created']}</code> 条"
        )
    else:
        collect_note = "离线快照模式（跳过外网抓取）"

    cards_html = "\n".join(event_cards) if event_cards else '<p class="empty">当前时间窗口内暂无新增有效动态。</p>'

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>AI Ecosystem Radar · {period_label}（{today}）</title>
  <style>
    :root {{ --bg:#0e1915; --card:#14251f; --border:#274639; --text:#eff5f1; --muted:#93b0a1; --lime:#d7f67c; --green:#34d399; --p0:#f87171; --p1:#fbbf24; --p2:#94a3b8; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font:15px/1.65 "Microsoft YaHei","PingFang SC",-apple-system,sans-serif; background:var(--bg); color:var(--text); }}
    .wrap {{ max-width:1040px; margin:0 auto; padding:32px 20px 64px; }}
    header {{ border-bottom:1px solid var(--border); padding-bottom:20px; margin-bottom:24px; }}
    .eyebrow {{ color:var(--lime); font:700 12px/1 monospace; letter-spacing:.08em; text-transform:uppercase; }}
    h1 {{ margin:8px 0 6px; font-size:28px; }}
    .meta {{ color:var(--muted); font-size:13px; }}
    .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin:20px 0 28px; }}
    .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:14px 16px; }}
    .kpi span {{ display:block; color:var(--muted); font-size:12px; }}
    .kpi strong {{ font-size:26px; color:var(--lime); font-family:Consolas,monospace; }}
    .panel {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:18px 20px; margin-bottom:24px; }}
    h2 {{ margin:0 0 14px; font-size:18px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:18px 20px; margin-bottom:14px; }}
    .card-head {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:8px; }}
    .card h3 {{ margin:0 0 8px; font-size:17px; }}
    .summary {{ margin:0 0 10px; color:#d2e2d9; }}
    .vendor {{ font-weight:700; color:var(--green); font-size:13px; }}
    .tag {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:700; }}
    .tag-p0 {{ background:#451a1d; color:var(--p0); }}
    .tag-p1 {{ background:#422c0c; color:var(--p1); }}
    .tag-p2 {{ background:#1e293b; color:var(--p2); }}
    .tag-rel {{ background:#1c3a2d; color:var(--lime); border:1px solid #376d55; }}
    .cost-pill {{ display:inline-block; margin-bottom:10px; padding:4px 10px; border-radius:8px; background:#193528; color:var(--lime); font-size:13px; font-weight:600; }}
    .roles {{ display:grid; gap:6px; font-size:13.5px; color:#bfd3c7; border-top:1px solid #203b30; padding-top:10px; }}
    .links {{ margin-top:10px; font-size:12.5px; color:var(--muted); }}
    .links a {{ color:var(--green); text-decoration:none; }}
    .links a:hover {{ text-decoration:underline; }}
    .table-wrap {{ overflow-x:auto; }}
    table {{ width:100%; border-collapse:collapse; font-size:13.5px; }}
    th, td {{ text-align:left; padding:9px 10px; border-bottom:1px solid #223e32; }}
    th {{ color:var(--muted); font-weight:600; }}
    code {{ font-family:Consolas,monospace; background:#10201a; padding:1px 5px; border-radius:4px; }}
    .empty {{ color:var(--muted); }}
    footer {{ margin-top:36px; text-align:center; color:var(--muted); font-size:12.5px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="eyebrow">AI Ecosystem Radar · Zero-Server Digest</div>
      <h1>AI 生态新动态{period_label}（{today}）</h1>
      <div class="meta">{collect_note}</div>
    </header>
    <div class="kpis">
      <div class="kpi"><span>本期收录动态</span><strong>{len(events)}</strong></div>
      <div class="kpi"><span>紧急提醒 (P0)</span><strong>{p0_cnt}</strong></div>
      <div class="kpi"><span>重要提醒 (P1)</span><strong>{p1_cnt}</strong></div>
      <div class="kpi"><span>命中关注栈</span><strong>{rel_cnt}</strong></div>
    </div>
    {dep_section}
    <section>
      <h2>📡 优先动态与三视角行动建议</h2>
      {cards_html}
    </section>
    <footer>由 AI Ecosystem Radar v0.3.0 自动生成 · GitHub Actions 零服务器模式</footer>
  </div>
</body>
</html>
"""


def run_scheduled_digest(
    *,
    db_path: str | Path = "data/radar_actions.db",
    config_path: str | Path | None = "configs/radar_watch.yaml",
    out_dir: str | Path = "dist/digest",
    period: str | None = None,
    style: str | None = None,
    only_relevant: bool | None = None,
    offline: bool = False,
    send_notifications: bool = False,
    max_sources: int | None = None,
    step_summary_path: str | Path | None = None,
) -> dict[str, Any]:
    """Execute one zero-server scheduled run: apply config -> optional collect -> render MD/HTML/JSON -> optional send."""
    cfg = load_watch_config(config_path)
    profile_cfg = cfg.get("profile") if isinstance(cfg.get("profile"), dict) else {}
    digest_cfg = cfg.get("digest") if isinstance(cfg.get("digest"), dict) else {}

    eff_period = period or str(digest_cfg.get("period") or "daily")
    eff_style = style or str(digest_cfg.get("style") or "compact")
    eff_only_rel = (
        bool(only_relevant)
        if only_relevant is not None
        else bool(digest_cfg.get("only_relevant", False))
    )
    eff_max_sources = int(max_sources if max_sources is not None else digest_cfg.get("max_sources", 25))
    if not offline and eff_max_sources <= 0:
        raise ValueError("max_sources must be positive")

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    # The gateway also seeds example history, independently of the demo cards.
    # Only clear it in a newly created live database, never a user's existing DB.
    fresh_live_db = not offline and not Path(db_path).exists()
    engine = RadarGatewayEngine(
        db_path=Path(db_path),
        bootstrap=offline,
        enable_scheduler_thread=False,
        demo_mode=False,
    )
    try:
        if fresh_live_db:
            engine.purge_demo_data()
        if profile_cfg:
            if "entities" not in profile_cfg and ("models" in profile_cfg or "frameworks" in profile_cfg):
                profile_cfg["entities"] = (profile_cfg.get("models") or []) + (profile_cfg.get("frameworks") or [])
            engine.update_stack_profile(profile_cfg)

        collection_res: dict[str, Any] | None = None
        if not offline:
            sources = [s["id"] for s in engine.store.list_sources() if s["enabled"]][:eff_max_sources]
            if not sources:
                raise RuntimeError("No enabled sources for the daily digest")
            collection_res = engine.run_collection(mode="live", source_ids=sources)
            checked, failed = collection_res["sources_checked"], collection_res["failures"]
            if not checked or failed >= checked:
                raise RuntimeError(f"No sources collected successfully ({failed}/{checked} failed)")

        briefing = engine.generate_briefing(
            only_relevant=eff_only_rel,
            severity="ALL",
            period=eff_period,
            style=eff_style,
        )
        events = engine.list_annotated_events(
            only_relevant=eff_only_rel,
            pin_relevant=True,
            limit=40,
        )
        deprecations = engine.get_deprecation_calendar()

        delivery_res: dict[str, Any] | None = None
        if send_notifications:
            has_channel = any(
                [
                    engine.dispatcher.feishu_webhook_url,
                    engine.dispatcher.generic_webhook_url,
                    engine.dispatcher.smtp_host,
                ]
            )
            if has_channel:
                delivery_res = engine.send_briefing(
                    only_relevant=eff_only_rel,
                    severity="ALL",
                    period=eff_period,
                    style=eff_style,
                )
            else:
                delivery_res = {"skipped": True, "reason": "No webhook or SMTP secret configured"}

        md_file = out_path / "daily-briefing.md"
        html_file = out_path / "index.html"
        json_file = out_path / "summary.json"

        md_file.write_text(briefing["markdown"] + "\n", encoding="utf-8")
        html_file.write_text(
            _render_standalone_html(briefing, events, deprecations, collection_res),
            encoding="utf-8",
        )

        summary = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "date": briefing["date"],
            "period": briefing["period"],
            "total_events": briefing["total_events"],
            "relevant_events": briefing["relevant_events"],
            "deprecation_count": len(deprecations.get("items") or []),
            "offline": offline,
            "collection": collection_res,
            "delivery": delivery_res,
            "artifacts": {
                "markdown": str(md_file),
                "html": str(html_file),
                "json": str(json_file),
            },
        }
        json_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

        summary_target = step_summary_path or os.getenv("GITHUB_STEP_SUMMARY")
        if summary_target:
            with Path(summary_target).open("a", encoding="utf-8") as fh:
                if collection_res:
                    fh.write(f"本次检查 {checked} 个来源，成功 {checked - failed} 个，失败 {failed} 个，"
                             f"新增 {collection_res['new_events_created']} 条动态。\n\n")
                    if collection_res.get("errors"):
                        ids = "、".join(e["source_id"] for e in collection_res["errors"])
                        fh.write(f"未能读取的来源为 {ids}。\n\n")
                fh.write(briefing["markdown"] + "\n\n")

        return summary
    finally:
        engine.store.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run AI Ecosystem Radar zero-server scheduled digest.")
    parser.add_argument("--db", default=os.getenv("RADAR_LOCAL_DB") or "data/radar_actions.db")
    parser.add_argument("--config", default="configs/radar_watch.yaml", help="Watch config YAML path")
    parser.add_argument("--out-dir", default="dist/digest", help="Output directory for MD/HTML/JSON reports")
    parser.add_argument("--period", choices=["daily", "weekly", "all"], default=None)
    parser.add_argument("--style", choices=["compact", "full"], default=None)
    parser.add_argument("--only-relevant", action="store_true", default=None)
    parser.add_argument("--offline", action="store_true", help="Skip outbound live crawl (use existing/bootstrap data)")
    parser.add_argument("--send", action="store_true", help="Push briefing via Feishu/DingTalk/Email if configured")
    parser.add_argument("--max-sources", type=int, default=None, help="Cap live sources fetched per run")
    args = parser.parse_args(argv)

    result = run_scheduled_digest(
        db_path=args.db,
        config_path=args.config,
        out_dir=args.out_dir,
        period=args.period,
        style=args.style,
        only_relevant=args.only_relevant,
        offline=args.offline,
        send_notifications=args.send,
        max_sources=args.max_sources,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
