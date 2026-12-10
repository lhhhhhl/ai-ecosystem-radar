from __future__ import annotations

from radar_agent.l1_mirror.denoiser import L1Denoiser
from radar_agent.models.schemas import DiffChunk


def _chunk(
    before: str,
    after: str,
    chunk_type: str = "markdown_block",
    structured_diff: dict | None = None,
) -> DiffChunk:
    return DiffChunk(
        chunk_id="test-c1",
        source_id="openai-changelog",
        source_name="OpenAI API Changelog",
        vendor="OpenAI",
        category="llm_vendor",
        source_url="https://platform.openai.com/docs/changelog",
        chunk_type=chunk_type,  # type: ignore[arg-type]
        section_path="Updates",
        change_op="MODIFIED",
        before_text=before,
        after_text=after,
        structured_diff=structured_diff,
    )


def test_l1_filters_boilerplate_timestamp_and_tracking() -> None:
    denoiser = L1Denoiser()
    res = denoiser.evaluate_chunk(
        _chunk(
            "Updated 2 minutes ago\nSign in\nPrivacy Policy\nhttps://x.ai/docs?utm_source=twitter",
            "Updated 14 minutes ago\nSign in\nPrivacy Policy\nhttps://x.ai/docs?utm_source=linkedin",
        )
    )
    assert res.l1_decision == "FILTERED_BOILERPLATE"


def test_l1_filters_whitespace_formatting_only() -> None:
    denoiser = L1Denoiser()
    res = denoiser.evaluate_chunk(
        _chunk(
            "1: Configure workspace folder; 2: Launch local runner",
            "1 - Configure workspace folder\n2 - Launch local runner",
        )
    )
    assert res.l1_decision == "FILTERED_WHITESPACE"


def test_l1_filters_simhash_near_duplicate() -> None:
    denoiser = L1Denoiser(simhash_threshold=3, min_substantive_tokens=4)
    base = (
        "Welcome to the developer documentation portal where teams explore interactive tutorials, "
        "walkthrough guides, architecture diagrams, authentication workflows, webhook handlers, "
        "environment variables, troubleshooting playbooks, workspace settings, dashboard charts, "
        "onboarding checklists, developer utilities, telemetry panels, layout themes, navigation bars, "
        "and community resources designed to help engineers build reliable applications smoothly every day. "
        "Explore interactive tutorials and walkthrough guides to configure workspace settings and dashboard charts."
    )
    modified = base.replace("explore interactive", "browse guided", 1)
    res = denoiser.evaluate_chunk(_chunk(base, modified))
    assert res.l1_decision == "FILTERED_SIMHASH"
    assert res.simhash_dist <= 3


def test_l1_filters_trivial_typo_and_protects_sensitive_numeric_delta() -> None:
    denoiser = L1Denoiser(min_substantive_tokens=4)
    typo = denoiser.evaluate_chunk(
        _chunk(
            "Please configure your enviroment variables carefully before starting.",
            "Please configure your environment variables carefully before starting.",
        )
    )
    assert typo.l1_decision == "FILTERED_TYPO"

    sensitive = denoiser.evaluate_chunk(
        _chunk(
            "Rate limit is 1000 RPM.",
            "Rate limit is 500 RPM.",
        )
    )
    assert sensitive.l1_decision == "PASSED"


def test_l1_always_passes_pricing_cell_with_structured_diff() -> None:
    denoiser = L1Denoiser()
    res = denoiser.evaluate_chunk(
        _chunk(
            "| deepseek-chat | $0.27 |",
            "| deepseek-chat | $0.14 |",
            chunk_type="pricing_cell",
            structured_diff={"model": "deepseek-chat", "input_old": 0.27, "input_new": 0.14, "input_delta_pct": -48.1},
        )
    )
    assert res.l1_decision == "PASSED"
