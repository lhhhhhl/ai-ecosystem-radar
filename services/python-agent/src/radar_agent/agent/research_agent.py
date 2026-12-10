"""Bounded Multi-Step ReAct Research Agent for AI Ecosystem Radar (v0.4.0).

Supports:
1. Native OpenAI-compatible Function Calling ReAct loop (max_steps=5) with 1-turn
   self-correction when the mandatory Grounding verifier catches ungrounded claims.
2. Deterministic multi-step planner fallback (zero API cost) for offline evaluation,
   unit tests, and the public ModelScope Studio Demo — producing full structured
   Tool Trace steps, Hybrid RRF citations, and 0-hallucination verification.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from radar_agent.agent.hybrid_rag import HybridKnowledgeRetriever, build_knowledge_corpus
from radar_agent.gateway.intelligence import (
    build_deprecation_calendar,
    build_timeline_trends,
    compare_model_alternatives,
)
from radar_agent.l4.grounding import check_attribution_grounding

_IN_MTOK_RE = re.compile(r"(?:输入|in(?:put)?)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*[mM]", re.IGNORECASE)
_OUT_MTOK_RE = re.compile(r"(?:输出|out(?:put)?)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*[mM]", re.IGNORECASE)
_SLASH_MTOK_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[mM]\s*/\s*(\d+(?:\.\d+)?)\s*[mM]", re.IGNORECASE)
_CACHE_PCT_RE = re.compile(r"(?:缓存|cache)[^\d]{0,8}(\d{1,2}(?:\.\d+)?)\s*%", re.IGNORECASE)

_COST_COMPARE_KEYWORDS = (
    "比价", "替代", "平替", "换用", "换谁", "省钱", "省多少", "月费", "月度", "划算",
    "便宜", "成本对比", "compare", "cheaper", "alternative", "monthly cost",
)
_DEPRECATION_KEYWORDS = (
    "下线", "废弃", "停服", "弃用", "破坏", "兼容", "风险", "倒计时", "迁移", "回归",
    "deprecation", "deprecated", "breaking", "sunset", "shutdown", "regression",
)
_TIMELINE_KEYWORDS = (
    "历史", "趋势", "演进", "之前", "过往", "调价记录", "复盘", "timeline", "history", "trend",
)

_VENDOR_ALIASES: tuple[tuple[str, str], ...] = (
    ("openai", "OpenAI"),
    ("gpt", "OpenAI"),
    ("deepseek", "DeepSeek"),
    ("深度求索", "DeepSeek"),
    ("anthropic", "Anthropic"),
    ("claude", "Anthropic"),
    ("google", "Google"),
    ("gemini", "Google"),
    ("通义", "Aliyun Bailian"),
    ("千问", "Aliyun Bailian"),
    ("百炼", "Aliyun Bailian"),
    ("qwen", "Aliyun Bailian"),
    ("豆包", "Volcengine Ark"),
    ("doubao", "Volcengine Ark"),
    ("vllm", "vLLM"),
    ("litellm", "LiteLLM"),
    ("dify", "Dify"),
    ("langgraph", "LangChain"),
)

OPENAI_AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "hybrid_search_kb",
            "description": "Search Radar knowledge base (events, model catalog, timelines, snapshots) using BM25 + Vector RRF hybrid retrieval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query in Chinese or English"},
                    "top_k": {"type": "integer", "default": 6},
                    "kind_filter": {"type": "string", "enum": ["", "event", "catalog", "timeline", "snapshot"], "default": ""},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_model_costs",
            "description": "Calculate monthly API cost of a baseline model and rank cheaper alternatives given monthly M tokens and cache hit ratio.",
            "parameters": {
                "type": "object",
                "properties": {
                    "model_id": {"type": "string"},
                    "in_mtok": {"type": "number", "default": 200},
                    "out_mtok": {"type": "number", "default": 50},
                    "cache_hit_ratio": {"type": "number", "default": 0.3},
                    "same_tier_only": {"type": "boolean", "default": True},
                },
                "required": ["model_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_deprecations",
            "description": "List upcoming model shutdowns, deprecations, and breaking SDK deadlines with countdown days and migration hints.",
            "parameters": {
                "type": "object",
                "properties": {
                    "vendor": {"type": "string", "default": ""},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_vendor_timeline",
            "description": "Retrieve persisted historical pricing and version evolution timeline points for a vendor.",
            "parameters": {
                "type": "object",
                "properties": {
                    "vendor": {"type": "string", "default": ""},
                },
            },
        },
    },
]


def _extract_usage_params(question: str) -> tuple[float, float, float]:
    in_mtok, out_mtok, cache_ratio = 200.0, 50.0, 0.3
    m_in = _IN_MTOK_RE.search(question)
    m_out = _OUT_MTOK_RE.search(question)
    if m_in:
        in_mtok = float(m_in.group(1))
    if m_out:
        out_mtok = float(m_out.group(1))
    if not m_in and not m_out:
        m_slash = _SLASH_MTOK_RE.search(question)
        if m_slash:
            in_mtok = float(m_slash.group(1))
            out_mtok = float(m_slash.group(2))
    m_cache = _CACHE_PCT_RE.search(question)
    if m_cache:
        cache_ratio = max(0.0, min(0.95, float(m_cache.group(1)) / 100.0))
    return in_mtok, out_mtok, cache_ratio


def _detect_target_model(question: str, catalog: list[dict[str, Any]]) -> str | None:
    low = question.lower()
    # Match longest catalog model_id first
    sorted_models = sorted(catalog, key=lambda m: len(str(m.get("model_id", ""))), reverse=True)
    for m in sorted_models:
        mid = str(m.get("model_id") or "").lower()
        dname = str(m.get("display_name") or "").lower()
        if mid and mid in low:
            return str(m["model_id"])
        if dname and len(dname) >= 4 and dname in low:
            return str(m["model_id"])
    return None


def _detect_vendors(question: str) -> list[str]:
    low = question.lower()
    found: list[str] = []
    for kw, canonical in _VENDOR_ALIASES:
        if kw in low and canonical not in found:
            found.append(canonical)
    return found


class RadarResearchAgent:
    """Bounded ReAct Research Agent backed by HybridKnowledgeRetriever + Radar intelligence tools."""

    def __init__(
        self,
        *,
        events: list[dict[str, Any]],
        catalog: list[dict[str, Any]],
        timeline_points: list[dict[str, Any]],
        snapshots: list[dict[str, Any]] | None = None,
        llm_client: Any = None,
        max_steps: int = 5,
    ) -> None:
        self.events = events
        self.catalog = catalog
        self.timeline_points = timeline_points
        self.snapshots = snapshots or []
        self.llm_client = llm_client
        self.max_steps = max(2, min(8, int(max_steps)))
        self.corpus = build_knowledge_corpus(
            events=events,
            catalog=catalog,
            timeline_points=timeline_points,
            snapshots=self.snapshots,
        )
        self.retriever = HybridKnowledgeRetriever(self.corpus)

    def _exec_tool(self, name: str, args: dict[str, Any]) -> tuple[Any, str, list[str]]:
        """Execute a single internal tool and return (raw_result, human_summary, evidence_texts)."""
        if name == "hybrid_search_kb":
            q = str(args.get("query") or "")
            top_k = max(1, min(12, int(args.get("top_k", 6))))
            kind_filter = str(args.get("kind_filter") or "")
            hits = self.retriever.search(q, top_k=top_k, strategy="hybrid_rrf", kind_filter=kind_filter)
            ev_texts = [f"{h['title']} {h['excerpt']} {h['date']}" for h in hits]
            summary = f"混合检索（BM25 + 向量 RRF）命中 {len(hits)} 条证据" + (
                f"（Top1: {hits[0]['title']}）" if hits else ""
            )
            return hits, summary, ev_texts

        if name == "compare_model_costs":
            model_id = str(args.get("model_id") or "gpt-4o")
            in_mtok = float(args.get("in_mtok", 200.0))
            out_mtok = float(args.get("out_mtok", 50.0))
            cache_hit = float(args.get("cache_hit_ratio", 0.3))
            same_tier = bool(args.get("same_tier_only", True))
            cmp_res = compare_model_alternatives(
                self.catalog,
                model_id,
                in_mtok=in_mtok,
                out_mtok=out_mtok,
                cache_hit_ratio=cache_hit,
                same_tier_only=same_tier,
            )
            target = cmp_res.get("target") or {}
            alts = [a for a in (cmp_res.get("alternatives") or []) if float(a.get("monthly_savings_usd") or 0) > 0][:3]
            alt_bits = [
                f"{a['model_id']} (${a['est_monthly_cost_usd']:.2f}/月，省 ${a['monthly_savings_usd']:.2f} / -{a['savings_pct']}%)"
                for a in alts
            ]
            summary = (
                f"基准 {target.get('model_id', model_id)} 月费 ${target.get('est_monthly_cost_usd', 0):.2f}；"
                + ("更省替代：" + "；".join(alt_bits) if alt_bits else "已是当前档位最低价")
            )
            ev_texts = [
                f"{target.get('model_id')} ${target.get('input_per_mtok')} ${target.get('output_per_mtok')} ${target.get('est_monthly_cost_usd'):.2f}"
            ]
            for a in alts:
                ev_texts.append(
                    f"{a['model_id']} ${a['input_per_mtok']} ${a['output_per_mtok']} ${a['est_monthly_cost_usd']:.2f} ${a['monthly_savings_usd']:.2f}"
                )
            return cmp_res, summary, ev_texts

        if name == "check_deprecations":
            vendor = str(args.get("vendor") or "").strip().lower()
            cal = build_deprecation_calendar(self.events, self.catalog)
            items = cal.get("items") or []
            if vendor:
                filtered = [i for i in items if vendor in str(i.get("vendor", "")).lower()]
                if filtered:
                    items = filtered
            ev_texts = [
                f"{i['vendor']} {i['entity']} {i['title']} {i['deadline']} {i.get('migration_hint', '')}"
                for i in items
            ]
            summary = f"检出 {len(items)} 条下线/破坏性变更倒计时" + (
                f"（最紧急：{items[0]['vendor']} {items[0]['entity']} 截止 {items[0]['deadline']}）" if items else ""
            )
            return {"summary": cal.get("summary", {}), "items": items}, summary, ev_texts

        if name == "get_vendor_timeline":
            vendor = str(args.get("vendor") or "").strip()
            trends = build_timeline_trends(self.timeline_points, vendor=vendor, limit=15)
            series = trends.get("series") or []
            ev_texts = []
            for s in series:
                for pt in s.get("points") or []:
                    ev_texts.append(f"{s['vendor']} {s['entity']} {pt['event_date']} {pt['label']} {pt.get('metric_value', '')}")
            summary = f"拉取到 {len(series)} 条持久化演进时间线（共 {sum(s['point_count'] for s in series)} 个历史节点）"
            return trends, summary, ev_texts

        raise ValueError(f"Unknown agent tool: {name}")

    def _build_citations(self, retrieved_hits: list[dict[str, Any]], top_k: int) -> list[dict[str, Any]]:
        seen: set[str] = set()
        citations: list[dict[str, Any]] = []
        for h in retrieved_hits:
            did = str(h.get("doc_id") or "")
            if did in seen:
                continue
            seen.add(did)
            citations.append(
                {
                    "index": len(citations) + 1,
                    "kind": h["kind"],
                    "title": h["title"],
                    "vendor": h["vendor"],
                    "source_name": h["source_name"],
                    "source_url": h["source_url"],
                    "date": h["date"],
                    "event_id": h["event_id"],
                    "score": h["score"],
                    "bm25_rank": h.get("bm25_rank"),
                    "vector_rank": h.get("vector_rank"),
                    "retrieval_strategy": h.get("retrieval_strategy", "hybrid_rrf"),
                    "excerpt": h["excerpt"],
                }
            )
            if len(citations) >= top_k:
                break
        return citations

    def _try_live_react(
        self,
        question: str,
        *,
        top_k: int,
    ) -> dict[str, Any] | None:
        """Run genuine OpenAI-compatible Function Calling ReAct loop with 1-turn grounding self-correction."""
        if self.llm_client is None or not getattr(self.llm_client, "live_llm_enabled", False):
            return None

        headers = {
            "Authorization": f"Bearer {self.llm_client.api_key}",
            "Content-Type": "application/json",
        }
        model_name = getattr(self.llm_client, "strong_model", None) or getattr(self.llm_client, "light_model", "")
        system_prompt = (
            "你是 AI Ecosystem Radar 的自主调研 Agent。你必须先调用工具获取真实证据，再给出简洁中文结论。\n"
            "硬性规则：\n"
            "1) 严禁编造任何工具观察结果中未出现的价格、日期或版本号；\n"
            "2) 关键结论尽量用 [1][2] 标出证据编号；\n"
            "3) 如果涉及费用对比，务必调用 compare_model_costs 精确计算，不要心算。"
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": question},
        ]
        tool_trace: list[dict[str, Any]] = []
        evidence_texts: list[str] = []
        retrieved_hits: list[dict[str, Any]] = []
        final_answer = ""

        try:
            with httpx.Client(timeout=25.0) as client:
                for step_idx in range(1, self.max_steps):
                    payload = {
                        "model": model_name,
                        "temperature": 0.1,
                        "messages": messages,
                        "tools": OPENAI_AGENT_TOOLS,
                        "tool_choice": "auto",
                    }
                    resp = client.post(f"{self.llm_client.base_url}/chat/completions", headers=headers, json=payload)
                    resp.raise_for_status()
                    choice_msg = resp.json()["choices"][0]["message"]
                    tool_calls = choice_msg.get("tool_calls") or []

                    if not tool_calls:
                        final_answer = str(choice_msg.get("content") or "").strip()
                        break

                    messages.append(choice_msg)
                    for tc in tool_calls[:3]:
                        fn = tc.get("function") or {}
                        tname = str(fn.get("name") or "")
                        try:
                            targs = json.loads(fn.get("arguments") or "{}")
                        except Exception:
                            targs = {}
                        t0 = time.perf_counter()
                        raw_res, obs_sum, evs = self._exec_tool(tname, targs)
                        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                        evidence_texts.extend(evs)
                        if tname == "hybrid_search_kb" and isinstance(raw_res, list):
                            retrieved_hits.extend(raw_res)
                        tool_trace.append(
                            {
                                "step": len(tool_trace) + 1,
                                "thought": str(choice_msg.get("content") or f"调用 {tname} 获取决策证据").strip()[:160],
                                "tool": tname,
                                "arguments": targs,
                                "observation_summary": obs_sum,
                                "duration_ms": dur_ms,
                            }
                        )
                        compact_tool_json = json.dumps(raw_res, ensure_ascii=False)[:3500]
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.get("id", f"call_{step_idx}"),
                                "content": compact_tool_json,
                            }
                        )

                if not final_answer:
                    return None

                # Ensure we always have Hybrid RAG citations for UI traceability
                if not retrieved_hits:
                    retrieved_hits = self.retriever.search(question, top_k=top_k, strategy="hybrid_rrf")
                    evidence_texts.extend(f"{h['title']} {h['excerpt']}" for h in retrieved_hits)

                # Mandatory final step: Grounding fact-check + 1-turn self-correction if needed
                t0 = time.perf_counter()
                grounding = check_attribution_grounding(generated_texts=[final_answer], evidence_texts=evidence_texts)
                if not grounding["grounded"]:
                    bad_claims = ", ".join(c["claim"] for c in grounding["ungrounded_claims"][:5])
                    messages.append({"role": "assistant", "content": final_answer})
                    messages.append(
                        {
                            "role": "user",
                            "content": f"事实核查发现以下数字/日期/版本号在证据中未出现：{bad_claims}。请删除或修正为证据原值后重写简洁中文回答。",
                        }
                    )
                    retry_resp = client.post(
                        f"{self.llm_client.base_url}/chat/completions",
                        headers=headers,
                        json={"model": model_name, "temperature": 0.0, "messages": messages},
                    )
                    retry_resp.raise_for_status()
                    final_answer = str(retry_resp.json()["choices"][0]["message"].get("content") or final_answer).strip()
                    grounding = check_attribution_grounding(generated_texts=[final_answer], evidence_texts=evidence_texts)

                tool_trace.append(
                    {
                        "step": len(tool_trace) + 1,
                        "thought": "对最终回答中的价格、日期与版本号执行原文事实核查，防幻觉兜底。",
                        "tool": "verify_answer_grounding",
                        "arguments": {"evidence_count": len(evidence_texts)},
                        "observation_summary": (
                            f"事实核查通过（{grounding['status']}，0 例未溯源声明）"
                            if grounding["grounded"]
                            else f"检出 {len(grounding['ungrounded_claims'])} 处未溯源声明"
                        ),
                        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }
                )

                citations = self._build_citations(retrieved_hits, top_k)
                return {
                    "question": question,
                    "answer": final_answer,
                    "citations": citations,
                    "mode": f"react_agent:live_llm:{model_name}",
                    "steps_used": len(tool_trace),
                    "tool_trace": tool_trace,
                    "grounding": grounding,
                    "retrieval_diagnostics": {
                        "strategy": "hybrid_rrf",
                        "corpus_size": len(self.corpus),
                        "citations_count": len(citations),
                    },
                }
        except Exception:
            return None

    def run(self, question: str, *, top_k: int = 6, use_live_llm: bool = True) -> dict[str, Any]:
        """Run the bounded multi-step ReAct Research Agent and return answer + citations + tool_trace."""
        q = (question or "").strip()
        if not q:
            return {
                "question": "",
                "answer": "请输入想查询的问题，例如：GPT-4o 每月 200M/50M 换谁最省钱？近期有哪些下线风险？",
                "citations": [],
                "mode": "react_agent:empty",
                "steps_used": 0,
                "tool_trace": [],
                "grounding": {"grounded": True, "status": "GROUNDED", "ungrounded_claims": []},
                "retrieval_diagnostics": {"strategy": "hybrid_rrf", "corpus_size": len(self.corpus), "citations_count": 0},
            }

        if use_live_llm:
            live_res = self._try_live_react(q, top_k=top_k)
            if live_res is not None:
                return live_res

        # Deterministic multi-step ReAct planner (zero API cost, transparent tool trace)
        q_low = q.lower()
        target_model = _detect_target_model(q, self.catalog)
        vendors = _detect_vendors(q)
        wants_cost = (
            any(k in q_low for k in _COST_COMPARE_KEYWORDS)
            or bool(_IN_MTOK_RE.search(q) or _SLASH_MTOK_RE.search(q))
            or ("对比" in q_low and ("价格" in q_low or "单价" in q_low or "费用" in q_low))
        )
        wants_dep = any(k in q_low for k in _DEPRECATION_KEYWORDS)
        wants_timeline = any(k in q_low for k in _TIMELINE_KEYWORDS)

        tool_trace: list[dict[str, Any]] = []
        evidence_texts: list[str] = []
        sections: list[str] = []
        retrieved_hits: list[dict[str, Any]] = []

        # Step 1: Always run Hybrid BM25 + Vector RRF retrieval over unified knowledge corpus
        t0 = time.perf_counter()
        hits, obs_sum, evs = self._exec_tool("hybrid_search_kb", {"query": q, "top_k": top_k})
        dur = round((time.perf_counter() - t0) * 1000.0, 2)
        retrieved_hits.extend(hits)
        evidence_texts.extend(evs)
        tool_trace.append(
            {
                "step": len(tool_trace) + 1,
                "thought": "先用 BM25 + 向量 RRF 混合检索知识库（事件、模型价目表、时间线、快照），定位直接证据。",
                "tool": "hybrid_search_kb",
                "arguments": {"query": q, "top_k": top_k},
                "observation_summary": obs_sum,
                "duration_ms": dur,
            }
        )

        # Step 2 (conditional): Model monthly cost comparison & cheaper alternatives
        if wants_cost and (target_model or any(v in ("OpenAI", "Anthropic", "DeepSeek", "Google", "Aliyun Bailian") for v in vendors)):
            in_mtok, out_mtok, cache_ratio = _extract_usage_params(q)
            base_model = target_model or ("gpt-4o" if "OpenAI" in vendors else "deepseek-chat")
            same_tier = "同档位" in q or "旗舰" in q or "平替" in q or "替代" in q
            t0 = time.perf_counter()
            cmp_args = {
                "model_id": base_model,
                "in_mtok": in_mtok,
                "out_mtok": out_mtok,
                "cache_hit_ratio": cache_ratio,
                "same_tier_only": same_tier,
            }
            cmp_res, obs_sum, evs = self._exec_tool("compare_model_costs", cmp_args)
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            evidence_texts.extend(evs)
            tool_trace.append(
                {
                    "step": len(tool_trace) + 1,
                    "thought": f"问题涉及费用对比，调用比价引擎测算 `{base_model}` 在 {in_mtok:g}M/{out_mtok:g}M（缓存 {int(cache_ratio * 100)}%）下的月度花费与替代方案。",
                    "tool": "compare_model_costs",
                    "arguments": cmp_args,
                    "observation_summary": obs_sum,
                    "duration_ms": dur,
                }
            )
            target = cmp_res.get("target") or {}
            alts = [a for a in (cmp_res.get("alternatives") or []) if float(a.get("monthly_savings_usd") or 0) > 0][:3]
            if target:
                cost_lines = [
                    f"### 1. 月度费用与替代比价（基准：`{target['model_id']}`，{in_mtok:g}M 输入 / {out_mtok:g}M 输出 / {int(cache_ratio * 100)}% 缓存）",
                    f"- 当前基准月费约 **`${target['est_monthly_cost_usd']:.2f}`**（输入 `${target['input_per_mtok']}/1M`、输出 `${target['output_per_mtok']}/1M`）。",
                ]
                for alt in alts:
                    cost_lines.append(
                        f"- 替代 **`{alt['model_id']}`**（{alt['vendor']}）：预计月费 **`${alt['est_monthly_cost_usd']:.2f}`**，每月省 **`${alt['monthly_savings_usd']:.2f}`**（-{alt['savings_pct']}%）。"
                    )
                sections.append("\n".join(cost_lines))

        # Step 3 (conditional): Deprecation & breaking change countdown check
        if wants_dep and len(tool_trace) < self.max_steps - 1:
            dep_vendor = vendors[0] if len(vendors) == 1 else ""
            t0 = time.perf_counter()
            dep_args = {"vendor": dep_vendor}
            dep_res, obs_sum, evs = self._exec_tool("check_deprecations", dep_args)
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            evidence_texts.extend(evs)
            tool_trace.append(
                {
                    "step": len(tool_trace) + 1,
                    "thought": "问题涉及下线或破坏性风险，调取下线倒计时日历核对截止时间与迁移建议。",
                    "tool": "check_deprecations",
                    "arguments": dep_args,
                    "observation_summary": obs_sum,
                    "duration_ms": dur,
                }
            )
            dep_items = (dep_res.get("items") or [])[:4]
            if dep_items:
                dep_lines = ["### 2. 近期下线与破坏性变更预警"]
                for item in dep_items:
                    hint = f" — {item['migration_hint']}" if item.get("migration_hint") else ""
                    dep_lines.append(
                        f"- **[{item['severity']}] {item['vendor']} · `{item['entity']}`**（截止 `{item['deadline']}`）：{item['title']}{hint}"
                    )
                sections.append("\n".join(dep_lines))

        # Step 4 (conditional): Historical vendor timeline evolution
        if wants_timeline and len(tool_trace) < self.max_steps - 1:
            tl_vendor = vendors[0] if vendors else ""
            t0 = time.perf_counter()
            tl_args = {"vendor": tl_vendor}
            tl_res, obs_sum, evs = self._exec_tool("get_vendor_timeline", tl_args)
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            evidence_texts.extend(evs)
            tool_trace.append(
                {
                    "step": len(tool_trace) + 1,
                    "thought": "问题关注历史趋势，查询持久化时间线记忆库获取过往价格与版本节点。",
                    "tool": "get_vendor_timeline",
                    "arguments": tl_args,
                    "observation_summary": obs_sum,
                    "duration_ms": dur,
                }
            )
            tl_series = (tl_res.get("series") or [])[:3]
            if tl_series:
                tl_lines = ["### 3. 历史演进时间线参考"]
                for s in tl_series:
                    pts = " → ".join(f"{p['event_date']} {p['label']}" for p in (s.get("points") or [])[-3:])
                    tl_lines.append(f"- **{s['vendor']} · `{s['entity']}`**：{pts}")
                sections.append("\n".join(tl_lines))

        citations = self._build_citations(retrieved_hits, top_k)

        if citations:
            ev_lines = [f"### 关联检索证据（Hybrid BM25 + 向量 RRF，共 {len(citations)} 条）"]
            for c in citations[:4]:
                dt = f"（{c['date']}）" if c["date"] else ""
                ev_lines.append(f"- **[{c['index']}] {c['title']}**{dt}：{c['excerpt']}")
            sections.append("\n".join(ev_lines))

        if not sections:
            answer = "当前知识库中未检索到与该问题直接相关的记录。建议先同步信源或在「监控来源」添加对应官网后再试。"
        else:
            answer = "\n\n".join(sections)

        # Mandatory final step: Grounding fact-check over all collected tool observations
        t0 = time.perf_counter()
        grounding = check_attribution_grounding(generated_texts=[answer], evidence_texts=evidence_texts)
        tool_trace.append(
            {
                "step": len(tool_trace) + 1,
                "thought": "对照本轮所有工具返回的原始证据，核查回答中的价格、日期与版本号是否存在编造。",
                "tool": "verify_answer_grounding",
                "arguments": {"evidence_count": len(evidence_texts)},
                "observation_summary": (
                    f"事实核查通过（{grounding['status']}，0 例未溯源声明）"
                    if grounding["grounded"]
                    else f"检出 {len(grounding['ungrounded_claims'])} 处未溯源声明"
                ),
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        )

        return {
            "question": q,
            "answer": answer,
            "citations": citations,
            "mode": "react_agent:deterministic_planner",
            "steps_used": len(tool_trace),
            "tool_trace": tool_trace,
            "grounding": grounding,
            "retrieval_diagnostics": {
                "strategy": "hybrid_rrf",
                "corpus_size": len(self.corpus),
                "bm25_hits": sum(1 for c in citations if c.get("bm25_rank") is not None),
                "vector_hits": sum(1 for c in citations if c.get("vector_rank") is not None),
                "citations_count": len(citations),
            },
        }
