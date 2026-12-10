"""L3 -> L4 Feedback Flywheel & Deterministic Policy Iteration Engine.

1. Converts online human feedback (👍 accurate / 👎 noise_formatting, severity_too_high,
   severity_too_low, duplicate, attribution_wrong, noise_other) into structured L4 Ground Truth
   regression samples.
2. Runs automated grid search over L1 SimHash & token thresholds to find Pareto-optimal
   zero-cost denoising parameters without causing signal recall regressions (FN = 0).
3. Persists and promotes active L1/L2 policy configurations for hot-reload.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from radar_agent.l4.evaluator import (
    default_dataset_path,
    default_hard_cases_path,
    evaluate_dataset,
    load_golden_dataset,
    load_hard_cases_dataset,
    save_eval_report,
)
from radar_agent.models.schemas import ChangeType, EvalSample, L1Policy, Severity


def default_flywheel_path() -> Path:
    return default_dataset_path().parent / "feedback_flywheel.jsonl"


def default_policy_path() -> Path:
    return default_dataset_path().parent / "active_policy.json"


def load_active_policy(path: Path | None = None) -> L1Policy:
    target = path or default_policy_path()
    if target.exists():
        try:
            return L1Policy.model_validate_json(target.read_text(encoding="utf-8"))
        except Exception:
            pass
    return L1Policy()


def save_active_policy(policy: L1Policy, path: Path | None = None) -> Path:
    target = path or default_policy_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(policy.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def feedback_record_to_eval_sample(record: dict[str, Any]) -> EvalSample | None:
    """Transforms an online feedback item + provenance anchor into an L4 EvalSample."""
    provenance = record.get("provenance") or []
    if not provenance:
        return None
    anchor = provenance[0]
    vote = record.get("vote", "up")
    reason_tag = record.get("reason_tag", "accurate")
    orig_sev: Severity = record.get("severity", "P2")
    orig_ctype: ChangeType = record.get("change_type", "release")

    if vote == "up":
        expected_is_signal = True
        expected_l1_filtered = False
        expected_sev: Severity = orig_sev
        expected_ctype: ChangeType = orig_ctype
    else:
        if reason_tag == "noise_formatting":
            expected_is_signal = False
            expected_l1_filtered = True
            expected_sev = "Noise"
            expected_ctype = "noise"
        elif reason_tag == "noise_other":
            expected_is_signal = False
            expected_l1_filtered = False
            expected_sev = "Noise"
            expected_ctype = "noise"
        elif reason_tag == "severity_too_high":
            expected_is_signal = True
            expected_l1_filtered = False
            downgrade_map: dict[str, Severity] = {"P0": "P1", "P1": "P2", "P2": "P2"}
            expected_sev = downgrade_map.get(orig_sev, "P2")
            expected_ctype = orig_ctype
        elif reason_tag == "severity_too_low":
            expected_is_signal = True
            expected_l1_filtered = False
            upgrade_map: dict[str, Severity] = {"P2": "P1", "P1": "P0", "P0": "P0"}
            expected_sev = upgrade_map.get(orig_sev, "P0")
            expected_ctype = orig_ctype
        else:
            # duplicate / attribution_wrong -> still a valid signal, keep type/severity or cluster id
            expected_is_signal = True
            expected_l1_filtered = False
            expected_sev = orig_sev
            expected_ctype = orig_ctype

    fid = str(record.get("feedback_id") or record.get("id") or anchor.get("chunk_id", "fb"))
    return EvalSample(
        sample_id=f"flywheel-{fid[:12]}",
        source_id=anchor.get("source_id", "unknown-source"),
        source_name=anchor.get("source_name", record.get("vendor", "Unknown")),
        vendor=record.get("vendor", "Unknown"),
        category=record.get("category", "llm_vendor"),
        source_url=anchor.get("source_url", "https://example.com"),
        chunk_type=anchor.get("chunk_type", "markdown_block"),
        section_path=anchor.get("section_path", "General"),
        change_op=anchor.get("change_op", "MODIFIED"),
        before_text=anchor.get("before_excerpt", ""),
        after_text=anchor.get("after_excerpt", ""),
        structured_diff=anchor.get("structured_diff"),
        expected_is_signal=expected_is_signal,
        expected_l1_filtered=expected_l1_filtered,
        expected_severity=expected_sev,
        expected_change_type=expected_ctype,
        expected_cluster_id=f"cluster-{str(record.get('event_id', ''))[:8]}" if reason_tag == "duplicate" else None,
        notes=f"Online feedback ({vote}:{reason_tag}) {record.get('comment', '')}".strip(),
        dataset_split="online_feedback",
    )


def append_flywheel_samples(
    records: list[dict[str, Any]],
    flywheel_path: Path | None = None,
) -> tuple[int, Path]:
    """Persists deduplicated feedback-derived EvalSamples into eval/feedback_flywheel.jsonl."""
    target = flywheel_path or default_flywheel_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    existing_ids: set[str] = set()
    if target.exists():
        for line in target.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    existing_ids.add(json.loads(line)["sample_id"])
                except Exception:
                    pass

    added = 0
    with target.open("a", encoding="utf-8") as fh:
        for rec in records:
            sample = feedback_record_to_eval_sample(rec)
            if sample is None or sample.sample_id in existing_ids:
                continue
            fh.write(sample.model_dump_json() + "\n")
            existing_ids.add(sample.sample_id)
            added += 1

    return added, target


def load_flywheel_samples(path: Path | None = None) -> list[EvalSample]:
    target = path or default_flywheel_path()
    if not target.exists():
        return []
    samples: list[EvalSample] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        samples.append(EvalSample.model_validate_json(line))
    return samples


def load_combined_eval_dataset(
    golden_path: Path | None = None,
    flywheel_path: Path | None = None,
    include_hard_cases: bool = True,
    hard_cases_path: Path | None = None,
) -> list[EvalSample]:
    base = load_golden_dataset(golden_path)
    seen = {s.sample_id for s in base}
    if include_hard_cases:
        hc_target = hard_cases_path or default_hard_cases_path()
        for hc in load_hard_cases_dataset(hc_target):
            if hc.sample_id not in seen:
                base.append(hc)
                seen.add(hc.sample_id)
    for fb_sample in load_flywheel_samples(flywheel_path):
        if not fb_sample.dataset_split or fb_sample.dataset_split == "synthetic_golden":
            fb_sample.dataset_split = "online_feedback"
        if fb_sample.sample_id not in seen:
            base.append(fb_sample)
            seen.add(fb_sample.sample_id)
    return base


def run_policy_grid_search(
    samples: list[EvalSample],
    current_policy: L1Policy | None = None,
) -> dict[str, Any]:
    """Sweeps L1 SimHash & token diff thresholds to identify optimal policy parameters."""
    active = current_policy or L1Policy()
    baseline_rep = evaluate_dataset(
        samples,
        run_tag=f"baseline-s{active.simhash_threshold}-t{active.min_substantive_tokens}",
        simhash_threshold=active.simhash_threshold,
        min_substantive_tokens=active.min_substantive_tokens,
        extra_noise_patterns=active.extra_noise_patterns,
    )
    baseline = {
        "simhash_threshold": active.simhash_threshold,
        "min_substantive_tokens": active.min_substantive_tokens,
        "l1_denoise_rate": baseline_rep.l1_denoise_rate,
        "l1_false_negatives": baseline_rep.l1_false_negatives,
        "precision": baseline_rep.precision,
        "recall": baseline_rep.recall,
        "f1_score": baseline_rep.f1_score,
        "avg_cost_per_valid_signal_usd": baseline_rep.avg_cost_per_valid_signal_usd,
    }

    candidates: list[dict[str, Any]] = []
    for sim_thresh in (2, 3, 4, 5):
        for min_toks in (2, 3, 4, 6):
            rep = evaluate_dataset(
                samples,
                run_tag=f"grid-s{sim_thresh}-t{min_toks}",
                simhash_threshold=sim_thresh,
                min_substantive_tokens=min_toks,
                extra_noise_patterns=active.extra_noise_patterns,
            )
            candidates.append(
                {
                    "simhash_threshold": sim_thresh,
                    "min_substantive_tokens": min_toks,
                    "l1_denoise_rate": rep.l1_denoise_rate,
                    "l1_false_negatives": rep.l1_false_negatives,
                    "precision": rep.precision,
                    "recall": rep.recall,
                    "f1_score": rep.f1_score,
                    "avg_cost_per_valid_signal_usd": rep.avg_cost_per_valid_signal_usd,
                }
            )

    # Prefer zero L1 false negatives first, then highest F1, then highest L1 zero-cost denoise rate, then lowest cost
    candidates.sort(
        key=lambda c: (
            c["l1_false_negatives"] == 0,
            c["f1_score"],
            c["l1_denoise_rate"],
            -c["avg_cost_per_valid_signal_usd"],
        ),
        reverse=True,
    )
    best = candidates[0] if candidates else baseline
    improvements = {
        "f1_delta": round(best["f1_score"] - baseline["f1_score"], 4),
        "l1_denoise_rate_delta": round(best["l1_denoise_rate"] - baseline["l1_denoise_rate"], 4),
        "cost_per_signal_delta": round(
            best["avg_cost_per_valid_signal_usd"] - baseline["avg_cost_per_valid_signal_usd"], 6
        ),
    }
    return {
        "dataset_size": len(samples),
        "baseline": baseline,
        "recommended_policy": best,
        "improvements": improvements,
        "grid_results": candidates,
    }


def run_feedback_flywheel_cycle(
    feedback_records: list[dict[str, Any]],
    golden_path: Path | None = None,
    flywheel_path: Path | None = None,
    policy_path: Path | None = None,
    auto_promote: bool = True,
) -> dict[str, Any]:
    """Executes an end-to-end L3 -> L4 feedback export, combined evaluation, and policy optimization cycle."""
    fw_path = flywheel_path or default_flywheel_path()
    pol_path = policy_path or default_policy_path()

    added_count, saved_fw_path = append_flywheel_samples(feedback_records, flywheel_path=fw_path)
    combined = load_combined_eval_dataset(golden_path=golden_path, flywheel_path=saved_fw_path)
    current_policy = load_active_policy(pol_path)

    search = run_policy_grid_search(combined, current_policy=current_policy)
    best = search["recommended_policy"]

    promoted = False
    active_policy = current_policy
    if auto_promote and best and best.get("l1_false_negatives", 1) == 0:
        active_policy = L1Policy(
            simhash_threshold=int(best["simhash_threshold"]),
            min_substantive_tokens=int(best["min_substantive_tokens"]),
            extra_noise_patterns=list(current_policy.extra_noise_patterns),
            updated_at=datetime.now(timezone.utc).isoformat(),
            source="flywheel_grid_search",
        )
        save_active_policy(active_policy, pol_path)
        promoted = True

    final_report = evaluate_dataset(
        combined,
        run_tag="l4-flywheel-cycle",
        simhash_threshold=active_policy.simhash_threshold,
        min_substantive_tokens=active_policy.min_substantive_tokens,
        extra_noise_patterns=active_policy.extra_noise_patterns,
    )
    out_dir = (golden_path.parent if golden_path else default_dataset_path().parent)
    save_eval_report(final_report, output_dir=out_dir)

    return {
        "added_flywheel_samples": added_count,
        "total_flywheel_samples": len(load_flywheel_samples(saved_fw_path)),
        "combined_dataset_size": len(combined),
        "promoted": promoted,
        "active_policy": active_policy.model_dump(),
        "baseline": search["baseline"],
        "recommended_policy": search["recommended_policy"],
        "improvements": search["improvements"],
        "grid_results": search["grid_results"],
        "report": final_report.model_dump(),
    }
