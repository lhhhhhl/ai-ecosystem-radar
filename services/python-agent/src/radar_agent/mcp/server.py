"""Zero-dependency Model Context Protocol (MCP) stdio Server for AI Ecosystem Radar (v0.2.0).

Implements JSON-RPC 2.0 over stdin/stdout (MCP 2024-11-05 & 2025-03-26) so coding agents
such as Cursor, Claude Desktop, Claude Code, and Windsurf can directly query model pricing,
deprecation deadlines, recent breaking changes, grounded Q&A, fact verification, and local
repository model/SDK risk audits without running a separate web server.

Usage:
    python -m radar_agent.mcp [--db data/radar_local.db] [--demo]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, TextIO

from radar_agent.gateway.service import RadarGatewayEngine
from radar_agent.mcp.repo_scanner import scan_repository_models

SERVER_NAME = "ai-ecosystem-radar"
SERVER_VERSION = "0.4.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "scan_repo_models",
            "description": (
                "Scan a local code repository for hardcoded LLM model IDs (e.g. gpt-4-turbo, "
                "claude-3-5-sonnet, deepseek-chat) and AI SDK dependencies, then report upcoming "
                "deprecation risks, breaking changes, and cheaper same-tier alternatives with file:line references."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_path": {
                        "type": "string",
                        "description": "Absolute or relative path to the local repository directory to scan.",
                    },
                    "in_mtok": {
                        "type": "number",
                        "description": "Estimated monthly input tokens in millions for cost comparison (default 200).",
                        "default": 200,
                    },
                    "out_mtok": {
                        "type": "number",
                        "description": "Estimated monthly output tokens in millions for cost comparison (default 50).",
                        "default": 50,
                    },
                    "cache_hit_ratio": {
                        "type": "number",
                        "description": "Prompt cache hit ratio between 0 and 0.95 (default 0.3).",
                        "default": 0.3,
                    },
                    "include_tests": {
                        "type": "boolean",
                        "description": "Whether to include test/fixture files in the scan (default true).",
                        "default": True,
                    },
                },
                "required": ["repo_path"],
            },
        },
        {
            "name": "check_model_deprecations",
            "description": (
                "List upcoming LLM model shutdowns, deprecations, and breaking changes with "
                "countdown days, risk lights (RED/YELLOW/GREEN), and migration recommendations."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "vendor": {
                        "type": "string",
                        "description": "Optional vendor filter (e.g. OpenAI, Anthropic, DeepSeek, vLLM).",
                    },
                    "models": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of model/framework IDs to filter by.",
                    },
                },
            },
        },
        {
            "name": "compare_model_pricing",
            "description": (
                "Compare monthly API cost of a baseline LLM model against alternatives in the "
                "Radar model catalog, factoring in monthly input/output M tokens and prompt cache hit ratio."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "model_id": {
                        "type": "string",
                        "description": "Baseline model ID (e.g. gpt-4o, claude-3.5-sonnet, deepseek-chat).",
                    },
                    "in_mtok": {
                        "type": "number",
                        "description": "Monthly input tokens in millions (default 200).",
                        "default": 200,
                    },
                    "out_mtok": {
                        "type": "number",
                        "description": "Monthly output tokens in millions (default 50).",
                        "default": 50,
                    },
                    "cache_hit_ratio": {
                        "type": "number",
                        "description": "Prompt cache hit ratio from 0.0 to 0.95 (default 0.3).",
                        "default": 0.3,
                    },
                    "same_tier_only": {
                        "type": "boolean",
                        "description": "Restrict comparison to same-tier models only (default false).",
                        "default": False,
                    },
                },
                "required": ["model_id"],
            },
        },
        {
            "name": "get_recent_ecosystem_events",
            "description": (
                "Query prioritized AI ecosystem change events (pricing shifts, model deprecations, "
                "framework breaking changes, security advisories) with R&D/PM/Ops impact summaries and diff anchors."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "severity": {
                        "type": "string",
                        "enum": ["ALL", "P0", "P1", "P2"],
                        "description": "Severity filter (default ALL).",
                        "default": "ALL",
                    },
                    "category": {
                        "type": "string",
                        "enum": ["ALL", "llm_vendor", "oss_framework", "ai_product"],
                        "description": "Ecosystem category filter (default ALL).",
                        "default": "ALL",
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional keyword, model, or vendor search string.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of events to return (1-50, default 10).",
                        "default": 10,
                    },
                },
            },
        },
        {
            "name": "ask_radar_kb",
            "description": (
                "Ask a natural-language question over the AI Ecosystem Radar knowledge base "
                "(model pricing catalog, change events, historical timelines, snapshots) and get a grounded answer with citations."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Question about model pricing, deprecations, breaking changes, or vendor history.",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Number of evidence items to retrieve (default 6).",
                        "default": 6,
                    },
                },
                "required": ["question"],
            },
        },
        {
            "name": "verify_fact_grounding",
            "description": (
                "Verify whether prices, dates, and version numbers in a generated summary are "
                "strictly grounded in the provided source evidence (anti-hallucination fact check)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "generated_text": {
                        "type": "string",
                        "description": "Summary or claim text to fact-check.",
                    },
                    "evidence_text": {
                        "type": "string",
                        "description": "Original source diff or official release note text.",
                    },
                },
                "required": ["generated_text", "evidence_text"],
            },
        },
        {
            "name": "research_ai_decision",
            "description": (
                "Run the bounded multi-step ReAct Research Agent (Hybrid BM25+Vector RRF + cost comparison + "
                "deprecation check + timeline history + grounding verification) to answer complex model selection "
                "or migration decision questions with a full tool call trace."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Multi-hop decision question (e.g. monthly cost alternative + deprecation risk).",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Number of hybrid-retrieved citations to include (default 6).",
                        "default": 6,
                    },
                    "max_steps": {
                        "type": "integer",
                        "description": "Maximum bounded ReAct tool steps (2-8, default 5).",
                        "default": 5,
                    },
                },
                "required": ["question"],
            },
        },
    ]


def _resource_definitions() -> list[dict[str, Any]]:
    return [
        {
            "uri": "radar://deprecations",
            "name": "AI Model Deprecation & Breaking Change Calendar",
            "description": "Live countdown calendar of deprecated models and breaking SDK changes.",
            "mimeType": "application/json",
        },
        {
            "uri": "radar://catalog",
            "name": "AI Model Pricing & Context Window Catalog",
            "description": "Structured pricing, cache-read rates, and context windows across tracked models.",
            "mimeType": "application/json",
        },
        {
            "uri": "radar://events/recent",
            "name": "Recent Prioritized AI Ecosystem Events",
            "description": "Latest deduplicated P0/P1/P2 AI ecosystem change events with impact summaries.",
            "mimeType": "application/json",
        },
    ]


def _prompt_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "audit_my_ai_stack",
            "description": "Scan a local workspace for deprecated LLM models and calculate potential API cost savings.",
            "arguments": [
                {
                    "name": "repo_path",
                    "description": "Path to the workspace directory to audit.",
                    "required": True,
                }
            ],
        }
    ]


class RadarMCPServer:
    """In-process and stdio JSON-RPC 2.0 MCP server backed by RadarGatewayEngine."""

    def __init__(self, engine: RadarGatewayEngine) -> None:
        self.engine = engine

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = arguments or {}
        if name == "scan_repo_models":
            repo_path = str(args.get("repo_path") or "").strip()
            if not repo_path:
                raise ValueError("Missing required argument: repo_path")
            report = self.engine.audit_repo(
                repo_path,
                in_mtok=float(args.get("in_mtok", 200.0)),
                out_mtok=float(args.get("out_mtok", 50.0)),
                cache_hit_ratio=float(args.get("cache_hit_ratio", 0.3)),
                include_tests=bool(args.get("include_tests", True)),
            )
            return {
                "content": [
                    {"type": "text", "text": report["markdown_report"]},
                    {
                        "type": "text",
                        "text": json.dumps(
                            {k: v for k, v in report.items() if k != "markdown_report"},
                            ensure_ascii=False,
                            indent=2,
                        ),
                    },
                ],
                "isError": False,
            }

        if name == "check_model_deprecations":
            cal = self.engine.get_deprecation_calendar()
            vendor_q = str(args.get("vendor") or "").strip().lower()
            model_qs = [str(m).strip().lower() for m in (args.get("models") or []) if str(m).strip()]
            items = list(cal.get("items") or [])
            if vendor_q:
                items = [i for i in items if vendor_q in str(i.get("vendor", "")).lower()]
            if model_qs:
                items = [
                    i
                    for i in items
                    if any(
                        q in str(i.get("entity", "")).lower() or q in str(i.get("title", "")).lower()
                        for q in model_qs
                    )
                ]
            payload = {"summary": cal.get("summary", {}), "matched_count": len(items), "items": items}
            return {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        if name == "compare_model_pricing":
            model_id = str(args.get("model_id") or "").strip()
            if not model_id:
                raise ValueError("Missing required argument: model_id")
            res = self.engine.compare_model(
                model_id,
                in_mtok=float(args.get("in_mtok", 200.0)),
                out_mtok=float(args.get("out_mtok", 50.0)),
                cache_hit_ratio=float(args.get("cache_hit_ratio", 0.3)),
                same_tier_only=bool(args.get("same_tier_only", False)),
            )
            return {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        if name == "get_recent_ecosystem_events":
            sev = str(args.get("severity") or "ALL").upper()
            cat = str(args.get("category") or "ALL")
            q = str(args.get("query") or "")
            limit = max(1, min(50, int(args.get("limit", 10))))
            events = self.engine.list_annotated_events(
                severity="" if sev == "ALL" else sev,
                category="" if cat == "ALL" else cat,
                query=q,
                limit=limit,
            )
            compact = [
                {
                    "id": e.get("id"),
                    "severity": e.get("severity"),
                    "vendor": e.get("vendor"),
                    "category": e.get("category"),
                    "change_type": e.get("change_type"),
                    "title": e.get("title"),
                    "summary": e.get("summary"),
                    "entities": e.get("entities", []),
                    "action_deadline": e.get("action_deadline", ""),
                    "rd_impact": e.get("rd_impact", {}),
                    "pm_impact": e.get("pm_impact", {}),
                    "ops_impact": e.get("ops_impact", {}),
                }
                for e in events
            ]
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"count": len(compact), "events": compact}, ensure_ascii=False, indent=2),
                    }
                ],
                "isError": False,
            }

        if name == "ask_radar_kb":
            question = str(args.get("question") or "").strip()
            if not question:
                raise ValueError("Missing required argument: question")
            top_k = max(1, min(15, int(args.get("top_k", 6))))
            ans = self.engine.ask_ecosystem_rag(question, top_k=top_k)
            return {
                "content": [{"type": "text", "text": json.dumps(ans, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        if name == "verify_fact_grounding":
            gen = str(args.get("generated_text") or "").strip()
            ev = str(args.get("evidence_text") or "").strip()
            if not gen or not ev:
                raise ValueError("Both generated_text and evidence_text are required")
            res = self.engine.check_grounding({"generated_text": gen, "evidence_text": ev})
            return {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        if name == "research_ai_decision":
            question = str(args.get("question") or "").strip()
            if not question:
                raise ValueError("Missing required argument: question")
            top_k = max(1, min(12, int(args.get("top_k", 6))))
            max_steps = max(2, min(8, int(args.get("max_steps", 5))))
            res = self.engine.ask_ecosystem_rag(question, top_k=top_k, max_steps=max_steps)
            return {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                "isError": False,
            }

        raise KeyError(f"Unknown tool: {name}")

    def _read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "radar://deprecations":
            data = self.engine.get_deprecation_calendar()
        elif uri == "radar://catalog":
            models = self.engine.list_model_catalog()
            data = {"count": len(models), "models": models}
        elif uri == "radar://events/recent":
            events = self.engine.list_annotated_events(limit=20)
            data = {"count": len(events), "events": events}
        else:
            raise KeyError(f"Unknown resource URI: {uri}")
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(data, ensure_ascii=False, indent=2),
                }
            ]
        }

    def _get_prompt(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name != "audit_my_ai_stack":
            raise KeyError(f"Unknown prompt: {name}")
        repo_path = str((arguments or {}).get("repo_path") or ".")
        return {
            "description": "Audit local repository AI models and dependencies using AI Ecosystem Radar.",
            "messages": [
                {
                    "role": "user",
                    "content": {
                        "type": "text",
                        "text": (
                            f"Please run the `scan_repo_models` tool on `{repo_path}` to detect all LLM model IDs "
                            f"and AI SDK pins. Then summarize: (1) any critical deprecated models with exact file:line "
                            f"locations and migration steps, (2) any breaking SDK changes, and (3) top same-tier "
                            f"cost-saving model alternatives."
                        ),
                    },
                }
            ],
        }

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Dispatch a single JSON-RPC 2.0 MCP message; returns None for notifications."""
        method = str(msg.get("method") or "")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        # Notifications have no id and require no response
        if msg_id is None and method.startswith("notifications/"):
            return None

        def _ok(result: Any) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}

        def _err(code: int, message: str) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

        try:
            if method == "initialize":
                requested = str(params.get("protocolVersion") or "")
                negotiated = (
                    requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
                )
                return _ok(
                    {
                        "protocolVersion": negotiated,
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"subscribe": False, "listChanged": False},
                            "prompts": {"listChanged": False},
                        },
                        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    }
                )
            if method == "ping":
                return _ok({})
            if method == "tools/list":
                return _ok({"tools": _tool_definitions()})
            if method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments") or {}
                try:
                    return _ok(self._call_tool(tool_name, tool_args))
                except KeyError as exc:
                    return _err(-32602, str(exc))
                except Exception as exc:
                    return _ok({"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True})
            if method == "resources/list":
                return _ok({"resources": _resource_definitions()})
            if method == "resources/read":
                uri = str(params.get("uri") or "")
                try:
                    return _ok(self._read_resource(uri))
                except KeyError as exc:
                    return _err(-32602, str(exc))
            if method == "prompts/list":
                return _ok({"prompts": _prompt_definitions()})
            if method == "prompts/get":
                pname = str(params.get("name") or "")
                try:
                    return _ok(self._get_prompt(pname, params.get("arguments") or {}))
                except KeyError as exc:
                    return _err(-32602, str(exc))
            return _err(-32601, f"Method not found: {method}")
        except Exception as exc:
            return _err(-32603, f"Internal error: {exc}")

    def serve_stdio(self, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
        """Run newline-delimited JSON-RPC 2.0 loop over stdin/stdout (never pollutes stdout)."""
        for raw_line in stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
                stdout.flush()
                continue

            if not isinstance(msg, dict):
                continue
            resp = self.handle_message(msg)
            if resp is not None:
                stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                stdout.flush()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run AI Ecosystem Radar MCP Server (stdio JSON-RPC 2.0)")
    parser.add_argument(
        "--db",
        default=os.getenv("RADAR_LOCAL_DB") or "data/radar_local.db",
        help="Path to SQLite database (defaults to RADAR_LOCAL_DB or data/radar_local.db)",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run backed by read-only demo bootstrap data without scheduler or outbound calls",
    )
    args = parser.parse_args(argv)

    engine = RadarGatewayEngine(
        db_path=Path(args.db),
        bootstrap=True,
        enable_scheduler_thread=False,
        demo_mode=bool(args.demo),
    )
    try:
        server = RadarMCPServer(engine)
        server.serve_stdio()
    finally:
        engine.store.close()


if __name__ == "__main__":
    main()
