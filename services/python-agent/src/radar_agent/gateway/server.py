"""Zero-dependency Starlette ASGI gateway serving REST API (Go-API parity + L2/L4 live endpoints) and Web Workbench."""
from __future__ import annotations

import argparse
import os
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from radar_agent.gateway.collector import POPULAR_SOURCE_PRESETS
from radar_agent.gateway.service import RadarGatewayEngine
from radar_agent.models.schemas import (
    ChunkIngestRequest,
    EventActivityRequest,
    FeedbackRequest,
    WorkflowUpdateRequest,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_INDEX = STATIC_DIR / "index.html"
PORTFOLIO_INDEX = STATIC_DIR / "portfolio.html"


def _actor_from_request(request: Request) -> tuple[str, str]:
    actor_name = (request.headers.get("x-actor-name") or "workbench-user").strip()[:64]
    actor_role = (request.headers.get("x-actor-role") or "pm").strip().lower()
    if actor_role not in ("rd", "pm", "ops"):
        actor_role = "pm"
    return actor_name, actor_role


DEMO_BLOCKED_MSG = (
    "在线演示环境使用只读示例。你可以体验三方视角、差异溯源、费用试算和溯源问答。"
)


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _demo_mode_enabled(explicit: bool | None = None) -> bool:
    if explicit is not None:
        return bool(explicit)
    return _is_truthy(os.getenv("RADAR_DEMO_MODE"))


def _json_error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _default_db_path(demo_mode: bool) -> str:
    return os.getenv("RADAR_LOCAL_DB") or ("data/radar_demo.db" if demo_mode else "data/radar_local.db")


def create_app(
    engine: RadarGatewayEngine | None = None,
    db_path: Path | str | None = None,
    bootstrap: bool = True,
    demo_mode: bool | None = None,
) -> Starlette:
    is_demo = _demo_mode_enabled(demo_mode) or (engine is not None and engine.demo_mode)
    if is_demo and engine is not None and not engine.demo_mode:
        raise ValueError("A public demo requires an engine started in demo mode")
    gw = engine or RadarGatewayEngine(
        db_path=db_path or _default_db_path(is_demo),
        bootstrap=bootstrap,
        demo_mode=is_demo,
    )
    demo_eval = gw.run_eval(run_tag="l4-public-demo") if is_demo else None

    async def block_demo(_request: Request) -> JSONResponse:
        return _json_error(403, DEMO_BLOCKED_MSG)

    def api_route(
        path: str,
        handler: Callable[[Request], Awaitable[Response]],
        *,
        methods: list[str],
        public_demo: bool = False,
    ) -> Route:
        endpoint = block_demo if is_demo and not public_demo else handler
        return Route(path, endpoint, methods=methods, name=handler.__name__)

    async def portfolio(_request: Request) -> Response:
        return HTMLResponse(PORTFOLIO_INDEX.read_text(encoding="utf-8"))

    async def workbench(_request: Request) -> Response:
        if STATIC_INDEX.exists():
            html = STATIC_INDEX.read_text(encoding="utf-8")
            if is_demo:
                html = html.replace("<body>", '<body data-demo="true">', 1)
            return HTMLResponse(html)
        return JSONResponse({"status": "ok", "message": "Web Workbench index.html not found"})

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "service": "radar-local-gateway",
                "demo_mode": is_demo,
                "live_llm": gw.llm.live_llm_enabled,
                "policy": gw.policy.model_dump(),
                "pipeline_stats": gw.pipeline.stats(),
                "time": datetime.now(timezone.utc).isoformat(),
            }
        )

    async def studio_config_probe(_request: Request) -> JSONResponse:
        """Readiness/health probe compatibility for ModelScope Gradio Studio (GET /config)."""
        return JSONResponse(
            {
                "status": "ok",
                "version": "4.44.0",
                "mode": "blocks",
                "app_id": 1,
                "dev_mode": False,
                "analytics_enabled": False,
                "title": "AI Ecosystem Radar",
                "enable_queue": True,
                "show_error": False,
                "show_api": False,
                "components": [],
                "dependencies": [],
                "layout": {"id": 0, "children": []},
                "stylesheets": [],
                "theme": "default",
                "protocol": "sse_v3",
                "demo_mode": is_demo,
            }
        )

    async def studio_info_probe(_request: Request) -> JSONResponse:
        """Gradio API discovery/readiness probe compatibility (GET /info)."""
        return JSONResponse(
            {
                "named_endpoints": {},
                "unnamed_endpoints": {},
            }
        )

    async def studio_startup_events(_request: Request) -> JSONResponse:
        return JSONResponse(True)

    async def studio_app_id(_request: Request) -> JSONResponse:
        return JSONResponse({"app_id": 1})

    async def studio_invoke_probe(_request: Request) -> JSONResponse:
        """Alibaba Cloud FC custom-runtime invoke probe compatibility (POST /invoke)."""
        return JSONResponse({"status": "ok", "service": "radar-local-gateway"})

    async def metrics(_request: Request) -> JSONResponse:
        return JSONResponse(gw.store.get_metrics())

    async def sources(_request: Request) -> JSONResponse:
        return JSONResponse({"sources": gw.store.list_sources()})

    async def list_events(request: Request) -> JSONResponse:
        qp = request.query_params
        only_relevant = qp.get("only_relevant", "").lower() in ("1", "true", "yes")
        pin_relevant = qp.get("pin_relevant", "true").lower() not in ("0", "false", "no")
        events = gw.list_annotated_events(
            severity=qp.get("severity", ""),
            category=qp.get("category", ""),
            status=qp.get("status", ""),
            query=qp.get("q", ""),
            only_relevant=only_relevant,
            pin_relevant=pin_relevant,
            origin=qp.get("origin", ""),
            role=qp.get("role", ""),
            assignee=qp.get("assignee", ""),
        )
        return JSONResponse({"events": events})

    async def get_event(request: Request) -> JSONResponse:
        ev = gw.get_annotated_event(request.path_params["id"])
        if ev is None:
            return _json_error(404, "event not found")
        return JSONResponse(ev)

    async def update_event_status(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        try:
            payload = await request.json()
        except Exception:
            return _json_error(400, "invalid json")
        status = payload.get("status", "")
        if status not in ("OPEN", "IN_PROGRESS", "ACKNOWLEDGED", "RESOLVED", "DISMISSED"):
            return _json_error(400, "invalid status")
        actor_name, actor_role = _actor_from_request(request)
        updated = gw.update_event_workflow(
            event_id,
            WorkflowUpdateRequest(status=status),
            actor_name=actor_name,
            actor_role=actor_role,
        )
        if updated is None:
            return _json_error(404, "event not found")
        return JSONResponse({"status": status, "event_id": event_id})

    async def update_event_workflow(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        try:
            payload = await request.json()
            req = WorkflowUpdateRequest.model_validate(payload)
        except Exception as exc:
            return _json_error(400, f"invalid workflow payload: {exc}")
        actor_name, actor_role = _actor_from_request(request)
        updated = gw.update_event_workflow(event_id, req, actor_name=actor_name, actor_role=actor_role)
        if updated is None:
            return _json_error(404, "event not found")
        return JSONResponse(updated)

    async def list_event_activities(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        items = gw.list_event_activities(event_id)
        if items is None:
            return _json_error(404, "event not found")
        return JSONResponse({"activities": items})

    async def post_event_activity(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        try:
            payload = await request.json()
            req = EventActivityRequest.model_validate(payload)
        except Exception as exc:
            return _json_error(400, f"invalid activity payload: {exc}")
        actor_name, actor_role = _actor_from_request(request)
        created = gw.add_event_activity(event_id, req, actor_name=actor_name, actor_role=actor_role)
        if created is None:
            return _json_error(404, "event not found")
        return JSONResponse(created, status_code=201)

    async def list_channels(_request: Request) -> JSONResponse:
        return JSONResponse({"channels": gw.list_role_channels()})

    async def put_channel(request: Request) -> JSONResponse:
        role = request.path_params["role"].lower()
        try:
            payload = await request.json()
        except Exception:
            return _json_error(400, "invalid json")
        updated = gw.update_role_channel(role, payload)
        if updated is None:
            return _json_error(404, "role channel not found")
        return JSONResponse({"channel": updated})

    async def list_catalog(request: Request) -> JSONResponse:
        qp = request.query_params
        items = gw.list_model_catalog(
            tier_class=qp.get("tier_class", ""),
            vendor=qp.get("vendor", ""),
        )
        return JSONResponse({"models": items, "count": len(items)})

    async def compare_catalog(request: Request) -> JSONResponse:
        qp = request.query_params
        model_id = qp.get("model", "")
        in_mtok = float(qp["in_mtok"]) if qp.get("in_mtok") else None
        out_mtok = float(qp["out_mtok"]) if qp.get("out_mtok") else None
        cache_ratio = float(qp.get("cache_hit_ratio", "0") or 0.0)
        same_tier = qp.get("same_tier", "").lower() in ("1", "true", "yes")
        return JSONResponse(
            gw.compare_model(
                model_id,
                in_mtok=in_mtok,
                out_mtok=out_mtok,
                cache_hit_ratio=cache_ratio,
                same_tier_only=same_tier,
            )
        )

    async def get_deprecations(_request: Request) -> JSONResponse:
        return JSONResponse(gw.get_deprecation_calendar())

    async def get_trends(request: Request) -> JSONResponse:
        qp = request.query_params
        vendor = qp.get("vendor", "")
        limit = min(int(qp.get("limit", "30")), 100)
        return JSONResponse(gw.get_timeline_trends(vendor=vendor, limit=limit))

    async def dispatch_event_roles(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        actor_name, actor_role = _actor_from_request(request)
        res = gw.dispatch_event_to_role_channels(event_id, actor_name=actor_name, actor_role=actor_role)
        if res is None:
            return _json_error(404, "event not found")
        return JSONResponse(res)

    async def post_rag_ask(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            question = str(payload.get("question") or "").strip()
            top_k = max(1, min(int(payload.get("top_k", 6)), 12))
            max_steps = max(2, min(int(payload.get("max_steps", 5)), 8))
        except (AttributeError, TypeError, ValueError):
            return _json_error(400, "问答参数无效。")
        if is_demo and len(question) > 500:
            return _json_error(400, "请输入不超过 500 字的问题。")
        return JSONResponse(gw.ask_ecosystem_rag(question, top_k=top_k, max_steps=max_steps))

    async def post_feedback(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        try:
            payload = await request.json()
            req = FeedbackRequest.model_validate(payload)
        except Exception as exc:
            return _json_error(400, f"invalid feedback payload: {exc}")
        res = gw.record_feedback(event_id, req)
        if res is None:
            return _json_error(404, "event not found")
        return JSONResponse(res, status_code=201)

    async def dispatch_event(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        rec = gw.dispatch_event(event_id)
        if rec is None:
            return _json_error(404, "event not found")
        return JSONResponse(
            {
                "status": rec["status"],
                "delivery": {
                    **rec,
                    "sent_at": rec["sent_at"].isoformat() if hasattr(rec["sent_at"], "isoformat") else str(rec["sent_at"]),
                },
            }
        )

    async def send_digest(_request: Request) -> JSONResponse:
        return JSONResponse(gw.send_p1_digest())

    async def export_feedback(request: Request) -> JSONResponse:
        only_new = request.query_params.get("unexported", "").lower() in ("1", "true", "yes")
        items = gw.store.export_feedback(only_unexported=only_new)
        return JSONResponse({"feedback_samples": items, "count": len(items)})

    async def latest_eval(_request: Request) -> JSONResponse:
        rep = demo_eval if is_demo else gw.get_latest_eval()
        if rep is None:
            return _json_error(404, "no eval report available")
        return JSONResponse(rep)

    async def ingest_chunk(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            req = ChunkIngestRequest.model_validate(payload)
        except Exception as exc:
            return _json_error(400, f"invalid chunk payload: {exc}")
        res = gw.ingest_request(req)
        # Ensure datetimes serialize cleanly
        return JSONResponse(json_safe(res))

    async def sandbox_dry_run(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            req = ChunkIngestRequest.model_validate(payload)
        except Exception as exc:
            return _json_error(400, f"invalid chunk payload: {exc}")
        return JSONResponse(json_safe(gw.dry_run_ingest_request(req)))

    async def eval_grid_preview(_request: Request) -> JSONResponse:
        return JSONResponse(json_safe(gw.preview_eval_grid()))

    async def collect_run(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        mode = payload.get("mode", "simulate")
        if mode not in ("simulate", "live"):
            return _json_error(400, "mode must be 'simulate' or 'live'")
        source_ids = payload.get("source_ids")
        res = gw.run_collection(mode=mode, source_ids=source_ids)
        return JSONResponse(res)

    async def list_chunks(request: Request) -> JSONResponse:
        decision = request.query_params.get("decision", "ALL")
        limit = min(int(request.query_params.get("limit", "100")), 500)
        return JSONResponse({"chunks": gw.store.list_diff_chunks(decision=decision, limit=limit)})

    async def list_deliveries(request: Request) -> JSONResponse:
        limit = min(int(request.query_params.get("limit", "100")), 500)
        return JSONResponse({"deliveries": gw.store.list_deliveries(limit=limit)})

    async def get_policy(_request: Request) -> JSONResponse:
        return JSONResponse(gw.policy.model_dump())

    async def get_timelines(_request: Request) -> JSONResponse:
        return JSONResponse({"timelines": gw.memory.get_timelines_dict()})

    async def run_eval(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        include_fw = bool(payload.get("include_flywheel", True))
        tag = str(payload.get("run_tag", "l4-workbench-run"))
        return JSONResponse(gw.run_eval(include_flywheel=include_fw, run_tag=tag))

    async def post_grounding_check(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return _json_error(400, "invalid json")
        res = gw.check_grounding(payload)
        if "error" in res:
            return _json_error(404, res["error"])
        return JSONResponse(res)

    async def post_audit_repo(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        repo_path = str(payload.get("repo_path") or "").strip()
        if not repo_path:
            return _json_error(400, "repo_path is required")
        try:
            res = gw.audit_repo(
                repo_path,
                in_mtok=float(payload.get("in_mtok", 200.0)),
                out_mtok=float(payload.get("out_mtok", 50.0)),
                cache_hit_ratio=float(payload.get("cache_hit_ratio", 0.3)),
                include_tests=bool(payload.get("include_tests", True)),
            )
        except (FileNotFoundError, ValueError) as exc:
            return _json_error(400, str(exc))
        return JSONResponse(res)

    async def get_onboarding_status(_request: Request) -> JSONResponse:
        return JSONResponse(gw.get_onboarding_status())

    async def post_onboarding_complete(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        return JSONResponse(gw.complete_onboarding(payload))

    async def get_event_ticket(request: Request) -> JSONResponse:
        event_id = request.path_params["id"]
        actor_name, actor_role = _actor_from_request(request)
        record = request.method.upper() == "POST"
        ticket = gw.get_migration_ticket(
            event_id,
            record_activity=record,
            actor_name=actor_name,
            actor_role=actor_role,
        )
        if ticket is None:
            return _json_error(404, "event not found")
        return JSONResponse(ticket)

    async def post_watchdog_run(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        dry_run = bool(payload.get("dry_run", False))
        today_iso = payload.get("today")
        return JSONResponse(gw.run_deadline_watchdog(dry_run=dry_run, today_iso=today_iso))

    async def sync_flywheel(_request: Request) -> JSONResponse:
        return JSONResponse(gw.sync_feedback_to_flywheel())

    async def optimize_flywheel(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        auto_promote = bool(payload.get("auto_promote", True))
        return JSONResponse(gw.optimize_flywheel(auto_promote=auto_promote))

    async def get_profile(_request: Request) -> JSONResponse:
        return JSONResponse(gw.get_stack_profile())

    async def put_profile(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            updated = gw.update_stack_profile(payload)
        except Exception as exc:
            return _json_error(400, f"invalid profile payload: {exc}")
        return JSONResponse(updated)

    async def import_profile_usage_csv(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            csv_text = str(payload.get("csv_text") or "")
            merge = bool(payload.get("merge", True))
            res = gw.import_usage_csv(csv_text, merge=merge)
        except Exception as exc:
            return _json_error(400, str(exc))
        return JSONResponse(res)

    async def list_source_presets(_request: Request) -> JSONResponse:
        return JSONResponse({"presets": POPULAR_SOURCE_PRESETS})

    async def list_source_packs(_request: Request) -> JSONResponse:
        return JSONResponse(gw.list_source_packs())

    async def install_source_pack(request: Request) -> JSONResponse:
        pack_id = request.path_params["pack_id"]
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        source_ids = payload.get("source_ids")
        if source_ids is not None and not isinstance(source_ids, list):
            return _json_error(400, "source_ids must be a list")
        res = gw.install_source_pack(pack_id, source_ids=source_ids)
        if res is None:
            return _json_error(404, "source pack not found")
        return JSONResponse(res)

    async def probe_source(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            res = gw.probe_custom_source(payload)
        except Exception as exc:
            return _json_error(400, str(exc))
        return JSONResponse(res)

    async def add_source(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
            created = gw.add_custom_source(payload)
        except Exception as exc:
            return _json_error(400, str(exc))
        collection = None
        if payload.get("fetch_now"):
            collection = gw.run_collection(mode="live", source_ids=[created["id"]], trigger="add_source")
            created = gw.store.get_source(created["id"]) or created
        return JSONResponse({"source": created, "collection": collection}, status_code=201)

    async def update_source(request: Request) -> JSONResponse:
        sid = request.path_params["id"]
        try:
            payload = await request.json()
        except Exception:
            return _json_error(400, "invalid json")
        updated = gw.update_source(sid, payload)
        if updated is None:
            return _json_error(404, "source not found")
        return JSONResponse({"source": updated})

    async def delete_source(request: Request) -> JSONResponse:
        sid = request.path_params["id"]
        if not gw.delete_source(sid):
            return _json_error(404, "source not found")
        return JSONResponse({"deleted": True, "id": sid})

    async def scheduler_status(_request: Request) -> JSONResponse:
        return JSONResponse(gw.get_scheduler_status())

    async def scheduler_tick(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        force = bool(payload.get("force", True))
        return JSONResponse(gw.run_scheduler_tick(force=force))

    async def data_overview(_request: Request) -> JSONResponse:
        overview = gw.data_overview()
        overview["demo_mode"] = is_demo
        return JSONResponse(overview)

    async def purge_demo(_request: Request) -> JSONResponse:
        return JSONResponse(gw.purge_demo_data())

    async def get_settings(_request: Request) -> JSONResponse:
        return JSONResponse(gw.get_runtime_settings(masked=True))

    async def put_settings(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return _json_error(400, "invalid json")
        return JSONResponse(gw.update_runtime_settings(payload))

    async def test_llm_settings(_request: Request) -> JSONResponse:
        return JSONResponse(gw.llm.test_connection())

    async def test_webhook_settings(_request: Request) -> JSONResponse:
        return JSONResponse(gw.dispatcher.send_test_message())

    async def get_briefing(request: Request) -> JSONResponse:
        qp = request.query_params
        only_rel = qp.get("only_relevant", "").lower() in ("1", "true", "yes")
        sev = qp.get("severity", "ALL")
        period = qp.get("period", "daily")
        style = qp.get("style", "full")
        return JSONResponse(gw.generate_briefing(only_relevant=only_rel, severity=sev, period=period, style=style))

    async def send_briefing(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        only_rel = bool(payload.get("only_relevant", False))
        sev = str(payload.get("severity", "ALL"))
        period = str(payload.get("period", "daily"))
        style = str(payload.get("style", "compact"))
        return JSONResponse(gw.send_briefing(only_relevant=only_rel, severity=sev, period=period, style=style))

    routes = [
        Route("/", portfolio if is_demo else workbench, methods=["GET"]),
        Route("/portfolio", portfolio, methods=["GET"]),
        Route("/workbench", workbench, methods=["GET"]),
        Route("/config", studio_config_probe, methods=["GET"]),
        Route("/gradio_api/config", studio_config_probe, methods=["GET"]),
        Route("/info", studio_info_probe, methods=["GET"]),
        Route("/gradio_api/info", studio_info_probe, methods=["GET"]),
        Route("/startup-events", studio_startup_events, methods=["GET"]),
        Route("/app_id", studio_app_id, methods=["GET"]),
        Route("/invoke", studio_invoke_probe, methods=["GET", "POST"]),
        Route("/healthz", health, methods=["GET"]),
        api_route("/api/v1/health", health, methods=["GET"], public_demo=True),
        api_route("/api/v1/metrics", metrics, methods=["GET"], public_demo=True),
        api_route("/api/v1/overview", data_overview, methods=["GET"], public_demo=True),
        api_route("/api/v1/demo/purge", purge_demo, methods=["POST"]),
        api_route("/api/v1/sources", sources, methods=["GET"], public_demo=True),
        api_route("/api/v1/sources/presets", list_source_presets, methods=["GET"]),
        api_route("/api/v1/sources/packs", list_source_packs, methods=["GET"], public_demo=True),
        api_route("/api/v1/sources/packs/{pack_id}/install", install_source_pack, methods=["POST"]),
        api_route("/api/v1/sources/probe", probe_source, methods=["POST"]),
        api_route("/api/v1/sources", add_source, methods=["POST"]),
        api_route("/api/v1/sources/{id}", update_source, methods=["PATCH"]),
        api_route("/api/v1/sources/{id}", delete_source, methods=["DELETE"]),
        api_route("/api/v1/scheduler/status", scheduler_status, methods=["GET"]),
        api_route("/api/v1/scheduler/tick", scheduler_tick, methods=["POST"]),
        api_route("/api/v1/profile", get_profile, methods=["GET"]),
        api_route("/api/v1/profile", put_profile, methods=["PUT"]),
        api_route("/api/v1/profile/import-usage-csv", import_profile_usage_csv, methods=["POST"]),
        api_route("/api/v1/settings", get_settings, methods=["GET"]),
        api_route("/api/v1/settings", put_settings, methods=["PUT"]),
        api_route("/api/v1/settings/test-llm", test_llm_settings, methods=["POST"]),
        api_route("/api/v1/settings/test-webhook", test_webhook_settings, methods=["POST"]),
        api_route("/api/v1/briefing", get_briefing, methods=["GET"], public_demo=True),
        api_route("/api/v1/briefing/send", send_briefing, methods=["POST"]),
        api_route("/api/v1/events", list_events, methods=["GET"], public_demo=True),
        api_route("/api/v1/events/{id}", get_event, methods=["GET"], public_demo=True),
        api_route("/api/v1/events/{id}/status", update_event_status, methods=["PATCH"]),
        api_route("/api/v1/events/{id}/workflow", update_event_workflow, methods=["PATCH"]),
        api_route("/api/v1/events/{id}/activities", list_event_activities, methods=["GET"], public_demo=True),
        api_route("/api/v1/events/{id}/activities", post_event_activity, methods=["POST"]),
        api_route("/api/v1/events/{id}/feedback", post_feedback, methods=["POST"]),
        api_route("/api/v1/events/{id}/dispatch", dispatch_event, methods=["POST"]),
        api_route("/api/v1/events/{id}/dispatch-roles", dispatch_event_roles, methods=["POST"]),
        api_route("/api/v1/channels", list_channels, methods=["GET"]),
        api_route("/api/v1/channels/{role}", put_channel, methods=["PUT"]),
        api_route("/api/v1/catalog", list_catalog, methods=["GET"], public_demo=True),
        api_route("/api/v1/catalog/compare", compare_catalog, methods=["GET"], public_demo=True),
        api_route("/api/v1/deprecations", get_deprecations, methods=["GET"], public_demo=True),
        api_route("/api/v1/trends", get_trends, methods=["GET"], public_demo=True),
        api_route("/api/v1/rag/ask", post_rag_ask, methods=["POST"], public_demo=True),
        api_route("/api/v1/agent/research", post_rag_ask, methods=["POST"], public_demo=True),
        api_route("/api/v1/digest/send", send_digest, methods=["POST"]),
        api_route("/api/v1/feedback/export", export_feedback, methods=["GET"]),
        api_route("/api/v1/eval/latest", latest_eval, methods=["GET"], public_demo=True),
        api_route("/api/v1/eval/grid-preview", eval_grid_preview, methods=["POST"], public_demo=True),
        api_route("/api/v1/ingest/chunk", ingest_chunk, methods=["POST"]),
        api_route("/api/v1/sandbox/dry-run", sandbox_dry_run, methods=["POST"], public_demo=True),
        api_route("/api/v1/collect/run", collect_run, methods=["POST"]),
        api_route("/api/v1/chunks", list_chunks, methods=["GET"], public_demo=True),
        api_route("/api/v1/deliveries", list_deliveries, methods=["GET"]),
        api_route("/api/v1/policy", get_policy, methods=["GET"], public_demo=True),
        api_route("/api/v1/timelines", get_timelines, methods=["GET"], public_demo=True),
        api_route("/api/v1/eval/run", run_eval, methods=["POST"]),
        api_route("/api/v1/eval/grounding-check", post_grounding_check, methods=["POST"], public_demo=True),
        api_route("/api/v1/audit/repo", post_audit_repo, methods=["POST"]),
        api_route("/api/v1/onboarding/status", get_onboarding_status, methods=["GET"]),
        api_route("/api/v1/onboarding/complete", post_onboarding_complete, methods=["POST"]),
        api_route("/api/v1/events/{id}/ticket", get_event_ticket, methods=["GET"], public_demo=True),
        api_route("/api/v1/events/{id}/ticket", get_event_ticket, methods=["POST"]),
        api_route("/api/v1/watchdog/run", post_watchdog_run, methods=["POST"]),
        api_route("/api/v1/flywheel/sync", sync_flywheel, methods=["POST"]),
        api_route("/api/v1/flywheel/optimize", optimize_flywheel, methods=["POST"]),
    ]
    if STATIC_DIR.exists():
        routes.append(Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"))

    app = Starlette(
        routes=routes,
        middleware=[
            Middleware(
                CORSMiddleware,
                allow_origins=["*"],
                allow_methods=["*"],
                allow_headers=["*"],
            )
        ],
    )
    app.state.engine = gw
    return app


def json_safe(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [json_safe(v) for v in obj]
    return obj


def main() -> None:
    default_port = int(os.getenv("PORT") or os.getenv("API_PORT") or "8080")
    default_host = os.getenv("API_HOST") or ("0.0.0.0" if os.getenv("PORT") else "127.0.0.1")
    demo_mode = _demo_mode_enabled()
    parser = argparse.ArgumentParser(description="Run AI Ecosystem Radar Local Full-Stack Gateway")
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--db", default=_default_db_path(demo_mode))
    args = parser.parse_args()

    sched_env = os.getenv("RADAR_SCHEDULER_ENABLED")
    enable_scheduler = _is_truthy(sched_env) if sched_env is not None else (not demo_mode)

    os.environ.setdefault("WEB_WORKBENCH_URL", f"http://{args.host}:{args.port}")
    engine = RadarGatewayEngine(
        db_path=args.db,
        bootstrap=True,
        enable_scheduler_thread=enable_scheduler,
        demo_mode=demo_mode,
    )
    app = create_app(engine=engine, demo_mode=demo_mode)
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
