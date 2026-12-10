from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from radar_agent.gateway.server import create_app
from radar_agent.gateway.service import RadarGatewayEngine
from radar_agent.mcp.cli import main as audit_cli_main
from radar_agent.mcp.server import RadarMCPServer


def _make_sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sample_ai_app"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "node_modules" / "ignored_pkg").mkdir(parents=True)

    (repo / "src" / "llm.py").write_text(
        'DEFAULT_MODEL = "gpt-4-turbo-preview"\n'
        'FALLBACK_MODEL = "gpt-4o"\n'
        'CLAUDE_MODEL = "claude-3-5-sonnet-20241022"\n',
        encoding="utf-8",
    )
    (repo / "requirements.txt").write_text(
        "openai>=1.55.0\nvllm==0.13.0\n# comment line\n",
        encoding="utf-8",
    )
    (repo / "package.json").write_text(
        json.dumps({"dependencies": {"@anthropic-ai/sdk": "^0.30.0", "openai": "^4.70.0"}}, indent=2),
        encoding="utf-8",
    )
    (repo / "tests" / "test_llm.py").write_text(
        'TEST_MODEL = "deepseek-chat"\n',
        encoding="utf-8",
    )
    (repo / "node_modules" / "ignored_pkg" / "index.js").write_text(
        'const x = "gemini-1.0-pro";\n',
        encoding="utf-8",
    )
    return repo


def _make_engine(tmp_path: Path, demo_mode: bool = False) -> RadarGatewayEngine:
    return RadarGatewayEngine(
        db_path=tmp_path / ("demo.db" if demo_mode else "radar.db"),
        bootstrap=True,
        enable_scheduler_thread=False,
        demo_mode=demo_mode,
    )


def test_repo_scanner_detects_deprecations_aliases_sdks_and_ignores_node_modules(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path)
    engine = _make_engine(tmp_path)
    try:
        report = engine.audit_repo(repo, in_mtok=200.0, out_mtok=50.0, cache_hit_ratio=0.3)
    finally:
        engine.store.close()

    assert report["overall_risk"] == "CRITICAL"
    assert report["summary"]["critical_count"] >= 1
    assert report["summary"]["prod_critical_count"] >= 1
    assert report["summary"]["max_monthly_savings_usd"] > 0

    by_id = {f["model_id"]: f for f in report["findings"]}
    assert "gpt-4-turbo" in by_id
    assert by_id["gpt-4-turbo"]["risk_level"] == "CRITICAL"
    assert by_id["gpt-4-turbo"]["deprecation"] is not None
    assert by_id["gpt-4-turbo"]["locations"][0]["file"] == "src/llm.py"
    assert by_id["gpt-4-turbo"]["locations"][0]["line"] == 1
    assert by_id["gpt-4-turbo"]["locations"][0]["matched_text"] == "gpt-4-turbo-preview"

    # Dated snapshot alias canonicalized cleanly
    assert "claude-3.5-sonnet" in by_id
    assert by_id["claude-3.5-sonnet"]["cheaper_alternatives"]

    # Active gpt-4o should surface cheaper same-tier alternatives and NOT falsely inherit gpt-4-turbo's shutdown event
    assert "gpt-4o" in by_id
    assert by_id["gpt-4o"]["cheaper_alternatives"][0]["monthly_savings_usd"] > 0
    assert not any("gpt-4-turbo" in e["title"].lower() for e in by_id["gpt-4o"]["related_events"])

    # Test file properly tagged and node_modules skipped
    assert by_id["deepseek-chat"]["test_reference_count"] == 1
    assert by_id["deepseek-chat"]["prod_reference_count"] == 0
    assert "gemini-1.0-pro" not in by_id

    # SDK dependencies extracted from requirements.txt and package.json
    sdk_pkgs = {s["package"]: s for s in report["sdk_dependencies"]}
    assert "vllm" in sdk_pkgs
    assert sdk_pkgs["vllm"]["version_spec"] == "==0.13.0"
    assert sdk_pkgs["vllm"]["related_events"]  # Matches vLLM v0.14.0 breaking change
    assert "openai" in sdk_pkgs
    assert "# AI Ecosystem Radar" in report["markdown_report"]


def test_mcp_server_protocol_tools_resources_and_prompts(tmp_path: Path) -> None:
    repo = _make_sample_repo(tmp_path)
    engine = _make_engine(tmp_path)
    try:
        server = RadarMCPServer(engine)

        # 1. Initialize & ping
        init = server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
        )
        assert init is not None
        assert init["result"]["protocolVersion"] == "2025-03-26"
        assert init["result"]["serverInfo"]["name"] == "ai-ecosystem-radar"
        assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
        assert server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}

        # 2. List all 7 tools
        tools_res = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        tool_names = {t["name"] for t in tools_res["result"]["tools"]}
        assert tool_names == {
            "scan_repo_models",
            "check_model_deprecations",
            "compare_model_pricing",
            "get_recent_ecosystem_events",
            "ask_radar_kb",
            "verify_fact_grounding",
            "research_ai_decision",
        }

        # 3. Call each tool
        scan_call = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "scan_repo_models", "arguments": {"repo_path": str(repo)}},
            }
        )
        assert scan_call["result"]["isError"] is False
        assert "gpt-4-turbo" in scan_call["result"]["content"][0]["text"]

        dep_call = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "check_model_deprecations", "arguments": {"vendor": "OpenAI"}},
            }
        )
        dep_payload = json.loads(dep_call["result"]["content"][0]["text"])
        assert dep_payload["matched_count"] >= 1

        cmp_call = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "compare_model_pricing",
                    "arguments": {"model_id": "gpt-4o", "in_mtok": 200, "out_mtok": 50},
                },
            }
        )
        cmp_payload = json.loads(cmp_call["result"]["content"][0]["text"])
        assert cmp_payload["target"]["model_id"] == "gpt-4o"
        assert len(cmp_payload["alternatives"]) >= 5

        ev_call = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "get_recent_ecosystem_events", "arguments": {"severity": "P0", "limit": 5}},
            }
        )
        ev_payload = json.loads(ev_call["result"]["content"][0]["text"])
        assert ev_payload["count"] >= 1

        rag_call = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "ask_radar_kb", "arguments": {"question": "DeepSeek 价格是多少？"}},
            }
        )
        rag_payload = json.loads(rag_call["result"]["content"][0]["text"])
        assert rag_payload["answer"]
        assert rag_payload["citations"]

        grd_call = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "verify_fact_grounding",
                    "arguments": {
                        "generated_text": "OpenAI 将于 2026-12-31 下线并调价至 $9.99",
                        "evidence_text": "gpt-4-turbo will be shut down on 2026-09-01.",
                    },
                },
            }
        )
        grd_payload = json.loads(grd_call["result"]["content"][0]["text"])
        assert grd_payload["grounded"] is False

        # 4. Resources & Prompts
        res_list = server.handle_message({"jsonrpc": "2.0", "id": 10, "method": "resources/list"})
        uris = {r["uri"] for r in res_list["result"]["resources"]}
        assert {"radar://deprecations", "radar://catalog", "radar://events/recent"} == uris
        read_res = server.handle_message(
            {"jsonrpc": "2.0", "id": 11, "method": "resources/read", "params": {"uri": "radar://catalog"}}
        )
        assert json.loads(read_res["result"]["contents"][0]["text"])["count"] >= 10

        prompt_res = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "prompts/get",
                "params": {"name": "audit_my_ai_stack", "arguments": {"repo_path": str(repo)}},
            }
        )
        assert "scan_repo_models" in prompt_res["result"]["messages"][0]["content"]["text"]

        # 5. Error handling
        unknown_method = server.handle_message({"jsonrpc": "2.0", "id": 13, "method": "foo/bar"})
        assert unknown_method["error"]["code"] == -32601
        unknown_tool = server.handle_message(
            {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}
        )
        assert unknown_tool["error"]["code"] == -32602
    finally:
        engine.store.close()


def test_mcp_stdio_subprocess_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "mcp_stdio.db"
    src_dir = Path(__file__).resolve().parents[1] / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(src_dir)
    env["LLM_API_KEY"] = ""

    requests = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]
    ) + "\n"

    proc = subprocess.run(
        [sys.executable, "-m", "radar_agent.mcp", "--db", str(db_path), "--demo"],
        input=requests,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 2
    r1 = json.loads(lines[0])
    r2 = json.loads(lines[1])
    assert r1["id"] == 1 and r1["result"]["serverInfo"]["name"] == "ai-ecosystem-radar"
    assert r2["id"] == 2 and len(r2["result"]["tools"]) == 7


def test_audit_cli_and_gateway_endpoint(tmp_path: Path, capsys) -> None:
    repo = _make_sample_repo(tmp_path)
    db_path = tmp_path / "cli_audit.db"

    # CLI exits with code 2 under --fail-on-critical when deprecated model is in prod code
    rc = audit_cli_main([str(repo), "--db", str(db_path), "--json", "--fail-on-critical"])
    out = capsys.readouterr().out
    assert rc == 2
    parsed = json.loads(out)
    assert parsed["overall_risk"] == "CRITICAL"

    # Clean repo exits with 0
    clean_repo = tmp_path / "clean_app"
    clean_repo.mkdir()
    (clean_repo / "app.py").write_text('MODEL = "deepseek-chat"\n', encoding="utf-8")
    rc_clean = audit_cli_main([str(clean_repo), "--db", str(db_path), "--fail-on-critical"])
    capsys.readouterr()
    assert rc_clean == 0

    # Gateway endpoint works in local mode and is blocked in public demo mode
    from test_gateway_api import _make_test_client

    gw_local = tmp_path / "gw_local"
    gw_demo = tmp_path / "gw_demo"
    gw_local.mkdir()
    gw_demo.mkdir()
    local_client = _make_test_client(gw_local, demo_mode=False)
    resp = local_client.post("/api/v1/audit/repo", json={"repo_path": str(repo)})
    assert resp.status_code == 200
    assert resp.json()["overall_risk"] == "CRITICAL"

    demo_client = _make_test_client(gw_demo, demo_mode=True)
    demo_resp = demo_client.post("/api/v1/audit/repo", json={"repo_path": str(repo)})
    assert demo_resp.status_code == 403
