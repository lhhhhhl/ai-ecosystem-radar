"""Thread-safe stdlib SQLite storage backend for zero-dependency local execution."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from radar_agent.models.schemas import (
    CanonicalEvent,
    DeliveryRecord,
    DiffChunk,
    EvalReport,
    EventActivity,
    FeedbackRequest,
    OpsImpact,
    PMImpact,
    ProvenanceAnchor,
    RDImpact,
    RoleChannel,
    TemporalContext,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class LocalSQLiteStore:
    """Stores L0 sources/snapshots, L1 diff chunks, L2 events, L3 deliveries/feedback, and L4 eval runs."""

    def __init__(self, db_path: Path | str = "data/radar_local.db") -> None:
        self._lock = threading.RLock()
        if str(db_path) == ":memory:":
            self.db_path = ":memory:"
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            path = Path(db_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = str(path)
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;

                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    category TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    url TEXT NOT NULL,
                    fallback_url TEXT NOT NULL DEFAULT '',
                    repo TEXT DEFAULT '',
                    poll_interval_minutes INTEGER NOT NULL DEFAULT 60,
                    etag TEXT DEFAULT '',
                    last_modified TEXT DEFAULT '',
                    last_status INTEGER NOT NULL DEFAULT 0,
                    last_fetched_at TEXT DEFAULT '',
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    last_fetch_mode TEXT NOT NULL DEFAULT '',
                    headless_fallback INTEGER NOT NULL DEFAULT 0,
                    noise_selectors_json TEXT NOT NULL DEFAULT '[]',
                    keywords_boost_json TEXT NOT NULL DEFAULT '[]',
                    enabled INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS snapshots (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    raw_bytes_len INTEGER NOT NULL DEFAULT 0,
                    normalized_md TEXT NOT NULL,
                    fetch_mode TEXT NOT NULL DEFAULT 'http',
                    http_status INTEGER NOT NULL DEFAULT 200,
                    fetched_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS diff_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    category TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    chunk_type TEXT NOT NULL,
                    section_path TEXT NOT NULL,
                    change_op TEXT NOT NULL,
                    before_text TEXT NOT NULL,
                    after_text TEXT NOT NULL,
                    structured_diff_json TEXT,
                    simhash_dist INTEGER NOT NULL DEFAULT 64,
                    l1_decision TEXT NOT NULL,
                    l1_reason TEXT NOT NULL,
                    detected_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    cluster_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    category TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    change_type TEXT NOT NULL,
                    entities_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    rd_impact_json TEXT NOT NULL,
                    pm_impact_json TEXT NOT NULL,
                    ops_impact_json TEXT NOT NULL DEFAULT '{}',
                    temporal_context_json TEXT NOT NULL,
                    provenance_json TEXT NOT NULL,
                    llm_cost_usd REAL NOT NULL DEFAULT 0.0,
                    triage_model TEXT NOT NULL,
                    attribution_model TEXT NOT NULL,
                    delivery_status TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    assignee TEXT NOT NULL DEFAULT '',
                    assignee_role TEXT NOT NULL DEFAULT '',
                    action_deadline TEXT NOT NULL DEFAULT '',
                    resolution_note TEXT NOT NULL DEFAULT '',
                    first_seen_at TEXT NOT NULL,
                    merged_source_count INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS timeline_points (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    vendor TEXT NOT NULL,
                    entity TEXT NOT NULL,
                    event_id TEXT DEFAULT '',
                    event_date TEXT NOT NULL,
                    label TEXT NOT NULL,
                    metric_type TEXT NOT NULL DEFAULT 'general',
                    metric_value TEXT DEFAULT '',
                    origin TEXT NOT NULL DEFAULT 'live',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_timeline_vendor_entity
                    ON timeline_points(workspace_id, vendor, entity, event_date);

                CREATE TABLE IF NOT EXISTS role_channels (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL DEFAULT 'default',
                    role TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    watched_vendors_json TEXT NOT NULL DEFAULT '[]',
                    watched_entities_json TEXT NOT NULL DEFAULT '[]',
                    change_types_json TEXT NOT NULL DEFAULT '[]',
                    min_severity TEXT NOT NULL DEFAULT 'P1',
                    webhook_url TEXT NOT NULL DEFAULT '',
                    digest_time TEXT NOT NULL DEFAULT '09:30',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS event_activities (
                    id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    actor_name TEXT NOT NULL DEFAULT 'workbench-user',
                    actor_role TEXT NOT NULL DEFAULT 'pm',
                    action_type TEXT NOT NULL DEFAULT 'comment',
                    content TEXT NOT NULL DEFAULT '',
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_activities_event
                    ON event_activities(event_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS deliveries (
                    id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    status TEXT NOT NULL,
                    response_body TEXT NOT NULL DEFAULT '',
                    sent_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    vote TEXT NOT NULL,
                    reason_tag TEXT NOT NULL DEFAULT '',
                    comment TEXT NOT NULL DEFAULT '',
                    reviewer TEXT NOT NULL DEFAULT 'workbench-user',
                    exported_to_eval INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_runs (
                    id TEXT PRIMARY KEY,
                    run_tag TEXT NOT NULL,
                    dataset_size INTEGER NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS model_catalog (
                    model_id TEXT PRIMARY KEY,
                    vendor TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    tier_class TEXT NOT NULL DEFAULT 'flagship',
                    input_per_mtok REAL NOT NULL DEFAULT 0.0,
                    output_per_mtok REAL NOT NULL DEFAULT 0.0,
                    cache_read_per_mtok REAL,
                    context_window INTEGER NOT NULL DEFAULT 128000,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    status TEXT NOT NULL DEFAULT 'active',
                    deprecation_date TEXT NOT NULL DEFAULT '',
                    source_id TEXT NOT NULL DEFAULT 'seed',
                    updated_at TEXT NOT NULL
                );
                """
            )
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(sources)").fetchall()
            }
            for col_name, col_def in (
                ("fallback_url", "TEXT NOT NULL DEFAULT ''"),
                ("last_error", "TEXT NOT NULL DEFAULT ''"),
                ("last_fetch_mode", "TEXT NOT NULL DEFAULT ''"),
                ("tier", "INTEGER NOT NULL DEFAULT 2"),
            ):
                if col_name not in existing_cols:
                    self._conn.execute(f"ALTER TABLE sources ADD COLUMN {col_name} {col_def}")

            event_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(events)").fetchall()
            }
            for col_name, col_def in (
                ("workspace_id", "TEXT NOT NULL DEFAULT 'default'"),
                ("ops_impact_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("assignee", "TEXT NOT NULL DEFAULT ''"),
                ("assignee_role", "TEXT NOT NULL DEFAULT ''"),
                ("action_deadline", "TEXT NOT NULL DEFAULT ''"),
                ("resolution_note", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in event_cols:
                    self._conn.execute(f"ALTER TABLE events ADD COLUMN {col_name} {col_def}")
            self._conn.commit()
            self._seed_default_role_channels()
            self._seed_default_model_catalog()

    def _seed_default_role_channels(self) -> None:
        defaults = [
            RoleChannel(
                id="channel-default-rd",
                workspace_id="default",
                role="rd",
                name="研发关注组",
                description="聚焦破坏性变更、模型下线、安全修复与框架大版本升级，保障线上稳定性。",
                change_types=["breaking_change", "deprecation", "security", "release"],
                min_severity="P1",
                digest_time="09:30",
                enabled=True,
            ),
            RoleChannel(
                id="channel-default-pm",
                workspace_id="default",
                role="pm",
                name="产品关注组",
                description="聚焦模型调价、新能力发布与竞品动态，辅助成本优化与功能规划。",
                change_types=["pricing", "product_feature", "release", "deprecation"],
                min_severity="P1",
                digest_time="09:30",
                enabled=True,
            ),
            RoleChannel(
                id="channel-default-ops",
                workspace_id="default",
                role="ops",
                name="运营关注组",
                description="聚焦影响终端用户的套餐调价、服务切换公告与行业热点借势机会。",
                change_types=["pricing", "deprecation", "product_feature"],
                min_severity="P1",
                digest_time="10:00",
                enabled=True,
            ),
        ]
        with self._lock:
            cnt = self._conn.execute("SELECT COUNT(*) FROM role_channels").fetchone()[0]
            if cnt == 0:
                now = _utc_now_iso()
                for ch in defaults:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO role_channels (
                            id, workspace_id, role, name, description,
                            watched_vendors_json, watched_entities_json, change_types_json,
                            min_severity, webhook_url, digest_time, enabled, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ch.id,
                            ch.workspace_id,
                            ch.role,
                            ch.name,
                            ch.description,
                            json.dumps(ch.watched_vendors, ensure_ascii=False),
                            json.dumps(ch.watched_entities, ensure_ascii=False),
                            json.dumps(ch.change_types, ensure_ascii=False),
                            ch.min_severity,
                            ch.webhook_url,
                            ch.digest_time,
                            1 if ch.enabled else 0,
                            now,
                        ),
                    )
                self._conn.commit()

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM app_settings WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row["value_json"])
            except Exception:
                return default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO app_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), _utc_now_iso()),
            )
            self._conn.commit()

    def add_source(self, src: dict[str, Any]) -> dict[str, Any]:
        self.seed_sources([src], preserve_user_fields=False)
        saved = self.get_source(src["id"])
        return saved or src

    def update_source_config(self, source_id: str, fields: dict[str, Any]) -> bool:
        """Partially updates user-editable source fields (name / vendor / category / interval / enabled)."""
        allowed = {
            "name": str,
            "vendor": str,
            "category": str,
            "poll_interval_minutes": int,
            "enabled": lambda v: 1 if v else 0,
        }
        sets: list[str] = []
        params: list[Any] = []
        for key, caster in allowed.items():
            if key in fields and fields[key] is not None:
                sets.append(f"{key} = ?")
                params.append(caster(fields[key]))
        if not sets:
            return self.get_source(source_id) is not None
        params.append(source_id)
        with self._lock:
            cur = self._conn.execute(f"UPDATE sources SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()
            return cur.rowcount > 0

    def purge_demo_data(self) -> dict[str, int]:
        """Removes bootstrap/simulated demo chunks and any event whose evidence is purely demo data."""
        demo_prefixes = ("boot-", "sim-")
        removed_events = 0
        with self._lock:
            rows = self._conn.execute("SELECT id, provenance_json FROM events").fetchall()
            demo_event_ids: list[str] = []
            for r in rows:
                try:
                    prov = json.loads(r["provenance_json"] or "[]")
                except Exception:
                    prov = []
                if prov and all(str(p.get("chunk_id", "")).startswith(demo_prefixes) for p in prov):
                    demo_event_ids.append(r["id"])
            for eid in demo_event_ids:
                self._conn.execute("DELETE FROM deliveries WHERE event_id = ?", (eid,))
                self._conn.execute("DELETE FROM feedback WHERE event_id = ?", (eid,))
                self._conn.execute("DELETE FROM event_activities WHERE event_id = ?", (eid,))
                self._conn.execute("DELETE FROM timeline_points WHERE event_id = ?", (eid,))
                self._conn.execute("DELETE FROM events WHERE id = ?", (eid,))
                removed_events += 1
            self._conn.execute("DELETE FROM timeline_points WHERE origin IN ('seed', 'demo')")
            cur = self._conn.execute(
                "DELETE FROM diff_chunks WHERE chunk_id LIKE 'boot-%' OR chunk_id LIKE 'sim-%'"
            )
            removed_chunks = cur.rowcount
            self._conn.execute(
                "UPDATE sources SET last_status = 0, etag = '', last_modified = '', last_fetch_mode = '' "
                "WHERE last_fetch_mode LIKE 'simulate%'"
            )
            self._conn.commit()
        return {"removed_events": removed_events, "removed_chunks": int(removed_chunks)}

    def delete_source(self, source_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def seed_sources(self, sources: list[dict[str, Any]], preserve_user_fields: bool = True) -> None:
        """Upserts source configs. On boot (preserve_user_fields=True) user-edited intervals are kept."""
        interval_clause = "" if preserve_user_fields else (
            "name = excluded.name, vendor = excluded.vendor, category = excluded.category, "
            "poll_interval_minutes = excluded.poll_interval_minutes,"
        )
        with self._lock:
            for src in sources:
                self._conn.execute(
                    f"""
                    INSERT INTO sources (
                        id, name, vendor, category, tier, source_type, url, fallback_url, repo,
                        poll_interval_minutes, headless_fallback, noise_selectors_json, keywords_boost_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        tier = excluded.tier,
                        source_type = excluded.source_type,
                        url = excluded.url,
                        fallback_url = excluded.fallback_url,
                        repo = excluded.repo,
                        {interval_clause}
                        headless_fallback = excluded.headless_fallback,
                        noise_selectors_json = excluded.noise_selectors_json,
                        keywords_boost_json = excluded.keywords_boost_json
                    """,
                    (
                        src["id"],
                        src["name"],
                        src["vendor"],
                        src["category"],
                        int(src.get("tier", 2)),
                        src["source_type"],
                        src["url"],
                        src.get("fallback_url", ""),
                        src.get("repo", ""),
                        int(src.get("poll_interval_minutes", 60)),
                        1 if src.get("headless_fallback") else 0,
                        json.dumps(src.get("noise_selectors", []), ensure_ascii=False),
                        json.dumps(src.get("keywords_boost", []), ensure_ascii=False),
                    ),
                )
            self._conn.commit()

    def set_source_enabled(self, source_id: str, enabled: bool) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE sources SET enabled = ? WHERE id = ?",
                (1 if enabled else 0, source_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_sources(self) -> list[dict[str, Any]]:
        from radar_agent.gateway.collector import compute_source_health

        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sources ORDER BY tier ASC, category, vendor, name"
            ).fetchall()
            out = []
            for r in rows:
                keys = r.keys()
                fetch_mode = r["last_fetch_mode"] if "last_fetch_mode" in keys else ""
                last_error = r["last_error"] if "last_error" in keys else ""
                health_state, health_note = compute_source_health(
                    r["source_type"],
                    fetch_mode,
                    int(r["last_status"] or 0),
                    int(r["consecutive_failures"] or 0),
                    last_error,
                )
                out.append(
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "vendor": r["vendor"],
                        "category": r["category"],
                        "tier": int(r["tier"]) if "tier" in keys and r["tier"] is not None else 2,
                        "source_type": r["source_type"],
                        "url": r["url"],
                        "fallback_url": r["fallback_url"] if "fallback_url" in keys else "",
                        "repo": r["repo"],
                        "poll_interval_minutes": r["poll_interval_minutes"],
                        "etag": r["etag"],
                        "last_modified": r["last_modified"],
                        "last_status": r["last_status"],
                        "last_fetched_at": r["last_fetched_at"],
                        "consecutive_failures": r["consecutive_failures"],
                        "last_error": last_error,
                        "last_fetch_mode": fetch_mode,
                        "health_state": health_state,
                        "health_note": health_note,
                        "headless_fallback": bool(r["headless_fallback"]),
                        "noise_selectors": json.loads(r["noise_selectors_json"] or "[]"),
                        "keywords_boost": json.loads(r["keywords_boost_json"] or "[]"),
                        "enabled": bool(r["enabled"]) if "enabled" in keys else True,
                    }
                )
            return out

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        for src in self.list_sources():
            if src["id"] == source_id:
                return src
        return None

    def update_source_fetch_state(
        self,
        source_id: str,
        etag: str,
        last_modified: str,
        status: int,
        consecutive_failures: int,
        last_error: str = "",
        last_fetch_mode: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE sources
                SET etag = ?, last_modified = ?, last_status = ?, last_fetched_at = ?,
                    consecutive_failures = ?, last_error = ?, last_fetch_mode = ?
                WHERE id = ?
                """,
                (etag, last_modified, status, _utc_now_iso(), consecutive_failures, last_error, last_fetch_mode, source_id),
            )
            self._conn.commit()

    def get_latest_snapshot(self, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM snapshots WHERE source_id = ? ORDER BY fetched_at DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            return dict(row) if row else None

    def save_snapshot(
        self,
        source_id: str,
        content_hash: str,
        normalized_md: str,
        raw_bytes_len: int,
        fetch_mode: str = "http",
        http_status: int = 200,
    ) -> str:
        snap_id = str(uuid.uuid4())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO snapshots (id, source_id, content_hash, raw_bytes_len, normalized_md, fetch_mode, http_status, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (snap_id, source_id, content_hash, raw_bytes_len, normalized_md, fetch_mode, http_status, _utc_now_iso()),
            )
            self._conn.commit()
        return snap_id

    def save_diff_chunk(self, chunk: DiffChunk) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO diff_chunks (
                    chunk_id, source_id, source_name, vendor, category, source_url,
                    chunk_type, section_path, change_op, before_text, after_text,
                    structured_diff_json, simhash_dist, l1_decision, l1_reason, detected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chunk.chunk_id,
                    chunk.source_id,
                    chunk.source_name,
                    chunk.vendor,
                    chunk.category,
                    chunk.source_url,
                    chunk.chunk_type,
                    chunk.section_path,
                    chunk.change_op,
                    chunk.before_text,
                    chunk.after_text,
                    json.dumps(chunk.structured_diff, ensure_ascii=False) if chunk.structured_diff else None,
                    chunk.simhash_dist,
                    chunk.l1_decision,
                    chunk.l1_reason,
                    chunk.detected_at.isoformat(),
                ),
            )
            self._conn.commit()

    def list_diff_chunks(self, decision: str = "", limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM diff_chunks"
            params: list[Any] = []
            if decision and decision != "ALL":
                if decision == "FILTERED":
                    sql += " WHERE l1_decision != 'PASSED'"
                else:
                    sql += " WHERE l1_decision = ?"
                    params.append(decision)
            sql += " ORDER BY detected_at DESC LIMIT ?"
            params.append(limit)
            rows = self._conn.execute(sql, params).fetchall()
            out = []
            for r in rows:
                out.append(
                    {
                        "chunk_id": r["chunk_id"],
                        "source_id": r["source_id"],
                        "source_name": r["source_name"],
                        "vendor": r["vendor"],
                        "category": r["category"],
                        "source_url": r["source_url"],
                        "chunk_type": r["chunk_type"],
                        "section_path": r["section_path"],
                        "change_op": r["change_op"],
                        "before_text": r["before_text"],
                        "after_text": r["after_text"],
                        "structured_diff": json.loads(r["structured_diff_json"]) if r["structured_diff_json"] else None,
                        "simhash_dist": r["simhash_dist"],
                        "l1_decision": r["l1_decision"],
                        "l1_reason": r["l1_reason"],
                        "detected_at": r["detected_at"],
                    }
                )
            return out

    def upsert_event(self, event: CanonicalEvent) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO events (
                    id, workspace_id, cluster_key, title, vendor, category, severity, change_type,
                    entities_json, summary, rd_impact_json, pm_impact_json, ops_impact_json,
                    temporal_context_json, provenance_json, llm_cost_usd,
                    triage_model, attribution_model, delivery_status, status,
                    assignee, assignee_role, action_deadline, resolution_note,
                    first_seen_at, merged_source_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    severity = excluded.severity,
                    entities_json = excluded.entities_json,
                    rd_impact_json = excluded.rd_impact_json,
                    pm_impact_json = excluded.pm_impact_json,
                    ops_impact_json = excluded.ops_impact_json,
                    temporal_context_json = excluded.temporal_context_json,
                    provenance_json = excluded.provenance_json,
                    llm_cost_usd = excluded.llm_cost_usd,
                    delivery_status = excluded.delivery_status,
                    action_deadline = CASE WHEN events.action_deadline = '' THEN excluded.action_deadline ELSE events.action_deadline END,
                    merged_source_count = excluded.merged_source_count,
                    updated_at = excluded.updated_at
                """,
                (
                    event.id,
                    event.workspace_id,
                    event.cluster_key,
                    event.title,
                    event.vendor,
                    event.category,
                    event.severity,
                    event.change_type,
                    json.dumps(event.entities, ensure_ascii=False),
                    event.summary,
                    event.rd_impact.model_dump_json(),
                    event.pm_impact.model_dump_json(),
                    event.ops_impact.model_dump_json(),
                    event.temporal_context.model_dump_json(),
                    json.dumps([p.model_dump() for p in event.provenance], ensure_ascii=False),
                    event.llm_cost_usd,
                    event.triage_model,
                    event.attribution_model,
                    event.delivery_status,
                    event.status,
                    event.assignee,
                    event.assignee_role,
                    event.action_deadline,
                    event.resolution_note,
                    event.first_seen_at.isoformat(),
                    event.merged_source_count,
                    _utc_now_iso(),
                ),
            )
            self._conn.commit()

    def _row_to_event(self, row: sqlite3.Row) -> CanonicalEvent:
        up_cnt, down_cnt = self._feedback_counts(row["id"])
        keys = set(row.keys())
        ops_raw = row["ops_impact_json"] if "ops_impact_json" in keys else "{}"
        try:
            ops_impact = OpsImpact.model_validate_json(ops_raw) if ops_raw and ops_raw != "{}" else OpsImpact()
        except Exception:
            ops_impact = OpsImpact()
        return CanonicalEvent(
            id=row["id"],
            workspace_id=row["workspace_id"] if "workspace_id" in keys else "default",
            cluster_key=row["cluster_key"],
            title=row["title"],
            vendor=row["vendor"],
            category=row["category"],
            severity=row["severity"],
            change_type=row["change_type"],
            entities=json.loads(row["entities_json"]),
            summary=row["summary"],
            rd_impact=RDImpact.model_validate_json(row["rd_impact_json"]),
            pm_impact=PMImpact.model_validate_json(row["pm_impact_json"]),
            ops_impact=ops_impact,
            temporal_context=TemporalContext.model_validate_json(row["temporal_context_json"]),
            provenance=[ProvenanceAnchor(**p) for p in json.loads(row["provenance_json"])],
            llm_cost_usd=float(row["llm_cost_usd"]),
            triage_model=row["triage_model"],
            attribution_model=row["attribution_model"],
            delivery_status=row["delivery_status"],
            status=row["status"],
            assignee=row["assignee"] if "assignee" in keys else "",
            assignee_role=row["assignee_role"] if "assignee_role" in keys else "",
            action_deadline=row["action_deadline"] if "action_deadline" in keys else "",
            resolution_note=row["resolution_note"] if "resolution_note" in keys else "",
            first_seen_at=datetime.fromisoformat(row["first_seen_at"]),
            feedback_up=up_cnt,
            feedback_down=down_cnt,
            merged_source_count=int(row["merged_source_count"]),
        )

    def _feedback_counts(self, event_id: str) -> tuple[int, int]:
        row = self._conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN vote = 'up' THEN 1 ELSE 0 END), 0) AS up_cnt,
                COALESCE(SUM(CASE WHEN vote = 'down' THEN 1 ELSE 0 END), 0) AS down_cnt
            FROM feedback WHERE event_id = ?
            """,
            (event_id,),
        ).fetchone()
        return int(row["up_cnt"]), int(row["down_cnt"])

    def list_events(
        self,
        severity: str = "",
        category: str = "",
        status: str = "",
        query: str = "",
        limit: int = 100,
    ) -> list[CanonicalEvent]:
        with self._lock:
            sql = "SELECT * FROM events WHERE severity != 'Noise'"
            params: list[Any] = []
            if severity and severity != "ALL":
                sql += " AND severity = ?"
                params.append(severity)
            if category and category != "ALL":
                sql += " AND category = ?"
                params.append(category)
            if status and status != "ALL":
                sql += " AND status = ?"
                params.append(status)
            if query.strip():
                like = f"%{query.strip()}%"
                sql += " AND (title LIKE ? OR summary LIKE ? OR vendor LIKE ? OR entities_json LIKE ?)"
                params.extend([like, like, like, like])
            sql += " ORDER BY CASE severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 ELSE 2 END, first_seen_at DESC LIMIT ?"
            params.append(limit)
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_event(r) for r in rows]

    def get_event(self, event_id: str) -> CanonicalEvent | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            return self._row_to_event(row) if row else None

    def update_event_status(self, event_id: str, status: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE events SET status = ?, updated_at = ? WHERE id = ?",
                (status, _utc_now_iso(), event_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def update_event_delivery_status(self, event_id: str, delivery_status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE events SET delivery_status = ?, updated_at = ? WHERE id = ?",
                (delivery_status, _utc_now_iso(), event_id),
            )
            self._conn.commit()

    def save_delivery(self, record: DeliveryRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO deliveries (id, event_id, channel, status, response_body, sent_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.event_id,
                    record.channel,
                    record.status,
                    record.response_body,
                    record.sent_at.isoformat(),
                ),
            )
            self._conn.commit()

    def list_deliveries(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT d.*, COALESCE(e.title, '') AS event_title, COALESCE(e.severity, '') AS severity, COALESCE(e.vendor, '') AS vendor
                FROM deliveries d
                LEFT JOIN events e ON e.id = d.event_id
                ORDER BY d.sent_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_feedback(self, event_id: str, req: FeedbackRequest) -> str:
        fid = str(uuid.uuid4())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO feedback (id, event_id, vote, reason_tag, comment, reviewer, exported_to_eval, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (fid, event_id, req.vote, req.reason_tag, req.comment, req.reviewer, _utc_now_iso()),
            )
            self._conn.commit()
        return fid

    def export_feedback(self, only_unexported: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            sql = """
                SELECT f.id AS feedback_id, f.event_id, f.vote, f.reason_tag, f.comment,
                       f.reviewer, f.exported_to_eval, f.created_at,
                       e.vendor, e.category, e.severity, e.change_type, e.provenance_json
                FROM feedback f
                JOIN events e ON e.id = f.event_id
            """
            if only_unexported:
                sql += " WHERE f.exported_to_eval = 0"
            sql += " ORDER BY f.created_at DESC LIMIT 200"
            rows = self._conn.execute(sql).fetchall()
            out = []
            for r in rows:
                out.append(
                    {
                        "feedback_id": r["feedback_id"],
                        "event_id": r["event_id"],
                        "vote": r["vote"],
                        "reason_tag": r["reason_tag"],
                        "comment": r["comment"],
                        "reviewer": r["reviewer"],
                        "exported_to_eval": bool(r["exported_to_eval"]),
                        "vendor": r["vendor"],
                        "category": r["category"],
                        "severity": r["severity"],
                        "change_type": r["change_type"],
                        "provenance": json.loads(r["provenance_json"] or "[]"),
                        "created_at": r["created_at"],
                    }
                )
            return out

    def mark_feedback_exported(self, feedback_ids: list[str]) -> None:
        if not feedback_ids:
            return
        with self._lock:
            placeholders = ",".join("?" for _ in feedback_ids)
            self._conn.execute(
                f"UPDATE feedback SET exported_to_eval = 1 WHERE id IN ({placeholders})",
                feedback_ids,
            )
            self._conn.commit()

    def save_eval_run(self, report: EvalReport) -> str:
        eid = str(uuid.uuid4())
        with self._lock:
            self._conn.execute(
                "INSERT INTO eval_runs (id, run_tag, dataset_size, details_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (eid, report.run_tag, report.dataset_size, report.model_dump_json(), _utc_now_iso()),
            )
            self._conn.commit()
        return eid

    def get_latest_eval_run(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT details_json FROM eval_runs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            return json.loads(row["details_json"]) if row else None

    def get_metrics(self) -> dict[str, Any]:
        with self._lock:
            chunk_row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_chunks,
                    SUM(CASE WHEN l1_decision = 'PASSED' THEN 1 ELSE 0 END) AS passed_chunks,
                    SUM(CASE WHEN l1_decision = 'FILTERED_BOILERPLATE' THEN 1 ELSE 0 END) AS f_boiler,
                    SUM(CASE WHEN l1_decision = 'FILTERED_WHITESPACE' THEN 1 ELSE 0 END) AS f_ws,
                    SUM(CASE WHEN l1_decision = 'FILTERED_SIMHASH' THEN 1 ELSE 0 END) AS f_sim,
                    SUM(CASE WHEN l1_decision = 'FILTERED_TYPO' THEN 1 ELSE 0 END) AS f_typo
                FROM diff_chunks
                """
            ).fetchone()
            total_chunks = int(chunk_row["total_chunks"] or 0)
            passed_chunks = int(chunk_row["passed_chunks"] or 0)
            denoise_rate = round((total_chunks - passed_chunks) / total_chunks, 4) if total_chunks > 0 else 0.0

            ev_row = self._conn.execute(
                """
                SELECT
                    SUM(CASE WHEN severity = 'P0' THEN 1 ELSE 0 END) AS p0,
                    SUM(CASE WHEN severity = 'P1' THEN 1 ELSE 0 END) AS p1,
                    SUM(CASE WHEN severity = 'P2' THEN 1 ELSE 0 END) AS p2,
                    COALESCE(SUM(llm_cost_usd), 0.0) AS total_cost,
                    COALESCE(SUM(CASE WHEN merged_source_count > 1 THEN merged_source_count - 1 ELSE 0 END), 0) AS merged_saved
                FROM events WHERE severity != 'Noise'
                """
            ).fetchone()
            p0 = int(ev_row["p0"] or 0)
            p1 = int(ev_row["p1"] or 0)
            p2 = int(ev_row["p2"] or 0)
            total_cost = round(float(ev_row["total_cost"] or 0.0), 6)
            merged_saved = int(ev_row["merged_saved"] or 0)

            src_row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_sources,
                    SUM(CASE WHEN last_status = 304 THEN 1 ELSE 0 END) AS hits_304
                FROM sources
                """
            ).fetchone()
            fb_total = int(self._conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] or 0)
            fb_unexported = int(
                self._conn.execute("SELECT COUNT(*) FROM feedback WHERE exported_to_eval = 0").fetchone()[0] or 0
            )
            total_events = p0 + p1 + p2
            avg_cost = round(total_cost / total_events, 6) if total_events > 0 else 0.0

            return {
                "total_diff_chunks": total_chunks,
                "passed_to_l2": passed_chunks,
                "l1_denoise_rate": denoise_rate,
                "l1_breakdown": {
                    "PASSED": passed_chunks,
                    "FILTERED_BOILERPLATE": int(chunk_row["f_boiler"] or 0),
                    "FILTERED_WHITESPACE": int(chunk_row["f_ws"] or 0),
                    "FILTERED_SIMHASH": int(chunk_row["f_sim"] or 0),
                    "FILTERED_TYPO": int(chunk_row["f_typo"] or 0),
                },
                "events_by_tier": {"P0": p0, "P1": p1, "P2": p2},
                "total_llm_cost": total_cost,
                "avg_cost_per_event_usd": avg_cost,
                "merged_sources_saved": merged_saved,
                "sources_total": int(src_row["total_sources"] or 0),
                "sources_304_hits": int(src_row["hits_304"] or 0),
                "feedback_total": fb_total,
                "feedback_unexported": fb_unexported,
            }

    # ------------------------------------------------------------------
    # Workflow, Collaboration Activities, Role Channels & Persistent Timeline
    # ------------------------------------------------------------------
    def update_event_workflow(
        self,
        event_id: str,
        *,
        status: str | None = None,
        assignee: str | None = None,
        assignee_role: str | None = None,
        action_deadline: str | None = None,
        resolution_note: str | None = None,
    ) -> bool:
        sets: list[str] = []
        params: list[Any] = []
        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if assignee is not None:
            sets.append("assignee = ?")
            params.append(assignee.strip())
        if assignee_role is not None:
            sets.append("assignee_role = ?")
            params.append(assignee_role.strip())
        if action_deadline is not None:
            sets.append("action_deadline = ?")
            params.append(action_deadline.strip())
        if resolution_note is not None:
            sets.append("resolution_note = ?")
            params.append(resolution_note.strip())
        if not sets:
            return self.get_event(event_id) is not None
        sets.append("updated_at = ?")
        params.append(_utc_now_iso())
        params.append(event_id)
        with self._lock:
            cur = self._conn.execute(f"UPDATE events SET {', '.join(sets)} WHERE id = ?", params)
            self._conn.commit()
            return cur.rowcount > 0

    def add_timeline_point(
        self,
        *,
        vendor: str,
        entity: str,
        event_date: str,
        label: str,
        metric_value: str | None = None,
        event_id: str | None = None,
        metric_type: str = "general",
        origin: str = "live",
        workspace_id: str = "default",
    ) -> str:
        point_id = str(uuid.uuid4())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO timeline_points (
                    id, workspace_id, vendor, entity, event_id, event_date,
                    label, metric_type, metric_value, origin, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    point_id,
                    workspace_id,
                    vendor.lower().split()[0],
                    entity.lower(),
                    event_id or "",
                    event_date,
                    label[:120],
                    metric_type,
                    metric_value or "",
                    origin,
                    _utc_now_iso(),
                ),
            )
            self._conn.commit()
        return point_id

    def list_timeline_points(
        self,
        *,
        vendor: str = "",
        entity: str = "",
        workspace_id: str = "default",
    ) -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM timeline_points WHERE workspace_id = ?"
            params: list[Any] = [workspace_id]
            if vendor:
                sql += " AND vendor = ?"
                params.append(vendor.lower().split()[0])
            if entity:
                sql += " AND entity = ?"
                params.append(entity.lower())
            sql += " ORDER BY event_date ASC, created_at ASC"
            rows = self._conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def add_event_activity(
        self,
        event_id: str,
        *,
        actor_name: str = "workbench-user",
        actor_role: str = "pm",
        action_type: str = "comment",
        content: str = "",
        meta: dict[str, Any] | None = None,
    ) -> EventActivity:
        act = EventActivity(
            id=str(uuid.uuid4()),
            event_id=event_id,
            actor_name=(actor_name or "workbench-user")[:64],
            actor_role=actor_role if actor_role in ("rd", "pm", "ops") else "pm",
            action_type=action_type,
            content=content[:1000],
            meta=meta or {},
            created_at=_utc_now_iso(),
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO event_activities (
                    id, event_id, actor_name, actor_role, action_type, content, meta_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    act.id,
                    act.event_id,
                    act.actor_name,
                    act.actor_role,
                    act.action_type,
                    act.content,
                    json.dumps(act.meta, ensure_ascii=False),
                    act.created_at,
                ),
            )
            self._conn.commit()
        return act

    def list_event_activities(self, event_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM event_activities WHERE event_id = ? ORDER BY created_at DESC LIMIT ?",
                (event_id, limit),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                out.append(
                    {
                        "id": r["id"],
                        "event_id": r["event_id"],
                        "actor_name": r["actor_name"],
                        "actor_role": r["actor_role"],
                        "action_type": r["action_type"],
                        "content": r["content"],
                        "meta": json.loads(r["meta_json"] or "{}"),
                        "created_at": r["created_at"],
                    }
                )
            return out

    def list_role_channels(self, workspace_id: str = "default") -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM role_channels WHERE workspace_id = ?
                ORDER BY CASE role WHEN 'rd' THEN 0 WHEN 'pm' THEN 1 WHEN 'ops' THEN 2 ELSE 3 END
                """,
                (workspace_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                out.append(
                    {
                        "id": r["id"],
                        "workspace_id": r["workspace_id"],
                        "role": r["role"],
                        "name": r["name"],
                        "description": r["description"],
                        "watched_vendors": json.loads(r["watched_vendors_json"] or "[]"),
                        "watched_entities": json.loads(r["watched_entities_json"] or "[]"),
                        "change_types": json.loads(r["change_types_json"] or "[]"),
                        "min_severity": r["min_severity"],
                        "webhook_url": r["webhook_url"],
                        "digest_time": r["digest_time"],
                        "enabled": bool(r["enabled"]),
                        "updated_at": r["updated_at"],
                    }
                )
            return out

    def update_role_channel(self, role: str, fields: dict[str, Any], workspace_id: str = "default") -> dict[str, Any] | None:
        if role not in ("rd", "pm", "ops"):
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM role_channels WHERE workspace_id = ? AND role = ?",
                (workspace_id, role),
            ).fetchone()
            if not row:
                return None
            name = str(fields.get("name") or row["name"]).strip()
            desc = str(fields.get("description") if "description" in fields else row["description"]).strip()
            vendors = fields.get("watched_vendors") if isinstance(fields.get("watched_vendors"), list) else json.loads(row["watched_vendors_json"] or "[]")
            entities = fields.get("watched_entities") if isinstance(fields.get("watched_entities"), list) else json.loads(row["watched_entities_json"] or "[]")
            ctypes = fields.get("change_types") if isinstance(fields.get("change_types"), list) else json.loads(row["change_types_json"] or "[]")
            min_sev = fields.get("min_severity") if fields.get("min_severity") in ("P0", "P1", "P2") else row["min_severity"]
            webhook = str(fields.get("webhook_url") if "webhook_url" in fields else row["webhook_url"]).strip()
            digest_time = str(fields.get("digest_time") or row["digest_time"]).strip()
            enabled = 1 if (fields["enabled"] if "enabled" in fields else bool(row["enabled"])) else 0
            now = _utc_now_iso()
            self._conn.execute(
                """
                UPDATE role_channels
                SET name = ?, description = ?, watched_vendors_json = ?, watched_entities_json = ?,
                    change_types_json = ?, min_severity = ?, webhook_url = ?, digest_time = ?,
                    enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name,
                    desc,
                    json.dumps(vendors, ensure_ascii=False),
                    json.dumps(entities, ensure_ascii=False),
                    json.dumps(ctypes, ensure_ascii=False),
                    min_sev,
                    webhook,
                    digest_time,
                    enabled,
                    now,
                    row["id"],
                ),
            )
            self._conn.commit()
        channels = self.list_role_channels(workspace_id=workspace_id)
        return next((c for c in channels if c["role"] == role), None)

    # ------------------------------------------------------------------
    # Structured Model Catalog (Tier-1 Pricing Truth) & Snapshots for RAG
    # ------------------------------------------------------------------
    def _seed_default_model_catalog(self) -> None:
        defaults = [
            {"model_id": "deepseek-chat", "vendor": "DeepSeek", "display_name": "DeepSeek Chat (V3)", "tier_class": "flagship", "input_per_mtok": 0.14, "output_per_mtok": 0.28, "cache_read_per_mtok": 0.035, "context_window": 128000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "deepseek-reasoner", "vendor": "DeepSeek", "display_name": "DeepSeek Reasoner (R1)", "tier_class": "reasoning", "input_per_mtok": 0.55, "output_per_mtok": 2.19, "cache_read_per_mtok": 0.14, "context_window": 128000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "gpt-4o", "vendor": "OpenAI", "display_name": "GPT-4o", "tier_class": "flagship", "input_per_mtok": 2.50, "output_per_mtok": 10.00, "cache_read_per_mtok": 1.25, "context_window": 128000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "gpt-4.1", "vendor": "OpenAI", "display_name": "GPT-4.1", "tier_class": "flagship", "input_per_mtok": 2.00, "output_per_mtok": 8.00, "cache_read_per_mtok": 0.50, "context_window": 1000000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "gpt-4o-mini", "vendor": "OpenAI", "display_name": "GPT-4o mini", "tier_class": "fast_economy", "input_per_mtok": 0.15, "output_per_mtok": 0.60, "cache_read_per_mtok": 0.075, "context_window": 128000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "gpt-4-turbo", "vendor": "OpenAI", "display_name": "GPT-4 Turbo (Legacy)", "tier_class": "flagship", "input_per_mtok": 10.00, "output_per_mtok": 30.00, "cache_read_per_mtok": None, "context_window": 128000, "currency": "USD", "status": "deprecated", "deprecation_date": "2026-09-01", "source_id": "seed"},
            {"model_id": "o3", "vendor": "OpenAI", "display_name": "OpenAI o3", "tier_class": "reasoning", "input_per_mtok": 2.00, "output_per_mtok": 8.00, "cache_read_per_mtok": 0.50, "context_window": 200000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "claude-3.5-sonnet", "vendor": "Anthropic", "display_name": "Claude 3.5 Sonnet", "tier_class": "flagship", "input_per_mtok": 3.00, "output_per_mtok": 15.00, "cache_read_per_mtok": 0.30, "context_window": 200000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "claude-sonnet-4", "vendor": "Anthropic", "display_name": "Claude Sonnet 4", "tier_class": "flagship", "input_per_mtok": 3.00, "output_per_mtok": 15.00, "cache_read_per_mtok": 0.30, "context_window": 200000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "claude-3.5-haiku", "vendor": "Anthropic", "display_name": "Claude 3.5 Haiku", "tier_class": "fast_economy", "input_per_mtok": 0.80, "output_per_mtok": 4.00, "cache_read_per_mtok": 0.08, "context_window": 200000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "gemini-2.5-pro", "vendor": "Google", "display_name": "Gemini 2.5 Pro", "tier_class": "flagship", "input_per_mtok": 1.25, "output_per_mtok": 10.00, "cache_read_per_mtok": 0.3125, "context_window": 1000000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "gemini-2.5-flash", "vendor": "Google", "display_name": "Gemini 2.5 Flash", "tier_class": "fast_economy", "input_per_mtok": 0.15, "output_per_mtok": 0.60, "cache_read_per_mtok": 0.0375, "context_window": 1000000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "qwen-plus", "vendor": "Aliyun Bailian", "display_name": "通义千问 Qwen-Plus", "tier_class": "flagship", "input_per_mtok": 0.11, "output_per_mtok": 0.28, "cache_read_per_mtok": 0.055, "context_window": 131072, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
            {"model_id": "doubao-1.5-pro", "vendor": "Volcengine Ark", "display_name": "豆包 Doubao-1.5-Pro", "tier_class": "flagship", "input_per_mtok": 0.11, "output_per_mtok": 0.28, "cache_read_per_mtok": None, "context_window": 256000, "currency": "USD", "status": "active", "deprecation_date": "", "source_id": "seed"},
        ]
        with self._lock:
            cnt = self._conn.execute("SELECT COUNT(*) FROM model_catalog").fetchone()[0]
            if cnt == 0:
                self.upsert_model_catalog(defaults)

    def upsert_model_catalog(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        now = _utc_now_iso()
        with self._lock:
            for rec in records:
                mid = str(rec.get("model_id") or "").strip().lower()
                if not mid:
                    continue
                self._conn.execute(
                    """
                    INSERT INTO model_catalog (
                        model_id, vendor, display_name, tier_class,
                        input_per_mtok, output_per_mtok, cache_read_per_mtok,
                        context_window, currency, status, deprecation_date, source_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(model_id) DO UPDATE SET
                        vendor = excluded.vendor,
                        display_name = excluded.display_name,
                        tier_class = excluded.tier_class,
                        input_per_mtok = excluded.input_per_mtok,
                        output_per_mtok = excluded.output_per_mtok,
                        cache_read_per_mtok = COALESCE(excluded.cache_read_per_mtok, model_catalog.cache_read_per_mtok),
                        context_window = excluded.context_window,
                        currency = excluded.currency,
                        status = excluded.status,
                        deprecation_date = CASE WHEN excluded.deprecation_date != '' THEN excluded.deprecation_date ELSE model_catalog.deprecation_date END,
                        source_id = excluded.source_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        mid,
                        str(rec.get("vendor") or "Unknown"),
                        str(rec.get("display_name") or mid),
                        str(rec.get("tier_class") or "flagship"),
                        float(rec.get("input_per_mtok") or 0.0),
                        float(rec.get("output_per_mtok") or 0.0),
                        float(rec["cache_read_per_mtok"]) if rec.get("cache_read_per_mtok") is not None else None,
                        int(rec.get("context_window") or 128000),
                        str(rec.get("currency") or "USD"),
                        str(rec.get("status") or "active"),
                        str(rec.get("deprecation_date") or ""),
                        str(rec.get("source_id") or "live"),
                        now,
                    ),
                )
            self._conn.commit()
        return len(records)

    def list_model_catalog(self, tier_class: str = "", vendor: str = "") -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM model_catalog WHERE 1=1"
            params: list[Any] = []
            if tier_class and tier_class != "ALL":
                sql += " AND tier_class = ?"
                params.append(tier_class)
            if vendor and vendor != "ALL":
                sql += " AND LOWER(vendor) = ?"
                params.append(vendor.lower())
            sql += " ORDER BY tier_class, input_per_mtok ASC"
            rows = self._conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def list_recent_snapshots(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.id, s.source_id, s.normalized_md, s.fetch_mode, s.fetched_at,
                       src.name AS source_name, src.vendor, src.url AS source_url
                FROM snapshots s
                LEFT JOIN sources src ON src.id = s.source_id
                ORDER BY s.fetched_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
