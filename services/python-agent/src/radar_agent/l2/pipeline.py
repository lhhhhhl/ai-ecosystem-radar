from __future__ import annotations

import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from radar_agent.l2.llm_client import DualModelLLMClient
from radar_agent.l2.memory import TemporalMemoryStore
from radar_agent.models.schemas import CanonicalEvent, DiffChunk, ProvenanceAnchor, TriageResult


@dataclass
class ProcessOutcome:
    triage: TriageResult
    event: CanonicalEvent | None
    merged_into_existing: bool
    llm_cost_usd: float
    stage_reached: str = "L2_ATTRIBUTED_NEW"
    temporal_hit: bool = False
    cluster_matched_event_id: str | None = None
    latency_ms: float = 0.0


class L2AttributionPipeline:
    """4-Stage Semantic Attribution & Temporal Memory Pipeline.

    Stage 1: Light-model triage (P0/P1/P2/Noise) -> drops Noise before strong model.
    Stage 2: Cross-source event clustering (Official Docs + GitHub + Blog -> 1 Event).
    Stage 3: Temporal Memory lookup for historical trend/price comparison.
    Stage 4: Strong-model dual-perspective impact assessment (R&D + PM) + provenance anchors.
    """

    def __init__(
        self,
        llm_client: DualModelLLMClient | None = None,
        memory: TemporalMemoryStore | None = None,
    ) -> None:
        self.llm = llm_client or DualModelLLMClient()
        self.memory = memory or TemporalMemoryStore()
        self.chunks_processed = 0
        self.dropped_noise = 0
        self.clusters_merged = 0
        self.events_created = 0
        self.temporal_hits = 0
        self.total_llm_cost_usd = 0.0

    def stats(self) -> dict[str, Any]:
        return {
            "chunks_processed": self.chunks_processed,
            "dropped_noise": self.dropped_noise,
            "clusters_merged": self.clusters_merged,
            "events_created": self.events_created,
            "temporal_hits": self.temporal_hits,
            "total_llm_cost_usd": round(self.total_llm_cost_usd, 6),
            "active_cluster_pool": len(self.memory.active_events),
        }

    def process_batch(self, chunks: list[DiffChunk]) -> list[ProcessOutcome]:
        return [self.process_chunk(c) for c in chunks]

    def process_chunk(self, chunk: DiffChunk) -> ProcessOutcome:
        started = time.perf_counter()
        self.chunks_processed += 1

        # Stage 1: Light-model triage
        triage = self.llm.triage_chunk(chunk)
        if triage.severity == "Noise":
            self.dropped_noise += 1
            self.total_llm_cost_usd += triage.cost_usd
            return ProcessOutcome(
                triage=triage,
                event=None,
                merged_into_existing=False,
                llm_cost_usd=triage.cost_usd,
                stage_reached="L2_DROPPED_NOISE",
                temporal_hit=False,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        # Stage 2: Cross-source event clustering & deduplication
        existing = self.memory.find_matching_cluster(chunk, triage)
        if existing is not None:
            merged = self.memory.merge_into_event(existing, chunk, triage)
            self.clusters_merged += 1
            self.total_llm_cost_usd += triage.cost_usd
            return ProcessOutcome(
                triage=triage,
                event=merged,
                merged_into_existing=True,
                llm_cost_usd=triage.cost_usd,
                stage_reached="L2_MERGED_CLUSTER",
                temporal_hit=merged.temporal_context.has_history,
                cluster_matched_event_id=merged.id,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        # Stage 3: Temporal Memory retrieval
        temporal = self.memory.query_temporal_context(chunk, triage)
        if temporal.has_history:
            self.temporal_hits += 1

        # Stage 4: Strong-model tri-perspective attribution (R&D + PM + Ops) + provenance
        title, summary, rd_impact, pm_impact, ops_impact, attr_cost, attr_model = self.llm.generate_tri_attribution(
            chunk, triage, temporal
        )

        primary_entity = triage.entities[0] if triage.entities else chunk.vendor.lower()
        cluster_key = hashlib.sha1(
            f"{chunk.vendor.lower()}:{triage.change_type}:{primary_entity.lower()}".encode("utf-8")
        ).hexdigest()[:12]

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

        delivery_status = {
            "P0": "SENT_REALTIME_P0",
            "P1": "QUEUED_DAILY_DIGEST_P1",
            "P2": "ARCHIVED_P2",
        }.get(triage.severity, "ARCHIVED_P2")

        total_cost = round(triage.cost_usd + attr_cost, 6)
        self.total_llm_cost_usd += total_cost
        self.events_created += 1

        deadline_match = (
            re.search(r"\b202[5-9]-\d{2}-\d{2}\b", chunk.after_text)
            if triage.change_type in ("deprecation", "breaking_change")
            else None
        )
        action_deadline = deadline_match.group(0) if deadline_match else ""
        event_id = str(uuid.uuid4())
        origin = (
            "demo"
            if chunk.chunk_id.startswith(("boot-", "sim-"))
            else ("live" if chunk.chunk_id.startswith("live-") and not chunk.chunk_id.startswith("live-req-") else "manual")
        )

        event = CanonicalEvent(
            id=event_id,
            cluster_key=cluster_key,
            title=title,
            vendor=chunk.vendor,
            category=chunk.category,
            severity=triage.severity,
            change_type=triage.change_type,
            entities=triage.entities,
            summary=summary,
            rd_impact=rd_impact,
            pm_impact=pm_impact,
            ops_impact=ops_impact,
            temporal_context=temporal,
            provenance=[anchor],
            llm_cost_usd=total_cost,
            triage_model=triage.model_used,
            attribution_model=attr_model,
            delivery_status=delivery_status,
            action_deadline=action_deadline,
            first_seen_at=chunk.detected_at,
            merged_source_count=1,
        )
        self.memory.active_events.append(event)
        self.memory.record_timeline_point(
            chunk.vendor,
            primary_entity,
            title,
            temporal.delta_highlight or triage.severity,
            event_id=event_id,
            metric_type=triage.change_type,
            origin=origin,
        )
        return ProcessOutcome(
            triage=triage,
            event=event,
            merged_into_existing=False,
            llm_cost_usd=total_cost,
            stage_reached="L2_ATTRIBUTED_NEW",
            temporal_hit=temporal.has_history,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )
