from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from starlette.testclient import TestClient

from radar_agent.gateway.server import create_app
from radar_agent.gateway.service import RadarGatewayEngine
from radar_agent.l4.evaluator import default_dataset_path, default_hard_cases_path


@dataclass
class _ASGIResponse:
    status_code: int
    headers: dict[str, str]
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


class _SyncASGIClient:
    """Zero-socket synchronous Starlette ASGI driver for sandbox-safe endpoint testing."""

    def __init__(self, app: Any) -> None:
        self.app = app

    def request(self, method: str, url: str, json: Any = None) -> _ASGIResponse:  # noqa: A002
        parsed = urlsplit(url)
        body = b""
        headers: list[tuple[bytes, bytes]] = []
        if json is not None:
            import json as json_mod

            body = json_mod.dumps(json).encode("utf-8")
            headers.append((b"content-type", b"application/json"))
            headers.append((b"content-length", str(len(body)).encode("ascii")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": parsed.path or "/",
            "raw_path": (parsed.path or "/").encode("ascii"),
            "query_string": parsed.query.encode("ascii"),
            "headers": headers,
            "client": ("127.0.0.1", 0),
            "server": ("testserver", 80),
        }

        sent_body = False
        status_code = 500
        resp_headers: dict[str, str] = {}
        chunks: list[bytes] = []

        async def receive() -> dict[str, Any]:
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code, resp_headers
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                resp_headers = {
                    k.decode("latin1").lower(): v.decode("latin1")
                    for k, v in message.get("headers", [])
                }
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        coro = self.app(scope, receive, send)
        try:
            coro.send(None)
        except StopIteration:
            pass
        else:
            coro.close()
            raise AssertionError("ASGI coroutine yielded unexpectedly")

        return _ASGIResponse(status_code=status_code, headers=resp_headers, content=b"".join(chunks))

    def get(self, url: str) -> _ASGIResponse:
        return self.request("GET", url)

    def post(self, url: str, json: Any = None) -> _ASGIResponse:  # noqa: A002
        return self.request("POST", url, json=json)

    def patch(self, url: str, json: Any = None) -> _ASGIResponse:  # noqa: A002
        return self.request("PATCH", url, json=json)

    def put(self, url: str, json: Any = None) -> _ASGIResponse:  # noqa: A002
        return self.request("PUT", url, json=json)

    def delete(self, url: str) -> _ASGIResponse:
        return self.request("DELETE", url)

    def put(self, url: str, json: Any = None) -> _ASGIResponse:  # noqa: A002
        return self.request("PUT", url, json=json)

    def put(self, url: str, json: Any = None) -> _ASGIResponse:  # noqa: A002
        return self.request("PUT", url, json=json)


def _make_test_client(tmp_path: Path, *, demo_mode: bool = False) -> _SyncASGIClient:
    golden_copy = tmp_path / "golden_dataset.jsonl"
    shutil.copyfile(default_dataset_path(), golden_copy)
    if demo_mode:
        shutil.copyfile(default_hard_cases_path(), tmp_path / "real_world_hard_cases.jsonl")
    engine = RadarGatewayEngine(
        db_path=tmp_path / "test_radar.db",
        golden_path=golden_copy,
        flywheel_path=tmp_path / "feedback_flywheel.jsonl",
        policy_path=tmp_path / "active_policy.json",
        bootstrap=True,
        demo_mode=demo_mode,
        enable_scheduler_thread=demo_mode,
    )
    app = create_app(engine=engine, demo_mode=demo_mode)
    return _SyncASGIClient(app)


def test_gateway_bootstrap_and_api_parity(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    idx = client.get("/")
    assert idx.status_code == 200
    assert "AI 动态雷达" in idx.text
    for label in ("最新动态", "我的关注与费用", "监控来源", "设置"):
        assert label in idx.text

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    metrics = client.get("/api/v1/metrics").json()
    assert metrics["sources_total"] >= 50
    assert metrics["total_diff_chunks"] >= 20
    assert metrics["l1_denoise_rate"] >= 0.65

    events = client.get("/api/v1/events").json()["events"]
    assert len(events) >= 4
    first_id = events[0]["id"]

    # Status update & detail fetch
    patch_res = client.patch(f"/api/v1/events/{first_id}/status", json={"status": "ACKNOWLEDGED"})
    assert patch_res.status_code == 200
    assert client.get(f"/api/v1/events/{first_id}").json()["status"] == "ACKNOWLEDGED"

    # Manual P0 dispatch & P1 digest
    assert client.post(f"/api/v1/events/{first_id}/dispatch").status_code == 200
    assert client.post("/api/v1/digest/send").status_code == 200


def test_gateway_ingest_simulate_and_flywheel_optimize(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # 1. Ingest noise -> dropped at L1
    noise_res = client.post(
        "/api/v1/ingest/chunk",
        json={
            "source_id": "openai-changelog",
            "vendor": "OpenAI",
            "category": "llm_vendor",
            "before_text": "Updated 1 minute ago\nSign in",
            "after_text": "Updated 9 minutes ago\nSign in",
        },
    )
    assert noise_res.status_code == 200
    assert noise_res.json()["trace"]["stage_reached"] == "L1_DROPPED"

    # 2. Ingest P0 pricing signal -> new event + real-time delivery
    sig_res = client.post(
        "/api/v1/ingest/chunk",
        json={
            "source_id": "deepseek-pricing",
            "vendor": "DeepSeek",
            "category": "llm_vendor",
            "chunk_type": "pricing_cell",
            "section_path": "Model Pricing > deepseek-reasoner",
            "before_text": "| deepseek-reasoner | $0.55 / 1M | $2.19 / 1M |",
            "after_text": "| deepseek-reasoner | $0.28 / 1M (-49% price cut) | $1.10 / 1M (-49.8%) |",
        },
    )
    assert sig_res.status_code == 200
    sig_data = sig_res.json()
    assert sig_data["trace"]["stage_reached"] == "L2_ATTRIBUTED_NEW"
    ev_id = sig_data["event"]["id"]

    # 3. Simulate collection sweep
    col = client.post("/api/v1/collect/run", json={"mode": "simulate"})
    assert col.status_code == 200
    assert col.json()["http_304_hits"] >= 10

    # 4. Feedback -> Flywheel Optimize -> Policy Hot-Reload
    fb = client.post(
        f"/api/v1/events/{ev_id}/feedback",
        json={"vote": "up", "reason_tag": "accurate", "comment": "Spot on"},
    )
    assert fb.status_code == 201
    assert fb.json()["feedback_up"] == 1

    opt = client.post("/api/v1/flywheel/optimize", json={"auto_promote": True})
    assert opt.status_code == 200
    opt_data = opt.json()
    assert opt_data["exported_feedback_records"] == 1
    assert opt_data["promoted"] is True
    assert client.get("/api/v1/policy").json()["source"] == "flywheel_grid_search"


def test_custom_source_normalization_and_crud(tmp_path: Path) -> None:
    from radar_agent.gateway.collector import normalize_custom_source_input

    gh = normalize_custom_source_input({"target": "sgl-project/sglang"})
    assert gh["source_type"] == "github_releases"
    assert gh["repo"] == "sgl-project/sglang"
    assert gh["url"] == "https://api.github.com/repos/sgl-project/sglang/releases"

    blob_md = normalize_custom_source_input({
        "target": "https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md"
    })
    assert blob_md["source_type"] == "markdown_raw"
    assert blob_md["url"] == "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md"

    rss = normalize_custom_source_input({"target": "https://openai.com/news/rss.xml"})
    assert rss["source_type"] == "rss_feed"

    bare_doc = normalize_custom_source_input({"target": "docs.example.ai/changelog"})
    assert bare_doc["source_type"] == "html_changelog"
    assert bare_doc["url"] == "https://docs.example.ai/changelog"

    client = _make_test_client(tmp_path)
    created = client.post(
        "/api/v1/sources",
        json={"target": "huggingface/transformers", "poll_interval_minutes": 15},
    )
    assert created.status_code == 201
    src = created.json()["source"]
    assert src["repo"] == "huggingface/transformers"
    assert src["poll_interval_minutes"] == 15

    # Duplicate URL rejected
    dup = client.post("/api/v1/sources", json={"target": "https://github.com/huggingface/transformers"})
    assert dup.status_code == 400

    # Update interval & disable
    upd = client.patch(f"/api/v1/sources/{src['id']}", json={"poll_interval_minutes": 30, "enabled": False})
    assert upd.status_code == 200
    assert upd.json()["source"]["poll_interval_minutes"] == 30
    assert upd.json()["source"]["enabled"] is False

    # Delete
    deleted = client.delete(f"/api/v1/sources/{src['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_live_collection_probe_fallback_scheduler_and_demo_purge(tmp_path: Path, monkeypatch: Any) -> None:
    import httpx

    client = _make_test_client(tmp_path)

    atom_v1 = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Release notes from demo-repo</title>
      <entry>
        <title>v2.0.0 Breaking API Release</title>
        <updated>2026-12-01T10:00:00Z</updated>
        <link rel="alternate" href="https://github.com/acme/demo-repo/releases/tag/v2.0.0" />
        <content type="html">Breaking change: removed legacy v1 endpoints and lowered token pricing by 40% to $0.10 per 1M tokens.</content>
      </entry>
    </feed>"""

    atom_v2 = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Release notes from demo-repo</title>
      <entry>
        <title>v2.1.0 Security &amp; Deprecation Notice</title>
        <updated>2026-12-01T12:00:00Z</updated>
        <link rel="alternate" href="https://github.com/acme/demo-repo/releases/tag/v2.1.0" />
        <content type="html">Deprecation notice: old streaming transport will be discontinued on 2027-01-15; migrate to Streamable HTTP.</content>
      </entry>
      <entry>
        <title>v2.0.0 Breaking API Release</title>
        <updated>2026-12-01T10:00:00Z</updated>
        <link rel="alternate" href="https://github.com/acme/demo-repo/releases/tag/v2.0.0" />
        <content type="html">Breaking change: removed legacy v1 endpoints and lowered token pricing by 40% to $0.10 per 1M tokens.</content>
      </entry>
    </feed>"""

    cf_challenge_html = "<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing. Enable JavaScript and cookies to continue.</body></html>"
    rss_fallback = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Vendor News</title>
      <item>
        <title>Major Pricing Update 2026</title>
        <pubDate>Tue, 01 Dec 2026 08:00:00 GMT</pubDate>
        <link>https://vendor.example.com/news/pricing-2026</link>
        <description>API input pricing cut by 50% from $2.00 to $1.00 per 1M tokens effective immediately.</description>
      </item>
    </channel></rss>"""

    state = {"atom_version": 1, "etag": '"etag-v1"'}

    def fake_get(self: httpx.Client, url: str, headers: dict[str, str] | None = None, **kwargs: Any) -> httpx.Response:
        req = httpx.Request("GET", url, headers=headers or {})
        hdrs = headers or {}
        if "github.com/acme/demo-repo/releases.atom" in url:
            if hdrs.get("If-None-Match") == state["etag"]:
                return httpx.Response(304, request=req)
            body = atom_v1 if state["atom_version"] == 1 else atom_v2
            return httpx.Response(200, text=body, headers={"ETag": state["etag"]}, request=req)
        if "blocked.example.com/changelog" in url:
            return httpx.Response(200, text=cf_challenge_html, request=req)
        if "blocked.example.com/rss.xml" in url:
            return httpx.Response(200, text=rss_fallback, headers={"ETag": '"rss-1"'}, request=req)
        return httpx.Response(404, request=req)

    monkeypatch.setattr(httpx.Client, "get", fake_get)

    # 1. Probe custom GitHub repo before adding
    probe = client.post("/api/v1/sources/probe", json={"target": "acme/demo-repo"})
    assert probe.status_code == 200
    pdata = probe.json()
    assert pdata["ok"] is True
    assert pdata["fetch_mode"] == "github_atom"
    assert pdata["sections_count"] == 1

    # 2. Add custom GitHub repo with fetch_now=True -> immediately creates a real live event
    add_res = client.post(
        "/api/v1/sources",
        json={"target": "acme/demo-repo", "poll_interval_minutes": 10, "fetch_now": True},
    )
    assert add_res.status_code == 201
    added = add_res.json()
    sid = added["source"]["id"]
    assert added["source"]["last_fetch_mode"] == "github_atom"
    assert added["collection"]["new_events_created"] >= 1

    # 3. Second live fetch hits 304 Not Modified (zero diff)
    col_304 = client.post("/api/v1/collect/run", json={"mode": "live", "source_ids": [sid]})
    assert col_304.status_code == 200
    assert col_304.json()["http_304_hits"] == 1
    assert col_304.json()["new_events_created"] == 0

    # 4. Upstream publishes v2.1.0 -> ETag changes -> real diff detected & new live event created
    state["atom_version"] = 2
    state["etag"] = '"etag-v2"'
    col_v2 = client.post("/api/v1/collect/run", json={"mode": "live", "source_ids": [sid]})
    assert col_v2.status_code == 200
    assert col_v2.json()["http_200_updates"] == 1
    assert col_v2.json()["new_events_created"] >= 1

    # 5. Cloudflare/JS-challenge page automatically falls back to RSS fallback_url
    fb_add = client.post(
        "/api/v1/sources",
        json={
            "target": "https://blocked.example.com/changelog",
            "fallback_url": "https://blocked.example.com/rss.xml",
            "vendor": "BlockedVendor",
            "fetch_now": True,
        },
    )
    assert fb_add.status_code == 201
    assert fb_add.json()["source"]["last_fetch_mode"] == "fallback_rss"
    assert fb_add.json()["collection"]["new_events_created"] >= 1

    # 6. Purge demo data -> only real live events remain, and origin=live filter works
    purge = client.post("/api/v1/demo/purge")
    assert purge.status_code == 200
    assert purge.json()["removed_events"] >= 1

    live_events = client.get("/api/v1/events?origin=live").json()["events"]
    assert len(live_events) >= 2
    assert all(ev["data_origin"] == "live" for ev in live_events)
    assert client.get("/api/v1/events?origin=demo").json()["events"] == []

    # 7. Scheduler status & patrol history recorded
    sched = client.get("/api/v1/scheduler/status").json()
    assert len(sched["history"]) >= 2


def test_stack_profile_relevance_pinning_and_cost_estimation(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # 1. Verify UI includes stack profile & billing workbench elements
    idx_html = client.get("/").text
    assert "我的关注与费用" in idx_html
    assert "预计费用变化" in idx_html
    assert "filter-only-rel" in idx_html
    assert "filter-pin-rel" in idx_html

    # 2. Fetch default profile & catalog
    prof = client.get("/api/v1/profile").json()
    assert "DeepSeek" in prof["available_vendors"]
    assert "vllm" in prof["available_libraries"]
    assert prof["monthly_input_mtok"] == 200.0
    assert prof["monthly_output_mtok"] == 50.0

    # 3. Default bootstrap has DeepSeek pricing cut ($0.27->$0.14 input, $1.10->$0.28 output)
    # With 200M input / 50M output: old = 54 + 55 = $109.00, new = 28 + 14 = $42.00, delta = -$67.00
    ov = client.get("/api/v1/overview").json()
    assert ov["relevant_events"] >= 3
    assert ov["monthly_delta_usd"] == -67.0
    assert len(ov["pricing_impacts"]) >= 1

    # 4. Update profile: watch ONLY Cursor (P2) + custom per-model usage for deepseek-chat
    upd = client.put(
        "/api/v1/profile",
        json={
            "vendors": ["Cursor"],
            "entities": ["cursor"],
            "custom_keywords": [],
            "monthly_input_mtok": 100,
            "monthly_output_mtok": 20,
            "usage": [{"name": "deepseek-chat", "input_mtok": 400, "output_mtok": 100}],
        },
    )
    assert upd.status_code == 200
    assert upd.json()["vendors"] == ["Cursor"]
    assert upd.json()["usage"] == [{"name": "deepseek-chat", "input_mtok": 400.0, "output_mtok": 100.0}]

    # Invalid profile payload should return 400
    bad = client.put("/api/v1/profile", json={"monthly_input_mtok": "not-a-number"})
    assert bad.status_code == 400

    # 5. Filter only_relevant=true -> only Cursor and deepseek-chat (implicitly watched via usage)
    rel_only = client.get("/api/v1/events?only_relevant=true").json()["events"]
    assert len(rel_only) == 2
    assert all(ev["relevance"]["matched"] for ev in rel_only)

    # 6. Verify pin_relevant=true puts matched P2 (Cursor) ahead of unmatched P0 (OpenAI/vLLM)
    pinned = client.get("/api/v1/events?pin_relevant=true").json()["events"]
    assert pinned[0]["relevance"]["matched"] is True
    assert pinned[1]["relevance"]["matched"] is True
    assert pinned[2]["relevance"]["matched"] is False

    # 7. Verify per-model usage override doubled the DeepSeek monthly savings (-$67 -> -$134)
    deepseek_ev = next(ev for ev in pinned if ev["vendor"] == "DeepSeek")
    cb = deepseek_ev["relevance"]["cost_breakdown"]
    assert cb["monthly_old_cost"] == 218.0
    assert cb["monthly_new_cost"] == 84.0
    assert cb["monthly_delta"] == -134.0
    assert "deepseek-chat" in cb["usage_basis"]

    # 8. Ingest a Chinese CNY/1K pricing change (Aliyun Bailian) and verify CNY extraction
    client.put(
        "/api/v1/profile",
        json={
            "vendors": ["Aliyun Bailian"],
            "entities": ["qwen-plus"],
            "custom_keywords": [],
            "monthly_input_mtok": 10,
            "monthly_output_mtok": 5,
            "usage": [],
        },
    )
    cny_res = client.post(
        "/api/v1/ingest/chunk",
        json={
            "source_id": "aliyun-bailian-changelog",
            "vendor": "Aliyun Bailian",
            "category": "llm_vendor",
            "chunk_type": "pricing_cell",
            "section_path": "Model Pricing > qwen-plus",
            "before_text": "qwen-plus 输入 0.004元/千Tokens，输出 0.012元/千Tokens",
            "after_text": "qwen-plus 降价至 输入 0.002元/千Tokens，输出 0.006元/千Tokens",
        },
    )
    assert cny_res.status_code == 200
    cny_ev = cny_res.json()["event"]
    assert cny_ev is not None
    cny_cb = cny_ev["relevance"]["cost_breakdown"]
    assert cny_cb["currency"] == "CNY"
    assert cny_cb["symbol"] == "¥"
    # old = 0.004*10*1000 + 0.012*5*1000 = 40 + 60 = 100; new = 20 + 30 = 50; delta = -50
    assert cny_cb["monthly_old_cost"] == 100.0
    assert cny_cb["monthly_new_cost"] == 50.0
    assert cny_cb["monthly_delta"] == -50.0

    ov2 = client.get("/api/v1/overview").json()
    assert ov2["monthly_delta_cny"] == -50.0


def test_settings_center_persistence_and_briefing_export(tmp_path: Path) -> None:
    golden_copy = tmp_path / "golden_dataset.jsonl"
    shutil.copyfile(default_dataset_path(), golden_copy)
    db_file = tmp_path / "test_settings.db"

    engine = RadarGatewayEngine(
        db_path=db_file,
        golden_path=golden_copy,
        flywheel_path=tmp_path / "feedback_flywheel.jsonl",
        policy_path=tmp_path / "active_policy.json",
        bootstrap=True,
    )
    client = _SyncASGIClient(create_app(engine=engine))

    # 1. Verify the settings and briefing controls are served in the workbench.
    html = client.get("/").text
    assert "开发者工具" in html
    assert "预览简报" in html
    assert "cfg-llm-api-key" in html
    assert "cfg-feishu-url" in html
    assert "cfg-generic-url" in html
    assert "briefing-modal" in html

    # 2. Save LLM + Feishu + DingTalk settings via API
    put_res = client.put(
        "/api/v1/settings",
        json={
            "llm_base_url": "https://api.deepseek.com/v1",
            "llm_api_key": "demo-test-key-1234567890",
            "llm_light_model": "deepseek-chat",
            "llm_strong_model": "deepseek-reasoner",
            "feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/demo-token",
            "feishu_secret": "feishu-sec-xyz",
            "generic_webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=demo-dt",
            "generic_webhook_secret": "demo-webhook-secret-xyz",
            "briefing_auto_enabled": True,
            "briefing_auto_period": "weekly",
            "briefing_auto_time": "08:45",
        },
    )
    assert put_res.status_code == 200
    saved = put_res.json()
    assert saved["live_llm_enabled"] is True
    assert saved["llm_api_key_set"] is True
    assert "****" in saved["llm_api_key"]
    assert saved["llm_base_url"] == "https://api.deepseek.com/v1"
    assert saved["feishu_webhook_url"].endswith("demo-token")
    assert saved["feishu_secret_set"] is True
    assert saved["generic_webhook_url"].endswith("demo-dt")
    assert saved["generic_webhook_secret_set"] is True
    assert saved["briefing_auto_enabled"] is True
    assert saved["briefing_auto_period"] == "weekly"
    assert saved["briefing_auto_time"] == "08:45"

    # 3. Verify persistence across engine restart on same DB
    engine2 = RadarGatewayEngine(
        db_path=db_file,
        golden_path=golden_copy,
        flywheel_path=tmp_path / "feedback_flywheel.jsonl",
        policy_path=tmp_path / "active_policy.json",
        bootstrap=False,
    )
    client2 = _SyncASGIClient(create_app(engine=engine2))
    reloaded = client2.get("/api/v1/settings").json()
    assert reloaded["live_llm_enabled"] is True
    assert reloaded["feishu_webhook_url"].endswith("demo-token")
    assert reloaded["generic_webhook_url"].endswith("demo-dt")
    assert reloaded["feishu_secret_set"] is True
    assert reloaded["generic_webhook_secret_set"] is True

    # 4. Clear LLM key & webhooks -> returns to heuristic/dry-run mode
    cleared = client2.put(
        "/api/v1/settings",
        json={
            "clear_llm_api_key": True,
            "feishu_webhook_url": "",
            "generic_webhook_url": "",
            "clear_feishu_secret": True,
            "clear_generic_webhook_secret": True,
        },
    ).json()
    assert cleared["live_llm_enabled"] is False
    assert cleared["llm_api_key_set"] is False
    assert cleared["feishu_secret_set"] is False
    assert cleared["generic_webhook_secret_set"] is False

    # 5. Export Daily (compact) & Weekly (full) Markdown briefings
    daily = client2.get("/api/v1/briefing?period=daily&style=compact&severity=ALL").json()
    assert daily["period"] == "daily"
    assert daily["period_label"] == "日报"
    assert daily["style"] == "compact"
    assert daily["total_events"] >= 4
    assert "# AI 生态新动态日报" in daily["markdown"]

    weekly = client2.get("/api/v1/briefing?period=weekly&style=full&only_relevant=true&severity=P0,P1").json()
    assert weekly["period"] == "weekly"
    assert weekly["period_label"] == "周报"
    assert "# AI 生态新动态周报" in weekly["markdown"]
    assert "开发侧影响与行动建议" in weekly["markdown"]

    # 6. Send briefing in dry_run mode (no webhook configured) & verify audit log
    send_res = client2.post(
        "/api/v1/briefing/send",
        json={"period": "daily", "style": "compact", "severity": "ALL", "only_relevant": False},
    )
    assert send_res.status_code == 200
    send_data = send_res.json()
    assert send_data["ok"] is True
    assert send_data["mode"] == "dry_run"
    assert "# AI 生态新动态日报" in send_data["markdown"]

    deliveries = client2.get("/api/v1/deliveries?limit=10").json()["deliveries"]
    assert any(d["channel"] == "briefing_webhook" for d in deliveries)


def test_dispatcher_checks_webhook_error_codes() -> None:
    import httpx
    import pytest

    from radar_agent.gateway.dispatcher import LocalL3Dispatcher

    ok_resp = httpx.Response(200, json={"code": 0, "msg": "ok"}, request=httpx.Request("POST", "https://example.com"))
    LocalL3Dispatcher._check_webhook_response(ok_resp)

    feishu_err = httpx.Response(
        200,
        json={"code": 19021, "msg": "sign match fail"},
        request=httpx.Request("POST", "https://open.feishu.cn/open-apis/bot/v2/hook/test"),
    )
    with pytest.raises(RuntimeError, match="19021"):
        LocalL3Dispatcher._check_webhook_response(feishu_err)

    dingtalk_err = httpx.Response(
        200,
        json={"errcode": 310000, "errmsg": "keywords not in content"},
        request=httpx.Request("POST", "https://oapi.dingtalk.com/robot/send?access_token=test"),
    )
    with pytest.raises(RuntimeError, match="310000"):
        LocalL3Dispatcher._check_webhook_response(dingtalk_err)


def test_persistent_timeline_survives_restart(tmp_path: Path) -> None:
    db_file = tmp_path / "persist_timeline.db"
    golden_copy = tmp_path / "golden_dataset.jsonl"
    shutil.copyfile(default_dataset_path(), golden_copy)

    engine1 = RadarGatewayEngine(
        db_path=db_file,
        golden_path=golden_copy,
        flywheel_path=tmp_path / "fw.jsonl",
        policy_path=tmp_path / "pol.json",
        bootstrap=False,
    )
    client1 = _SyncASGIClient(create_app(engine=engine1))
    ingest = client1.post(
        "/api/v1/ingest/chunk",
        json={
            "chunk_id": "live-persist-01",
            "source_id": "deepseek-pricing",
            "source_name": "DeepSeek API Pricing & Models",
            "vendor": "DeepSeek",
            "category": "llm_vendor",
            "source_url": "https://api-docs.deepseek.com/quick_start/pricing",
            "chunk_type": "pricing_cell",
            "section_path": "Model Pricing > deepseek-reasoner",
            "change_op": "MODIFIED",
            "before_text": "| deepseek-reasoner | $0.55 / 1M | $2.19 / 1M |",
            "after_text": "| deepseek-reasoner | $0.28 / 1M (-49% price cut) | $1.10 / 1M (-49.8%) |",
        },
    )
    assert ingest.status_code == 200
    assert ingest.json()["event"]["ops_impact"]["summary"]
    engine1.store.close()

    # Restart a brand new engine against the same SQLite DB
    engine2 = RadarGatewayEngine(
        db_path=db_file,
        golden_path=golden_copy,
        flywheel_path=tmp_path / "fw.jsonl",
        policy_path=tmp_path / "pol.json",
        bootstrap=False,
    )
    client2 = _SyncASGIClient(create_app(engine=engine2))
    timelines = client2.get("/api/v1/timelines").json()["timelines"]
    assert "deepseek:deepseek-reasoner" in timelines
    assert any("deepseek-reasoner" in pt["label"].lower() for pt in timelines["deepseek:deepseek-reasoner"])
    engine2.store.close()


def test_tri_perspective_workflow_activities_and_role_channels(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # 1. Modular frontend shell links external CSS & JS
    idx = client.get("/")
    assert idx.status_code == 200
    assert "/static/css/app.css" in idx.text
    assert "/static/js/main.js" in idx.text
    assert "/static/js/channels.js" in idx.text

    # 2. Tri-perspective (R&D / PM / Ops) + role query param
    events = client.get("/api/v1/events?role=ops").json()["events"]
    assert len(events) >= 4
    ev = events[0]
    assert ev["rd_impact"]["summary"]
    assert ev["pm_impact"]["summary"]
    assert ev["ops_impact"]["summary"]
    assert ev["role_view"]["role"] == "ops"

    # 3. Workflow claim + deadline + status + auto activity audit
    wf = client.patch(
        f"/api/v1/events/{ev['id']}/workflow",
        json={
            "status": "IN_PROGRESS",
            "assignee": "张伟",
            "assignee_role": "rd",
            "action_deadline": "2026-08-15",
            "resolution_note": "本周内完成模型路由切换压测",
        },
    )
    assert wf.status_code == 200
    wf_data = wf.json()
    assert wf_data["status"] == "IN_PROGRESS"
    assert wf_data["assignee"] == "张伟"
    assert wf_data["action_deadline"] == "2026-08-15"
    assert len(wf_data["activities"]) >= 1

    # 4. Comment activity endpoint
    comment_res = client.post(
        f"/api/v1/events/{ev['id']}/activities",
        json={"action_type": "comment", "content": "@运营 请准备面向客户的迁移公告"},
    )
    assert comment_res.status_code == 201
    acts = client.get(f"/api/v1/events/{ev['id']}/activities").json()["activities"]
    assert any("迁移公告" in a["content"] for a in acts)

    # 5. Three-role channels (rd / pm / ops)
    channels = client.get("/api/v1/channels").json()["channels"]
    assert [c["role"] for c in channels] == ["rd", "pm", "ops"]
    upd_ch = client.put(
        "/api/v1/channels/ops",
        json={
            "min_severity": "P0",
            "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/ops-demo",
            "digest_time": "10:15",
            "enabled": True,
        },
    )
    assert upd_ch.status_code == 200
    assert upd_ch.json()["channel"]["min_severity"] == "P0"
    assert upd_ch.json()["channel"]["digest_time"] == "10:15"


def test_four_tier_sources_parsers_and_explicit_degradation_health() -> None:
    from radar_agent.gateway.collector import (
        _github_regression_issues_to_markdown,
        compute_source_health,
        parse_litellm_pricing_json,
        parse_openrouter_models_json,
    )

    # Tier-1 LiteLLM pricing JSON parser
    litellm_raw = json.dumps(
        {
            "gpt-4o": {
                "litellm_provider": "openai",
                "input_cost_per_token": 0.0000025,
                "output_cost_per_token": 0.00001,
                "cache_read_input_token_cost": 0.00000125,
                "max_input_tokens": 128000,
            },
            "deepseek-chat": {
                "litellm_provider": "deepseek",
                "input_cost_per_token": 0.00000014,
                "output_cost_per_token": 0.00000028,
                "max_input_tokens": 128000,
            },
        }
    )
    md_ll, recs_ll = parse_litellm_pricing_json(litellm_raw)
    assert "gpt-4o" in md_ll and len(recs_ll) == 2
    assert recs_ll[0]["input_per_mtok"] == 2.5

    # Tier-1 OpenRouter catalog JSON parser
    or_raw = json.dumps(
        {
            "data": [
                {
                    "id": "anthropic/claude-3.5-sonnet",
                    "name": "Claude 3.5 Sonnet",
                    "context_length": 200000,
                    "pricing": {"prompt": "0.000003", "completion": "0.000015"},
                }
            ]
        }
    )
    md_or, recs_or = parse_openrouter_models_json(or_raw)
    assert "claude-3.5-sonnet" in md_or and len(recs_or) == 1
    assert recs_or[0]["output_per_mtok"] == 15.0

    # Tier-4 GitHub regression issues parser (skips PRs)
    iss_raw = json.dumps(
        [
            {"number": 101, "title": "PR ignored", "pull_request": {}, "comments": 99},
            {
                "number": 202,
                "title": "v0.14.0 KV Cache OOM regression",
                "comments": 24,
                "labels": [{"name": "bug"}, {"name": "regression"}],
                "html_url": "https://github.com/vllm-project/vllm/issues/202",
                "body": "Memory spikes 2x on FP8 workloads after upgrading to v0.14.0.",
            },
        ]
    )
    md_iss = _github_regression_issues_to_markdown(iss_raw)
    assert "Issue #202" in md_iss and "PR ignored" not in md_iss

    # Explicit degradation health contract
    h_state, h_note = compute_source_health("pricing_table", "fallback_rss", 200, 0)
    assert h_state == "DEGRADED_FALLBACK"
    assert "降级" in h_note
    assert compute_source_health("litellm_pricing_json", "structured_api", 200, 0)[0] == "HEALTHY"
    assert compute_source_health("html_changelog", "http", 500, 2, "500 error")[0] == "BROKEN"


def test_five_data_utilization_engines_end_to_end(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # Verify all 4 source tiers are loaded
    sources = client.get("/api/v1/sources").json()["sources"]
    assert len(sources) >= 50
    tiers = {s["tier"] for s in sources}
    assert tiers == {1, 2, 3, 4}
    assert all("health_state" in s and "health_note" in s for s in sources)

    # Mode 1: Horizontal model comparison & alternative selection
    cat = client.get("/api/v1/catalog").json()
    assert cat["count"] >= 10
    cmp_res = client.get("/api/v1/catalog/compare?model=gpt-4o&in_mtok=200&out_mtok=50&cache_hit_ratio=0.3").json()
    assert cmp_res["target"]["model_id"] == "gpt-4o"
    assert cmp_res["target"]["est_monthly_cost_usd"] > 0
    assert len(cmp_res["alternatives"]) >= 5
    ds_alt = next(a for a in cmp_res["alternatives"] if a["model_id"] == "deepseek-chat")
    assert ds_alt["monthly_savings_usd"] > 0

    # Mode 2: Deprecation & deadline countdown calendar
    dep = client.get("/api/v1/deprecations").json()
    assert dep["summary"]["total"] >= 1
    assert any("gpt-4-turbo" in str(i["entity"]).lower() for i in dep["items"])

    # Mode 3: Persisted timeline trends & Markdown review export
    trends = client.get("/api/v1/trends?vendor=deepseek").json()
    assert trends["total_series"] >= 1
    assert "# AI 生态演进与价格趋势复盘" in trends["markdown_report"]

    # Mode 4: Role-based smart routing dispatch
    events = client.get("/api/v1/events").json()["events"]
    p0_ev = next(e for e in events if e["severity"] == "P0")
    role_disp = client.post(f"/api/v1/events/{p0_ev['id']}/dispatch-roles").json()
    assert role_disp["matched_count"] >= 1
    assert all(d["role"] in ("rd", "pm", "ops") for d in role_disp["deliveries"])

    # Mode 5: Grounded Ecosystem Knowledge Base Q&A (RAG)
    rag = client.post(
        "/api/v1/rag/ask",
        json={"question": "gpt-4-turbo 什么时候下线？DeepSeek 价格是多少？", "top_k": 5},
    ).json()
    assert rag["answer"]
    assert len(rag["citations"]) >= 2
    assert any(c["kind"] in ("event", "catalog", "timeline") for c in rag["citations"])


def test_finops_three_modes_sliders_csv_import_and_confidence_range(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # 1. Mode A: Monthly spend reverse-engineering (¥20,000/mo, agent_code 10:1, custom FX 7.0)
    upd_spend = client.put(
        "/api/v1/profile",
        json={
            "input_mode": "spend",
            "monthly_spend": 20000,
            "spend_currency": "CNY",
            "workload_preset": "agent_code",
            "usd_cny_rate": 7.0,
        },
    )
    assert upd_spend.status_code == 200
    ov_spend = client.get("/api/v1/overview").json()
    ds_imp = next(i for i in ov_spend["pricing_impacts"] if "deepseek" in i["cost_breakdown"]["model"].lower())
    cb_spend = ds_imp["cost_breakdown"]
    assert "反推" in cb_spend["usage_basis"]
    assert cb_spend["monthly_input_mtok"] > 0
    assert cb_spend["monthly_delta_low"] < cb_spend["monthly_delta_high"]
    assert len(cb_spend["assumptions"]) >= 4

    # 2. Mode B: Token mode with FinOps sliders (cache 50%, long-context 20%, batch 40%)
    upd_finops = client.put(
        "/api/v1/profile",
        json={
            "input_mode": "tokens",
            "monthly_input_mtok": 200,
            "monthly_output_mtok": 50,
            "cache_hit_ratio": 0.5,
            "long_context_ratio": 0.2,
            "batch_ratio": 0.4,
            "usd_cny_rate": 7.1,
        },
    )
    assert upd_finops.status_code == 200
    ov_finops = client.get("/api/v1/overview").json()
    cb_fin = next(i["cost_breakdown"] for i in ov_finops["pricing_impacts"] if "deepseek" in i["cost_breakdown"]["model"].lower())
    assert cb_fin["cache_hit_ratio"] == 0.5
    assert cb_fin["long_context_ratio"] == 0.2
    assert cb_fin["batch_ratio"] == 0.4
    assert cb_fin["usd_cny_rate"] == 7.1
    assert cb_fin["monthly_old_cost"] != 109.0  # Adjusted by FinOps levers

    # 3. Mode C: CSV Usage Import with automatic cache-hit detection
    csv_sample = (
        "model,input_tokens,output_tokens,cached_tokens\n"
        "deepseek-chat,100000000,25000000,40000000\n"
        "deepseek-chat,50000000,15000000,20000000\n"
        "gpt-4o,40000000,10000000,16000000\n"
    )
    imp_res = client.post(
        "/api/v1/profile/import-usage-csv",
        json={"csv_text": csv_sample, "merge": False},
    )
    assert imp_res.status_code == 200
    imp_data = imp_res.json()
    assert imp_data["rows_parsed"] == 3
    assert imp_data["imported_models"] == 2
    assert imp_data["detected_cache_hit_ratio"] == 0.4
    usage_map = {r["name"]: r for r in imp_data["profile"]["usage"]}
    assert usage_map["deepseek-chat"]["input_mtok"] == 150.0
    assert usage_map["deepseek-chat"]["output_mtok"] == 40.0


def test_l4_decoupled_eval_hard_cases_and_hallucination_detection(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # 1. Run L4 eval -> verifies eval_mode + dataset_breakdown (synthetic_golden & real_world_hard_cases) + grounding
    rep = client.post("/api/v1/eval/run", json={"include_flywheel": True, "run_tag": "l4-split-check"}).json()
    assert rep["eval_mode"] == "heuristic_fallback"
    assert rep["is_live_llm"] is False
    assert "synthetic_golden" in rep["dataset_breakdown"]
    assert "real_world_hard_cases" in rep["dataset_breakdown"]
    assert rep["dataset_breakdown"]["real_world_hard_cases"]["total"] >= 10
    assert 0.0 <= rep["grounding_pass_rate"] <= 1.0

    # 2. Grounding API: clean grounded claim passes
    ok_g = client.post(
        "/api/v1/eval/grounding-check",
        json={
            "generated_text": "DeepSeek deepseek-chat 输入降价至 $0.14，输出 $0.28，将于 2026-09-01 生效。",
            "evidence_text": "| deepseek-chat | $0.14 / 1M | $0.28 / 1M | effective 2026-09-01",
        },
    ).json()
    assert ok_g["grounded"] is True
    assert ok_g["status"] == "GROUNDED"

    # 3. Grounding API: fabricated price + fake shutdown date + fake version -> HALLUCINATION_FAIL
    bad_g = client.post(
        "/api/v1/eval/grounding-check",
        json={
            "generated_text": "OpenAI 将于 2026-12-31 下线 v9.9.9 并将价格调整为 $0.99。",
            "evidence_text": "gpt-4-turbo will be shut down on 2026-09-01. Pricing remains $10.00.",
        },
    ).json()
    assert bad_g["grounded"] is False
    assert bad_g["status"] == "HALLUCINATION_FAIL"
    ungrounded_types = {c["type"] for c in bad_g["ungrounded_claims"]}
    assert {"price", "date", "version"}.issubset(ungrounded_types)


def test_onboarding_wizard_migration_ticket_and_deadline_watchdog(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # 1. Point 5: Onboarding status starts in demo_mode with 3 presets
    ob = client.get("/api/v1/onboarding/status").json()
    assert ob["demo_mode"] is True
    assert ob["demo_events_count"] >= 4
    assert len(ob["presets"]) == 3

    # 2. Point 6a: One-click Migration Ticket Markdown + Repo Grep Command
    events = client.get("/api/v1/events").json()["events"]
    dep_ev = next(e for e in events if e["change_type"] == "deprecation")
    ticket = client.post(f"/api/v1/events/{dep_ev['id']}/ticket").json()
    assert "[AI Radar]" in ticket["issue_title"]
    assert "- [ ]" in ticket["issue_markdown"]
    assert "rg -n -i" in ticket["grep_commands"]["ripgrep"]
    acts = client.get(f"/api/v1/events/{dep_ev['id']}/activities").json()["activities"]
    assert any(a["action_type"] == "export_ticket" for a in acts)

    # 3. Point 6b: Deadline Watchdog triggers T-7 escalation & deduplicates second run
    # dep_ev has deadline 2026-09-01 -> with today=2026-08-26 (6 days left) -> T-7 milestone fires!
    wd1 = client.post("/api/v1/watchdog/run", json={"dry_run": False, "today": "2026-08-26"}).json()
    assert wd1["dispatched_count"] >= 1
    assert any(a["milestone"] == "T-7" for a in wd1["dispatched"])

    # Second run on same day must deduplicate (0 new dispatches)
    wd2 = client.post("/api/v1/watchdog/run", json={"dry_run": False, "today": "2026-08-26"}).json()
    assert wd2["dispatched_count"] == 0

    # 4. Point 5b: Complete onboarding -> applies preset & exits demo mode cleanly
    done = client.post(
        "/api/v1/onboarding/complete",
        json={"preset_id": "cn_app", "purge_demo": True, "run_live": False},
    ).json()
    assert done["ok"] is True
    assert done["onboarding"]["demo_mode"] is False
    assert done["onboarding"]["demo_events_count"] == 0
    assert "Aliyun Bailian" in done["profile"]["vendors"]


def test_builtin_source_packs_catalog_and_batch_install(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    # 1. Built-in curated catalog reaches 160+ sources across 8 domain packs
    packs_data = client.get("/api/v1/sources/packs").json()
    assert packs_data["core_count"] >= 50
    assert packs_data["packs_source_count"] >= 110
    assert packs_data["total_builtin_catalog"] >= 160
    assert len(packs_data["packs"]) == 8

    # 2. Single-source install from a pack
    single = client.post(
        "/api/v1/sources/packs/vector_rag/install",
        json={"source_ids": ["milvus-releases"]},
    ).json()
    assert single["added_count"] == 1
    assert single["added_ids"] == ["milvus-releases"]

    # 3. Full-pack install skips already-installed milvus and adds the rest
    full = client.post("/api/v1/sources/packs/vector_rag/install", json={}).json()
    assert full["skipped_count"] == 1
    assert full["added_count"] >= 10

    # 4. Second full-pack install is idempotent (0 added)
    again = client.post("/api/v1/sources/packs/vector_rag/install", json={}).json()
    assert again["added_count"] == 0
    assert again["skipped_count"] >= 11

    # Verify metrics & pack installed_count updated
    updated_packs = client.get("/api/v1/sources/packs").json()
    vr = next(p for p in updated_packs["packs"] if p["id"] == "vector_rag")
    assert vr["installed_count"] == vr["total_count"]


def test_public_demo_mode_guard(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("LLM_API_KEY", "test-key-never-used")
    monkeypatch.setenv("FEISHU_WEBHOOK_URL", "https://example.invalid/test-hook")
    monkeypatch.setenv("GENERIC_WEBHOOK_URL", "https://example.invalid/second-hook")
    monkeypatch.setenv("SMTP_HOST", "example.invalid")
    monkeypatch.setenv("GITHUB_TOKEN", "fake-collector-token")
    monkeypatch.setenv("RADAR_SCHEDULER_ENABLED", "true")
    client = _make_test_client(tmp_path, demo_mode=True)

    health = client.get("/api/v1/health").json()
    assert health["demo_mode"] is True
    assert health["live_llm"] is False
    engine = client.app.state.engine
    assert not engine.dispatcher.feishu_webhook_url
    assert not engine.dispatcher.generic_webhook_url
    assert not engine.dispatcher.smtp_host
    assert not engine.collector.github_token
    assert not engine.get_scheduler_status()["running"]
    assert not engine.get_scheduler_status()["enabled"]
    assert client.get("/api/v1/overview").json()["demo_mode"] is True
    homepage = client.get("/")
    assert homepage.status_code == 200
    assert "进入 Demo" in homepage.text
    assert 'href="workbench?sample=boot-sig-01-deepseek-table"' in homepage.text
    assert 'data-demo="true"' in client.get("/workbench").text
    assert TestClient(client.app).get("/static/css/portfolio.css").status_code == 200
    assert client.get("/config").status_code == 200
    assert client.get("/gradio_api/config").status_code == 200
    assert client.get("/info").status_code == 200
    assert client.get("/gradio_api/info").status_code == 200
    assert client.get("/startup-events").status_code == 200
    assert client.get("/app_id").status_code == 200
    assert client.post("/invoke", json={}).status_code == 200
    assert client.get("/healthz").status_code == 200

    events_before = client.get("/api/v1/events").json()["events"]
    event_id = events_before[0]["id"]
    activities = f"/api/v1/events/{event_id}/activities"
    activities_before = client.get(activities).json()

    # Shared state and administration remain unavailable in public demo mode.
    for method, url, payload in (
        ("POST", "/api/v1/demo/purge", None),
        ("POST", "/api/v1/onboarding/complete", {}),
        ("POST", "/api/v1/onboarding/complete", {"preset_id": "cn_app", "purge_demo": False}),
        ("GET", "/api/v1/settings", None),
        ("PUT", "/api/v1/settings", {"llm_api_key": "sk-test"}),
        ("POST", "/api/v1/settings/test-llm", None),
        ("POST", "/api/v1/settings/test-webhook", None),
        ("POST", "/api/v1/sources/probe", {"target": "https://example.com"}),
        ("DELETE", "/api/v1/sources/deepseek-pricing", None),
        ("POST", "/api/v1/collect/run", {"mode": "live"}),
        ("POST", "/api/v1/collect/run", {"mode": "simulate"}),
        ("POST", "/api/v1/briefing/send", {}),
        ("PUT", "/api/v1/profile", {"vendors": ["Example"]}),
        ("POST", "/api/v1/profile/import-usage-csv", {}),
        ("PATCH", f"/api/v1/events/{event_id}/status", {"status": "RESOLVED"}),
        ("PATCH", f"/api/v1/events/{event_id}/workflow", {"assignee": "Example"}),
        ("POST", activities, {"content": "example"}),
        ("POST", f"/api/v1/events/{event_id}/feedback", {"vote": "up"}),
        ("POST", f"/api/v1/events/{event_id}/ticket", {}),
        ("POST", f"/api/v1/events/{event_id}/dispatch", {}),
        ("POST", "/api/v1/watchdog/run", {}),
        ("POST", "/api/v1/ingest/chunk", {}),
        ("POST", "/api/v1/eval/run", {}),
        ("POST", "/api/v1/flywheel/sync", {}),
        ("POST", "/api/v1/flywheel/optimize", {}),
    ):
        resp = client.request(method, url, json=payload)
        assert resp.status_code == 403, f"{method} {url} should be 403, got {resp.status_code}"
        assert "在线演示环境" in resp.json()["error"]

    rag = client.post("/api/v1/rag/ask", json={"question": "DeepSeek 价格有什么变化？"})
    assert rag.status_code == 200
    assert rag.json()["citations"]
    assert client.get("/api/v1/catalog/compare?model=gpt-4o&in_mtok=300").status_code == 200
    assert client.get(f"/api/v1/events/{event_id}/ticket").json()["issue_markdown"]
    report = client.get("/api/v1/eval/latest").json()
    assert report["is_live_llm"] is False
    assert report["dataset_breakdown"]["real_world_hard_cases"]["total"] > 0
    assert not (tmp_path / "latest_report.json").exists()

    assert client.get("/api/v1/events").json()["events"] == events_before
    assert client.get(activities).json() == activities_before
