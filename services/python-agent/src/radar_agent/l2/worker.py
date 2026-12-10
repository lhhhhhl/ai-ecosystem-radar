"""Redis Stream consumer worker connecting Go L1 (radar:diff_chunks) to Python L2 Attribution."""
from __future__ import annotations

import logging
import os
import time

from radar_agent.l2.pipeline import L2AttributionPipeline
from radar_agent.models.schemas import DiffChunk

logging.basicConfig(level=logging.INFO, format="%(asctime)s [L2-WORKER] %(message)s")
log = logging.getLogger(__name__)

STREAM_IN = "radar:diff_chunks"
STREAM_OUT = "radar:events"
GROUP_NAME = "l2-attribution-workers"
CONSUMER_NAME = "worker-1"


def run_worker() -> None:
    try:
        import redis
    except ImportError as exc:
        raise RuntimeError(
            "redis package is required for Redis Stream worker mode. "
            "Install optional extra `worker` (`pip install .[worker]`) or use `python run_local.py` for zero-dependency mode."
        ) from exc

    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    client = redis.from_url(redis_url, decode_responses=True)
    pipeline = L2AttributionPipeline()

    try:
        client.xgroup_create(STREAM_IN, GROUP_NAME, id="0", mkstream=True)
    except redis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise

    log.info("Listening on Redis Stream '%s' (live_llm=%s)...", STREAM_IN, pipeline.llm.live_llm_enabled)
    try:
        while True:
            entries = client.xreadgroup(GROUP_NAME, CONSUMER_NAME, {STREAM_IN: ">"}, count=10, block=5000)
            if not entries:
                continue
            for _stream, messages in entries:
                for msg_id, fields in messages:
                    try:
                        raw_payload = fields.get("payload", "{}")
                        chunk = DiffChunk.model_validate_json(raw_payload)
                        outcome = pipeline.process_chunk(chunk)
                        if outcome.event is not None:
                            client.xadd(
                                STREAM_OUT,
                                {
                                    "event_id": outcome.event.id,
                                    "severity": outcome.event.severity,
                                    "merged": str(outcome.merged_into_existing).lower(),
                                    "payload": outcome.event.model_dump_json(),
                                },
                                maxlen=10000,
                                approximate=True,
                            )
                            log.info(
                                "Processed chunk=%s -> event=%s severity=%s merged=%s cost=$%.5f",
                                chunk.chunk_id,
                                outcome.event.id,
                                outcome.event.severity,
                                outcome.merged_into_existing,
                                outcome.llm_cost_usd,
                            )
                        else:
                            log.info("Dropped noise chunk=%s at L2 triage", chunk.chunk_id)
                        client.xack(STREAM_IN, GROUP_NAME, msg_id)
                    except Exception as exc:
                        log.exception("Failed processing message %s: %s", msg_id, exc)
                        time.sleep(1)
    except KeyboardInterrupt:
        log.info("Worker stopped cleanly.")


if __name__ == "__main__":
    run_worker()
