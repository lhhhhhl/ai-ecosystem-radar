"""L4 Offline Golden Evaluation Suite & Policy Iteration Benchmark.

Evaluates the end-to-end L1 (Zero-Cost Deterministic Denoiser) -> L2 (Triage + Cross-Source
Clustering + Temporal Memory + Dual-Perspective Attribution) pipeline against 100+ annotated
real-world AI ecosystem change Ground Truth samples.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from radar_agent.l1_mirror.denoiser import L1Denoiser
from radar_agent.l2.llm_client import LIGHT_CALL_EST_COST_USD, STRONG_CALL_EST_COST_USD, DualModelLLMClient
from radar_agent.l2.pipeline import L2AttributionPipeline
from radar_agent.l4.grounding import check_event_grounding
from radar_agent.models.schemas import DiffChunk, EvalReport, EvalSample


def default_dataset_path() -> Path:
    # Walk upwards to find project root /eval/golden_dataset.jsonl
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "eval" / "golden_dataset.jsonl"
        if candidate.exists():
            return candidate
    return Path.cwd() / "eval" / "golden_dataset.jsonl"


def default_hard_cases_path() -> Path:
    return default_dataset_path().parent / "real_world_hard_cases.jsonl"


def load_hard_cases_dataset(path: Path | None = None) -> list[EvalSample]:
    target = path or default_hard_cases_path()
    if not target.exists():
        return []
    samples: list[EvalSample] = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            s = EvalSample.model_validate_json(line)
            if not s.dataset_split or s.dataset_split == "synthetic_golden":
                s.dataset_split = "real_world_hard_cases"
            samples.append(s)
    return samples


def load_golden_dataset(path: Path | None = None) -> list[EvalSample]:
    ds_path = path or default_dataset_path()
    samples: list[EvalSample] = []
    with ds_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            samples.append(EvalSample.model_validate_json(line))
    return samples


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def evaluate_dataset(
    samples: list[EvalSample],
    run_tag: str = "l4-golden-benchmark",
    simhash_threshold: int = 3,
    min_substantive_tokens: int = 4,
    extra_noise_patterns: list[str] | None = None,
    *,
    offline: bool = False,
    disable_l1: bool = False,
    force_strong_triage: bool = False,
    llm_client: DualModelLLMClient | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> EvalReport:
    denoiser = L1Denoiser(
        simhash_threshold=simhash_threshold,
        min_substantive_tokens=min_substantive_tokens,
    )
    client = llm_client or DualModelLLMClient(
        extra_noise_patterns=extra_noise_patterns,
        force_strong_triage=force_strong_triage,
        force_heuristic=offline,
    )
    if offline:
        client.configure(api_key="")
    client.reset_telemetry()
    pipeline = L2AttributionPipeline(llm_client=client)
    is_live_llm = client.live_llm_enabled
    if is_live_llm:
        triage_label = client.strong_model if client.force_strong_triage else client.light_model
        eval_mode = f"live_llm:{triage_label}->{client.strong_model}"
    else:
        eval_mode = "heuristic_fallback"

    noise_samples = [s for s in samples if not s.expected_is_signal]
    signal_samples = [s for s in samples if s.expected_is_signal]

    l1_filtered_total = 0
    l1_noise_filtered = 0
    l1_false_negatives = 0

    tp = fp = tn = fn = 0
    sev_correct = 0
    sev_total = 0
    tier_stats: dict[str, dict[str, int]] = {
        "P0": {"expected": 0, "predicted": 0, "correct": 0},
        "P1": {"expected": 0, "predicted": 0, "correct": 0},
        "P2": {"expected": 0, "predicted": 0, "correct": 0},
    }
    split_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "tp": 0, "fp": 0, "tn": 0, "fn": 0, "l1_filtered": 0, "l1_fn": 0}
    )
    grounding_checked = 0
    hallucination_cases: list[dict[str, Any]] = []

    total_llm_cost = 0.0
    # Baseline cost if L1 did not exist: every sample hits light triage, and non-noise hits strong model
    no_l1_baseline_cost = len(samples) * LIGHT_CALL_EST_COST_USD + len(signal_samples) * STRONG_CALL_EST_COST_USD

    # Track cluster purity/dedup on multi-source signal groups
    expected_cluster_to_pred_events: dict[str, set[str]] = defaultdict(set)
    predicted_signal_event_ids: set[str] = set()
    failure_cases: list[dict[str, Any]] = []
    sample_latencies_ms: list[float] = []

    for idx, sample in enumerate(samples, start=1):
        t0 = time.perf_counter()
        if progress_cb is not None:
            progress_cb(idx, len(samples), sample.sample_id)
        split = sample.dataset_split or "synthetic_golden"
        split_stats[split]["total"] += 1
        chunk = DiffChunk(
            chunk_id=sample.sample_id,
            source_id=sample.source_id,
            source_name=sample.source_name,
            vendor=sample.vendor,
            category=sample.category,
            source_url=sample.source_url,
            chunk_type=sample.chunk_type,
            section_path=sample.section_path,
            change_op=sample.change_op,
            before_text=sample.before_text,
            after_text=sample.after_text,
            structured_diff=sample.structured_diff,
        )

        if sample.expected_is_signal and sample.expected_severity in tier_stats:
            tier_stats[sample.expected_severity]["expected"] += 1

        # Stage L1: Zero-cost deterministic denoise (bypassed when disable_l1=True in ablation)
        if disable_l1:
            checked = chunk.model_copy(
                update={"l1_decision": "PASSED", "l1_reason": "l1_disabled_ablation", "simhash_dist": 64}
            )
        else:
            checked = denoiser.evaluate_chunk(chunk)
        if checked.l1_decision != "PASSED":
            sample_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            l1_filtered_total += 1
            split_stats[split]["l1_filtered"] += 1
            if not sample.expected_is_signal:
                l1_noise_filtered += 1
                tn += 1
                split_stats[split]["tn"] += 1
            else:
                l1_false_negatives += 1
                fn += 1
                split_stats[split]["fn"] += 1
                split_stats[split]["l1_fn"] += 1
                failure_cases.append(
                    {
                        "sample_id": sample.sample_id,
                        "dataset_split": split,
                        "stage": "L1_FALSE_NEGATIVE",
                        "expected_severity": sample.expected_severity,
                        "predicted_severity": "Noise",
                        "reason": f"{checked.l1_decision}: {checked.l1_reason}",
                        "source_id": sample.source_id,
                    }
                )
            continue

        # Stage L2: Light triage -> Clustering -> Temporal Memory -> Tri-Perspective Attribution
        outcome = pipeline.process_chunk(checked)
        sample_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        total_llm_cost += outcome.llm_cost_usd
        pred_is_signal = outcome.event is not None and outcome.triage.severity != "Noise"
        pred_sev = outcome.triage.severity
        if pred_is_signal and pred_sev in tier_stats:
            tier_stats[pred_sev]["predicted"] += 1

        # Grounding / Hallucination verification on newly attributed events
        if outcome.event is not None and not outcome.merged_into_existing:
            grounding_checked += 1
            g_res = check_event_grounding(outcome.event.model_dump(mode="json"))
            if not g_res["grounded"]:
                hallucination_cases.append(
                    {
                        "sample_id": sample.sample_id,
                        "dataset_split": split,
                        "event_title": outcome.event.title,
                        "ungrounded_claims": g_res["ungrounded_claims"],
                    }
                )

        if sample.expected_is_signal and pred_is_signal:
            tp += 1
            split_stats[split]["tp"] += 1
            sev_total += 1
            if pred_sev == sample.expected_severity:
                sev_correct += 1
                if pred_sev in tier_stats:
                    tier_stats[pred_sev]["correct"] += 1
            else:
                failure_cases.append(
                    {
                        "sample_id": sample.sample_id,
                        "dataset_split": split,
                        "stage": "L2_SEVERITY_MISMATCH",
                        "expected_severity": sample.expected_severity,
                        "predicted_severity": pred_sev,
                        "reason": outcome.triage.rationale,
                        "source_id": sample.source_id,
                    }
                )
            if outcome.event is not None:
                predicted_signal_event_ids.add(outcome.event.id)
                if sample.expected_cluster_id:
                    expected_cluster_to_pred_events[sample.expected_cluster_id].add(outcome.event.id)
        elif not sample.expected_is_signal and not pred_is_signal:
            tn += 1
            split_stats[split]["tn"] += 1
        elif not sample.expected_is_signal and pred_is_signal:
            fp += 1
            split_stats[split]["fp"] += 1
            failure_cases.append(
                {
                    "sample_id": sample.sample_id,
                    "dataset_split": split,
                    "stage": "L2_FALSE_POSITIVE",
                    "expected_severity": "Noise",
                    "predicted_severity": pred_sev,
                    "reason": outcome.triage.rationale,
                    "source_id": sample.source_id,
                }
            )
        else:
            fn += 1
            split_stats[split]["fn"] += 1
            failure_cases.append(
                {
                    "sample_id": sample.sample_id,
                    "dataset_split": split,
                    "stage": "L2_FALSE_NEGATIVE",
                    "expected_severity": sample.expected_severity,
                    "predicted_severity": pred_sev,
                    "reason": outcome.triage.rationale,
                    "source_id": sample.source_id,
                }
            )

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    severity_acc = sev_correct / sev_total if sev_total > 0 else 0.0

    l1_denoise_rate = l1_noise_filtered / len(noise_samples) if noise_samples else 0.0
    l1_overall_drop_rate = l1_filtered_total / len(samples) if samples else 0.0

    # Cross-source cluster deduplication rate:
    # Out of all redundant signal mentions (total_multi_source_signals - unique_multi_source_clusters),
    # what fraction were successfully collapsed into a single canonical event?
    cluster_member_counts: dict[str, int] = defaultdict(int)
    for s in signal_samples:
        if s.expected_cluster_id:
            cluster_member_counts[s.expected_cluster_id] += 1

    multi_clusters = {cid: cnt for cid, cnt in cluster_member_counts.items() if cnt > 1}
    redundant_expected = sum(cnt - 1 for cnt in multi_clusters.values())
    redundant_collapsed = 0
    for cid, cnt in multi_clusters.items():
        pred_events = expected_cluster_to_pred_events.get(cid, set())
        if pred_events:
            collapsed = max(0, cnt - len(pred_events))
            redundant_collapsed += collapsed
    cluster_dedup_rate = (redundant_collapsed / redundant_expected) if redundant_expected > 0 else 1.0

    expected_unique_clusters = len({s.expected_cluster_id or s.sample_id for s in signal_samples})
    predicted_unique_clusters = len(predicted_signal_event_ids)

    avg_cost_per_signal = (total_llm_cost / tp) if tp > 0 else 0.0
    cost_savings_pct = (
        max(0.0, (1.0 - total_llm_cost / no_l1_baseline_cost) * 100.0)
        if no_l1_baseline_cost > 0
        else 0.0
    )

    grounding_pass_rate = (
        round((grounding_checked - len(hallucination_cases)) / grounding_checked, 4)
        if grounding_checked > 0
        else 1.0
    )
    dataset_breakdown: dict[str, dict[str, Any]] = {}
    for sp, st in split_stats.items():
        s_tp, s_fp, s_fn = st["tp"], st["fp"], st["fn"]
        s_prec = s_tp / (s_tp + s_fp) if (s_tp + s_fp) > 0 else 1.0
        s_rec = s_tp / (s_tp + s_fn) if (s_tp + s_fn) > 0 else 1.0
        s_f1 = (2 * s_prec * s_rec / (s_prec + s_rec)) if (s_prec + s_rec) > 0 else 0.0
        dataset_breakdown[sp] = {
            "total": st["total"],
            "tp": s_tp,
            "fp": s_fp,
            "tn": st["tn"],
            "fn": s_fn,
            "l1_filtered": st["l1_filtered"],
            "l1_false_negatives": st["l1_fn"],
            "precision": round(s_prec, 4),
            "recall": round(s_rec, 4),
            "f1_score": round(s_f1, 4),
        }

    telemetry = client.telemetry_snapshot()
    avg_latency_ms = round(sum(sample_latencies_ms) / len(sample_latencies_ms), 2) if sample_latencies_ms else 0.0

    return EvalReport(
        run_tag=run_tag,
        generated_at=datetime.now(timezone.utc).isoformat(),
        eval_mode=eval_mode,
        is_live_llm=is_live_llm,
        l1_enabled=not disable_l1,
        force_strong_triage=bool(client.force_strong_triage),
        dataset_size=len(samples),
        noise_sample_count=len(noise_samples),
        signal_sample_count=len(signal_samples),
        l1_filtered_total=l1_filtered_total,
        l1_noise_filtered=l1_noise_filtered,
        l1_false_negatives=l1_false_negatives,
        l1_denoise_rate=round(l1_denoise_rate, 4),
        l1_overall_drop_rate=round(l1_overall_drop_rate, 4),
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1_score=round(f1, 4),
        severity_accuracy=round(severity_acc, 4),
        cluster_dedup_rate=round(cluster_dedup_rate, 4),
        expected_unique_clusters=expected_unique_clusters,
        predicted_unique_clusters=predicted_unique_clusters,
        total_llm_cost_usd=round(total_llm_cost, 6),
        avg_cost_per_valid_signal_usd=round(avg_cost_per_signal, 6),
        cost_savings_vs_no_l1_pct=round(cost_savings_pct, 2),
        confusion_matrix={"TP": tp, "FP": fp, "TN": tn, "FN": fn},
        grounding_pass_rate=grounding_pass_rate,
        hallucination_fail_count=len(hallucination_cases),
        hallucination_cases=hallucination_cases,
        dataset_breakdown=dataset_breakdown,
        p50_latency_ms=_percentile(sample_latencies_ms, 50),
        p95_latency_ms=_percentile(sample_latencies_ms, 95),
        avg_latency_ms=avg_latency_ms,
        total_prompt_tokens=int(telemetry["prompt_tokens"]),
        total_completion_tokens=int(telemetry["completion_tokens"]),
        total_tokens=int(telemetry["total_tokens"]),
        light_llm_calls=int(telemetry["light_calls"]),
        strong_llm_calls=int(telemetry["strong_calls"]),
        live_llm_errors=int(telemetry["live_errors"]),
        live_error_samples=telemetry["error_samples"],
        tier_metrics={
            tier: {
                "expected": float(vals["expected"]),
                "predicted": float(vals["predicted"]),
                "correct": float(vals["correct"]),
                "accuracy": round(vals["correct"] / vals["expected"], 4) if vals["expected"] > 0 else 1.0,
            }
            for tier, vals in tier_stats.items()
        },
        failure_cases=failure_cases,
    )


def save_eval_report(report: EvalReport, output_dir: Path | None = None) -> tuple[Path, Path]:
    out_dir = output_dir or default_dataset_path().parent
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "latest_report.json"
    md_path = out_dir / "latest_report.md"

    json_path.write_text(json.dumps(report.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")

    md = f"""# L4 Offline Golden Evaluation Report (`{report.run_tag}`)

Generated at: `{report.generated_at}`

## Core Metrics Summary

| Metric | Value | Target |
|---|---:|---|
| Ground Truth Dataset Size | **{report.dataset_size}** ({report.signal_sample_count} signals / {report.noise_sample_count} noise) | >= 100 |
| **L1 Zero-Cost Noise Drop Rate** | **{report.l1_denoise_rate * 100:.1f}%** ({report.l1_noise_filtered}/{report.noise_sample_count} noise dropped at $0) | >= 80% |
| L1 False Negatives (Signal Leakage) | **{report.l1_false_negatives}** | 0 |
| **End-to-End Precision** | **{report.precision * 100:.2f}%** | >= 92% |
| **End-to-End Recall** | **{report.recall * 100:.2f}%** | >= 95% |
| **End-to-End F1 Score** | **{report.f1_score * 100:.2f}%** | >= 93% |
| Tier Severity Accuracy (P0/P1/P2) | **{report.severity_accuracy * 100:.2f}%** | >= 90% |
| **Cross-Source Cluster Dedup Rate** | **{report.cluster_dedup_rate * 100:.1f}%** ({report.expected_unique_clusters} expected vs {report.predicted_unique_clusters} predicted) | >= 85% |
| Total LLM Cost (All {report.dataset_size} chunks) | **${report.total_llm_cost_usd:.5f}** | — |
| **Avg Cost per Valid Signal** | **${report.avg_cost_per_valid_signal_usd:.5f} / signal** | < $0.005 |
| Cost Savings vs No-L1 Pipeline | **{report.cost_savings_vs_no_l1_pct:.1f}%** | >= 25% |

## Confusion Matrix

- **TP**: {report.confusion_matrix["TP"]} | **FP**: {report.confusion_matrix["FP"]}
- **TN**: {report.confusion_matrix["TN"]} | **FN**: {report.confusion_matrix["FN"]}

## Failure Cases ({len(report.failure_cases)})

"""
    if not report.failure_cases:
        md += "_None — 0 failure cases on golden dataset._\n"
    else:
        for fc in report.failure_cases[:20]:
            md += f"- `{fc['sample_id']}` [{fc['stage']}] expected={fc['expected_severity']} pred={fc['predicted_severity']} ({fc['reason']})\n"

    md_path.write_text(md, encoding="utf-8")
    return json_path, md_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run L4 Golden Evaluation Suite")
    parser.add_argument("--dataset", type=Path, default=None, help="Path to golden_dataset.jsonl")
    parser.add_argument("--tag", type=str, default="l4-golden-v1", help="Run tag")
    parser.add_argument("--include-flywheel", action="store_true", help="Include feedback_flywheel.jsonl samples")
    args = parser.parse_args()

    if args.include_flywheel:
        from radar_agent.l4.flywheel import load_combined_eval_dataset

        samples = load_combined_eval_dataset(golden_path=args.dataset)
    else:
        samples = load_golden_dataset(args.dataset)
    report = evaluate_dataset(samples, run_tag=args.tag)
    json_path, md_path = save_eval_report(report)

    print(json.dumps(report.model_dump(), ensure_ascii=False, indent=2))
    print(f"\nSaved reports to: {json_path} and {md_path}")


if __name__ == "__main__":
    main()
