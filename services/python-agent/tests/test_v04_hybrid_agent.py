from __future__ import annotations

import json
from pathlib import Path

from radar_agent.agent.hybrid_rag import HybridKnowledgeRetriever, build_knowledge_corpus
from radar_agent.agent.research_agent import RadarResearchAgent
from radar_agent.gateway.service import RadarGatewayEngine
from radar_agent.l4.rag_eval import evaluate_rag_and_agent
from radar_agent.mcp.server import RadarMCPServer


def _make_engine(tmp_path: Path, demo_mode: bool = False) -> RadarGatewayEngine:
    return RadarGatewayEngine(
        db_path=tmp_path / ("demo.db" if demo_mode else "radar.db"),
        bootstrap=True,
        enable_scheduler_thread=False,
        demo_mode=demo_mode,
    )


def test_hybrid_retriever_bm25_vector_and_rrf(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    try:
        corpus = build_knowledge_corpus(
            events=engine.list_annotated_events(limit=120),
            catalog=engine.store.list_model_catalog(),
            timeline_points=engine.store.list_timeline_points(),
            snapshots=[],
        )
        retriever = HybridKnowledgeRetriever(corpus)

        # Bilingual Chinese paraphrase should hit fast_economy models via hybrid RRF
        hits = retriever.search("适合高并发、便宜的轻量经济模型有哪些？", top_k=5, strategy="hybrid_rrf")
        assert hits
        top_entities = {e for h in hits[:3] for e in h["entities"]}
        assert top_entities & {"gpt-4o-mini", "gemini-2.5-flash", "claude-3.5-haiku"}
        assert hits[0]["retrieval_strategy"] == "hybrid_rrf"
        assert hits[0]["bm25_rank"] is not None or hits[0]["vector_rank"] is not None

        # Million-token context query
        ctx_hits = retriever.search("支持 1000K 百万上下文窗口的模型", top_k=5, strategy="hybrid_rrf")
        ctx_entities = {e for h in ctx_hits[:3] for e in h["entities"]}
        assert ctx_entities & {"gpt-4.1", "gemini-2.5-pro", "gemini-2.5-flash"}
    finally:
        engine.store.close()


def test_react_research_agent_multihop_tool_trace_and_grounding(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    try:
        agent = RadarResearchAgent(
            events=engine.list_annotated_events(limit=120),
            catalog=engine.store.list_model_catalog(),
            timeline_points=engine.store.list_timeline_points(),
            snapshots=[],
            llm_client=None,
            max_steps=5,
        )
        q = "我们每月用 GPT-4o 输入 200M、输出 50M、缓存 30%，换谁最省钱？另外近期有哪些模型下线风险？"
        res = agent.run(q, top_k=5, use_live_llm=False)

        assert res["steps_used"] == 4
        tools_called = [s["tool"] for s in res["tool_trace"]]
        assert tools_called == [
            "hybrid_search_kb",
            "compare_model_costs",
            "check_deprecations",
            "verify_answer_grounding",
        ]
        assert res["grounding"]["grounded"] is True
        assert res["grounding"]["ungrounded_claims"] == []
        assert "$925.00" in res["answer"]
        assert "gpt-4-turbo" in res["answer"].lower()
        assert len(res["citations"]) >= 3
    finally:
        engine.store.close()


def test_agent_research_gateway_endpoint_and_mcp_tool(tmp_path: Path) -> None:
    from test_gateway_api import _make_test_client

    demo_dir = tmp_path / "gw_demo"
    demo_dir.mkdir()
    client = _make_test_client(demo_dir, demo_mode=True)

    resp = client.post(
        "/api/v1/agent/research",
        json={"question": "GPT-4o 每月 200M/50M 换谁最省钱？近期有哪些下线风险？", "top_k": 5},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["steps_used"] >= 3
    assert body["grounding"]["grounded"] is True
    assert len(body["tool_trace"]) == body["steps_used"]

    # Also verify 7th MCP tool `research_ai_decision`
    engine = _make_engine(tmp_path / "mcp_sub")
    try:
        server = RadarMCPServer(engine)
        call = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "tools/call",
                "params": {
                    "name": "research_ai_decision",
                    "arguments": {"question": "DeepSeek 历史调价趋势与当前单价是多少？"},
                },
            }
        )
        assert call["result"]["isError"] is False
        payload = json.loads(call["result"]["content"][0]["text"])
        assert payload["grounding"]["grounded"] is True
        assert any(s["tool"] == "get_vendor_timeline" for s in payload["tool_trace"])
    finally:
        engine.store.close()


def test_rag_and_agent_benchmark_meets_quality_targets() -> None:
    report = evaluate_rag_and_agent(top_k=5, use_live_llm=False)
    assert report["dataset_size"] == 20
    hybrid = report["retrieval_comparison"]["hybrid_rrf"]
    assert hybrid["recall_at_k"] >= 0.95
    assert hybrid["hit_at_1"] >= 0.90
    assert hybrid["mrr_at_k"] >= 0.92
    am = report["agent_metrics"]
    assert am["avg_tool_recall"] >= 0.95
    assert am["grounding_pass_rate"] == 1.0
    assert am["hallucination_count"] == 0
