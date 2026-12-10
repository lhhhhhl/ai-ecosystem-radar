"""Offline Benchmark Suite comparing BM25, Vector, Hybrid RRF, and ReAct Research Agent (v0.4.0)."""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from radar_agent.agent.hybrid_rag import HybridKnowledgeRetriever, build_knowledge_corpus
from radar_agent.agent.research_agent import RadarResearchAgent
from radar_agent.gateway.service import RadarGatewayEngine


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[5]


def default_rag_eval_path() -> Path:
    return _repo_root() / "eval" / "rag_eval_dataset.jsonl"


def load_rag_eval_dataset(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or default_rag_eval_path()
    rows: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _doc_matches_expected(doc: dict[str, Any], expected_entities: list[str]) -> bool:
    ents = [str(e).lower() for e in (doc.get("entities") or [])]
    blob = f"{doc.get('title', '')} {doc.get('excerpt', '')}".lower()
    for exp in expected_entities:
        e = exp.lower()
        if e in ents or e in blob:
            return True
    return False


def evaluate_rag_and_agent(
    dataset_path: Path | None = None,
    *,
    top_k: int = 5,
    use_live_llm: bool = False,
) -> dict[str, Any]:
    """Benchmark BM25 vs Vector vs Hybrid RRF retrieval and end-to-end ReAct Agent accuracy."""
    samples = load_rag_eval_dataset(dataset_path)
    with tempfile.TemporaryDirectory(prefix="radar_rag_eval_") as tmp:
        engine = RadarGatewayEngine(
            db_path=Path(tmp) / "rag_eval.db",
            bootstrap=True,
            enable_scheduler_thread=False,
            demo_mode=False,
        )
        try:
            events = engine.list_annotated_events(limit=120)
            catalog = engine.store.list_model_catalog()
            timelines = engine.store.list_timeline_points()
            snapshots = engine.store.list_recent_snapshots(limit=40)
            corpus = build_knowledge_corpus(
                events=events,
                catalog=catalog,
                timeline_points=timelines,
                snapshots=snapshots,
            )
            retriever = HybridKnowledgeRetriever(corpus)

            retrieval_metrics: dict[str, dict[str, Any]] = {}
            for strategy in ("bm25", "vector", "hybrid_rrf"):
                hit1 = 0
                hitk = 0
                rr_sum = 0.0
                for s in samples:
                    expected = [str(e).lower() for e in s["expected_entities"]]
                    docs = retriever.search(s["question"], top_k=top_k, strategy=strategy)
                    first_rank = None
                    for rank_idx, d in enumerate(docs, start=1):
                        if _doc_matches_expected(d, expected):
                            first_rank = rank_idx
                            break
                    if first_rank == 1:
                        hit1 += 1
                    if first_rank is not None:
                        hitk += 1
                        rr_sum += 1.0 / first_rank
                n = len(samples) or 1
                retrieval_metrics[strategy] = {
                    "hit_at_1": round(hit1 / n, 4),
                    "recall_at_k": round(hitk / n, 4),
                    "mrr_at_k": round(rr_sum / n, 4),
                    "top_k": top_k,
                }

            # End-to-end ReAct Agent benchmark
            agent = RadarResearchAgent(
                events=events,
                catalog=catalog,
                timeline_points=timelines,
                snapshots=snapshots,
                llm_client=engine.llm if use_live_llm else None,
                max_steps=5,
            )
            tool_recalls: list[float] = []
            latencies_ms: list[float] = []
            steps_list: list[int] = []
            grounded_pass = 0
            hallucinations = 0
            case_results: list[dict[str, Any]] = []

            for s in samples:
                t0 = time.perf_counter()
                res = agent.run(s["question"], top_k=top_k, use_live_llm=use_live_llm)
                dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                latencies_ms.append(dur_ms)
                steps_list.append(int(res.get("steps_used") or 0))

                used_tools = {step["tool"] for step in (res.get("tool_trace") or [])}
                exp_tools = set(s.get("expected_tools") or [])
                t_recall = (len(used_tools & exp_tools) / len(exp_tools)) if exp_tools else 1.0
                tool_recalls.append(t_recall)

                is_grounded = bool((res.get("grounding") or {}).get("grounded", True))
                if is_grounded:
                    grounded_pass += 1
                else:
                    hallucinations += 1

                case_results.append(
                    {
                        "id": s["id"],
                        "steps_used": res.get("steps_used", 0),
                        "tools_used": sorted(used_tools),
                        "expected_tools": sorted(exp_tools),
                        "tool_recall": round(t_recall, 4),
                        "grounded": is_grounded,
                        "latency_ms": dur_ms,
                    }
                )

            lat_sorted = sorted(latencies_ms)
            p50 = round(statistics.median(lat_sorted), 2) if lat_sorted else 0.0
            p95 = round(lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))], 2) if lat_sorted else 0.0
            n = len(samples) or 1

            return {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "dataset_size": len(samples),
                "corpus_size": len(corpus),
                "top_k": top_k,
                "retrieval_comparison": retrieval_metrics,
                "agent_metrics": {
                    "avg_tool_recall": round(sum(tool_recalls) / n, 4),
                    "avg_steps": round(sum(steps_list) / n, 2),
                    "grounding_pass_rate": round(grounded_pass / n, 4),
                    "hallucination_count": hallucinations,
                    "p50_latency_ms": p50,
                    "p95_latency_ms": p95,
                },
                "cases": case_results,
            }
        finally:
            engine.store.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Hybrid RAG & ReAct Agent offline benchmark")
    parser.add_argument("--dataset", type=Path, default=None)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    report = evaluate_rag_and_agent(args.dataset, top_k=args.top_k, use_live_llm=False)
    out_path = args.out_json or (_repo_root() / "eval" / "rag_eval_report.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    rc = report["retrieval_comparison"]
    am = report["agent_metrics"]
    print(f"Hybrid RAG & ReAct Agent Benchmark (N={report['dataset_size']}, corpus={report['corpus_size']}):")
    for strat in ("bm25", "vector", "hybrid_rrf"):
        m = rc[strat]
        print(
            f"  {strat:10s} | Hit@1={m['hit_at_1']*100:5.1f}% | Recall@{report['top_k']}={m['recall_at_k']*100:5.1f}% | MRR@{report['top_k']}={m['mrr_at_k']:.4f}"
        )
    print(
        f"  ReAct Agent | ToolRecall={am['avg_tool_recall']*100:5.1f}% | AvgSteps={am['avg_steps']:.2f} | Grounding={am['grounding_pass_rate']*100:5.1f}% ({am['hallucination_count']} hallu) | P50={am['p50_latency_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
