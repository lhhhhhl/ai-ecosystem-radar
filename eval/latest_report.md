# L4 Offline Golden Evaluation Report (`l4-workbench-manual`)

Generated at: `2026-12-09T11:19:39.646066+00:00`

## Core Metrics Summary

| Metric | Value | Target |
|---|---:|---|
| Ground Truth Dataset Size | **127** (69 signals / 58 noise) | >= 100 |
| **L1 Zero-Cost Noise Drop Rate** | **81.0%** (47/58 noise dropped at $0) | >= 80% |
| L1 False Negatives (Signal Leakage) | **0** | 0 |
| **End-to-End Precision** | **100.00%** | >= 92% |
| **End-to-End Recall** | **100.00%** | >= 95% |
| **End-to-End F1 Score** | **100.00%** | >= 93% |
| Tier Severity Accuracy (P0/P1/P2) | **97.10%** | >= 90% |
| **Cross-Source Cluster Dedup Rate** | **100.0%** (57 expected vs 57 predicted) | >= 85% |
| Total LLM Cost (All 127 chunks) | **$0.20940** | — |
| **Avg Cost per Valid Signal** | **$0.00303 / signal** | < $0.005 |
| Cost Savings vs No-L1 Pipeline | **34.1%** | >= 25% |

## Confusion Matrix

- **TP**: 69 | **FP**: 0
- **TN**: 58 | **FN**: 0

## Failure Cases (2)

- `rw-004` [L2_SEVERITY_MISMATCH] expected=P0 pred=P2 (常规小版本修复、文档补充或局部参数优化，存档备查。)
- `rw-007` [L2_SEVERITY_MISMATCH] expected=P1 pred=P0 (检测到定价或计费口径变更（幅度约 75.0% / 计费策略变化）。)
