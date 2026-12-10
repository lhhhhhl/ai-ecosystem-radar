from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from radar_agent.l2.llm_client import _CVE_RE, canonicalize_entity
from radar_agent.models.schemas import (
    CanonicalEvent,
    ChangeType,
    DiffChunk,
    ProvenanceAnchor,
    TemporalContext,
    TemporalPoint,
    TriageResult,
)

# Pre-seeded realistic historical baseline snapshots for Temporal Memory trend comparison
INITIAL_HISTORICAL_TIMELINE: dict[tuple[str, str], list[TemporalPoint]] = {
    ("deepseek", "deepseek-chat"): [
        TemporalPoint(date="2025-12-26", label="DeepSeek-V3 上线初期定价", metric_value="$0.27 / $1.10 per 1M"),
        TemporalPoint(date="2026-02-26", label="新增夜间错峰 50% 折扣", metric_value="$0.135 / $0.55 (off-peak)"),
    ],
    ("openai", "gpt-4-turbo"): [
        TemporalPoint(date="2025-09-15", label="OpenAI 推荐迁移至 gpt-4o / gpt-4.1", metric_value="Legacy status"),
        TemporalPoint(date="2026-04-01", label="标记 gpt-4-turbo 为 Deprecated", metric_value="Deprecation notice"),
    ],
    ("anthropic", "claude-3.5-sonnet"): [
        TemporalPoint(date="2025-10-22", label="Claude 3.5 Sonnet v2 发布", metric_value="$3.00 / $15.00 per 1M"),
        TemporalPoint(date="2026-03-10", label="Prompt Caching 命中折扣扩展至 90%", metric_value="Cache read $0.30/1M"),
    ],
    ("mcp", "mcp"): [
        TemporalPoint(date="2025-03-26", label="引入 Streamable HTTP 传输规范", metric_value="Spec 2025-03-26"),
        TemporalPoint(date="2025-06-18", label="新增 OAuth 2.1 资源服务器鉴权", metric_value="Spec 2025-06-18"),
    ],
    ("cursor", "cursor"): [
        TemporalPoint(date="2025-06-16", label="Pro 套餐从 500 Fast Requests 切向额度制", metric_value="$20/mo usage pool"),
        TemporalPoint(date="2026-01-12", label="推出 Ultra $200/mo 高频 Agent 套餐", metric_value="$200/mo Ultra"),
    ],
    ("vllm", "vllm"): [
        TemporalPoint(date="2025-08-01", label="V1 Engine 成为默认推理引擎", metric_value="v0.10.0"),
        TemporalPoint(date="2026-02-18", label="宣布 V0 Engine 将在下个主版本移除", metric_value="v0.12.0"),
    ],
    ("google", "gemini-2.5-pro"): [
        TemporalPoint(date="2025-11-10", label="Gemini 2.5 Pro 开放 2M 上下文计费阶梯", metric_value="$1.25 / $10.00 (<=200k)"),
        TemporalPoint(date="2026-03-05", label="上线隐式 Context Caching 自动抵扣", metric_value="75% cache discount"),
    ],
    ("aliyun", "qwen-plus"): [
        TemporalPoint(date="2025-12-01", label="通义千问 Qwen-Plus 年度降价", metric_value="¥0.0008 / 千Tokens"),
        TemporalPoint(date="2026-04-15", label="百炼推出 Batch 批处理半价调用", metric_value="50% batch discount"),
    ],
    ("langchain", "langgraph"): [
        TemporalPoint(date="2025-10-18", label="LangGraph v0.3 引入 interrupt() 人机协同原语", metric_value="v0.3.0"),
        TemporalPoint(date="2026-03-22", label="LangGraph v0.4 升级 Checkpoint 序列化协议", metric_value="v0.4.0"),
    ],
    ("litellm", "litellm"): [
        TemporalPoint(date="2026-01-20", label="LiteLLM Proxy 统一支持 Anthropic/OpenAI Prompt Caching 路由", metric_value="v1.61.0"),
    ],
    ("volcengine", "doubao-1.5-pro"): [
        TemporalPoint(date="2025-11-20", label="火山方舟 Doubao-1.5-Pro 上线企业并发包", metric_value="¥0.0008 / 千Tokens"),
        TemporalPoint(date="2026-03-18", label="豆包 1.5 Pro 32K 推出推理批处理半价", metric_value="50% batch discount"),
    ],
    ("openai", "gpt-4o"): [
        TemporalPoint(date="2025-08-06", label="gpt-4o-2024-08-06 输入降价 50%", metric_value="$2.50 / $10.00 per 1M"),
        TemporalPoint(date="2026-02-10", label="OpenAI 开放 GPT-4o 隐式 Prompt Caching 50% 折扣", metric_value="Cache read $1.25/1M"),
    ],
    ("anthropic", "claude-code"): [
        TemporalPoint(date="2025-09-30", label="Claude Code 支持 MCP Servers 与 Hook 扩展", metric_value="v1.0.24"),
        TemporalPoint(date="2026-04-02", label="新增 Subagent 并发与权限沙箱策略", metric_value="v1.1.0"),
    ],
    ("anthropic", "claude-3-opus"): [
        TemporalPoint(date="2025-07-01", label="Claude 3 Opus 标记为 Legacy，推荐迁移至 Claude 4 Opus", metric_value="$15.00 / $75.00"),
    ],
    ("dify", "dify"): [
        TemporalPoint(date="2026-01-10", label="Dify v1.0 插件市场架构重构", metric_value="v1.0.0"),
    ],
    ("ollama", "ollama"): [
        TemporalPoint(date="2026-02-05", label="Ollama 支持结构化输出与并发 KV Cache 调度", metric_value="v0.6.0"),
    ],
    ("perplexity", "sonar-pro"): [
        TemporalPoint(date="2026-01-28", label="Perplexity Sonar Pro API 开放实时搜索引用分级计费", metric_value="$3.00 / $15.00 per 1M"),
    ],
    ("bytedance", "coze"): [
        TemporalPoint(date="2026-02-14", label="扣子 Coze 专业版引入资源点按量阶梯计费", metric_value="资源点包月"),
    ],
}


def _token_set(text: str) -> set[str]:
    lower = text.lower()
    tokens = set(re.findall(r"[a-z0-9]{2,}", lower))
    for zh_run in re.findall(r"[\u4e00-\u9fff]+", lower):
        if len(zh_run) == 1:
            tokens.add(zh_run)
        else:
            for i in range(len(zh_run) - 1):
                tokens.add(zh_run[i : i + 2])
    return tokens


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class TemporalMemoryStore:
    """Tracks per-entity timeline snapshots (DB-backed when store is provided) and 72-hour cross-source clustering."""

    def __init__(
        self,
        cluster_window_hours: int = 72,
        store: Any | None = None,
        seed_baseline: bool = True,
    ) -> None:
        self.cluster_window = timedelta(hours=cluster_window_hours)
        self.store = store
        self.timelines: dict[tuple[str, str], list[TemporalPoint]] = {}
        self.active_events: list[CanonicalEvent] = []
        if self.store is not None:
            self._hydrate_from_store(seed_baseline=seed_baseline)
        elif seed_baseline:
            self.timelines = {k: list(v) for k, v in INITIAL_HISTORICAL_TIMELINE.items()}

    def _hydrate_from_store(self, seed_baseline: bool = True) -> None:
        assert self.store is not None
        rows = self.store.list_timeline_points()
        if not rows and seed_baseline:
            for (vendor, entity), pts in INITIAL_HISTORICAL_TIMELINE.items():
                for pt in pts:
                    self.store.add_timeline_point(
                        vendor=vendor,
                        entity=entity,
                        event_date=pt.date,
                        label=pt.label,
                        metric_value=pt.metric_value,
                        metric_type=pt.metric_type,
                        origin="seed",
                    )
            rows = self.store.list_timeline_points()
        rebuilt: dict[tuple[str, str], list[TemporalPoint]] = {}
        for row in rows:
            key = (str(row["vendor"]).lower(), str(row["entity"]).lower())
            rebuilt.setdefault(key, []).append(
                TemporalPoint(
                    date=row["event_date"],
                    label=row["label"],
                    metric_value=row.get("metric_value") or None,
                    event_id=row.get("event_id") or None,
                    metric_type=row.get("metric_type") or "general",
                    origin=row.get("origin") or "seed",
                )
            )
        self.timelines = rebuilt

    def reload_from_store(self) -> None:
        if self.store is not None:
            self._hydrate_from_store(seed_baseline=False)

    def query_temporal_context(self, chunk: DiffChunk, triage: TriageResult) -> TemporalContext:
        vendor_key = chunk.vendor.lower().split()[0]
        matched_points: list[TemporalPoint] = []
        matched_entity = triage.entities[0] if triage.entities else vendor_key

        for ent in triage.entities:
            ent_norm = canonicalize_entity(ent)
            pts = self.timelines.get((vendor_key, ent_norm)) or self.timelines.get(
                (vendor_key, ent_norm.replace(" ", "-"))
            )
            if pts:
                matched_points = list(pts)
                matched_entity = ent
                break

        delta_highlight = self._build_delta_highlight(chunk)
        if matched_points:
            last = matched_points[-1]
            trend_summary = (
                f"时间线记忆命中 {len(matched_points)} 条历史快照：上次记录为 {last.date}「{last.label}」"
                f"（{last.metric_value or '状态记录'}）。"
            )
            if delta_highlight:
                trend_summary += f" 本次核心变化：{delta_highlight}。"
            return TemporalContext(
                has_history=True,
                trend_summary=trend_summary,
                delta_highlight=delta_highlight,
                history_points=matched_points[-5:],
            )

        return TemporalContext(
            has_history=False,
            trend_summary=f"首次捕获 {chunk.vendor} / {matched_entity} 的 {triage.change_type} 节点，已建档供后续趋势对比。",
            delta_highlight=delta_highlight,
            history_points=[],
        )

    def record_timeline_point(
        self,
        vendor: str,
        entity: str,
        label: str,
        metric_value: str | None = None,
        *,
        event_id: str | None = None,
        metric_type: str = "general",
        origin: str = "live",
    ) -> None:
        vendor_key = vendor.lower().split()[0]
        entity_key = entity.lower()
        key = (vendor_key, entity_key)
        event_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        clean_label = label[:80]
        pt = TemporalPoint(
            date=event_date,
            label=clean_label,
            metric_value=metric_value,
            event_id=event_id,
            metric_type=metric_type,
            origin=origin,
        )
        self.timelines.setdefault(key, []).append(pt)
        if self.store is not None:
            self.store.add_timeline_point(
                vendor=vendor_key,
                entity=entity_key,
                event_date=event_date,
                label=clean_label,
                metric_value=metric_value,
                event_id=event_id,
                metric_type=metric_type,
                origin=origin,
            )

    def find_matching_cluster(self, chunk: DiffChunk, triage: TriageResult) -> CanonicalEvent | None:
        """Merges cross-source announcements (e.g. Official Pricing + Changelog + GitHub Release) into 1 event."""
        chunk_tokens = _token_set(f"{chunk.section_path} {chunk.after_text}")
        chunk_entities = {canonicalize_entity(e) for e in triage.entities if e}
        chunk_cves = {
            c.lower()
            for c in _CVE_RE.findall(f"{chunk.section_path} {chunk.after_text} {' '.join(chunk_entities)}")
        }
        now = chunk.detected_at

        best_match: CanonicalEvent | None = None
        best_score = 0.0
        vendor_low = chunk.vendor.lower().strip()
        vendor_norm = vendor_low.replace(" ", "-")
        vendor_first = vendor_low.split()[0] if vendor_low else ""
        generic_vendor_tags = {v for v in (vendor_low, vendor_norm, vendor_first) if v}
        chunk_specific = chunk_entities - generic_vendor_tags

        for ev in self.active_events:
            if abs((now - ev.first_seen_at).total_seconds()) > self.cluster_window.total_seconds():
                continue
            if ev.vendor.lower() != chunk.vendor.lower():
                continue
            if not self._compatible_change_type(ev.change_type, triage.change_type):
                continue

            ev_entities = {canonicalize_entity(e) for e in ev.entities if e}
            ev_specific = ev_entities - generic_vendor_tags
            ev_raw_text = " ".join(f"{p.section_path} {p.after_excerpt}" for p in ev.provenance)
            ev_cves = {
                c.lower()
                for c in _CVE_RE.findall(f"{ev.title} {ev.summary} {' '.join(ev_entities)} {ev_raw_text}")
            }
            if chunk_cves and ev_cves and not (chunk_cves & ev_cves):
                continue
            if chunk_specific and ev_specific and not (chunk_specific & ev_specific) and not (chunk_cves & ev_cves):
                continue

            shared_entities = (chunk_entities & ev_entities) | (chunk_cves & ev_cves)
            if not shared_entities:
                continue

            specific_shared = {e for e in shared_entities if e not in generic_vendor_tags}

            # Compare against raw provenance excerpts to avoid Chinese LLM summary dilution on English feeds
            prov_sims = [
                _jaccard(chunk_tokens, _token_set(f"{p.section_path} {p.after_excerpt}"))
                for p in ev.provenance
            ]
            raw_prov_sim = max(prov_sims) if prov_sims else 0.0
            full_sim = _jaccard(chunk_tokens, _token_set(f"{ev.title} {ev.summary} {ev_raw_text}"))
            text_sim = max(raw_prov_sim, full_sim)

            # Prevent merging two completely unrelated events from the same vendor/repo
            same_source = any(p.source_id == chunk.source_id for p in ev.provenance)
            min_sim = 0.28 if same_source else (0.14 if specific_shared else 0.22)
            if text_sim >= min_sim or (not same_source and len(specific_shared) >= 2 and text_sim >= 0.08):
                score = (0.55 if specific_shared else 0.25) + text_sim
                if score > best_score:
                    best_score = score
                    best_match = ev

        return best_match

    def merge_into_event(self, event: CanonicalEvent, chunk: DiffChunk, triage: TriageResult) -> CanonicalEvent:
        anchor = ProvenanceAnchor(
            chunk_id=chunk.chunk_id,
            source_id=chunk.source_id,
            source_name=chunk.source_name,
            source_url=chunk.source_url,
            chunk_type=chunk.chunk_type,
            section_path=chunk.section_path,
            change_op=chunk.change_op,
            before_excerpt=chunk.before_text[:600],
            after_excerpt=chunk.after_text[:600],
            before_line_span=chunk.before_line_span,
            after_line_span=chunk.after_line_span,
            structured_diff=chunk.structured_diff,
        )
        if not any(p.chunk_id == chunk.chunk_id for p in event.provenance):
            event.provenance.append(anchor)
        # Upgrade severity if secondary source carries higher criticality (P0 > P1 > P2)
        rank = {"P0": 3, "P1": 2, "P2": 1, "Noise": 0}
        if rank[triage.severity] > rank[event.severity]:
            event.severity = triage.severity
            event.delivery_status = {
                "P0": "SENT_REALTIME_P0",
                "P1": "QUEUED_DAILY_DIGEST_P1",
                "P2": "ARCHIVED_P2",
            }.get(triage.severity, event.delivery_status)
        delta_hl = self._build_delta_highlight(chunk)
        if delta_hl and not event.temporal_context.delta_highlight:
            event.temporal_context.delta_highlight = delta_hl
            event.temporal_context.trend_summary = (
                f"{event.temporal_context.trend_summary} 跨源补充量化变化：{delta_hl}。"
            ).strip()
        for e in triage.entities:
            canon = canonicalize_entity(e)
            if canon and canon not in event.entities:
                event.entities.append(canon)
        event.merged_source_count = len({p.source_id for p in event.provenance})
        event.llm_cost_usd = round(event.llm_cost_usd + triage.cost_usd, 6)
        return event

    def load_active_events(self, events: list[CanonicalEvent]) -> None:
        """Hydrates clustering window from persisted events on gateway startup."""
        self.active_events = list(events)

    def get_timelines_dict(self) -> dict[str, list[dict[str, object]]]:
        return {
            f"{vendor}:{entity}": [pt.model_dump() for pt in pts]
            for (vendor, entity), pts in sorted(self.timelines.items())
        }

    @staticmethod
    def _compatible_change_type(a: ChangeType, b: ChangeType) -> bool:
        if a == b:
            return True
        compat_groups = [
            {"pricing", "product_feature"},
            {"breaking_change", "deprecation", "release", "product_feature"},
            {"security", "release", "breaking_change"},
        ]
        return any(a in g and b in g for g in compat_groups)

    @staticmethod
    def _build_delta_highlight(chunk: DiffChunk) -> str | None:
        sd = chunk.structured_diff or {}
        parts = []
        if "input_old" in sd and "input_new" in sd:
            pct = sd.get("input_delta_pct")
            pct_str = f" ({pct:+.1f}%)" if isinstance(pct, (int, float)) else ""
            parts.append(f"Input ${sd['input_old']} -> ${sd['input_new']}{pct_str}")
        if "output_old" in sd and "output_new" in sd:
            pct = sd.get("output_delta_pct")
            pct_str = f" ({pct:+.1f}%)" if isinstance(pct, (int, float)) else ""
            parts.append(f"Output ${sd['output_old']} -> ${sd['output_new']}{pct_str}")
        return " | ".join(parts) if parts else None
