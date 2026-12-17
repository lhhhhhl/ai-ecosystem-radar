"""Publish only normalized public source text. Never export the database or settings."""
import hashlib
import json
import sqlite3
from pathlib import Path

import yaml


def export(db, config, target):
    known = {s["id"]: s["url"] for s in yaml.safe_load(config.read_text(encoding="utf-8"))["sources"]}
    items = []
    for sid, url, stamp, md in db.execute("""
        SELECT s.source_id, a.url, s.fetched_at, s.normalized_md
        FROM snapshots s JOIN sources a ON a.id=s.source_id
        WHERE a.enabled AND a.last_status IN (200,304) AND s.http_status=200
          AND s.fetch_mode NOT LIKE 'fallback%'
          AND s.id=(SELECT id FROM snapshots WHERE source_id=s.source_id ORDER BY fetched_at DESC LIMIT 1)
        ORDER BY s.source_id"""):
        if known.get(sid) != url or not url.startswith("https://") or not md.strip():
            continue
        items.append(dict(id=sid, url=url, fetched_at=stamp, markdown=md,
                          sha256=hashlib.sha256(md.encode()).hexdigest()))
    if not items:
        raise RuntimeError("No public snapshots available")
    target.write_text(json.dumps({"schema": 2, "sources": items}, ensure_ascii=False), encoding="utf-8")
    print(f"Exported {len(items)} public sources")


if __name__ == "__main__":
    with sqlite3.connect("file:data/radar_actions.db?mode=ro", uri=True) as db:
        export(db, Path("configs/sources.yaml"), Path("dist/digest/knowledge.json"))
