from __future__ import annotations

from radar_agent.l2.llm_client import DualModelLLMClient, extract_entities
from radar_agent.l2.pipeline import L2AttributionPipeline
from radar_agent.models.schemas import DiffChunk


def test_extract_entities_no_substring_overlap() -> None:
    ents = extract_entities("Price update for gpt-4o-mini and o3-pro", "OpenAI")
    assert "gpt-4o-mini" in ents
    assert "gpt-4o" not in ents
    assert "o3-pro" in ents
    assert "o3" not in ents


def test_l2_four_stages_triage_clustering_temporal_and_dual_attribution() -> None:
    pipe = L2AttributionPipeline()

    # 1. Semantic noise dropped at Stage 1
    noise = DiffChunk(
        chunk_id="c-noise",
        source_id="openai-changelog",
        source_name="OpenAI API Changelog",
        vendor="OpenAI",
        category="llm_vendor",
        source_url="https://platform.openai.com/docs/changelog",
        section_path="Team",
        change_op="ADDED",
        before_text="Old text",
        after_text="We are hiring engineers; join our team on the careers page.",
    )
    out_noise = pipe.process_chunk(noise)
    assert out_noise.event is None
    assert out_noise.stage_reached == "L2_DROPPED_NOISE"

    # 2. P1 primary event -> Temporal Memory hit + dual R&D/PM attribution
    c1 = DiffChunk(
        chunk_id="c-cc-1",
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
    )
    out1 = pipe.process_chunk(c1)
    assert out1.event is not None
    assert out1.stage_reached == "L2_ATTRIBUTED_NEW"
    assert out1.temporal_hit is True
    assert out1.event.severity == "P1"
    assert out1.event.rd_impact.summary
    assert out1.event.pm_impact.summary
    assert len(out1.event.provenance) == 1

    # 3. Cross-source secondary mention (with P0 deprecation upgrade) merges into c1
    c2 = DiffChunk(
        chunk_id="c-cc-2",
        source_id="anthropic-changelog",
        source_name="Anthropic Claude Release Notes",
        vendor="Anthropic",
        category="llm_vendor",
        source_url="https://docs.anthropic.com/en/release-notes/api",
        chunk_type="markdown_block",
        section_path="Docs > Hooks & Subagents",
        change_op="ADDED",
        before_text="Subagent experimental flag documentation.",
        after_text="Breaking change: Claude Code v1.2.0 hooks and parallel subagent execution replace legacy single-agent mode.",
    )
    out2 = pipe.process_chunk(c2)
    assert out2.merged_into_existing is True
    assert out2.stage_reached == "L2_MERGED_CLUSTER"
    assert out2.event is not None
    assert out2.event.id == out1.event.id
    assert out2.event.merged_source_count == 2
    assert out2.event.severity == "P0"
    assert out2.event.delivery_status == "SENT_REALTIME_P0"


def test_l2_custom_noise_patterns_and_fence_stripping() -> None:
    llm = DualModelLLMClient(extra_noise_patterns=["partner spotlight series"])
    chunk = DiffChunk(
        chunk_id="c-custom-noise",
        source_id="cursor-changelog",
        source_name="Cursor Official Changelog",
        vendor="Cursor",
        category="ai_product",
        source_url="https://www.cursor.com/changelog",
        section_path="Blog",
        change_op="ADDED",
        before_text="",
        after_text="Read our new Partner Spotlight Series featuring community workflows.",
    )
    triage = llm.triage_chunk(chunk)
    assert triage.severity == "Noise"

    stripped = DualModelLLMClient._strip_json_fences('```json\n{"severity": "P1"}\n```')
    assert stripped == '{"severity": "P1"}'


def test_worker_module_imports_without_redis() -> None:
    import radar_agent.l2.worker as worker

    assert hasattr(worker, "run_worker")
