from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import httpx

from radar_agent.models.schemas import (
    ChangeType,
    DiffChunk,
    OpsImpact,
    PMImpact,
    RDImpact,
    Severity,
    TemporalContext,
    TriageResult,
)

# Approximate per-call LLM costs for telemetry & L4 benchmarking
LIGHT_CALL_EST_COST_USD = 0.00022   # e.g. gpt-4o-mini / deepseek-chat (~900 in + 180 out tokens)
STRONG_CALL_EST_COST_USD = 0.00420  # e.g. gpt-4o / claude-sonnet (~1200 in + 450 out tokens)

# Per-1M-token USD rates for accurate live ablation billing across mainstream OpenAI-compatible providers
_MODEL_PRICING_PER_MTOK: tuple[tuple[str, float, float], ...] = (
    ("deepseek-reasoner", 0.55, 2.19),
    ("deepseek-chat", 0.27, 1.10),
    ("deepseek-v3", 0.27, 1.10),
    ("qwen-flash", 0.021, 0.062),     # ~¥0.15 / ¥0.45 per 1M tokens
    ("qwen4-turbo", 0.042, 0.084),
    ("qwen4-plus", 0.11, 0.28),
    ("qwen4-max", 0.33, 1.33),
    ("qwen-turbo", 0.042, 0.084),     # ~¥0.3 / ¥0.6 per 1M tokens
    ("qwen-plus", 0.11, 0.28),        # ~¥0.8 / ¥2.0 per 1M tokens
    ("qwen-max", 0.33, 1.33),         # ~¥2.4 / ¥9.6 per 1M tokens
    ("qwen3", 0.11, 0.28),
    ("gpt-4o-mini", 0.15, 0.60),
    ("gpt-4.1-mini", 0.40, 1.60),
    ("gpt-4.1-nano", 0.10, 0.40),
    ("gpt-4.1", 2.00, 8.00),
    ("gpt-4o", 2.50, 10.00),
    ("claude-3-5-haiku", 0.80, 4.00),
    ("claude-3.5-haiku", 0.80, 4.00),
    ("claude-sonnet", 3.00, 15.00),
    ("claude-3-5-sonnet", 3.00, 15.00),
    ("claude-3.5-sonnet", 3.00, 15.00),
    ("gemini-2.5-flash", 0.15, 0.60),
    ("gemini-2.5-pro", 1.25, 10.00),
)


def resolve_model_pricing_per_mtok(model: str, *, is_strong: bool) -> tuple[float, float]:
    low = (model or "").strip().lower()
    for prefix, in_rate, out_rate in _MODEL_PRICING_PER_MTOK:
        if prefix in low:
            return in_rate, out_rate
    return (2.50, 10.00) if is_strong else (0.15, 0.60)

KNOWN_ENTITIES = [
    "gpt-5", "gpt-4.5", "gpt-4.1", "gpt-4o-realtime", "gpt-4o-mini", "gpt-4o", "gpt-4-turbo", "gpt-4-32k",
    "o3-pro", "o3", "o4-mini", "realtime api", "responses api", "assistants api",
    "claude-4", "claude-sonnet-4", "claude-opus-4", "claude-3.7-sonnet", "claude-3.7", "claude-3.5-sonnet",
    "claude-3.5-haiku", "claude-3-opus", "claude-code", "claude code", "prompt caching",
    "deepseek-chat", "deepseek-reasoner", "deepseek-v3.1", "deepseek-v3", "deepseek-r1",
    "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-pro", "gemini-1.5-flash",
    "qwen3", "qwen-max", "qwen-plus", "qwen-turbo", "qwen-flash", "qwen-coder", "qwen2.5",
    "doubao-1.5-pro", "doubao-seed", "doubao-pro",
    "mcp", "streamable http", "langgraph", "vllm", "litellm", "ollama", "dify",
    "cursor", "perplexity", "sonar-deep-research", "sonar-pro", "sonar", "coze",
]

ENTITY_ALIASES: dict[str, str] = {
    "claude code": "claude-code",
    "streamable-http": "streamable http",
    "prompt-caching": "prompt caching",
    "responses-api": "responses api",
    "realtime-api": "realtime api",
    "assistants-api": "assistants api",
    "deepseek v3": "deepseek-v3",
    "deepseek v3.1": "deepseek-v3.1",
    "deepseek chat": "deepseek-chat",
    "deepseek r1": "deepseek-r1",
    "deepseek reasoner": "deepseek-reasoner",
    "gpt 4o": "gpt-4o",
    "gpt 4o mini": "gpt-4o-mini",
    "gpt 4o realtime": "gpt-4o-realtime",
    "gpt 4 turbo": "gpt-4-turbo",
    "gpt 4.1": "gpt-4.1",
    "gpt 4.5": "gpt-4.5",
    "gpt 5": "gpt-5",
    "o3 pro": "o3-pro",
    "o4 mini": "o4-mini",
    "claude 4": "claude-4",
    "claude 3 opus": "claude-3-opus",
    "claude 3.0 opus": "claude-3-opus",
    "claude opus 4": "claude-opus-4",
    "claude sonnet 4": "claude-sonnet-4",
    "claude 3.5 sonnet": "claude-3.5-sonnet",
    "claude-3-5-sonnet": "claude-3.5-sonnet",
    "claude 3.7 sonnet": "claude-3.7-sonnet",
    "claude-3-7-sonnet": "claude-3.7-sonnet",
    "claude 3.5 haiku": "claude-3.5-haiku",
    "claude-3-5-haiku": "claude-3.5-haiku",
    "gemini 2.5 pro": "gemini-2.5-pro",
    "gemini 2.5 flash": "gemini-2.5-flash",
    "gemini 2.0 flash": "gemini-2.0-flash",
    "gemini 1.5 pro": "gemini-1.5-pro",
    "gemini 1.5 flash": "gemini-1.5-flash",
    "qwen plus": "qwen-plus",
    "qwen max": "qwen-max",
    "qwen turbo": "qwen-turbo",
    "qwen flash": "qwen-flash",
    "qwen coder": "qwen-coder",
    "doubao 1.5 pro": "doubao-1.5-pro",
    "doubao pro": "doubao-pro",
    "doubao seed": "doubao-seed",
    "sonar pro": "sonar-pro",
    "sonar deep research": "sonar-deep-research",
    "litellm proxy": "litellm",
}

_GENERIC_ENTITY_FILLERS: set[str] = {
    "api", "pricing", "update", "release", "changelog", "docs", "model", "models",
    "security", "deprecation", "breaking change", "feature", "plan", "pro", "free",
}
_CVE_RE = re.compile(r"\bcve-\d{4}-\d{4,7}\b", re.IGNORECASE)
_SEMVER_RE = re.compile(r"\bv\d+\.\d+(?:\.\d+)?\b", re.IGNORECASE)

VALID_SEVERITIES: set[str] = {"P0", "P1", "P2", "Noise"}
VALID_CHANGE_TYPES: set[str] = {
    "pricing",
    "deprecation",
    "breaking_change",
    "release",
    "product_feature",
    "security",
    "noise",
}


def canonicalize_entity(raw: str) -> str:
    """Normalize an entity name into its canonical lowercase slug."""
    norm = re.sub(r"\s+", " ", (raw or "").strip().lower())
    return ENTITY_ALIASES.get(norm, norm)


def _scan_canonical_entities(text: str) -> list[str]:
    lower = (text or "").lower()
    raw_matches: list[str] = []
    canonical_matches: list[str] = []
    candidates = sorted(set(KNOWN_ENTITIES) | set(ENTITY_ALIASES.keys()), key=len, reverse=True)
    for ent in candidates:
        canon = canonicalize_entity(ent)
        if any(ent in existing or canon in existing for existing in raw_matches):
            continue
        if canon in canonical_matches:
            continue
        if re.search(r"[\u4e00-\u9fff]", ent):
            matched = ent in lower
        else:
            pattern = r"(?<![a-z0-9-])" + re.escape(ent) + r"(?![a-z0-9-])"
            matched = re.search(pattern, lower) is not None
        if matched:
            raw_matches.append(ent)
            canonical_matches.append(canon)
    for cve in _CVE_RE.findall(lower):
        cve_norm = cve.lower()
        if cve_norm not in canonical_matches:
            canonical_matches.append(cve_norm)
    for ver in _SEMVER_RE.findall(lower):
        ver_norm = ver.lower()
        if ver_norm not in canonical_matches:
            canonical_matches.append(ver_norm)
    return canonical_matches


def extract_entities(text: str, vendor: str) -> list[str]:
    found = _scan_canonical_entities(text)
    if not found:
        found.append(vendor.lower().replace(" ", "-"))
    return found[:6]


def normalize_entities(raw_entities: Any, text: str, vendor: str) -> list[str]:
    """Align free-form LLM entities with deterministic canonical slugs and identifiers."""
    found = _scan_canonical_entities(text)
    vendor_low = (vendor or "").strip().lower()
    vendor_first = vendor_low.split()[0] if vendor_low else ""
    vendor_tokens = {v for v in (vendor_low, vendor_low.replace(" ", "-"), vendor_first) if v}
    items = raw_entities if isinstance(raw_entities, list) else ([raw_entities] if isinstance(raw_entities, str) else [])
    for item in items:
        s_item = str(item or "").strip()
        if not s_item:
            continue
        sub_canon = _scan_canonical_entities(s_item)
        if sub_canon:
            for c in sub_canon:
                if c not in found and not (found and c in vendor_tokens):
                    found.append(c)
            continue
        cand = canonicalize_entity(s_item)
        if not (2 <= len(cand) <= 40) or cand in _GENERIC_ENTITY_FILLERS or cand in found:
            continue
        if cand in vendor_tokens:
            continue
        rem_match = False
        for v in vendor_tokens:
            if cand.startswith(v + " "):
                rem_words = cand[len(v) + 1 :].split()
                if rem_words and all(w in _GENERIC_ENTITY_FILLERS for w in rem_words):
                    rem_match = True
                    break
        if rem_match:
            continue
        if not any(existing in cand for existing in found):
            found.append(cand)
    if not found:
        found.append(vendor.lower().replace(" ", "-"))
    return found[:6]


class DualModelLLMClient:
    """Supports real OpenAI-compatible endpoints AND deterministic zero-key heuristic mode."""

    def __init__(
        self,
        extra_noise_patterns: list[str] | None = None,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        light_model: str | None = None,
        strong_model: str | None = None,
        force_strong_triage: bool = False,
        force_heuristic: bool = False,
    ) -> None:
        self.base_url = (base_url if base_url is not None else os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = ("" if force_heuristic else (api_key if api_key is not None else os.getenv("LLM_API_KEY", ""))).strip()
        self.light_model = light_model if light_model is not None else os.getenv("LLM_LIGHT_MODEL", "gpt-4o-mini")
        self.strong_model = strong_model if strong_model is not None else os.getenv("LLM_STRONG_MODEL", "gpt-4o")
        self.force_strong_triage = force_strong_triage
        self.force_heuristic = force_heuristic
        self.extra_noise_patterns: list[str] = [
            p.strip().lower() for p in (extra_noise_patterns or []) if p.strip()
        ]
        self.reset_telemetry()

    def reset_telemetry(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.light_calls = 0
        self.strong_calls = 0
        self.live_errors = 0
        self.error_samples: list[dict[str, Any]] = []
        self.call_latencies_ms: list[float] = []

    def telemetry_snapshot(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "light_calls": self.light_calls,
            "strong_calls": self.strong_calls,
            "live_errors": self.live_errors,
            "error_samples": list(self.error_samples[:10]),
            "call_latencies_ms": list(self.call_latencies_ms),
        }

    def update_noise_patterns(self, patterns: list[str]) -> None:
        self.extra_noise_patterns = [p.strip().lower() for p in patterns if p.strip()]

    def configure(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        light_model: str | None = None,
        strong_model: str | None = None,
    ) -> None:
        if base_url is not None and base_url.strip():
            self.base_url = base_url.strip().rstrip("/")
        if api_key is not None:
            self.api_key = api_key.strip()
        if light_model is not None and light_model.strip():
            self.light_model = light_model.strip()
        if strong_model is not None and strong_model.strip():
            self.strong_model = strong_model.strip()

    def test_connection(self) -> dict[str, Any]:
        import time

        if not self.live_llm_enabled:
            return {"ok": False, "model": self.light_model, "message": "未配置 API Key，当前处于本地启发式模式。"}
        started = time.perf_counter()
        try:
            headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
            payload = {
                "model": self.light_model,
                "max_tokens": 16,
                "messages": [{"role": "user", "content": "Reply with OK"}],
            }
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
                resp.raise_for_status()
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return {
                "ok": True,
                "model": self.light_model,
                "latency_ms": latency_ms,
                "message": f"连接成功！模型 {self.light_model} 响应正常 ({latency_ms} ms)。",
            }
        except Exception as exc:
            return {"ok": False, "model": self.light_model, "message": f"连接失败: {exc}"}

    @property
    def live_llm_enabled(self) -> bool:
        return bool(self.api_key) and not self.force_heuristic

    def triage_chunk(self, chunk: DiffChunk) -> TriageResult:
        if self.live_llm_enabled:
            try:
                return self._call_live_triage(chunk)
            except Exception as exc:
                self.live_errors += 1
                if len(self.error_samples) < 10:
                    self.error_samples.append({"stage": "triage", "chunk_id": chunk.chunk_id, "error": str(exc)[:200]})
        return self._heuristic_triage(chunk)

    def generate_tri_attribution(
        self,
        chunk: DiffChunk,
        triage: TriageResult,
        temporal: TemporalContext,
    ) -> tuple[str, str, RDImpact, PMImpact, OpsImpact, float, str]:
        if self.live_llm_enabled:
            try:
                return self._call_live_attribution(chunk, triage, temporal)
            except Exception as exc:
                self.live_errors += 1
                if len(self.error_samples) < 10:
                    self.error_samples.append({"stage": "attribution", "chunk_id": chunk.chunk_id, "error": str(exc)[:200]})
        return self._heuristic_attribution(chunk, triage, temporal)

    def generate_dual_attribution(
        self,
        chunk: DiffChunk,
        triage: TriageResult,
        temporal: TemporalContext,
    ) -> tuple[str, str, RDImpact, PMImpact, float, str]:
        title, summary, rd, pm, _ops, cost, model = self.generate_tri_attribution(chunk, triage, temporal)
        return title, summary, rd, pm, cost, model

    def _call_live_triage(self, chunk: DiffChunk) -> TriageResult:
        prompt = (
            "You are an AI Ecosystem Intelligence Triage Classifier. Classify the following diff chunk strictly into JSON "
            "with keys: severity (P0|P1|P2|Noise), change_type (pricing|deprecation|breaking_change|release|product_feature|security|noise), "
            "entities (list of strings), confidence (0-1), rationale (concise Chinese).\n"
            "Severity Rubric (follow strictly):\n"
            "- P0: Critical security/CVE; explicit breaking change or removed API/engine/parameter; concrete model/API deprecation or shutdown date; major pricing/billing change (>=20% price cut/hike or billing model shift).\n"
            "- P1: Moderate pricing/quota/rate-limit update (<20% change); major model/SDK/feature GA release (e.g. caching, tool calling, MCP); upstream API outage/degradation status incident.\n"
            "- P2: Minor patch release, small bugfix, or routine non-breaking functional/SDK/API tweak.\n"
            "- Noise: Boilerplate, footer/timestamp/copyright/build hash, URL tracking params (utm/ref/fbclid/gclid), whitespace/typo/CSS/UI-only visual brand refresh (logos, fonts, theme colors, transitions), static pricing page headers/currency selectors/marketing taglines without concrete price or API change, WAF/JS challenge shell, GitHub issue template checklist, or marketing/hiring/community copy.\n"
            f"Source: {chunk.source_name} ({chunk.vendor}, {chunk.category})\n"
            f"Section: {chunk.section_path}\n"
            f"Before:\n{chunk.before_text[:1200]}\n"
            f"After:\n{chunk.after_text[:1200]}\n"
        )
        triage_model = self.strong_model if self.force_strong_triage else self.light_model
        data, real_cost = self._chat_json_with_cost(triage_model, prompt, is_strong=self.force_strong_triage)
        sev = data.get("severity", "P2")
        if sev not in VALID_SEVERITIES:
            sev = "P2"
        ctype = data.get("change_type", "release")
        if ctype not in VALID_CHANGE_TYPES:
            ctype = "release"
        return TriageResult(
            severity=sev,
            change_type=ctype,
            entities=normalize_entities(
                data.get("entities"),
                f"{chunk.section_path} {chunk.after_text} {chunk.before_text}",
                chunk.vendor,
            ),
            confidence=float(data.get("confidence", 0.85)),
            rationale=data.get("rationale", ""),
            model_used=triage_model,
            cost_usd=real_cost,
        )

    @staticmethod
    def _normalize_risk_level(value: Any) -> str:
        raw = str(value or "").strip()
        up = raw.upper()
        if up in ("HIGH", "MEDIUM", "LOW"):
            return up
        if any(k in raw for k in ("高", "严重", "紧急", "CRITICAL", "SEVERE")):
            return "HIGH"
        if any(k in raw for k in ("中", "一般", "MODERATE", "MED")):
            return "MEDIUM"
        return "LOW"

    @staticmethod
    def _normalize_urgency(value: Any) -> str:
        raw = str(value or "").strip()
        up = raw.upper()
        if up in ("IMMEDIATE", "MONITOR", "LOW"):
            return up
        if any(k in raw for k in ("立即", "紧急", "高", "URGENT", "HIGH", "NOW")):
            return "IMMEDIATE"
        if any(k in raw for k in ("关注", "监控", "中", "WATCH", "MEDIUM")):
            return "MONITOR"
        return "LOW"

    @staticmethod
    def _as_str_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(x).strip() for x in value if str(x).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    def _call_live_attribution(
        self,
        chunk: DiffChunk,
        triage: TriageResult,
        temporal: TemporalContext,
    ) -> tuple[str, str, RDImpact, PMImpact, OpsImpact, float, str]:
        prompt = (
            "You are a Principal AI Architect, Staff PM, and AI Operations Lead. Produce a tri-perspective impact assessment strictly in JSON "
            "with keys: title, summary, "
            "rd_impact ({summary, risk_level (EXACT English enum: HIGH|MEDIUM|LOW), breaking (boolean), affected_components (string[]), migration_steps (string[]), action_window}), "
            "pm_impact ({summary, cost_impact, competitive_signal, product_opportunities (string[]), recommended_action}), "
            "ops_impact ({summary, customer_impact, pricing_packaging_hint, comms_draft_angle, urgency (EXACT English enum: IMMEDIATE|MONITOR|LOW)}). "
            "Ground every price, date, and version strictly in the provided Before/After diff and history—never invent numbers. "
            "Write all prose values in concise Chinese, while keeping JSON keys and enum values (HIGH/MEDIUM/LOW, IMMEDIATE/MONITOR/LOW) strictly in English.\n"
            f"Vendor: {chunk.vendor} | Source: {chunk.source_name} | Severity: {triage.severity} | Type: {triage.change_type}\n"
            f"Earlier changes: {temporal.trend_summary}\n"
            f"Before:\n{chunk.before_text[:1600]}\n"
            f"After:\n{chunk.after_text[:1600]}\n"
        )
        data, real_cost = self._chat_json_with_cost(self.strong_model, prompt, is_strong=True)
        rd_raw = data.get("rd_impact") if isinstance(data.get("rd_impact"), dict) else {}
        pm_raw = data.get("pm_impact") if isinstance(data.get("pm_impact"), dict) else {}
        ops_raw = data.get("ops_impact") if isinstance(data.get("ops_impact"), dict) else None

        rd = RDImpact(
            summary=str(rd_raw.get("summary") or data.get("summary") or ""),
            risk_level=self._normalize_risk_level(rd_raw.get("risk_level")),  # type: ignore[arg-type]
            breaking=bool(rd_raw.get("breaking", False)),
            affected_components=self._as_str_list(rd_raw.get("affected_components")),
            migration_steps=self._as_str_list(rd_raw.get("migration_steps")),
            action_window=str(rd_raw.get("action_window") or "本周评估"),
        )
        pm = PMImpact(
            summary=str(pm_raw.get("summary") or data.get("summary") or ""),
            cost_impact=str(pm_raw.get("cost_impact") or "暂无直接成本变化"),
            competitive_signal=str(pm_raw.get("competitive_signal") or ""),
            product_opportunities=self._as_str_list(pm_raw.get("product_opportunities")),
            recommended_action=str(pm_raw.get("recommended_action") or "持续观察"),
        )
        if ops_raw is not None:
            ops = OpsImpact(
                summary=str(ops_raw.get("summary") or data.get("summary") or ""),
                customer_impact=str(ops_raw.get("customer_impact") or ""),
                pricing_packaging_hint=str(ops_raw.get("pricing_packaging_hint") or ""),
                comms_draft_angle=str(ops_raw.get("comms_draft_angle") or ""),
                urgency=self._normalize_urgency(ops_raw.get("urgency")),  # type: ignore[arg-type]
            )
        else:
            ops = self._build_heuristic_ops(chunk, triage, temporal)
        return (
            str(data.get("title") or f"{chunk.vendor} 更新"),
            str(data.get("summary") or ""),
            rd,
            pm,
            ops,
            real_cost,
            self.strong_model,
        )

    @staticmethod
    def _strip_json_fences(content: str) -> str:
        text = content.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
            text = re.sub(r"\s*```$", "", text)
        return text.strip()

    def _chat_json_with_cost(self, model: str, prompt: str, is_strong: bool = False) -> tuple[dict[str, Any], float]:
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        }
        # Disable hidden thinking-token bloat on DashScope Qwen3/Qwen4/Flash models for structured JSON speed & cost
        use_disable_thinking = "dashscope.aliyuncs.com" in self.base_url.lower() and any(
            k in model.lower() for k in ("qwen3", "qwen4", "qwen-flash", "qwen-plus")
        )
        if use_disable_thinking:
            payload["enable_thinking"] = False

        started = time.perf_counter()
        last_exc: Exception | None = None
        body: dict[str, Any] | None = None
        with httpx.Client(timeout=45.0) as client:
            for attempt in range(4):
                try:
                    resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
                    if resp.status_code == 400 and "enable_thinking" in payload:
                        # Retry once without enable_thinking if this specific endpoint rejects the flag
                        payload.pop("enable_thinking", None)
                        continue
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                        time.sleep(min(12.0, 2.0 * (2**attempt)))
                        continue
                    if resp.status_code >= 400:
                        detail = (resp.text or "").strip().replace("\n", " ")[:260]
                        raise RuntimeError(f"HTTP {resp.status_code} ({model}): {detail}")
                    body = resp.json()
                    break
                except httpx.TimeoutException as exc:
                    last_exc = exc
                    if attempt < 3:
                        time.sleep(2.0 * (attempt + 1))
                        continue
                    raise
                except Exception as exc:
                    last_exc = exc
                    raise
        if body is None:
            raise last_exc or RuntimeError(f"Empty LLM response from {model}")

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        self.call_latencies_ms.append(latency_ms)
        if is_strong:
            self.strong_calls += 1
        else:
            self.light_calls += 1

        content = body["choices"][0]["message"]["content"]
        parsed = json.loads(self._strip_json_fences(content))
        if isinstance(parsed, list):
            parsed = next((item for item in parsed if isinstance(item, dict)), {})
        if not isinstance(parsed, dict):
            raise ValueError(f"Expected JSON object from {model}, got {type(parsed).__name__}")
        usage = body.get("usage") or {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if isinstance(prompt_tokens, (int, float)) and isinstance(completion_tokens, (int, float)):
            pt = int(prompt_tokens)
            ct = int(completion_tokens)
            self.prompt_tokens += pt
            self.completion_tokens += ct
            self.total_tokens += pt + ct
            in_per_mtok, out_per_mtok = resolve_model_pricing_per_mtok(model, is_strong=is_strong)
            cost = round((pt * in_per_mtok + ct * out_per_mtok) / 1_000_000.0, 6)
        else:
            cost = STRONG_CALL_EST_COST_USD if is_strong else LIGHT_CALL_EST_COST_USD
        return parsed, cost

    def _chat_json(self, model: str, prompt: str) -> dict[str, Any]:
        parsed, _ = self._chat_json_with_cost(model, prompt, is_strong=False)
        return parsed

    # ------------------------------------------------------------------
    # Deterministic zero-API-key heuristic engine (calibrated for L2/L4)
    # ------------------------------------------------------------------
    def _heuristic_triage(self, chunk: DiffChunk) -> TriageResult:
        combined = f"{chunk.section_path}\n{chunk.before_text}\n{chunk.after_text}".lower()
        after_l = chunk.after_text.lower()
        entities = extract_entities(f"{chunk.section_path} {chunk.after_text} {chunk.before_text}", chunk.vendor)

        # Check explicit noise markers that slipped past L1 (including real-world crawl bad cases)
        noise_patterns = (
            "we are hiring", "join our team", "careers page", "follow us on x",
            "community meetup", "community hackathon", "meet our hiring team",
            "podcast episode", "webinar registration",
            "css layout", "dark mode logo", "brand refresh", "footer link",
            "grammar fix", "typo in example", "docs sidebar reorder",
            "just a moment", "checking your browser", "enable javascript and cookies",
            "preflight checklist", "i have searched existing issues", "i have searched [existing issues]",
            "keep up with the latest releases, improvements, and fixes",
            "usd ($) eur", "your personal ai agent for everyday",
            *self.extra_noise_patterns,
        )
        has_concrete_price = re.search(r"[$¥€]\s*\d", after_l) is not None
        if any(p in combined for p in noise_patterns) and not (
            has_concrete_price
            or any(k in after_l for k in ("price cut", "per 1m", "mtok", "deprecat", "breaking", "cve-", "sunset", "降价", "下线"))
        ):
            return TriageResult(
                severity="Noise",
                change_type="noise",
                entities=entities,
                confidence=0.92,
                rationale="营销/社区活动、反爬拦截壳、Issue 模板或导航文案，无 API、定价或产品能力实质变化。",
                model_used=f"{self.light_model}(heuristic)",
                cost_usd=LIGHT_CALL_EST_COST_USD,
            )

        # 1. Security / CVE -> P0
        if (
            re.search(r"\b(cve-\d+|rce|xss|ssrf)\b", combined) is not None
            or any(k in combined for k in ("critical vulnerability", "security advisory", "auth bypass", "remote code execution", "高危漏洞"))
        ):
            return TriageResult(
                severity="P0",
                change_type="security",
                entities=entities,
                confidence=0.97,
                rationale="涉及安全漏洞或鉴权风险，需研发立即评估升级。",
                model_used=f"{self.light_model}(heuristic)",
                cost_usd=LIGHT_CALL_EST_COST_USD,
            )

        # 1b. Status Feed / Live Service Incident -> P1 security/availability alert
        if any(
            k in combined
            for k in (
                "elevated errors", "intermittent errors", "degraded performance", "service outage",
                "partial outage", "major outage", "delays in the arrival", "api outage", "incident report",
            )
        ):
            return TriageResult(
                severity="P1",
                change_type="security",
                entities=entities,
                confidence=0.91,
                rationale="检测到上游 API 服务异常/故障状态通告，需关注可用性与降级切换。",
                model_used=f"{self.light_model}(heuristic)",
                cost_usd=LIGHT_CALL_EST_COST_USD,
            )

        # 2. Breaking change / Removal -> P0
        if any(
            k in combined
            for k in (
                "breaking change", "breaking:", "feat!:", "removed support", "no longer supported",
                "incompatible", "must migrate", "removed endpoint", "dropped python",
                "破坏性变更", "不兼容", "移除旧接口",
            )
        ):
            return TriageResult(
                severity="P0",
                change_type="breaking_change",
                entities=entities,
                confidence=0.95,
                rationale="包含显式 Breaking Change 或接口移除，直接影响线上兼容性。",
                model_used=f"{self.light_model}(heuristic)",
                cost_usd=LIGHT_CALL_EST_COST_USD,
            )

        # 3. Deprecation / Sunset -> P0
        if any(
            k in combined
            for k in ("deprecated", "deprecation", "will be shut down", "sunset", "discontinued", "停用", "即将下线", "停止维护")
        ):
            return TriageResult(
                severity="P0",
                change_type="deprecation",
                entities=entities,
                confidence=0.94,
                rationale="模型或核心接口进入废弃/下线倒计时，需提前安排迁移。",
                model_used=f"{self.light_model}(heuristic)",
                cost_usd=LIGHT_CALL_EST_COST_USD,
            )

        # 4. Pricing & Billing / Quota changes -> P0 if >=20% swing or billing model shift, else P1
        if chunk.chunk_type == "pricing_cell" or any(
            k in combined
            for k in (
                "per 1m tokens", "mtok", "pricing", "price cut", "discount", "usage-based",
                "fast requests", "billing", "quota", "rate limit", "降价", "涨价", "计费", "资源点", "元/百万", "免费额度",
            )
        ):
            delta = self._extract_max_abs_delta_pct(chunk)
            is_major_shift = (
                delta >= 20.0
                or any(k in combined for k in ("50%", "75%", "48%", "usage-based", "price cut", "降价", "涨价", "计费模式", "套餐调整", "off-peak"))
            )
            sev: Severity = "P0" if is_major_shift else "P1"
            return TriageResult(
                severity=sev,
                change_type="pricing",
                entities=entities,
                confidence=0.93,
                rationale=f"检测到定价或计费口径变更（幅度约 {delta:.1f}% / 计费策略变化）。" if delta else "检测到定价、额度或限流政策变更。",
                model_used=f"{self.light_model}(heuristic)",
                cost_usd=LIGHT_CALL_EST_COST_USD,
            )

        # 5. Major OSS Releases & Product Features -> P1
        if any(
            k in combined
            for k in (
                "generally available", "now available", "introducing", "v1 engine", "streamable http",
                "background agent", "hooks", "subagent", "deep research", "prompt caching",
                "structured outputs", "tool calling", "plugin", "major release", "正式发布", "重磅", "上线",
            )
        ):
            ctype: ChangeType = "product_feature" if chunk.category == "ai_product" else "release"
            return TriageResult(
                severity="P1",
                change_type=ctype,
                entities=entities,
                confidence=0.89,
                rationale="核心能力上线或重要版本迭代，值得进入每日精选评估采纳。",
                model_used=f"{self.light_model}(heuristic)",
                cost_usd=LIGHT_CALL_EST_COST_USD,
            )

        # 6. Minor updates / patches -> P2
        return TriageResult(
            severity="P2",
            change_type="release" if chunk.category == "oss_framework" else "product_feature",
            entities=entities,
            confidence=0.80,
            rationale="常规小版本修复、文档补充或局部参数优化，存档备查。",
            model_used=f"{self.light_model}(heuristic)",
            cost_usd=LIGHT_CALL_EST_COST_USD,
        )

    def _extract_max_abs_delta_pct(self, chunk: DiffChunk) -> float:
        if chunk.structured_diff:
            vals = [
                abs(float(v))
                for k, v in chunk.structured_diff.items()
                if "delta_pct" in k and isinstance(v, (int, float))
            ]
            if vals:
                return max(vals)
        pcts = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%", chunk.after_text)]
        return max(pcts) if pcts else 0.0

    def _build_heuristic_ops(
        self,
        chunk: DiffChunk,
        triage: TriageResult,
        temporal: TemporalContext,
    ) -> OpsImpact:
        primary_entity = triage.entities[0] if triage.entities else chunk.vendor
        if triage.change_type == "pricing":
            delta_str = temporal.delta_highlight or "模型计费策略出现变化"
            return OpsImpact(
                summary=f"{chunk.vendor} 调整了 {primary_entity} 价格（{delta_str}），建议评估是否同步优化对外套餐权益或开展降本宣传。",
                customer_impact="中：直接影响我方面向客户的套餐毛利与按量计费竞争力",
                pricing_packaging_hint="核对现有会员额度/Token 消耗倍率，必要时推出限时加量包或新阶梯套餐",
                comms_draft_angle=f"可结合「{chunk.vendor} {primary_entity} 调价」准备客户成本优化案例与更新说明",
                urgency="IMMEDIATE" if triage.severity == "P0" else "MONITOR",
            )
        if triage.change_type in ("deprecation", "breaking_change", "security"):
            return OpsImpact(
                summary=f"{primary_entity} 出现下线或破坏性变更，需提前同步客服与大客户团队，避免切换窗口期引发客诉。",
                customer_impact="高：若线上功能依赖该能力，未及时迁移可能导致终端用户报错或服务中断",
                pricing_packaging_hint="检查旧版模型绑定套餐，提前规划平滑迁移补偿或替代方案说明",
                comms_draft_angle=f"准备《{primary_entity} 服务升级与平滑迁移通知》，明确切换时间点与无感升级保障",
                urgency="IMMEDIATE",
            )
        return OpsImpact(
            summary=f"{chunk.vendor} 发布 {primary_entity} 新动态，可评估是否作为行业热点内容或新能力亮点进行用户触达。",
            customer_impact="低：当前以增量能力与体验提升为主",
            pricing_packaging_hint="保持现有套餐不变，待产品验证后再决定是否纳入付费权益",
            comms_draft_angle=f"可围绕 {primary_entity} 新特性策划公众号/社群实测内容，提升活跃与转化",
            urgency="MONITOR" if triage.severity == "P1" else "LOW",
        )

    def _heuristic_attribution(
        self,
        chunk: DiffChunk,
        triage: TriageResult,
        temporal: TemporalContext,
    ) -> tuple[str, str, RDImpact, PMImpact, OpsImpact, float, str]:
        primary_entity = triage.entities[0] if triage.entities else chunk.vendor
        entity_disp = primary_entity.upper() if len(primary_entity) <= 4 else primary_entity
        type_label = {
            "pricing": "定价与计费调整",
            "deprecation": "下线/废弃通知",
            "breaking_change": "破坏性兼容变更",
            "security": "高危安全修复",
            "release": "重要版本发布",
            "product_feature": "新能力上线",
        }.get(triage.change_type, "生态关键异动")

        sd = chunk.structured_diff or {}
        clean_after = re.sub(r"\s*\|\s*", " · ", chunk.after_text).strip()
        clean_after = re.sub(r"\s+", " ", clean_after).strip(" ·")[:160]

        if triage.change_type == "pricing" and "input_old" in sd and "input_new" in sd:
            in_pct = sd.get("input_delta_pct")
            out_pct = sd.get("output_delta_pct")
            action_word = "降价" if isinstance(in_pct, (int, float)) and in_pct < 0 else "调价"
            pct_note = f" {abs(float(in_pct)):.0f}%" if isinstance(in_pct, (int, float)) else ""
            title = f"{chunk.vendor} {entity_disp} {action_word}{pct_note}"
            in_str = f"输入单价从 ${sd['input_old']} 调整为 ${sd['input_new']}/1M"
            out_str = f"，输出从 ${sd['output_old']} 调整为 ${sd['output_new']}/1M" if "output_old" in sd and "output_new" in sd else ""
            pct_tail = f"（降幅 {abs(float(out_pct)):.1f}%）" if isinstance(out_pct, (int, float)) else ""
            summary = f"{chunk.vendor} 调整了 {entity_disp} 定价：{in_str}{out_str}{pct_tail}。"
        elif triage.change_type == "deprecation":
            date_match = re.search(r"\b202[5-9]-\d{2}-\d{2}\b", chunk.after_text)
            deadline = f"（计划截止 {date_match.group(0)}）" if date_match else ""
            title = f"{chunk.vendor} {entity_disp} {type_label}{deadline}"
            summary = f"{chunk.vendor} 在「{chunk.section_path}」发布 {entity_disp} 废弃通知{deadline}：{clean_after}"
        elif triage.change_type in ("breaking_change", "security"):
            ver_match = re.search(r"\bv\d+\.\d+(?:\.\d+)?\b", chunk.after_text, re.IGNORECASE)
            ver_tag = f" {ver_match.group(0)}" if ver_match else ""
            title = f"{chunk.vendor} {entity_disp}{ver_tag} {type_label}"
            summary = f"{chunk.vendor} 在「{chunk.section_path}」发生{type_label}：{clean_after}"
        else:
            title = f"{chunk.vendor} {entity_disp} {type_label}"
            summary = f"{chunk.source_name} 在「{chunk.section_path}」更新：{clean_after}"

        if triage.change_type == "pricing":
            delta_str = temporal.delta_highlight or "定价或计费方式有变化"
            rd = RDImpact(
                summary=f"检查系统里 {primary_entity} 的价格设置，并评估缓存或批量处理能否降低费用。",
                risk_level="HIGH" if triage.severity == "P0" else "MEDIUM",
                breaking=False,
                affected_components=["模型调用配置", "费用跟踪和用量限制", f"{chunk.vendor} SDK 配置"],
                migration_steps=[
                    "更新模型价格表，并检查预算提醒是否需要调整",
                    "在调用量较大的场景比较使用缓存或批量处理前后的费用",
                ],
                action_window="在 48 小时内重新估算费用" if triage.severity == "P0" else "本周内评估",
            )
            pm = PMImpact(
                summary=f"{chunk.vendor} 的调价可能改变使用该模型的成本，建议重新评估默认模型和付费套餐的价格。",
                cost_impact=delta_str,
                competitive_signal="可以对比其他厂商在高频调用和长文本场景中的报价。",
                product_opportunities=[
                    "比较成本较高的功能能否换用更合适的模型",
                    "重新核算套餐毛利，判断是否需要调整免费额度或付费权益",
                ],
                recommended_action="与开发团队按各项业务的月用量估算费用变化。",
            )
        elif triage.change_type in ("deprecation", "breaking_change", "security"):
            rd = RDImpact(
                summary=f"如果系统依赖 {primary_entity}，请核对官方说明，确认哪些调用需要修改或升级。",
                risk_level="HIGH",
                breaking=True,
                affected_components=[f"{chunk.vendor} 集成", primary_entity, "自动部署和线上模型服务"],
                migration_steps=[
                    f"在代码中查找 {primary_entity} 和旧接口字段的使用位置",
                    "按官方说明，在测试环境验证升级后原有功能和接口是否正常",
                    "如官方公布了截止日期，提前切换线上版本并清理旧依赖",
                ],
                action_window="尽快检查，在 7 天内安排升级",
            )
            pm = PMImpact(
                summary="依赖这一服务的产品功能可能受影响。请预留时间检查和升级，避免用户遇到功能异常。",
                cost_impact="需要安排升级和测试时间。换用新版模型时，也应检查处理速度和价格。",
                competitive_signal="关注厂商的后续支持计划和替代选项。",
                product_opportunities=[
                    "升级时比较新版能否提高回复质量或缩短等待时间",
                ],
                recommended_action="优先安排受影响功能的升级，并确认上线前要验证哪些场景。",
            )
        else:
            rd = RDImpact(
                summary=f"{chunk.vendor} 更新了 {primary_entity}。可以先在测试环境试用，再决定是否升级。",
                risk_level="MEDIUM" if triage.severity == "P1" else "LOW",
                breaking=False,
                affected_components=[f"{chunk.vendor} SDK", "相关的自动化工具"],
                migration_steps=[
                    "检查新功能能否与现有工具配合，以及是否影响响应速度",
                    "做一个小样，评估能否替换当前的临时方案",
                ],
                action_window="可安排在接下来的两周内评估",
            )
            pm = PMImpact(
                summary=f"可以评估 {primary_entity} 的更新是否能改善现有产品功能，或减少重复工作。",
                cost_impact="是否影响费用取决于采用方式和用量。",
                product_opportunities=[
                    "选择一个用户常用的场景，试用并比较效果",
                ],
                recommended_action="在本周产品会上讨论是否值得先做一个原型。",
            )

        ops = self._build_heuristic_ops(chunk, triage, temporal)
        cost = STRONG_CALL_EST_COST_USD if triage.severity in ("P0", "P1") else 0.0008
        if temporal.has_history and temporal.history_points:
            last_pt = temporal.history_points[-1]
            rd.summary = f"{rd.summary} 可参考 {last_pt.date} 的记录「{last_pt.label}」。"
            pm.summary = f"{pm.summary} 较早的记录显示「{last_pt.metric_value or last_pt.label}」。"
            ops.summary = f"{ops.summary} 历史节点参考：{last_pt.date}「{last_pt.label}」。"
        return title, summary, rd, pm, ops, cost, f"{self.strong_model}(heuristic)"
