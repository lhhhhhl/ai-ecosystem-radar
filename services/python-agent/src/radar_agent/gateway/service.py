"""RadarGatewayEngine: orchestrates L0 -> L1 -> L2 -> L3 -> L4 in a single zero-dependency runtime."""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from radar_agent.gateway.collector import (
    LocalL0L1Collector,
    load_source_packs,
    normalize_custom_source_input,
)
from radar_agent.gateway.dispatcher import LocalL3Dispatcher
from radar_agent.gateway.finops import (
    WORKLOAD_PRESETS,
    calculate_finops_bill_impact,
    parse_usage_csv,
    reverse_engineer_tokens_from_spend,
)
from radar_agent.gateway.intelligence import (
    answer_grounded_question,
    build_deprecation_calendar,
    build_migration_ticket,
    build_timeline_trends,
    compare_model_alternatives,
    evaluate_deadline_watchdog,
    match_role_channels,
)
from radar_agent.gateway.store import LocalSQLiteStore
from radar_agent.l1_mirror.denoiser import L1Denoiser
from radar_agent.l2.llm_client import DualModelLLMClient
from radar_agent.l2.memory import TemporalMemoryStore
from radar_agent.l2.pipeline import L2AttributionPipeline
from radar_agent.l4.evaluator import default_dataset_path, evaluate_dataset, save_eval_report
from radar_agent.l4.grounding import check_attribution_grounding, check_event_grounding
from radar_agent.l4.flywheel import (
    default_flywheel_path,
    default_policy_path,
    load_active_policy,
    load_combined_eval_dataset,
    run_feedback_flywheel_cycle,
    run_policy_grid_search,
)
from radar_agent.models.schemas import (
    CanonicalEvent,
    ChunkIngestRequest,
    DiffChunk,
    EventActivityRequest,
    FeedbackRequest,
    L1Policy,
    StageTrace,
    WorkflowUpdateRequest,
)


def _build_bootstrap_chunks() -> list[DiffChunk]:
    """Curated initial batch processed through REAL L1 -> L2 -> L3 engines on first boot."""
    chunks: list[DiffChunk] = []

    # 16 deterministic noise chunks (boilerplate, whitespace, SimHash paraphrase, typo) -> 0 LLM cost!
    noise_defs = [
        ("openai-changelog", "OpenAI API Changelog", "OpenAI", "llm_vendor", "https://platform.openai.com/docs/changelog", "Page Chrome", "Updated 3 minutes ago\nSign in\nPrivacy Policy", "Updated 14 minutes ago\nSign in\nPrivacy Policy"),
        ("anthropic-changelog", "Anthropic Claude Release Notes", "Anthropic", "llm_vendor", "https://docs.anthropic.com/en/release-notes/api", "Footer", "Last edited 2 hours ago\nWas this page helpful?\nYes\nNo", "Last edited 6 hours ago\nWas this page helpful?\nYes\nNo"),
        ("deepseek-pricing", "DeepSeek API Pricing & Models", "DeepSeek", "llm_vendor", "https://api-docs.deepseek.com/quick_start/pricing", "Build Meta", "build=a1b2c3d4\nDocs\nHome\nCookie Preferences", "build=f9e8d7c6\nDocs\nHome\nCookie Preferences"),
        ("gemini-changelog", "Google Gemini API Changelog", "Google", "llm_vendor", "https://ai.google.dev/gemini-api/docs/changelog", "Copyright", "Copyright 2025\nTerms of Service\nAll rights reserved", "Copyright 2025 - 2026\nTerms of Service\nAll rights reserved"),
        ("cursor-changelog", "Cursor Official Changelog", "Cursor", "ai_product", "https://www.cursor.com/changelog", "Tracking", "https://example.org/guide?utm_source=twitter&utm_medium=social", "https://example.org/guide?utm_source=linkedin&utm_medium=feed"),
        ("vllm-releases", "vLLM Releases & Breaking PRs", "vLLM", "oss_framework", "https://api.github.com/repos/vllm-project/vllm/releases", "Formatting", "Quickstart guide for workspace setup and local environment configuration.", "Quickstart guide   for workspace setup\nand local environment configuration."),
        ("langgraph-releases", "LangGraph GitHub Releases", "LangChain", "oss_framework", "https://api.github.com/repos/langchain-ai/langgraph/releases", "Formatting", "- Step one: verify credentials\n- Step two: inspect logs", "* Step one - verify credentials\n* Step two - inspect logs"),
        ("mcp-spec-releases", "Model Context Protocol (MCP) Releases", "MCP", "oss_framework", "https://api.github.com/repos/modelcontextprotocol/specification/releases", "Formatting", "Install the CLI package globally before running diagnostics.", "  Install the CLI package globally   before running diagnostics.  "),
        ("ollama-releases", "Ollama GitHub Releases", "Ollama", "oss_framework", "https://api.github.com/repos/ollama/ollama/releases", "Formatting", "Telemetry dashboard displays latency histograms across regions.", "Telemetry dashboard  displays  latency histograms\tacross regions."),
        ("dify-releases", "Dify Releases & Breaking PRs", "Dify", "oss_framework", "https://api.github.com/repos/langgenius/dify/releases", "Typo", "Please configure your enviroment variables carefully before starting.", "Please configure your environment variables carefully before starting."),
        ("litellm-releases", "LiteLLM Proxy & SDK Releases", "LiteLLM", "oss_framework", "https://api.github.com/repos/BerriAI/litellm/releases", "Typo", "You will recieve confirmation notifications in the console.", "You will receive confirmation notifications in the console."),
        ("perplexity-changelog", "Perplexity Product & API Updates", "Perplexity", "ai_product", "https://docs.perplexity.ai/changelog/changelog", "Typo", "Keep seperate workspace folders for staging and testing.", "Keep separate workspace folders for staging and testing."),
        (
            "openai-pricing", "OpenAI API Pricing", "OpenAI", "llm_vendor", "https://openai.com/api/pricing/", "Portal Intro",
            "Welcome to the developer documentation portal where teams explore interactive tutorials, walkthrough guides, architecture diagrams, authentication workflows, webhook handlers, environment variables, troubleshooting playbooks, workspace settings, dashboard charts, and community resources designed to help engineers build reliable applications faster every day.",
            "Welcome to the developer documentation portal where teams browse interactive tutorials, walkthrough guides, architecture diagrams, authentication workflows, webhook handlers, environment variables, troubleshooting playbooks, workspace settings, dashboard charts, and community resources designed to help engineers build reliable applications faster every day.",
        ),
        (
            "anthropic-pricing", "Anthropic Claude Pricing", "Anthropic", "llm_vendor", "https://docs.anthropic.com/en/docs/about-claude/pricing", "Portal Intro",
            "Welcome to the developer documentation portal where teams explore interactive tutorials, walkthrough guides, architecture diagrams, authentication workflows, webhook handlers, environment variables, troubleshooting playbooks, workspace settings, dashboard charts, and community resources designed to help engineers build reliable applications faster every day.",
            "Welcome to the developer documentation portal where teams explore interactive tutorials, starter guides, architecture diagrams, authentication workflows, webhook handlers, environment variables, troubleshooting playbooks, workspace settings, dashboard charts, and community resources designed to help engineers build reliable applications faster every day.",
        ),
        ("coze-changelog", "扣子 (Coze) 更新日志与计费说明", "ByteDance Coze", "ai_product", "https://www.coze.cn/open/docs/guides/changelog", "Footer", "sha=deadbeef01\nAccept all cookies\nSubscribe to newsletter", "sha=cafebabe99\nAccept all cookies\nSubscribe to newsletter"),
        ("aliyun-bailian-changelog", "阿里云百炼 模型更新与计费公告", "Aliyun Bailian", "llm_vendor", "https://help.aliyun.com/zh/model-studio/getting-started/models", "Formatting", "Batch jobs execute asynchronously inside isolated worker queues.", "Batch jobs execute asynchronously\ninside isolated worker queues."),
    ]
    for i, (sid, sname, vendor, cat, url, sec, before, after) in enumerate(noise_defs, start=1):
        chunks.append(
            DiffChunk(
                chunk_id=f"boot-noise-{i:02d}",
                source_id=sid,
                source_name=sname,
                vendor=vendor,
                category=cat,  # type: ignore[arg-type]
                source_url=url,
                chunk_type="markdown_block",
                section_path=sec,
                change_op="MODIFIED",
                before_text=before,
                after_text=after,
            )
        )

    # 7 real signal chunks (including 2-source DeepSeek price cut + 2-source Claude Code feature cluster!)
    signal_defs = [
        DiffChunk(
            chunk_id="boot-sig-01-deepseek-table",
            source_id="deepseek-pricing",
            source_name="DeepSeek API Pricing & Models",
            vendor="DeepSeek",
            category="llm_vendor",
            source_url="https://api-docs.deepseek.com/quick_start/pricing",
            chunk_type="pricing_cell",
            section_path="Model Pricing > deepseek-chat",
            change_op="MODIFIED",
            before_text="| deepseek-chat | $0.27 / 1M tokens (input) | $1.10 / 1M tokens (output) |\n| Cache Hit | $0.07 / 1M tokens | — |",
            after_text="| deepseek-chat | $0.14 / 1M tokens (-48.1% price cut) | $0.28 / 1M tokens (-74.5%) |\n| Cache Hit | $0.035 / 1M tokens (-50%) | — |",
            structured_diff={
                "model": "deepseek-chat",
                "input_old": 0.27,
                "input_new": 0.14,
                "input_delta_pct": -48.1,
                "output_old": 1.10,
                "output_new": 0.28,
                "output_delta_pct": -74.5,
            },
        ),
        DiffChunk(
            chunk_id="boot-sig-02-deepseek-blog",
            source_id="deepseek-blog",
            source_name="DeepSeek Official Blog",
            vendor="DeepSeek",
            category="llm_vendor",
            source_url="https://api-docs.deepseek.com/news",
            chunk_type="markdown_block",
            section_path="Announcements > Pricing Update",
            change_op="ADDED",
            before_text="Standard API pricing remains $0.27 input / $1.10 output per 1M tokens.",
            after_text="Effective today, deepseek-chat API pricing receives a major price cut to $0.14 input and $0.28 output per 1M tokens.",
        ),
        DiffChunk(
            chunk_id="boot-sig-03-openai-sunset",
            source_id="openai-changelog",
            source_name="OpenAI API Changelog",
            vendor="OpenAI",
            category="llm_vendor",
            source_url="https://platform.openai.com/docs/changelog",
            chunk_type="markdown_block",
            section_path="Deprecations > gpt-4-turbo",
            change_op="ADDED",
            before_text="gpt-4-turbo remains available in legacy endpoints.",
            after_text="Deprecation notice: gpt-4-turbo will be shut down and discontinued on 2026-09-01. Migrate active workloads to gpt-4.1 or gpt-4o.",
        ),
        DiffChunk(
            chunk_id="boot-sig-04-vllm-breaking",
            source_id="vllm-releases",
            source_name="vLLM Releases & Breaking PRs",
            vendor="vLLM",
            category="oss_framework",
            source_url="https://api.github.com/repos/vllm-project/vllm/releases",
            chunk_type="github_release",
            section_path="v0.14.0 Breaking Changes",
            change_op="ADDED",
            before_text="vLLM V0 engine available via VLLM_USE_V1=0 compatibility flag.",
            after_text="Breaking change in vLLM v0.14.0: removed support for legacy V0 engine; V1 engine is now mandatory and incompatible flags fail startup.",
        ),
        DiffChunk(
            chunk_id="boot-sig-05-claude-code-gh",
            source_id="claude-code-changelog",
            source_name="Claude Code Changelog",
            vendor="Anthropic",
            category="ai_product",
            source_url="https://api.github.com/repos/anthropics/claude-code/releases",
            chunk_type="github_release",
            section_path="Claude Code v1.2.0",
            change_op="ADDED",
            before_text="Claude Code v1.1.0 single-agent loop.",
            after_text="Introducing Claude Code v1.2.0: native hooks lifecycle callbacks and parallel subagent execution are now available.",
        ),
        DiffChunk(
            chunk_id="boot-sig-06-claude-code-docs",
            source_id="anthropic-changelog",
            source_name="Anthropic Claude Release Notes",
            vendor="Anthropic",
            category="llm_vendor",
            source_url="https://docs.anthropic.com/en/release-notes/api",
            chunk_type="markdown_block",
            section_path="Docs > Hooks & Subagents",
            change_op="ADDED",
            before_text="Subagent experimental flag documentation.",
            after_text="Claude Code v1.2.0 hooks and parallel subagent execution are now generally available with JSON tool permission rules.",
        ),
        DiffChunk(
            chunk_id="boot-sig-07-cursor-p2",
            source_id="cursor-changelog",
            source_name="Cursor Official Changelog",
            vendor="Cursor",
            category="ai_product",
            source_url="https://www.cursor.com/changelog",
            chunk_type="markdown_block",
            section_path="Editor Polish > Terminal Tabs",
            change_op="ADDED",
            before_text="Single terminal pane in composer.",
            after_text="Added keyboard shortcut customization for integrated terminal tab cycling inside Cursor IDE.",
        ),
    ]
    return chunks + signal_defs


DEFAULT_STACK_PROFILE: dict[str, Any] = {
    "vendors": ["DeepSeek", "OpenAI", "Anthropic", "vLLM"],
    "entities": ["deepseek-chat", "gpt-4-turbo", "gpt-4o", "claude-code", "vllm", "mcp"],
    "custom_keywords": [],
    "input_mode": "tokens",  # 'spend' | 'tokens' | 'csv'
    "monthly_spend": 0.0,
    "spend_currency": "CNY",
    "workload_preset": "agent_code",
    "monthly_input_mtok": 200.0,
    "monthly_output_mtok": 50.0,
    "cache_hit_ratio": 0.0,
    "long_context_ratio": 0.0,
    "batch_ratio": 0.0,
    "usd_cny_rate": 7.2,
    # Optional per-model / per-vendor monthly usage overrides: [{"name", "input_mtok", "output_mtok"}]
    "usage": [],
}

SCHEDULER_TICK_SECONDS = 30.0
DEMO_CHUNK_PREFIXES = ("boot-", "sim-")


def _normalize_hhmm(value: Any) -> str:
    m = re.match(r"^\s*(\d{1,2})[:：](\d{1,2})\s*$", str(value or ""))
    if not m:
        return "09:30"
    hh, mm = min(23, int(m.group(1))), min(59, int(m.group(2)))
    return f"{hh:02d}:{mm:02d}"


def _event_data_origin(event: CanonicalEvent) -> str:
    """'live' = fetched from a real upstream source, 'manual' = injected via API/sandbox, 'demo' = bootstrap/simulated."""
    ids = [p.chunk_id for p in event.provenance]
    if any(i.startswith("live-") and not i.startswith("live-req-") for i in ids):
        return "live"
    if any(not i.startswith(DEMO_CHUNK_PREFIXES) for i in ids):
        return "manual"
    return "demo"

VENDOR_ALIASES: dict[str, list[str]] = {
    "aliyun bailian": ["qwen", "通义千问", "bailian", "百炼"],
    "volcengine ark": ["doubao", "豆包", "volcengine", "火山方舟"],
    "google": ["gemini", "google"],
    "langchain": ["langgraph", "langchain"],
    "bytedance coze": ["coze", "扣子"],
    "anthropic": ["claude", "anthropic"],
    "openai": ["gpt", "o3", "o4", "openai"],
    "deepseek": ["deepseek"],
}

DEFAULT_AVAILABLE_LIBRARIES: list[str] = [
    "deepseek-chat",
    "deepseek-reasoner",
    "gpt-4o",
    "gpt-4-turbo",
    "gpt-4.1",
    "claude-3.5-sonnet",
    "claude-code",
    "gemini-2.5-pro",
    "qwen-plus",
    "doubao-1.5-pro",
    "mcp",
    "langgraph",
    "vllm",
    "litellm",
    "ollama",
    "dify",
    "cursor",
    "sglang",
]


ONBOARDING_STACK_PRESETS: dict[str, dict[str, Any]] = {
    "cn_app": {
        "id": "cn_app",
        "label": "国内大模型 + 应用编排",
        "description": "DeepSeek / 阿里云百炼 / 火山方舟 + Dify / 扣子",
        "vendors": ["DeepSeek", "Aliyun Bailian", "Volcengine Ark", "Dify", "ByteDance Coze"],
        "entities": ["deepseek-chat", "deepseek-reasoner", "qwen-plus", "doubao-1.5-pro", "dify", "coze"],
    },
    "global_agent": {
        "id": "global_agent",
        "label": "海外旗舰 + Agent 工程",
        "description": "OpenAI / Anthropic / Google + LangGraph / MCP / Claude Code",
        "vendors": ["OpenAI", "Anthropic", "Google", "LangChain", "MCP", "Cursor"],
        "entities": ["gpt-4o", "gpt-4.1", "gpt-4-turbo", "claude-3.5-sonnet", "claude-code", "gemini-2.5-pro", "langgraph", "mcp", "cursor"],
    },
    "self_hosted": {
        "id": "self_hosted",
        "label": "自建推理 + 开源生态",
        "description": "vLLM / SGLang / Ollama / LiteLLM + DeepSeek",
        "vendors": ["vLLM", "SGLang", "Ollama", "LiteLLM", "DeepSeek"],
        "entities": ["vllm", "sglang", "ollama", "litellm", "deepseek-chat", "deepseek-reasoner"],
    },
}


class RadarGatewayEngine:
    """Full-stack L0 -> L1 -> L2 -> L3 -> L4 orchestrator backed by LocalSQLiteStore."""

    def __init__(
        self,
        db_path: Path | str = "data/radar_local.db",
        golden_path: Path | None = None,
        flywheel_path: Path | None = None,
        policy_path: Path | None = None,
        sources_config_path: Path | None = None,
        bootstrap: bool = True,
        enable_scheduler_thread: bool = False,
        demo_mode: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._collect_lock = threading.Lock()
        self.store = LocalSQLiteStore(db_path=db_path)
        self.collector = LocalL0L1Collector(sources_config_path=sources_config_path)
        self.collector.seed_store(self.store)
        # Respect sources the user deleted in the UI (YAML seeds would otherwise re-create them on boot)
        for deleted_id in self.store.get_setting("deleted_source_ids", []) or []:
            self.store.delete_source(str(deleted_id))
        self.dispatcher = LocalL3Dispatcher()

        self.golden_path = golden_path or default_dataset_path()
        self.flywheel_path = flywheel_path or default_flywheel_path()
        self.policy_path = policy_path or default_policy_path()

        self.policy: L1Policy = load_active_policy(self.policy_path)
        self.denoiser = L1Denoiser(
            simhash_threshold=self.policy.simhash_threshold,
            min_substantive_tokens=self.policy.min_substantive_tokens,
        )
        self.llm = DualModelLLMClient(extra_noise_patterns=self.policy.extra_noise_patterns)
        self.memory = TemporalMemoryStore(
            store=self.store,
            seed_baseline=not bool(self.store.get_setting("demo_purged", False)),
        )
        self.pipeline = L2AttributionPipeline(llm_client=self.llm, memory=self.memory)

        # Load persisted runtime settings (LLM + Webhook + Scheduler)
        self.demo_mode = demo_mode
        self._enable_scheduler_thread = enable_scheduler_thread and not demo_mode
        self._runtime_cfg = self._load_initial_runtime_config()
        self._apply_runtime_config(self._runtime_cfg)

        self._scheduler_stop = threading.Event()
        self._scheduler_wake = threading.Event()
        sched_state = self.store.get_setting("scheduler_state", {}) or {}
        self._scheduler_last_run: str = str(sched_state.get("last_run") or "")
        self._scheduler_next_run: str = ""
        self._scheduler_last_summary: str = str(sched_state.get("last_summary") or "尚未执行自动巡检")
        self._scheduler_thread: threading.Thread | None = None

        # Hydrate active clustering window from persisted DB events
        existing_events = self.store.list_events(limit=200)
        if existing_events:
            self.memory.load_active_events(existing_events)

        if (
            bootstrap
            and not self.store.get_setting("demo_purged", False)
            and self.store.get_metrics()["total_diff_chunks"] == 0
        ):
            self._bootstrap_initial_data()

        if self._enable_scheduler_thread:
            self._start_scheduler_thread()

    def _load_initial_runtime_config(self) -> dict[str, Any]:
        saved = self.store.get_setting("runtime_config", {}) or {}
        return {
            "llm_base_url": saved.get("llm_base_url") or os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
            "llm_api_key": saved.get("llm_api_key") if "llm_api_key" in saved else os.getenv("LLM_API_KEY", ""),
            "llm_light_model": saved.get("llm_light_model") or os.getenv("LLM_LIGHT_MODEL", "gpt-4o-mini"),
            "llm_strong_model": saved.get("llm_strong_model") or os.getenv("LLM_STRONG_MODEL", "gpt-4o"),
            "feishu_webhook_url": saved.get("feishu_webhook_url") if "feishu_webhook_url" in saved else os.getenv("FEISHU_WEBHOOK_URL", ""),
            "generic_webhook_url": saved.get("generic_webhook_url") if "generic_webhook_url" in saved else os.getenv("GENERIC_WEBHOOK_URL", ""),
            "smtp_host": saved.get("smtp_host") if "smtp_host" in saved else os.getenv("SMTP_HOST", ""),
            "smtp_port": int(saved.get("smtp_port") or os.getenv("SMTP_PORT", "587") or 587),
            "smtp_user": saved.get("smtp_user") if "smtp_user" in saved else os.getenv("SMTP_USER", ""),
            "smtp_pass": saved.get("smtp_pass") if "smtp_pass" in saved else os.getenv("SMTP_PASS", ""),
            "alert_email_to": saved.get("alert_email_to") if "alert_email_to" in saved else os.getenv("ALERT_EMAIL_TO", ""),
            "github_token": saved.get("github_token") if "github_token" in saved else os.getenv("GITHUB_TOKEN", ""),
            "scheduler_enabled": (
                bool(saved["scheduler_enabled"])
                if "scheduler_enabled" in saved
                else (
                    os.getenv("RADAR_SCHEDULER_ENABLED", "").lower() in ("1", "true", "yes")
                    if os.getenv("RADAR_SCHEDULER_ENABLED") is not None
                    else bool(getattr(self, "_enable_scheduler_thread", False))
                )
            ),
            "scheduler_interval_minutes": max(5, int(saved.get("scheduler_interval_minutes") or 60)),
            "scheduler_mode": saved.get("scheduler_mode") if saved.get("scheduler_mode") in ("live", "simulate") else "live",
            "feishu_secret": str(saved.get("feishu_secret") if "feishu_secret" in saved else os.getenv("FEISHU_WEBHOOK_SECRET", "")),
            "generic_webhook_secret": str(saved.get("generic_webhook_secret") if "generic_webhook_secret" in saved else os.getenv("GENERIC_WEBHOOK_SECRET", "")),
            "briefing_auto_enabled": bool(saved.get("briefing_auto_enabled", False)),
            "briefing_auto_time": _normalize_hhmm(saved.get("briefing_auto_time") or "09:30"),
            "briefing_auto_period": saved.get("briefing_auto_period") if saved.get("briefing_auto_period") in ("daily", "weekly") else "daily",
            "briefing_auto_only_relevant": bool(saved.get("briefing_auto_only_relevant", True)),
        }

    def _apply_runtime_config(self, cfg: dict[str, Any]) -> None:
        if self.demo_mode:
            self.llm.configure(api_key="")
            self.dispatcher.configure(feishu_webhook_url="", generic_webhook_url="", smtp_host="")
            self.collector.github_token = ""
            cfg["scheduler_enabled"] = False
            cfg["briefing_auto_enabled"] = False
            return
        self.llm.configure(
            base_url=cfg["llm_base_url"],
            api_key=cfg["llm_api_key"],
            light_model=cfg["llm_light_model"],
            strong_model=cfg["llm_strong_model"],
        )
        self.dispatcher.configure(
            feishu_webhook_url=cfg["feishu_webhook_url"],
            generic_webhook_url=cfg["generic_webhook_url"],
            smtp_host=cfg["smtp_host"],
            smtp_port=cfg["smtp_port"],
            smtp_user=cfg["smtp_user"],
            smtp_pass=cfg["smtp_pass"],
            alert_email_to=cfg["alert_email_to"],
            feishu_secret=cfg.get("feishu_secret", ""),
            generic_webhook_secret=cfg.get("generic_webhook_secret", ""),
        )
        self.collector.github_token = str(cfg.get("github_token") or "").strip()

    def _start_scheduler_thread(self) -> None:
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        self._scheduler_thread = threading.Thread(target=self._scheduler_loop, daemon=True, name="radar-scheduler")
        self._scheduler_thread.start()

    # ------------------------------------------------------------------
    # Background patrol: per-source interval polling + scheduled briefing push
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_iso(value: str) -> datetime | None:
        if not value:
            return None
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def _source_next_due(self, src: dict[str, Any]) -> datetime | None:
        """Returns when a source is next due for a live fetch (None = due immediately)."""
        last_dt = self._parse_iso(str(src.get("last_fetched_at") or ""))
        # Simulated fetch states do not count as a real observation of the upstream source
        if last_dt is None or str(src.get("last_fetch_mode") or "").startswith("simulate"):
            return None
        interval = max(5, int(src.get("poll_interval_minutes") or self._runtime_cfg.get("scheduler_interval_minutes", 60)))
        return last_dt + timedelta(minutes=interval)

    def due_sources(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or datetime.now(timezone.utc)
        due: list[dict[str, Any]] = []
        for src in self.store.list_sources():
            if not src.get("enabled", True):
                continue
            nxt = self._source_next_due(src)
            if nxt is None or nxt <= now:
                due.append(src)
        return due

    def _next_patrol_at(self) -> str:
        if not self._runtime_cfg.get("scheduler_enabled", False):
            return ""
        candidates: list[datetime] = []
        now = datetime.now(timezone.utc)
        for src in self.store.list_sources():
            if not src.get("enabled", True):
                continue
            nxt = self._source_next_due(src)
            candidates.append(nxt or now)
        if not candidates:
            return ""
        return max(min(candidates), now).isoformat()

    def run_scheduler_tick(self, now: datetime | None = None, force: bool = False) -> dict[str, Any]:
        """Executes one background patrol iteration. Public so tests / admin endpoints can drive it."""
        out: dict[str, Any] = {"collected": None, "briefing": None, "due_count": 0}
        if force or self._runtime_cfg.get("scheduler_enabled", False):
            due = self.due_sources(now)
            out["due_count"] = len(due)
            if due:
                try:
                    out["collected"] = self.run_collection(
                        mode="live",
                        source_ids=[s["id"] for s in due],
                        trigger="manual_tick" if force else "scheduler",
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    self._record_patrol(f"自动巡检异常: {exc}", trigger="scheduler")
        out["briefing"] = self._maybe_auto_send_briefing(now)
        return out

    def _maybe_auto_send_briefing(self, now: datetime | None = None) -> dict[str, Any] | None:
        cfg = self._runtime_cfg
        if not cfg.get("briefing_auto_enabled", False):
            return None
        local_now = (now or datetime.now(timezone.utc)).astimezone()
        hh, mm = (int(x) for x in _normalize_hhmm(cfg.get("briefing_auto_time", "09:30")).split(":"))
        if (local_now.hour, local_now.minute) < (hh, mm):
            return None
        period = cfg.get("briefing_auto_period", "daily")
        if period == "weekly" and local_now.weekday() != 0:
            return None
        today = local_now.strftime("%Y-%m-%d")
        state = self.store.get_setting("briefing_auto_state", {}) or {}
        if state.get("last_sent_date") == today:
            return None
        res = self.send_briefing(
            only_relevant=bool(cfg.get("briefing_auto_only_relevant", True)),
            period=period,
            style="compact",
        )
        self.store.set_setting(
            "briefing_auto_state",
            {
                "last_sent_date": today,
                "last_sent_at": datetime.now(timezone.utc).isoformat(),
                "last_result": res.get("message", ""),
                "ok": bool(res.get("ok")),
            },
        )
        return res

    def _record_patrol(self, summary: str, trigger: str, result: dict[str, Any] | None = None) -> None:
        self._scheduler_last_run = datetime.now(timezone.utc).isoformat()
        self._scheduler_last_summary = summary
        self.store.set_setting(
            "scheduler_state",
            {"last_run": self._scheduler_last_run, "last_summary": self._scheduler_last_summary},
        )
        history = self.store.get_setting("collect_history", []) or []
        entry = {"at": self._scheduler_last_run, "trigger": trigger, "summary": summary}
        if result:
            entry.update(
                {
                    k: result.get(k)
                    for k in ("mode", "sources_checked", "http_304_hits", "http_200_updates", "failures", "new_events_created")
                }
            )
            entry["errors"] = (result.get("errors") or [])[:5]
        history.insert(0, entry)
        self.store.set_setting("collect_history", history[:30])

    def get_scheduler_status(self) -> dict[str, Any]:
        sources = self.store.list_sources()
        enabled_sources = [s for s in sources if s.get("enabled", True)]
        failing = [s for s in enabled_sources if int(s.get("consecutive_failures") or 0) > 0]
        brief_state = self.store.get_setting("briefing_auto_state", {}) or {}
        return {
            "enabled": bool(self._runtime_cfg.get("scheduler_enabled", False)),
            "running": bool(self._scheduler_thread and self._scheduler_thread.is_alive()),
            "tick_seconds": SCHEDULER_TICK_SECONDS,
            "default_interval_minutes": self._runtime_cfg.get("scheduler_interval_minutes", 60),
            "last_run": self._scheduler_last_run,
            "last_summary": self._scheduler_last_summary,
            "next_run": self._next_patrol_at(),
            "due_now": len(self.due_sources()) if self._runtime_cfg.get("scheduler_enabled", False) else 0,
            "sources_enabled": len(enabled_sources),
            "sources_failing": len(failing),
            "history": (self.store.get_setting("collect_history", []) or [])[:15],
            "briefing_auto_enabled": bool(self._runtime_cfg.get("briefing_auto_enabled", False)),
            "briefing_auto_time": self._runtime_cfg.get("briefing_auto_time", "09:30"),
            "briefing_last_sent_at": brief_state.get("last_sent_at", ""),
            "briefing_last_result": brief_state.get("last_result", ""),
        }

    def _scheduler_loop(self) -> None:
        # Brief initial delay so HTTP server binds immediately before first live patrol
        self._scheduler_wake.wait(timeout=2.0)
        self._scheduler_wake.clear()
        while not self._scheduler_stop.is_set():
            try:
                self.run_scheduler_tick()
                self.run_deadline_watchdog()
            except Exception as exc:  # pragma: no cover - defensive
                self._record_patrol(f"自动巡检异常: {exc}", trigger="scheduler")
            self._scheduler_next_run = self._next_patrol_at()
            self._scheduler_wake.wait(timeout=SCHEDULER_TICK_SECONDS)
            self._scheduler_wake.clear()

    def stop_scheduler(self) -> None:
        self._scheduler_stop.set()
        self._scheduler_wake.set()

    def _bootstrap_initial_data(self) -> None:
        # Mark initial 304 states for simulated cache-hit telemetry
        self.collector.collect_simulate(self.store, source_ids=[s["id"] for s in self.store.list_sources() if s["id"] not in {"deepseek-pricing", "openai-changelog", "vllm-releases", "claude-code-changelog", "anthropic-changelog", "cursor-changelog"}])
        for chunk in _build_bootstrap_chunks():
            self.ingest_chunk(chunk)
        # Seed latest eval report into DB if available on disk
        latest_json = self.golden_path.parent / "latest_report.json"
        if latest_json.exists():
            try:
                from radar_agent.models.schemas import EvalReport

                rep = EvalReport.model_validate_json(latest_json.read_text(encoding="utf-8"))
                self.store.save_eval_run(rep)
            except Exception:
                pass

    def ingest_chunk(self, chunk: DiffChunk) -> dict[str, Any]:
        with self._lock:
            checked = self.denoiser.evaluate_chunk(chunk)
            self.store.save_diff_chunk(checked)

            if checked.l1_decision != "PASSED":
                trace = StageTrace(
                    l1_decision=checked.l1_decision,
                    l1_reason=checked.l1_reason,
                    simhash_dist=checked.simhash_dist,
                    stage_reached="L1_DROPPED",
                    latency_ms=0.1,
                )
                return {
                    "chunk": checked.model_dump(),
                    "trace": trace.model_dump(),
                    "event": None,
                    "delivery": None,
                }

            outcome = self.pipeline.process_chunk(checked)
            if outcome.event is None:
                trace = StageTrace(
                    l1_decision=checked.l1_decision,
                    l1_reason=checked.l1_reason,
                    simhash_dist=checked.simhash_dist,
                    stage_reached="L2_DROPPED_NOISE",
                    triage_severity=outcome.triage.severity,
                    triage_confidence=outcome.triage.confidence,
                    latency_ms=outcome.latency_ms,
                )
                return {
                    "chunk": checked.model_dump(),
                    "trace": trace.model_dump(),
                    "event": None,
                    "delivery": None,
                }

            self.store.upsert_event(outcome.event)
            delivery_dict: dict[str, Any] | None = None
            if not outcome.merged_into_existing:
                rec = self.dispatcher.route_event(outcome.event)
                self.store.save_delivery(rec)
                delivery_dict = rec.model_dump()

            trace = StageTrace(
                l1_decision=checked.l1_decision,
                l1_reason=checked.l1_reason,
                simhash_dist=checked.simhash_dist,
                stage_reached=outcome.stage_reached,  # type: ignore[arg-type]
                triage_severity=outcome.triage.severity,
                triage_confidence=outcome.triage.confidence,
                cluster_matched_event_id=outcome.cluster_matched_event_id,
                temporal_hit=outcome.temporal_hit,
                latency_ms=outcome.latency_ms,
            )
            return {
                "chunk": checked.model_dump(),
                "trace": trace.model_dump(),
                "event": self.annotate_event(outcome.event),
                "delivery": delivery_dict,
            }

    # ------------------------------------------------------------------
    # Stack Profile, Relevance Matching, Cost Estimation & Briefings
    # ------------------------------------------------------------------
    def _build_stack_catalog(self) -> tuple[list[str], list[str]]:
        vendors: list[str] = []
        seen_v: set[str] = set()
        for src in self.store.list_sources():
            v = str(src.get("vendor") or "").strip()
            if v and v.lower() not in seen_v:
                seen_v.add(v.lower())
                vendors.append(v)
        for v in DEFAULT_STACK_PROFILE["vendors"]:
            if v.lower() not in seen_v:
                seen_v.add(v.lower())
                vendors.append(v)

        libs: list[str] = []
        seen_l: set[str] = set()
        for lib in DEFAULT_AVAILABLE_LIBRARIES:
            if lib.lower() not in seen_l:
                seen_l.add(lib.lower())
                libs.append(lib)
        for src in self.store.list_sources():
            repo = str(src.get("repo") or "").strip()
            if repo and "/" in repo:
                name = repo.split("/")[-1].lower()
                if name not in seen_l:
                    seen_l.add(name)
                    libs.append(name)
        return vendors, libs

    def get_stack_profile(self) -> dict[str, Any]:
        saved = self.store.get_setting("stack_profile")
        merged = dict(DEFAULT_STACK_PROFILE)
        if saved:
            merged.update(saved)
        merged["usage"] = list(merged.get("usage") or [])
        avail_vendors, avail_libs = self._build_stack_catalog()
        merged["available_vendors"] = avail_vendors
        merged["available_libraries"] = avail_libs
        return merged

    @staticmethod
    def _parse_usage_rows(rows: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()
            if not name or name.lower() in seen:
                continue
            try:
                in_m = max(0.0, float(row.get("input_mtok") or 0.0))
                out_m = max(0.0, float(row.get("output_mtok") or 0.0))
            except (TypeError, ValueError):
                continue
            seen.add(name.lower())
            out.append({"name": name, "input_mtok": in_m, "output_mtok": out_m})
        return out

    def update_stack_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_stack_profile()
        mode = str(payload.get("input_mode", cur.get("input_mode", "tokens"))).strip().lower()
        if mode not in ("spend", "tokens", "csv"):
            mode = "tokens"
        spend_ccy = str(payload.get("spend_currency", cur.get("spend_currency", "CNY"))).strip().upper()
        if spend_ccy not in ("CNY", "USD"):
            spend_ccy = "CNY"
        preset = str(payload.get("workload_preset", cur.get("workload_preset", "agent_code"))).strip().lower()
        if preset not in WORKLOAD_PRESETS:
            preset = "agent_code"
        updated = {
            "vendors": [str(v).strip() for v in payload.get("vendors", cur["vendors"]) if str(v).strip()],
            "entities": [str(e).strip().lower() for e in payload.get("entities", cur["entities"]) if str(e).strip()],
            "custom_keywords": [str(k).strip() for k in payload.get("custom_keywords", cur["custom_keywords"]) if str(k).strip()],
            "input_mode": mode,
            "monthly_spend": max(0.0, float(payload.get("monthly_spend", cur.get("monthly_spend", 0.0)))),
            "spend_currency": spend_ccy,
            "workload_preset": preset,
            "monthly_input_mtok": max(0.0, float(payload.get("monthly_input_mtok", cur["monthly_input_mtok"]))),
            "monthly_output_mtok": max(0.0, float(payload.get("monthly_output_mtok", cur["monthly_output_mtok"]))),
            "cache_hit_ratio": max(0.0, min(0.95, float(payload.get("cache_hit_ratio", cur.get("cache_hit_ratio", 0.0))))),
            "long_context_ratio": max(0.0, min(1.0, float(payload.get("long_context_ratio", cur.get("long_context_ratio", 0.0))))),
            "batch_ratio": max(0.0, min(1.0, float(payload.get("batch_ratio", cur.get("batch_ratio", 0.0))))),
            "usd_cny_rate": max(1.0, float(payload.get("usd_cny_rate", cur.get("usd_cny_rate", 7.2)))),
            "usage": self._parse_usage_rows(payload.get("usage", cur.get("usage", []))),
        }
        self.store.set_setting("stack_profile", updated)
        return self.get_stack_profile()

    def import_usage_csv(self, csv_text: str, *, merge: bool = True) -> dict[str, Any]:
        parsed = parse_usage_csv(csv_text)
        cur = self.get_stack_profile()
        existing_map = {str(r["name"]).lower(): r for r in (cur.get("usage") or [])} if merge else {}
        for row in parsed["usage"]:
            existing_map[str(row["name"]).lower()] = row
        payload: dict[str, Any] = {
            "input_mode": "csv",
            "usage": list(existing_map.values()),
        }
        if parsed["detected_cache_hit_ratio"] is not None:
            payload["cache_hit_ratio"] = parsed["detected_cache_hit_ratio"]
        profile = self.update_stack_profile(payload)
        return {
            "imported_models": parsed["models_count"],
            "rows_parsed": parsed["rows_parsed"],
            "detected_cache_hit_ratio": parsed["detected_cache_hit_ratio"],
            "profile": profile,
        }

    @staticmethod
    def _resolve_usage(prof: dict[str, Any], model: str, vendor: str) -> tuple[float, float, str]:
        """Picks the most specific monthly usage (model > vendor > global default)."""
        model_l = (model or "").lower()
        vendor_l = (vendor or "").lower()
        rows = prof.get("usage") or []
        for row in rows:
            name_l = str(row.get("name", "")).lower()
            if name_l and model_l and (name_l == model_l or name_l in model_l or model_l in name_l):
                return float(row["input_mtok"]), float(row["output_mtok"]), f"按「{row['name']}」单独设置的用量"
        for row in rows:
            name_l = str(row.get("name", "")).lower()
            if name_l and vendor_l and (name_l == vendor_l or name_l in VENDOR_ALIASES.get(vendor_l, [])):
                return float(row["input_mtok"]), float(row["output_mtok"]), f"按「{row['name']}」厂商用量"
        return (
            float(prof.get("monthly_input_mtok", 0.0)),
            float(prof.get("monthly_output_mtok", 0.0)),
            "按默认月用量",
        )

    @staticmethod
    def _extract_pricing_numbers(anchor_sd: dict[str, Any], before_text: str, after_text: str) -> dict[str, float] | None:
        price_pat = re.compile(r"(?:[$¥]\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*元)")

        def _find_prices(text: str) -> list[float]:
            vals: list[float] = []
            for m in price_pat.finditer(text or ""):
                raw = m.group(1) or m.group(2)
                if raw is not None:
                    vals.append(float(raw))
            return vals

        if "input_old" in anchor_sd and "input_new" in anchor_sd:
            out = {
                "input_old": float(anchor_sd["input_old"]),
                "input_new": float(anchor_sd["input_new"]),
            }
            if "output_old" in anchor_sd and "output_new" in anchor_sd:
                out["output_old"] = float(anchor_sd["output_old"])
                out["output_new"] = float(anchor_sd["output_new"])
            else:
                b_nums = _find_prices(before_text)
                a_nums = _find_prices(after_text)
                if len(b_nums) >= 2 and len(a_nums) >= 2:
                    out["output_old"] = b_nums[1]
                    out["output_new"] = a_nums[1]
            return out
        # Regex fallback for "$X / 1M" or "X元/千Tokens" patterns in before/after text
        b_nums = _find_prices(before_text)
        a_nums = _find_prices(after_text)
        if b_nums and a_nums:
            out = {"input_old": b_nums[0], "input_new": a_nums[0]}
            if len(b_nums) >= 2 and len(a_nums) >= 2:
                out["output_old"] = b_nums[1]
                out["output_new"] = a_nums[1]
            return out
        return None

    @staticmethod
    def _token_in_text(token: str, text: str) -> bool:
        tok = (token or "").strip().lower()
        if not tok:
            return False
        if tok.isascii() and len(tok) <= 3:
            return bool(re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", text))
        return tok in text

    def annotate_event(self, event: CanonicalEvent, profile: dict[str, Any] | None = None) -> dict[str, Any]:
        prof = profile or self.get_stack_profile()
        vendor_display = {v.lower(): v for v in prof.get("vendors", [])}
        watched_vendors = set(vendor_display)
        watched_entities = {e.lower() for e in prof.get("entities", [])}
        # Models the user entered usage for are implicitly part of their stack
        watched_entities |= {str(r.get("name", "")).lower() for r in prof.get("usage", []) if r.get("name")}
        watched_entities.discard("")
        custom_kws = [k.lower() for k in prof.get("custom_keywords", []) if k.strip()]

        matched_tags: list[str] = []
        ev_vendor_l = event.vendor.lower()
        prov_text = " ".join(f"{p.source_id} {p.source_name}" for p in event.provenance).lower()
        haystack = f"{event.title} {event.summary} {' '.join(event.entities)} {prov_text}".lower()

        def _add_tag(tag: str) -> None:
            if tag and tag.lower() not in {t.lower() for t in matched_tags}:
                matched_tags.append(tag)

        if ev_vendor_l in watched_vendors:
            _add_tag(vendor_display[ev_vendor_l])
        else:
            for wv in watched_vendors:
                aliases = VENDOR_ALIASES.get(wv, [wv])
                if self._token_in_text(wv, prov_text) or any(
                    self._token_in_text(a, ev_vendor_l) or self._token_in_text(a, haystack) for a in aliases
                ):
                    _add_tag(vendor_display[wv])
                    break

        for ent in event.entities:
            ent_l = ent.lower()
            if ent_l in watched_entities or ent_l.replace(" ", "-") in watched_entities:
                _add_tag(ent)

        for we in watched_entities:
            if self._token_in_text(we, haystack):
                _add_tag(we)

        for kw in custom_kws:
            if self._token_in_text(kw, haystack):
                _add_tag(kw)

        matched = bool(matched_tags)
        reason = f"命中你的技术栈: {', '.join(matched_tags)}" if matched else "未命中当前关注栈（全生态动态）"

        # Monthly cost delta estimation (supports USD/1M and CNY/1K tokens)
        est_delta: float | None = None
        cost_summary: str | None = None
        cost_breakdown: dict[str, Any] | None = None

        for anchor in event.provenance:
            sd = anchor.structured_diff or {}
            is_pricing_ctx = (
                "input_old" in sd or anchor.chunk_type == "pricing_cell" or event.change_type == "pricing"
            )
            if not is_pricing_ctx:
                continue
            prices = self._extract_pricing_numbers(sd, anchor.before_excerpt, anchor.after_excerpt)
            if not prices:
                continue
            model_name = str(sd.get("model") or (event.entities[0] if event.entities else event.vendor))
            combined_excerpt = f"{anchor.before_excerpt}\n{anchor.after_excerpt}".lower()
            is_cny = ("¥" in combined_excerpt) or ("元/" in combined_excerpt) or ("千tokens" in combined_excerpt)
            is_1k_unit = ("千tokens" in combined_excerpt) or ("/1k" in combined_excerpt) or ("/ 1k" in combined_excerpt)
            currency = "CNY" if is_cny else "USD"
            fx = float(prof.get("usd_cny_rate", 7.2) or 7.2)

            in_old = prices["input_old"]
            in_new = prices["input_new"]
            out_old = prices.get("output_old")
            out_new = prices.get("output_new")

            if prof.get("input_mode") == "spend" and float(prof.get("monthly_spend") or 0.0) > 0:
                in_mtok, out_mtok, usage_basis = reverse_engineer_tokens_from_spend(
                    float(prof["monthly_spend"]),
                    str(prof.get("spend_currency", "CNY")),
                    input_price=in_old,
                    output_price=out_old,
                    price_currency=currency,
                    is_1k_unit=is_1k_unit,
                    workload_preset=str(prof.get("workload_preset", "agent_code")),
                    usd_cny_rate=fx,
                )
            else:
                in_mtok, out_mtok, usage_basis = self._resolve_usage(prof, model_name, event.vendor)

            finops_res = calculate_finops_bill_impact(
                model_name=model_name,
                usage_basis=usage_basis,
                in_mtok=in_mtok,
                out_mtok=out_mtok,
                in_old=in_old,
                in_new=in_new,
                out_old=out_old,
                out_new=out_new,
                currency=currency,
                is_1k_unit=is_1k_unit,
                cache_hit_ratio=float(prof.get("cache_hit_ratio", 0.0) or 0.0),
                long_context_ratio=float(prof.get("long_context_ratio", 0.0) or 0.0),
                batch_ratio=float(prof.get("batch_ratio", 0.0) or 0.0),
                usd_cny_rate=fx,
            )
            est_delta = finops_res["est_delta_usd"]
            cost_summary = finops_res["cost_summary"]
            cost_breakdown = finops_res["cost_breakdown"]
            break

        data = event.model_dump(mode="json")
        data["data_origin"] = _event_data_origin(event)
        data["relevance"] = {
            "matched": matched,
            "matched_tags": matched_tags,
            "reason": reason,
            "estimated_monthly_delta_usd": est_delta,
            "cost_summary": cost_summary,
            "cost_breakdown": cost_breakdown,
        }
        return data

    def list_annotated_events(
        self,
        severity: str = "",
        category: str = "",
        status: str = "",
        query: str = "",
        only_relevant: bool = False,
        pin_relevant: bool = True,
        limit: int = 100,
        origin: str = "",
        role: str = "",
        assignee: str = "",
    ) -> list[dict[str, Any]]:
        profile = self.get_stack_profile()
        sev_tokens = [s.strip().upper() for s in re.split(r"[,+]", severity or "") if s.strip() and s.strip().upper() != "ALL"]
        sql_sev = sev_tokens[0] if len(sev_tokens) == 1 else ""
        fetch_limit = max(limit * 3, 200) if (only_relevant or len(sev_tokens) > 1 or origin or role or assignee) else limit
        events = self.store.list_events(severity=sql_sev, category=category, status=status, query=query, limit=fetch_limit)
        if len(sev_tokens) > 1:
            allowed_sevs = set(sev_tokens)
            events = [ev for ev in events if ev.severity in allowed_sevs]
        if assignee.strip():
            target_assignee = assignee.strip().lower()
            events = [ev for ev in events if ev.assignee.lower() == target_assignee]

        role_norm = (role or "").strip().lower()
        role_channel = None
        if role_norm in ("rd", "pm", "ops"):
            channels = self.store.list_role_channels()
            role_channel = next((c for c in channels if c["role"] == role_norm), None)

        annotated = [self.annotate_event(ev, profile=profile) for ev in events]
        if role_norm in ("rd", "pm", "ops"):
            allowed_ctypes = set(role_channel["change_types"]) if (role_channel and role_channel.get("change_types")) else set()
            for item in annotated:
                role_match = (not allowed_ctypes) or (item.get("change_type") in allowed_ctypes)
                item["role_view"] = {
                    "role": role_norm,
                    "focused": role_match,
                }
        if only_relevant:
            annotated = [item for item in annotated if item["relevance"]["matched"]]
        origin_tokens = {o.strip().lower() for o in (origin or "").split(",") if o.strip() and o.strip().upper() != "ALL"}
        if origin_tokens:
            annotated = [item for item in annotated if item.get("data_origin") in origin_tokens]
        sev_rank = {"P0": 0, "P1": 1, "P2": 2}
        if pin_relevant:
            annotated.sort(
                key=lambda item: (
                    0 if item.get("role_view", {}).get("focused", True) else 1,
                    0 if item["relevance"]["matched"] else 1,
                    sev_rank.get(item["severity"], 9),
                    -(datetime.fromisoformat(item["first_seen_at"]).timestamp() if item.get("first_seen_at") else 0.0),
                )
            )
        return annotated[:limit]

    def get_annotated_event(self, event_id: str) -> dict[str, Any] | None:
        ev = self.store.get_event(event_id)
        if ev is None:
            return None
        data = self.annotate_event(ev)
        data["activities"] = self.store.list_event_activities(event_id, limit=30)
        return data

    def update_event_workflow(
        self,
        event_id: str,
        req: WorkflowUpdateRequest,
        *,
        actor_name: str = "workbench-user",
        actor_role: str = "pm",
    ) -> dict[str, Any] | None:
        existing = self.store.get_event(event_id)
        if existing is None:
            return None
        ok = self.store.update_event_workflow(
            event_id,
            status=req.status,
            assignee=req.assignee,
            assignee_role=req.assignee_role,
            action_deadline=req.action_deadline,
            resolution_note=req.resolution_note,
        )
        if not ok:
            return None

        changes: list[str] = []
        if req.status is not None and req.status != existing.status:
            changes.append(f"状态: {existing.status} -> {req.status}")
        if req.assignee is not None and req.assignee.strip() != existing.assignee:
            changes.append(f"负责人: {req.assignee.strip() or '未分配'}")
        if req.action_deadline is not None and req.action_deadline.strip() != existing.action_deadline:
            changes.append(f"截止日期: {req.action_deadline.strip() or '已清除'}")
        if req.resolution_note is not None and req.resolution_note.strip() != existing.resolution_note:
            changes.append(f"处置结论: {req.resolution_note.strip()[:120]}")
        if changes:
            self.store.add_event_activity(
                event_id,
                actor_name=actor_name,
                actor_role=actor_role,
                action_type="status_change" if req.status else "claim",
                content="；".join(changes),
                meta=req.model_dump(exclude_none=True),
            )
        return self.get_annotated_event(event_id)

    def list_event_activities(self, event_id: str, limit: int = 50) -> list[dict[str, Any]] | None:
        if self.store.get_event(event_id) is None:
            return None
        return self.store.list_event_activities(event_id, limit=limit)

    def add_event_activity(
        self,
        event_id: str,
        req: EventActivityRequest,
        *,
        actor_name: str = "workbench-user",
        actor_role: str = "pm",
    ) -> dict[str, Any] | None:
        if self.store.get_event(event_id) is None:
            return None
        act = self.store.add_event_activity(
            event_id,
            actor_name=actor_name,
            actor_role=actor_role,
            action_type=req.action_type,
            content=req.content,
            meta=req.meta,
        )
        return act.model_dump()

    def list_role_channels(self) -> list[dict[str, Any]]:
        return self.store.list_role_channels()

    def update_role_channel(self, role: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        return self.store.update_role_channel(role, payload)

    # ------------------------------------------------------------------
    # 5 Data Utilization Asset Engines (Catalog / Deprecations / Trends / Role Routing / RAG)
    # ------------------------------------------------------------------
    def list_model_catalog(self, tier_class: str = "", vendor: str = "") -> list[dict[str, Any]]:
        return self.store.list_model_catalog(tier_class=tier_class, vendor=vendor)

    def compare_model(
        self,
        model_id: str,
        *,
        in_mtok: float | None = None,
        out_mtok: float | None = None,
        cache_hit_ratio: float = 0.0,
        same_tier_only: bool = False,
    ) -> dict[str, Any]:
        prof = self.get_stack_profile()
        catalog = self.store.list_model_catalog()
        use_in = float(in_mtok) if in_mtok is not None else float(prof.get("monthly_input_mtok", 200.0))
        use_out = float(out_mtok) if out_mtok is not None else float(prof.get("monthly_output_mtok", 50.0))
        return compare_model_alternatives(
            catalog,
            model_id,
            in_mtok=use_in,
            out_mtok=use_out,
            cache_hit_ratio=cache_hit_ratio,
            same_tier_only=same_tier_only,
        )

    def get_deprecation_calendar(self) -> dict[str, Any]:
        annotated = self.list_annotated_events(limit=200)
        catalog = self.store.list_model_catalog()
        return build_deprecation_calendar(annotated, catalog)

    def get_timeline_trends(self, vendor: str = "", limit: int = 30) -> dict[str, Any]:
        points = self.store.list_timeline_points()
        return build_timeline_trends(points, vendor=vendor, limit=limit)

    def dispatch_event_to_role_channels(
        self,
        event_id: str,
        *,
        actor_name: str = "workbench-user",
        actor_role: str = "pm",
    ) -> dict[str, Any] | None:
        ev = self.store.get_event(event_id)
        if ev is None:
            return None
        annotated = self.annotate_event(ev)
        channels = self.store.list_role_channels()
        matched = match_role_channels(annotated, channels)
        results: list[dict[str, Any]] = []
        for ch in matched:
            role = ch["role"]
            role_webhook = str(ch.get("webhook_url") or "").strip()
            if role_webhook:
                temp_disp = LocalL3Dispatcher()
                temp_disp.configure(
                    feishu_webhook_url=role_webhook if "feishu" in role_webhook or "larksuite" in role_webhook else "",
                    generic_webhook_url="" if ("feishu" in role_webhook or "larksuite" in role_webhook) else role_webhook,
                )
                rec = temp_disp.route_event(ev, force_realtime=True)
            else:
                rec = self.dispatcher.route_event(ev, force_realtime=True)
            rec.channel = f"role:{role}:{rec.channel}"
            self.store.save_delivery(rec)
            results.append(
                {
                    "role": role,
                    "channel_name": ch["name"],
                    "dedicated_webhook": bool(role_webhook),
                    "status": rec.status,
                    "response_body": rec.response_body,
                }
            )
        if results:
            self.store.add_event_activity(
                event_id,
                actor_name=actor_name,
                actor_role=actor_role,
                action_type="dispatch",
                content=f"已按三方关注组路由推送：{', '.join(r['channel_name'] for r in results)}",
                meta={"matched_roles": [r["role"] for r in results]},
            )
        return {
            "event_id": event_id,
            "matched_count": len(results),
            "deliveries": results,
        }

    def ask_ecosystem_rag(self, question: str, top_k: int = 6, max_steps: int = 5) -> dict[str, Any]:
        from radar_agent.agent.research_agent import RadarResearchAgent

        events = self.list_annotated_events(limit=120)
        catalog = self.store.list_model_catalog()
        timelines = self.store.list_timeline_points()
        snapshots = self.store.list_recent_snapshots(limit=40)
        agent = RadarResearchAgent(
            events=events,
            catalog=catalog,
            timeline_points=timelines,
            snapshots=snapshots,
            llm_client=self.llm,
            max_steps=max_steps,
        )
        return agent.run(question, top_k=top_k, use_live_llm=True)

    def check_grounding(self, payload: dict[str, Any]) -> dict[str, Any]:
        event_id = str(payload.get("event_id") or "").strip()
        if event_id:
            ev = self.store.get_event(event_id)
            if ev is None:
                return {"error": "event not found"}
            return {"event_id": event_id, **check_event_grounding(ev.model_dump(mode="json"))}
        gen_texts = payload.get("generated_texts") or [str(payload.get("generated_text") or "")]
        ev_texts = payload.get("evidence_texts") or [str(payload.get("evidence_text") or "")]
        return check_attribution_grounding(
            generated_texts=[str(t) for t in gen_texts],
            evidence_texts=[str(t) for t in ev_texts],
            structured_diff=payload.get("structured_diff"),
        )

    def audit_repo(
        self,
        repo_path: str | Path,
        *,
        in_mtok: float = 200.0,
        out_mtok: float = 50.0,
        cache_hit_ratio: float = 0.3,
        include_tests: bool = True,
        max_files: int = 400,
    ) -> dict[str, Any]:
        from radar_agent.mcp.repo_scanner import scan_repository_models

        return scan_repository_models(
            repo_path,
            catalog=self.store.list_model_catalog(),
            deprecations=self.get_deprecation_calendar(),
            events=self.list_annotated_events(limit=120),
            compare_fn=self.compare_model,
            in_mtok=in_mtok,
            out_mtok=out_mtok,
            cache_hit_ratio=cache_hit_ratio,
            include_tests=include_tests,
            max_files=max_files,
        )

    # ------------------------------------------------------------------
    # Point 5: 3-Step Cold-Start Onboarding (Demo/Live Isolation)
    # ------------------------------------------------------------------
    def get_onboarding_status(self) -> dict[str, Any]:
        ov = self.data_overview()
        origins = ov.get("events_by_origin") or {}
        demo_cnt = int(origins.get("demo", 0))
        live_cnt = int(origins.get("live", 0))
        cfg = self._runtime_cfg
        return {
            "demo_mode": demo_cnt > 0 and not bool(ov.get("demo_purged")),
            "demo_purged": bool(ov.get("demo_purged")),
            "demo_events_count": demo_cnt,
            "live_events_count": live_cnt,
            "llm_configured": bool(self.llm.live_llm_enabled),
            "webhook_configured": bool(cfg.get("feishu_webhook_url") or cfg.get("generic_webhook_url")),
            "presets": list(ONBOARDING_STACK_PRESETS.values()),
        }

    def complete_onboarding(self, payload: dict[str, Any]) -> dict[str, Any]:
        preset_id = str(payload.get("preset_id") or "").strip()
        profile = self.get_stack_profile()
        if preset_id and preset_id in ONBOARDING_STACK_PRESETS:
            p = ONBOARDING_STACK_PRESETS[preset_id]
            profile = self.update_stack_profile({"vendors": p["vendors"], "entities": p["entities"]})

        settings_patch: dict[str, Any] = {}
        for k in ("llm_api_key", "llm_base_url", "feishu_webhook_url", "generic_webhook_url"):
            if payload.get(k):
                settings_patch[k] = payload[k]
        if settings_patch:
            self.update_runtime_settings(settings_patch)

        purge_res = self.purge_demo_data() if payload.get("purge_demo", True) else None
        collect_res = None
        if payload.get("run_live"):
            collect_res = self.run_collection(mode="live", trigger="onboarding")
        return {
            "ok": True,
            "preset_applied": preset_id or None,
            "profile": profile,
            "purge": purge_res,
            "collection": collect_res,
            "onboarding": self.get_onboarding_status(),
        }

    # ------------------------------------------------------------------
    # Point 6: Action Loop (Deadline Watchdog + One-Click Migration Ticket)
    # ------------------------------------------------------------------
    def get_migration_ticket(
        self,
        event_id: str,
        *,
        record_activity: bool = False,
        actor_name: str = "workbench-user",
        actor_role: str = "rd",
    ) -> dict[str, Any] | None:
        ev = self.get_annotated_event(event_id)
        if ev is None:
            return None
        ticket = build_migration_ticket(ev)
        if record_activity:
            self.store.add_event_activity(
                event_id,
                actor_name=actor_name,
                actor_role=actor_role,
                action_type="export_ticket",
                content=f"已导出迁移工单：{ticket['issue_title']}",
                meta={"deadline": ticket["deadline"]},
            )
        return ticket

    def run_deadline_watchdog(
        self,
        *,
        dry_run: bool = False,
        actor_name: str = "deadline-watchdog",
        today_iso: str | None = None,
    ) -> dict[str, Any]:
        from datetime import date as _date

        ref_day = _date.fromisoformat(today_iso) if today_iso else None
        annotated = self.list_annotated_events(limit=200)
        sent_reg: dict[str, list[str]] = dict(self.store.get_setting("deadline_watchdog_sent", {}) or {})
        due = evaluate_deadline_watchdog(annotated, sent_reg, today=ref_day)

        dispatched: list[dict[str, Any]] = []
        if not dry_run:
            for item in due:
                eid = item["event_id"]
                milestone = item["milestone"]
                ev = self.store.get_event(eid)
                if ev is None:
                    continue
                rec = self.dispatcher.route_event(ev, force_realtime=True)
                rec.channel = f"watchdog:{milestone}:{rec.channel}"
                self.store.save_delivery(rec)
                self.store.add_event_activity(
                    eid,
                    actor_name=actor_name,
                    actor_role="rd",
                    action_type="dispatch",
                    content=f"触发下线倒计时催办（{milestone}，截止 {item['deadline']}，剩余 {item['days_remaining']} 天）",
                    meta={"milestone": milestone, "deadline": item["deadline"]},
                )
                sent_reg.setdefault(eid, [])
                if milestone not in sent_reg[eid]:
                    sent_reg[eid].append(milestone)
                dispatched.append({**item, "delivery_status": rec.status})
            if dispatched:
                self.store.set_setting("deadline_watchdog_sent", sent_reg)
        return {
            "dry_run": dry_run,
            "due_count": len(due),
            "dispatched_count": len(dispatched),
            "due_alerts": due,
            "dispatched": dispatched,
        }

    def probe_custom_source(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.collector.probe_source(payload)

    def list_source_packs(self) -> dict[str, Any]:
        packs = load_source_packs()
        installed_sources = self.store.list_sources()
        installed_ids = {s["id"] for s in installed_sources}
        installed_urls = {s["url"] for s in installed_sources}

        annotated_packs: list[dict[str, Any]] = []
        packs_source_total = 0
        for p in packs:
            srcs = []
            inst_cnt = 0
            for s in p["sources"]:
                is_inst = (s["id"] in installed_ids) or (s["url"] in installed_urls)
                if is_inst:
                    inst_cnt += 1
                srcs.append({**s, "installed": is_inst})
            packs_source_total += len(srcs)
            annotated_packs.append(
                {
                    "id": p["id"],
                    "name": p["name"],
                    "description": p["description"],
                    "icon": p["icon"],
                    "total_count": len(srcs),
                    "installed_count": inst_cnt,
                    "sources": srcs,
                }
            )
        return {
            "core_count": len(self.collector.sources),
            "packs_source_count": packs_source_total,
            "total_builtin_catalog": len(self.collector.sources) + packs_source_total,
            "installed_total": len(installed_sources),
            "packs": annotated_packs,
        }

    def install_source_pack(
        self,
        pack_id: str,
        source_ids: list[str] | None = None,
    ) -> dict[str, Any] | None:
        packs = load_source_packs()
        target_pack = next((p for p in packs if p["id"] == pack_id), None)
        if target_pack is None:
            return None
        allowed = set(source_ids) if source_ids else None
        existing = self.store.list_sources()
        existing_ids = {s["id"] for s in existing}
        existing_urls = {s["url"] for s in existing}
        deleted = list(self.store.get_setting("deleted_source_ids", []) or [])
        deleted_changed = False

        added_ids: list[str] = []
        skipped_count = 0
        for src in target_pack["sources"]:
            if allowed is not None and src["id"] not in allowed:
                continue
            if src["id"] in existing_ids or src["url"] in existing_urls:
                skipped_count += 1
                continue
            if src["id"] in deleted:
                deleted.remove(src["id"])
                deleted_changed = True
            self.store.add_source(src)
            existing_ids.add(src["id"])
            existing_urls.add(src["url"])
            added_ids.append(src["id"])

        if deleted_changed:
            self.store.set_setting("deleted_source_ids", deleted)
        if added_ids:
            self._scheduler_wake.set()
        return {
            "pack_id": pack_id,
            "pack_name": target_pack["name"],
            "added_count": len(added_ids),
            "skipped_count": skipped_count,
            "added_ids": added_ids,
        }

    def add_custom_source(self, payload: dict[str, Any]) -> dict[str, Any]:
        payload = dict(payload)
        if not payload.get("poll_interval_minutes"):
            payload["poll_interval_minutes"] = self._runtime_cfg.get("scheduler_interval_minutes", 60)
        payload["poll_interval_minutes"] = max(5, int(payload["poll_interval_minutes"]))
        src = normalize_custom_source_input(payload)
        existing = {s["url"]: s for s in self.store.list_sources()}
        if src["url"] in existing:
            raise ValueError(f"该订阅已存在：{existing[src['url']]['name']}")
        deleted = [d for d in (self.store.get_setting("deleted_source_ids", []) or []) if d != src["id"]]
        self.store.set_setting("deleted_source_ids", deleted)
        created = self.store.add_source(src)
        self._scheduler_wake.set()
        return created

    def toggle_source(self, source_id: str, enabled: bool) -> dict[str, Any] | None:
        if not self.store.set_source_enabled(source_id, enabled):
            return None
        self._scheduler_wake.set()
        return self.store.get_source(source_id)

    def update_source(self, source_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        fields: dict[str, Any] = {}
        for key in ("name", "vendor"):
            if key in payload and str(payload[key] or "").strip():
                fields[key] = str(payload[key]).strip()
        if payload.get("category") in ("llm_vendor", "oss_framework", "ai_product"):
            fields["category"] = payload["category"]
        if payload.get("poll_interval_minutes") is not None:
            fields["poll_interval_minutes"] = max(5, int(payload["poll_interval_minutes"]))
        if "enabled" in payload:
            fields["enabled"] = bool(payload["enabled"])
        if not self.store.update_source_config(source_id, fields):
            return None
        self._scheduler_wake.set()
        return self.store.get_source(source_id)

    def delete_source(self, source_id: str) -> bool:
        ok = self.store.delete_source(source_id)
        if ok:
            deleted = list(self.store.get_setting("deleted_source_ids", []) or [])
            if source_id not in deleted:
                deleted.append(source_id)
            self.store.set_setting("deleted_source_ids", deleted)
        return ok

    def purge_demo_data(self) -> dict[str, Any]:
        """Removes built-in demo/simulated data so the feed shows only real collected changes."""
        with self._lock:
            res = self.store.purge_demo_data()
            self.store.set_setting("demo_purged", True)
            # Rebuild the clustering memory so new live chunks never merge into purged demo events
            self.memory = TemporalMemoryStore(store=self.store, seed_baseline=False)
            self.pipeline = L2AttributionPipeline(llm_client=self.llm, memory=self.memory)
            remaining = self.store.list_events(limit=200)
            if remaining:
                self.memory.load_active_events(remaining)
            return {**res, "remaining_events": len(remaining)}

    def data_overview(self) -> dict[str, Any]:
        events = self.store.list_events(limit=500)
        profile = self.get_stack_profile()
        counts = {"live": 0, "manual": 0, "demo": 0}
        relevant_cnt = 0
        relevant_p0 = 0
        sev_counts = {"P0": 0, "P1": 0, "P2": 0}
        monthly_delta_usd = 0.0
        monthly_delta_cny = 0.0
        pricing_impacts: list[dict[str, Any]] = []

        for ev in events:
            counts[_event_data_origin(ev)] += 1
            if ev.severity in sev_counts:
                sev_counts[ev.severity] += 1
            ann = self.annotate_event(ev, profile=profile)
            rel = ann["relevance"]
            if rel["matched"]:
                relevant_cnt += 1
                if ev.severity == "P0":
                    relevant_p0 += 1
            cb = rel.get("cost_breakdown")
            if cb:
                if rel["matched"]:
                    if cb["currency"] == "CNY":
                        monthly_delta_cny = round(monthly_delta_cny + float(cb["monthly_delta"]), 2)
                    else:
                        monthly_delta_usd = round(monthly_delta_usd + float(cb["monthly_delta"]), 2)
                pricing_impacts.append(
                    {
                        "event_id": ev.id,
                        "title": ev.title,
                        "vendor": ev.vendor,
                        "severity": ev.severity,
                        "matched": rel["matched"],
                        "matched_tags": rel["matched_tags"],
                        "cost_summary": rel.get("cost_summary"),
                        "cost_breakdown": cb,
                    }
                )

        return {
            "events_by_origin": counts,
            "demo_purged": bool(self.store.get_setting("demo_purged", False)),
            "total_events": len(events),
            "relevant_events": relevant_cnt,
            "relevant_p0_events": relevant_p0,
            "events_by_severity": sev_counts,
            "monthly_delta_usd": monthly_delta_usd,
            "monthly_delta_cny": monthly_delta_cny,
            "pricing_impacts": pricing_impacts,
        }

    def get_runtime_settings(self, masked: bool = True) -> dict[str, Any]:
        cfg = dict(self._runtime_cfg)
        api_key = cfg.get("llm_api_key", "")
        smtp_pass = cfg.get("smtp_pass", "")
        gh_token = cfg.get("github_token", "")
        out = {
            "llm_base_url": cfg["llm_base_url"],
            "llm_api_key_set": bool(api_key),
            "llm_api_key": (f"{api_key[:4]}****{api_key[-4:]}" if len(api_key) > 8 else ("****" if api_key else "")) if masked else api_key,
            "llm_light_model": cfg["llm_light_model"],
            "llm_strong_model": cfg["llm_strong_model"],
            "live_llm_enabled": self.llm.live_llm_enabled,
            "feishu_webhook_url": cfg["feishu_webhook_url"],
            "generic_webhook_url": cfg["generic_webhook_url"],
            "smtp_host": cfg["smtp_host"],
            "smtp_port": cfg["smtp_port"],
            "smtp_user": cfg["smtp_user"],
            "smtp_pass_set": bool(smtp_pass),
            "alert_email_to": cfg["alert_email_to"],
            "github_token_set": bool(gh_token),
            "github_token": (f"{gh_token[:4]}****{gh_token[-4:]}" if len(gh_token) > 8 else ("****" if gh_token else "")) if masked else gh_token,
            "scheduler_enabled": cfg["scheduler_enabled"],
            "scheduler_interval_minutes": cfg["scheduler_interval_minutes"],
            "scheduler_mode": cfg["scheduler_mode"],
            "scheduler_last_run": self._scheduler_last_run,
            "scheduler_next_run": self._next_patrol_at(),
            "scheduler_last_summary": self._scheduler_last_summary,
            "feishu_secret_set": bool(cfg.get("feishu_secret")),
            "generic_webhook_secret_set": bool(cfg.get("generic_webhook_secret")),
            "briefing_auto_enabled": cfg.get("briefing_auto_enabled", False),
            "briefing_auto_time": cfg.get("briefing_auto_time", "09:30"),
            "briefing_auto_period": cfg.get("briefing_auto_period", "daily"),
            "briefing_auto_only_relevant": cfg.get("briefing_auto_only_relevant", True),
        }
        if not masked:
            out["feishu_secret"] = cfg.get("feishu_secret", "")
            out["generic_webhook_secret"] = cfg.get("generic_webhook_secret", "")
        return out

    def update_runtime_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = dict(self._runtime_cfg)
            for key in (
                "llm_base_url",
                "llm_light_model",
                "llm_strong_model",
                "feishu_webhook_url",
                "generic_webhook_url",
                "smtp_host",
                "smtp_user",
                "alert_email_to",
            ):
                if key in payload and payload[key] is not None:
                    cfg[key] = str(payload[key]).strip()

            if payload.get("clear_llm_api_key"):
                cfg["llm_api_key"] = ""
            elif payload.get("llm_api_key") is not None and str(payload["llm_api_key"]).strip():
                raw_key = str(payload["llm_api_key"]).strip()
                if "****" not in raw_key:
                    cfg["llm_api_key"] = raw_key

            if payload.get("clear_github_token"):
                cfg["github_token"] = ""
            elif payload.get("github_token") is not None and str(payload["github_token"]).strip():
                raw_gh = str(payload["github_token"]).strip()
                if "****" not in raw_gh:
                    cfg["github_token"] = raw_gh

            if payload.get("smtp_pass") is not None and str(payload["smtp_pass"]).strip():
                cfg["smtp_pass"] = str(payload["smtp_pass"]).strip()
            if "smtp_port" in payload and payload["smtp_port"] is not None:
                cfg["smtp_port"] = max(1, int(payload["smtp_port"]))
            if "scheduler_enabled" in payload:
                cfg["scheduler_enabled"] = bool(payload["scheduler_enabled"])
            if "scheduler_interval_minutes" in payload and payload["scheduler_interval_minutes"] is not None:
                cfg["scheduler_interval_minutes"] = max(5, int(payload["scheduler_interval_minutes"]))
            if payload.get("scheduler_mode") in ("live", "simulate"):
                cfg["scheduler_mode"] = payload["scheduler_mode"]

            for secret_key in ("feishu_secret", "generic_webhook_secret"):
                if payload.get(f"clear_{secret_key}"):
                    cfg[secret_key] = ""
                elif payload.get(secret_key) is not None and str(payload[secret_key]).strip():
                    cfg[secret_key] = str(payload[secret_key]).strip()
            if "briefing_auto_enabled" in payload:
                cfg["briefing_auto_enabled"] = bool(payload["briefing_auto_enabled"])
            if payload.get("briefing_auto_time"):
                cfg["briefing_auto_time"] = _normalize_hhmm(payload["briefing_auto_time"])
            if payload.get("briefing_auto_period") in ("daily", "weekly"):
                cfg["briefing_auto_period"] = payload["briefing_auto_period"]
            if "briefing_auto_only_relevant" in payload:
                cfg["briefing_auto_only_relevant"] = bool(payload["briefing_auto_only_relevant"])

            self._runtime_cfg = cfg
            self.store.set_setting("runtime_config", cfg)
            self._apply_runtime_config(cfg)
            self._scheduler_wake.set()
            return self.get_runtime_settings(masked=True)

    def generate_briefing(
        self,
        only_relevant: bool = False,
        severity: str = "ALL",
        period: str = "daily",
        style: str = "full",
    ) -> dict[str, Any]:
        period_norm = period if period in ("daily", "weekly", "all") else "daily"
        style_norm = style if style in ("full", "compact") else "full"
        all_items = self.list_annotated_events(severity=severity, only_relevant=only_relevant, pin_relevant=True, limit=80)
        now_utc = datetime.now(timezone.utc)
        window_note = ""
        items = all_items
        if period_norm in ("daily", "weekly"):
            hours = 24 if period_norm == "daily" else 24 * 7
            cutoff = now_utc - timedelta(hours=hours)
            recent = [
                e for e in all_items
                if e.get("first_seen_at") and datetime.fromisoformat(e["first_seen_at"]).astimezone(timezone.utc) >= cutoff
            ]
            if recent:
                items = recent
            elif all_items:
                window_note = f"（近 {'24 小时' if period_norm == 'daily' else '7 天'}没有新动态，以下是最近的动态）"

        today = datetime.now().strftime("%Y-%m-%d")
        period_label = {"daily": "日报", "weekly": "周报", "all": "近期汇总"}[period_norm]
        heading = "AI 生态近期动态汇总" if period_norm == "all" else f"AI 生态新动态{period_label}"
        p0_items = [e for e in items if e["severity"] == "P0"]
        p1_items = [e for e in items if e["severity"] == "P1"]
        p2_items = [e for e in items if e["severity"] == "P2"]
        relevant_cnt = sum(1 for e in items if e["relevance"]["matched"])

        usd_savings = 0.0
        cny_savings = 0.0
        for ev in items:
            cb = ev["relevance"].get("cost_breakdown")
            if cb and ev["relevance"]["matched"]:
                if cb["currency"] == "CNY":
                    cny_savings += float(cb["monthly_delta"])
                else:
                    usd_savings += float(cb["monthly_delta"])

        lines = [
            f"# {heading}（{today}）{window_note}",
            "",
            f"- 收录 **{len(items)}** 条动态（紧急 {len(p0_items)} 条、重要 {len(p1_items)} 条、一般 {len(p2_items)} 条），其中 **{relevant_cnt}** 条与我的关注相关。",
        ]
        if usd_savings != 0.0 or cny_savings != 0.0:
            parts = []
            if usd_savings != 0.0:
                parts.append(f"{'节省' if usd_savings < 0 else '增加'} ${abs(usd_savings):,.2f}/月")
            if cny_savings != 0.0:
                parts.append(f"{'节省' if cny_savings < 0 else '增加'} ¥{abs(cny_savings):,.2f}/月")
            lines.append(f"- 按当前用量估算，价格变动合计每月**{'，'.join(parts)}**。")
        lines.append("")

        def _append_section(heading: str, group: list[dict[str, Any]]) -> None:
            if not group:
                return
            lines.append(f"## {heading}")
            lines.append("")
            for idx, ev in enumerate(group, start=1):
                rel = ev["relevance"]
                tag_str = f" · 与我的关注相关（{'、'.join(rel['matched_tags'])}）" if rel["matched"] else ""
                if style_norm == "compact":
                    cost_part = f" · {rel['cost_summary']}" if rel.get("cost_summary") else ""
                    src_link = ""
                    if ev.get("provenance"):
                        p0 = ev["provenance"][0]
                        src_link = f" ([原文]({p0['source_url']}))"
                    lines.append(f"{idx}. **[{ev['vendor']}] {ev['title']}**{tag_str} — {ev['summary']}{cost_part}{src_link}")
                    lines.append(f"   - **开发建议** {ev['rd_impact']['summary']}（{ev['rd_impact']['action_window']}）")
                    continue
                lines.append(f"### {idx}. [{ev['vendor']}] {ev['title']}{tag_str}")
                lines.append(f"- **发生了什么** {ev['summary']}")
                if rel.get("cost_summary"):
                    lines.append(f"- **预计费用变化** {rel['cost_summary']}")
                lines.append(f"- **开发侧影响与行动建议** {ev['rd_impact']['summary']}（建议处理时间 {ev['rd_impact']['action_window']}）")
                lines.append(f"- **产品与业务影响** {ev['pm_impact']['summary']}")
                src_links = [f"[{p['source_name']}]({p['source_url']})" for p in ev.get("provenance", [])[:3]]
                if src_links:
                    lines.append(f"- **查看原文** {'、'.join(src_links)}")
                lines.append("")
            if style_norm == "compact":
                lines.append("")

        _append_section("紧急", p0_items)
        _append_section("重要", p1_items)
        _append_section("一般", p2_items)

        md = "\n".join(lines).strip()
        return {
            "date": today,
            "period": period_norm,
            "period_label": period_label,
            "style": style_norm,
            "total_events": len(items),
            "relevant_events": relevant_cnt,
            "markdown": md,
        }

    def send_briefing(
        self,
        only_relevant: bool = False,
        severity: str = "ALL",
        period: str = "daily",
        style: str = "compact",
    ) -> dict[str, Any]:
        from radar_agent.models.schemas import DeliveryRecord

        brief = self.generate_briefing(only_relevant=only_relevant, severity=severity, period=period, style=style)
        title = f"[AI 生态雷达] {brief['period_label']}（{brief['date']} · {brief['total_events']} 条）"
        res = self.dispatcher.send_briefing(title=title, markdown_body=brief["markdown"])
        self.store.save_delivery(
            DeliveryRecord(
                id=str(uuid.uuid4()),
                event_id=f"briefing-{brief['period']}-{brief['date']}",
                channel="briefing_webhook",
                status="SENT" if res.get("ok") else "FAILED",
                response_body=f"{res.get('mode', '')}: {res.get('message', '')}",
            )
        )
        return {**res, **brief}

    def ingest_request(self, req: ChunkIngestRequest) -> dict[str, Any]:
        src = self.store.get_source(req.source_id)
        chunk = DiffChunk(
            chunk_id=req.chunk_id or f"live-req-{uuid.uuid4().hex[:10]}",
            source_id=req.source_id,
            source_name=src["name"] if src else req.source_name,
            vendor=src["vendor"] if src else req.vendor,
            category=src["category"] if src else req.category,  # type: ignore[arg-type]
            source_url=src["url"] if src else req.source_url,
            chunk_type=req.chunk_type,
            section_path=req.section_path,
            change_op=req.change_op,
            before_text=req.before_text,
            after_text=req.after_text,
            structured_diff=req.structured_diff,
        )
        return self.ingest_chunk(chunk)

    def dry_run_ingest_request(self, req: ChunkIngestRequest) -> dict[str, Any]:
        """Stateless L1 -> L2 -> Grounding sandbox execution (zero DB or memory mutations)."""
        src = self.store.get_source(req.source_id)
        chunk = DiffChunk(
            chunk_id=req.chunk_id or f"sandbox-{uuid.uuid4().hex[:10]}",
            source_id=req.source_id,
            source_name=src["name"] if src else req.source_name,
            vendor=src["vendor"] if src else req.vendor,
            category=src["category"] if src else req.category,  # type: ignore[arg-type]
            source_url=src["url"] if src else req.source_url,
            chunk_type=req.chunk_type,
            section_path=req.section_path,
            change_op=req.change_op,
            before_text=req.before_text,
            after_text=req.after_text,
            structured_diff=req.structured_diff,
        )
        checked = self.denoiser.evaluate_chunk(chunk)
        if checked.l1_decision != "PASSED":
            trace = StageTrace(
                l1_decision=checked.l1_decision,
                l1_reason=checked.l1_reason,
                simhash_dist=checked.simhash_dist,
                stage_reached="L1_DROPPED",
                latency_ms=0.1,
            )
            return {
                "dry_run": True,
                "chunk": checked.model_dump(),
                "trace": trace.model_dump(),
                "event": None,
                "grounding": None,
            }

        temp_mem = TemporalMemoryStore(store=None, seed_baseline=True)
        existing_copies = [ev.model_copy(deep=True) for ev in self.store.list_events(limit=200)]
        if existing_copies:
            temp_mem.load_active_events(existing_copies)
        temp_pipeline = L2AttributionPipeline(llm_client=self.llm, memory=temp_mem)
        outcome = temp_pipeline.process_chunk(checked)
        if outcome.event is None:
            trace = StageTrace(
                l1_decision=checked.l1_decision,
                l1_reason=checked.l1_reason,
                simhash_dist=checked.simhash_dist,
                stage_reached="L2_DROPPED_NOISE",
                triage_severity=outcome.triage.severity,
                triage_confidence=outcome.triage.confidence,
                latency_ms=outcome.latency_ms,
            )
            return {
                "dry_run": True,
                "chunk": checked.model_dump(),
                "trace": trace.model_dump(),
                "event": None,
                "grounding": None,
            }

        ev_json = outcome.event.model_dump(mode="json")
        grounding = check_event_grounding(ev_json)
        trace = StageTrace(
            l1_decision=checked.l1_decision,
            l1_reason=checked.l1_reason,
            simhash_dist=checked.simhash_dist,
            stage_reached=outcome.stage_reached,  # type: ignore[arg-type]
            triage_severity=outcome.triage.severity,
            triage_confidence=outcome.triage.confidence,
            cluster_matched_event_id=outcome.cluster_matched_event_id,
            temporal_hit=outcome.temporal_hit,
            latency_ms=outcome.latency_ms,
        )
        return {
            "dry_run": True,
            "chunk": checked.model_dump(),
            "trace": trace.model_dump(),
            "event": {
                "title": outcome.event.title,
                "severity": outcome.event.severity,
                "change_type": outcome.event.change_type,
                "summary": outcome.event.summary,
                "merged_into_existing": outcome.merged_into_existing,
                "rd_impact": outcome.event.rd_impact.model_dump(),
                "pm_impact": outcome.event.pm_impact.model_dump(),
                "ops_impact": outcome.event.ops_impact.model_dump(),
            },
            "grounding": grounding,
        }

    def preview_eval_grid(self) -> dict[str, Any]:
        """Pure in-memory L4 Pareto grid search preview (zero disk or policy mutations)."""
        samples = load_combined_eval_dataset(
            golden_path=self.golden_path,
            flywheel_path=None if self.demo_mode else self.flywheel_path,
            include_hard_cases=True,
        )
        grid = run_policy_grid_search(samples, current_policy=self.policy)
        return {
            "dry_run": True,
            "combined_dataset_size": len(samples),
            "promoted": False,
            **grid,
        }

    def run_collection(
        self,
        mode: str = "simulate",
        source_ids: list[str] | None = None,
        trigger: str = "manual",
    ) -> dict[str, Any]:
        with self._collect_lock:
            if mode == "live":
                batch = self.collector.collect_live(self.store, source_ids=source_ids)
            else:
                batch = self.collector.collect_simulate(self.store, source_ids=source_ids)

            l1_dropped = 0
            l2_noise = 0
            merged = 0
            new_events = 0
            for chunk in batch["chunks"]:
                res = self.ingest_chunk(chunk)
                stage = res["trace"]["stage_reached"]
                if stage == "L1_DROPPED":
                    l1_dropped += 1
                elif stage == "L2_DROPPED_NOISE":
                    l2_noise += 1
                elif stage == "L2_MERGED_CLUSTER":
                    merged += 1
                else:
                    new_events += 1

            result = {
                "mode": batch["mode"],
                "trigger": trigger,
                "sources_checked": batch["sources_checked"],
                "http_304_hits": batch["http_304_hits"],
                "http_200_updates": batch["http_200_updates"],
                "failures": batch["failures"],
                "errors": batch.get("errors", []),
                "chunks_emitted": len(batch["chunks"]),
                "l1_dropped": l1_dropped,
                "l2_dropped_noise": l2_noise,
                "clusters_merged": merged,
                "new_events_created": new_events,
            }
            if mode == "live":
                summary = (
                    f"[实时采集·{trigger}] 检查 {batch['sources_checked']} 源 · 304未变 {batch['http_304_hits']} · "
                    f"更新 {batch['http_200_updates']} · 失败 {batch['failures']} · 新事件 {new_events}"
                )
                self._record_patrol(summary, trigger=trigger, result=result)
            return result

    def record_feedback(self, event_id: str, req: FeedbackRequest) -> dict[str, Any] | None:
        ev = self.store.get_event(event_id)
        if ev is None:
            return None
        fid = self.store.record_feedback(event_id, req)
        updated = self.store.get_event(event_id)
        return {
            "status": "recorded",
            "feedback_id": fid,
            "event_id": event_id,
            "vote": req.vote,
            "feedback_up": updated.feedback_up if updated else 0,
            "feedback_down": updated.feedback_down if updated else 0,
        }

    def dispatch_event(self, event_id: str) -> dict[str, Any] | None:
        ev = self.store.get_event(event_id)
        if ev is None:
            return None
        rec = self.dispatcher.route_event(ev, force_realtime=True)
        self.store.save_delivery(rec)
        if rec.status == "SENT":
            self.store.update_event_delivery_status(event_id, "SENT_REALTIME_MANUAL")
        return rec.model_dump()

    def send_p1_digest(self) -> dict[str, Any]:
        p1_events = self.store.list_events(severity="P1", limit=30)
        return self.dispatcher.send_daily_digest(p1_events)

    def run_eval(self, include_flywheel: bool = True, run_tag: str = "l4-workbench-run") -> dict[str, Any]:
        if self.demo_mode:
            from radar_agent.l4.evaluator import load_golden_dataset, load_hard_cases_dataset

            samples = load_golden_dataset(self.golden_path)
            samples += load_hard_cases_dataset(self.golden_path.parent / "real_world_hard_cases.jsonl")
        elif include_flywheel:
            samples = load_combined_eval_dataset(golden_path=self.golden_path, flywheel_path=self.flywheel_path)
        else:
            from radar_agent.l4.evaluator import load_golden_dataset

            samples = load_golden_dataset(self.golden_path)
        report = evaluate_dataset(
            samples,
            run_tag=run_tag,
            simhash_threshold=self.policy.simhash_threshold,
            min_substantive_tokens=self.policy.min_substantive_tokens,
            extra_noise_patterns=self.policy.extra_noise_patterns,
            offline=self.demo_mode,
        )
        if not self.demo_mode:
            self.store.save_eval_run(report)
            save_eval_report(report, output_dir=self.golden_path.parent)
        return report.model_dump()

    def get_latest_eval(self) -> dict[str, Any] | None:
        latest_json = self.golden_path.parent / "latest_report.json"
        if latest_json.exists():
            try:
                return json.loads(latest_json.read_text(encoding="utf-8"))
            except Exception:
                pass
        return self.store.get_latest_eval_run()

    def sync_feedback_to_flywheel(self) -> dict[str, Any]:
        from radar_agent.l4.flywheel import append_flywheel_samples, load_flywheel_samples

        records = self.store.export_feedback(only_unexported=True)
        added, path = append_flywheel_samples(records, flywheel_path=self.flywheel_path)
        self.store.mark_feedback_exported([r["feedback_id"] for r in records])
        return {
            "exported_feedback_records": len(records),
            "added_flywheel_samples": added,
            "total_flywheel_samples": len(load_flywheel_samples(path)),
            "flywheel_path": str(path),
        }

    def optimize_flywheel(self, auto_promote: bool = True) -> dict[str, Any]:
        with self._lock:
            records = self.store.export_feedback(only_unexported=True)
            result = run_feedback_flywheel_cycle(
                feedback_records=records,
                golden_path=self.golden_path,
                flywheel_path=self.flywheel_path,
                policy_path=self.policy_path,
                auto_promote=auto_promote,
            )
            self.store.mark_feedback_exported([r["feedback_id"] for r in records])
            if result.get("promoted"):
                new_pol = L1Policy.model_validate(result["active_policy"])
                self.policy = new_pol
                self.denoiser = L1Denoiser(
                    simhash_threshold=new_pol.simhash_threshold,
                    min_substantive_tokens=new_pol.min_substantive_tokens,
                )
                self.llm.update_noise_patterns(new_pol.extra_noise_patterns)
            from radar_agent.models.schemas import EvalReport

            rep = EvalReport.model_validate(result["report"])
            self.store.save_eval_run(rep)
            result["exported_feedback_records"] = len(records)
            return result
