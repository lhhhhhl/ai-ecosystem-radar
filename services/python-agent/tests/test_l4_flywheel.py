from __future__ import annotations

import shutil
from pathlib import Path

from radar_agent.l4.evaluator import default_dataset_path, evaluate_dataset, load_golden_dataset
from radar_agent.l4.flywheel import (
    append_flywheel_samples,
    feedback_record_to_eval_sample,
    run_feedback_flywheel_cycle,
)


def test_golden_dataset_meets_all_l4_targets() -> None:
    samples = load_golden_dataset()
    assert len(samples) >= 100

    report = evaluate_dataset(samples, run_tag="pytest-golden")
    assert report.l1_denoise_rate >= 0.80
    assert report.l1_false_negatives == 0
    assert report.precision >= 0.92
    assert report.recall >= 0.95
    assert report.f1_score >= 0.93
    assert report.severity_accuracy >= 0.90
    assert report.cluster_dedup_rate >= 0.85
    assert report.avg_cost_per_valid_signal_usd < 0.005
    assert report.tier_metrics["P0"]["accuracy"] >= 0.90


def test_feedback_record_conversion_and_flywheel_cycle(tmp_path: Path) -> None:
    golden_copy = tmp_path / "golden_dataset.jsonl"
    shutil.copyfile(default_dataset_path(), golden_copy)
    fw_path = tmp_path / "feedback_flywheel.jsonl"
    pol_path = tmp_path / "active_policy.json"

    base_rec = {
        "feedback_id": "fb-001",
        "event_id": "ev-001",
        "vendor": "OpenAI",
        "category": "llm_vendor",
        "severity": "P2",
        "change_type": "release",
        "comment": "Actually impacts SDK",
        "provenance": [
            {
                "chunk_id": "chk-001",
                "source_id": "openai-changelog",
                "source_name": "OpenAI API Changelog",
                "source_url": "https://platform.openai.com/docs/changelog",
                "chunk_type": "markdown_block",
                "section_path": "SDK",
                "change_op": "ADDED",
                "before_excerpt": "Old SDK retry defaults.",
                "after_excerpt": "Introducing Responses API retry tuning now available in SDK.",
            }
        ],
    }

    s_up = feedback_record_to_eval_sample({**base_rec, "vote": "up", "reason_tag": "accurate"})
    assert s_up is not None and s_up.expected_is_signal is True and s_up.expected_severity == "P2"

    s_low = feedback_record_to_eval_sample({**base_rec, "feedback_id": "fb-002", "vote": "down", "reason_tag": "severity_too_low"})
    assert s_low is not None and s_low.expected_severity == "P1"

    s_noise = feedback_record_to_eval_sample({**base_rec, "feedback_id": "fb-003", "vote": "down", "reason_tag": "noise_formatting"})
    assert s_noise is not None and s_noise.expected_is_signal is False and s_noise.expected_l1_filtered is True

    # Deduplicated append
    added1, _ = append_flywheel_samples([base_rec], flywheel_path=fw_path)
    added2, _ = append_flywheel_samples([base_rec], flywheel_path=fw_path)
    assert added1 == 1
    assert added2 == 0

    cycle = run_feedback_flywheel_cycle(
        feedback_records=[{**base_rec, "feedback_id": "fb-004", "vote": "down", "reason_tag": "severity_too_low"}],
        golden_path=golden_copy,
        flywheel_path=fw_path,
        policy_path=pol_path,
        auto_promote=True,
    )
    assert cycle["promoted"] is True
    assert pol_path.exists()
    assert cycle["combined_dataset_size"] >= 114
    assert cycle["recommended_policy"]["l1_false_negatives"] == 0


def test_ablation_suite_and_real_world_hard_cases_dry_run() -> None:
    from radar_agent.l4.ablation import render_benchmark_markdown, run_ablation_suite
    from radar_agent.l4.evaluator import load_hard_cases_dataset
    from radar_agent.l4.flywheel import load_combined_eval_dataset

    hard_cases = load_hard_cases_dataset()
    assert len(hard_cases) >= 15
    hard_ids = {s.sample_id for s in hard_cases}
    assert {"rw-011", "rw-012", "rw-013", "rw-014", "rw-015"}.issubset(hard_ids)

    samples = load_combined_eval_dataset(include_hard_cases=True)
    res = run_ablation_suite(
        samples,
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="",
        light_model="qwen-turbo",
        strong_model="qwen-max",
        dry_run=True,
        verbose=False,
    )
    assert len(res["arms"]) == 4
    by_id = {a["id"]: a["report"] for a in res["arms"]}
    assert by_id["no_l1_strong_only"]["l1_enabled"] is False
    assert by_id["with_l1_dual_routing"]["l1_enabled"] is True
    assert by_id["with_l1_dual_routing"]["f1_score"] > by_id["no_l1_strong_only"]["f1_score"]
    assert by_id["with_l1_dual_routing"]["p50_latency_ms"] >= 0.0

    md = render_benchmark_markdown(res)
    assert "四组消融核心指标对比" in md
    assert "① 纯本地规则引擎" in md
    assert "④ 有 L1 + 轻重双模型路由" in md


def test_live_audit_detects_empty_spa_shells_and_failures(tmp_path: Path) -> None:
    from radar_agent.gateway.store import LocalSQLiteStore
    from radar_agent.l4.live_audit import audit_sqlite_db, render_live_bad_cases_md

    db_path = tmp_path / "audit_test.db"
    store = LocalSQLiteStore(db_path=db_path)
    store.add_source(
        {
            "id": "spa-pricing",
            "name": "SPA Pricing",
            "vendor": "TestVendor",
            "category": "llm_vendor",
            "source_type": "pricing_table",
            "url": "https://example.com/pricing",
            "enabled": True,
        }
    )
    store.update_source_fetch_state(
        "spa-pricing",
        etag="",
        last_modified="",
        status=200,
        consecutive_failures=0,
        last_error="",
        last_fetch_mode="http",
    )
    store.save_snapshot(
        source_id="spa-pricing",
        content_hash="empty",
        normalized_md="",
        raw_bytes_len=4096,
        fetch_mode="http",
        http_status=200,
    )
    store.close()

    audit = audit_sqlite_db(db_path)
    assert audit["summary"]["silent_empty_spa_sources"] == 1
    assert audit["silent_empty_shells"][0]["source_id"] == "spa-pricing"
    md = render_live_bad_cases_md(audit)
    assert "HTTP 200 隐性空壳陷阱" in md
    assert "spa-pricing" in md


def test_normalize_entities_canonicalizes_aliases_and_cves() -> None:
    from radar_agent.l2.llm_client import canonicalize_entity, extract_entities, normalize_entities

    assert canonicalize_entity("Claude Code") == "claude-code"
    assert canonicalize_entity("Qwen Plus") == "qwen-plus"

    no_overlap = extract_entities("Price update for gpt-4o-mini and o3-pro", "OpenAI")
    assert "gpt-4o-mini" in no_overlap and "gpt-4o" not in no_overlap
    assert "o3-pro" in no_overlap and "o3" not in no_overlap

    cc = normalize_entities(["Claude Code v1.2.0", "hooks", "feature"], "Docs > Hooks: Claude Code v1.2.0 hooks", "Anthropic")
    assert cc[0] == "claude-code"
    assert "v1.2.0" in cc
    assert "feature" not in cc

    cve = normalize_entities(["LiteLLM Proxy (CVE-2026-31042)"], "Security advisory CVE-2026-31042 in LiteLLM Proxy", "LiteLLM")
    assert "litellm" in cve
    assert "cve-2026-31042" in cve

    qwen = normalize_entities(["Qwen Plus", "pricing"], "阿里云百炼 qwen-plus 降价 50%", "Aliyun Bailian")
    assert qwen[0] == "qwen-plus"
    assert "pricing" not in qwen


def test_cluster_dedup_resists_chinese_summary_dilution_and_entity_drift() -> None:
    from radar_agent.l2.llm_client import normalize_entities
    from radar_agent.l2.memory import TemporalMemoryStore
    from radar_agent.models.schemas import (
        CanonicalEvent,
        DiffChunk,
        OpsImpact,
        PMImpact,
        ProvenanceAnchor,
        RDImpact,
        TemporalContext,
        TriageResult,
    )

    mem = TemporalMemoryStore(seed_baseline=False)
    ev = CanonicalEvent(
        id="ev-cc-1",
        cluster_key="abc123",
        title="Anthropic 发布 Claude Code v1.2.0 原生生命周期钩子与并行子代理功能",
        vendor="Anthropic",
        category="ai_product",
        severity="P1",
        change_type="release",
        entities=normalize_entities(["Claude Code v1.2.0"], "Claude Code v1.2.0 native hooks", "Anthropic"),
        summary="本次重大更新引入原生生命周期钩子回调机制和并行子代理执行能力，支持开发团队在多任务编排和自动检查场景下大幅提升编码效率与沙箱安全性，建议尽快评估工作流升级方案与兼容性清单。",
        rd_impact=RDImpact(summary="接入", action_items=[], risk_level="LOW"),
        pm_impact=PMImpact(summary="增强", action_items=[], urgency="MONITOR"),
        ops_impact=OpsImpact(summary="观察", action_items=[], urgency="MONITOR"),
        temporal_context=TemporalContext(has_history=False, trend_summary="首次记录", history_points=[]),
        provenance=[
            ProvenanceAnchor(
                chunk_id="gt-070",
                source_id="claude-code-changelog",
                source_name="Claude Code Changelog",
                source_url="https://github.com/anthropics/claude-code/releases",
                chunk_type="github_release",
                section_path="Claude Code v1.2.0",
                change_op="ADDED",
                before_excerpt="v1.1.0",
                after_excerpt="Introducing Claude Code v1.2.0: native hooks lifecycle callbacks and parallel subagent execution.",
            )
        ],
    )
    mem.active_events.append(ev)

    c2 = DiffChunk(
        chunk_id="gt-071",
        source_id="anthropic-changelog",
        source_name="Anthropic Docs",
        vendor="Anthropic",
        category="llm_vendor",
        source_url="https://docs.anthropic.com/release-notes",
        section_path="Docs > Hooks & Subagents",
        change_op="ADDED",
        before_text="",
        after_text="Claude Code v1.2.0 hooks and parallel subagent execution are now generally available with JSON config.",
    )
    triage2 = TriageResult(
        severity="P1",
        change_type="product_feature",
        entities=normalize_entities(["Claude Code"], f"{c2.section_path} {c2.after_text}", c2.vendor),
        confidence=0.92,
        rationale="跨源文档同步说明",
        model_used="qwen-flash",
    )
    matched = mem.find_matching_cluster(c2, triage2)
    assert matched is not None
    assert matched.id == "ev-cc-1"


def test_cluster_dedup_cve_merge_and_disjoint_cve_isolation() -> None:
    from radar_agent.l2.llm_client import normalize_entities
    from radar_agent.l2.memory import TemporalMemoryStore
    from radar_agent.models.schemas import (
        CanonicalEvent,
        DiffChunk,
        OpsImpact,
        PMImpact,
        ProvenanceAnchor,
        RDImpact,
        TemporalContext,
        TriageResult,
    )

    mem = TemporalMemoryStore(seed_baseline=False)
    ev_cve1 = CanonicalEvent(
        id="ev-litellm-cve1",
        cluster_key="litellm-1",
        title="LiteLLM 修复 CVE-2026-31042 严重权限绕过漏洞",
        vendor="LiteLLM",
        category="oss_framework",
        severity="P0",
        change_type="security",
        entities=normalize_entities(["LiteLLM Proxy"], "Security advisory CVE-2026-31042 in LiteLLM Proxy v1.72.1", "LiteLLM"),
        summary="修复管理端接口认证绕过漏洞。",
        rd_impact=RDImpact(summary="立即升级", action_items=[], risk_level="HIGH"),
        pm_impact=PMImpact(summary="安全合规", action_items=[], urgency="IMMEDIATE"),
        ops_impact=OpsImpact(summary="紧急加固", action_items=[], urgency="IMMEDIATE"),
        temporal_context=TemporalContext(has_history=False, trend_summary="首次", history_points=[]),
        provenance=[
            ProvenanceAnchor(
                chunk_id="gt-073",
                source_id="litellm-releases",
                source_name="LiteLLM Releases",
                source_url="https://github.com/BerriAI/litellm/releases",
                chunk_type="github_release",
                section_path="Security Advisory v1.72.1",
                change_op="ADDED",
                before_excerpt="",
                after_excerpt="Security advisory CVE-2026-31042: critical vulnerability in LiteLLM Proxy admin routes allowing auth bypass. Upgrade to v1.72.1 immediately.",
            )
        ],
    )
    mem.active_events.append(ev_litellm_cve1 := ev_cve1)

    # Same CVE across docs source (change_type=release) MUST merge
    c_same_cve = DiffChunk(
        chunk_id="gt-074",
        source_id="litellm-docs",
        source_name="LiteLLM Docs",
        vendor="LiteLLM",
        category="oss_framework",
        source_url="https://docs.litellm.ai",
        section_path="Fix Proxy JWT Verification",
        change_op="ADDED",
        before_text="",
        after_text="Patch CVE-2026-31042 auth bypass critical vulnerability in LiteLLM Proxy v1.72.1 by enforcing strict JWT verification.",
    )
    t_same = TriageResult(
        severity="P0",
        change_type="release",
        entities=normalize_entities(["LiteLLM"], f"{c_same_cve.section_path} {c_same_cve.after_text}", c_same_cve.vendor),
        confidence=0.95,
        rationale="同一 CVE 补丁",
        model_used="qwen-flash",
    )
    assert mem.find_matching_cluster(c_same_cve, t_same) is ev_litellm_cve1

    # Different CVE from same repo MUST NOT merge
    c_other_cve = DiffChunk(
        chunk_id="rw-009",
        source_id="litellm-releases",
        source_name="LiteLLM Releases",
        vendor="LiteLLM",
        category="oss_framework",
        source_url="https://github.com/BerriAI/litellm/releases",
        section_path="Security Advisory",
        change_op="ADDED",
        before_text="",
        after_text="Critical security fix CVE-2026-1042: patched authentication bypass in virtual key admin endpoint.",
    )
    t_other = TriageResult(
        severity="P0",
        change_type="security",
        entities=normalize_entities(["LiteLLM"], f"{c_other_cve.section_path} {c_other_cve.after_text}", c_other_cve.vendor),
        confidence=0.95,
        rationale="另一 CVE",
        model_used="qwen-flash",
    )
    assert mem.find_matching_cluster(c_other_cve, t_other) is None


def test_ablation_update_single_arm_and_before_after_markdown() -> None:
    import copy
    from radar_agent.l4.ablation import render_benchmark_markdown, run_ablation_suite, update_single_arm_in_report
    from radar_agent.l4.flywheel import load_combined_eval_dataset

    samples = load_combined_eval_dataset(include_hard_cases=True)
    res = run_ablation_suite(
        samples,
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="",
        light_model="qwen-flash",
        strong_model="qwen4-max",
        dry_run=True,
        verbose=False,
    )
    res["is_live_llm_run"] = True

    # Simulate degraded Before state on arm 4, then apply optimized After update
    arm4 = next(a for a in res["arms"] if a["id"] == "with_l1_dual_routing")
    before_res = copy.deepcopy(res)
    before_arm4 = next(a for a in before_res["arms"] if a["id"] == "with_l1_dual_routing")
    before_arm4["report"]["cluster_dedup_rate"] = 0.25
    before_arm4["report"]["predicted_unique_clusters"] = 65
    before_arm4["report"]["strong_llm_calls"] = 67

    after_arm4 = copy.deepcopy(arm4)
    after_arm4["report"]["cluster_dedup_rate"] = 0.9167
    after_arm4["report"]["predicted_unique_clusters"] = 58
    after_arm4["report"]["strong_llm_calls"] = 59

    patched = update_single_arm_in_report(
        before_res,
        "with_l1_dual_routing",
        after_arm4,
        note="L2 实体归一化 + 去稀释聚类",
        light_model="qwen-flash",
        strong_model="qwen4-max",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    assert len(patched["optimization_history"]) == 1
    hist = patched["optimization_history"][0]
    assert hist["before"]["cluster_dedup_rate"] == 0.25
    assert hist["after"]["cluster_dedup_rate"] == 0.9167

    md = render_benchmark_markdown(patched)
    assert "消融驱动的闭环工程优化（Before vs After 实测对比）" in md
    assert "25.0%" in md
    assert "91.7%" in md
    assert "核心工程洞察（基于实测数据复盘）" in md
