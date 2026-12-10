"""FinOps Billing Impact Engine: 3-Mode Usage Input, Cache/Long-Context/Batch Modeling & Confidence Range."""
from __future__ import annotations

import csv
import io
from typing import Any

WORKLOAD_PRESETS: dict[str, dict[str, Any]] = {
    "chat": {
        "label": "对话 / 客服（输入:输出 ≈ 3:1）",
        "in_out_ratio": 3.0,
    },
    "agent_code": {
        "label": "代码 / Agent（输入:输出 ≈ 10:1）",
        "in_out_ratio": 10.0,
    },
    "rag_long": {
        "label": "长文档 / RAG（输入:输出 ≈ 20:1）",
        "in_out_ratio": 20.0,
    },
}


def reverse_engineer_tokens_from_spend(
    monthly_spend: float,
    spend_currency: str,
    *,
    input_price: float,
    output_price: float | None,
    price_currency: str,
    is_1k_unit: bool,
    workload_preset: str = "agent_code",
    usd_cny_rate: float = 7.2,
) -> tuple[float, float, str]:
    """Converts a monthly spend figure (e.g. ¥20,000/mo) into estimated monthly input/output M Tokens."""
    spend = max(0.0, float(monthly_spend or 0.0))
    fx = max(1.0, float(usd_cny_rate or 7.2))
    preset = WORKLOAD_PRESETS.get(workload_preset, WORKLOAD_PRESETS["agent_code"])
    ratio = float(preset["in_out_ratio"])

    # Normalize spend into the pricing currency
    spend_in_price_ccy = spend
    if spend_currency.upper() == "CNY" and price_currency.upper() == "USD":
        spend_in_price_ccy = spend / fx
    elif spend_currency.upper() == "USD" and price_currency.upper() == "CNY":
        spend_in_price_ccy = spend * fx

    mult = 1000.0 if is_1k_unit else 1.0
    in_per_m = max(0.0, float(input_price)) * mult
    out_per_m = max(0.0, float(output_price if output_price is not None else input_price * 2.0)) * mult

    # spend = out_mtok * (ratio * in_per_m + out_per_m)
    denom = ratio * in_per_m + out_per_m
    if denom <= 0 or spend_in_price_ccy <= 0:
        return 0.0, 0.0, f"按月花费反推（{preset['label']}）"

    out_mtok = round(spend_in_price_ccy / denom, 2)
    in_mtok = round(out_mtok * ratio, 2)
    sym = "¥" if spend_currency.upper() == "CNY" else "$"
    basis = f"按月花费 {sym}{spend:,.0f} 反推（{preset['label']}）"
    return in_mtok, out_mtok, basis


def parse_usage_csv(csv_text: str) -> dict[str, Any]:
    """Parses OpenAI / Anthropic / DeepSeek / LiteLLM usage CSV exports into per-model M Tokens."""
    text = (csv_text or "").strip().lstrip("\ufeff")
    if not text:
        raise ValueError("CSV 内容为空，请上传或粘贴包含 model 与 token 用量的账单文件")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("无法识别 CSV 表头，请确保第一行为列名（如 model, input_tokens, output_tokens）")

    norm_map = {name.strip().lower(): name for name in reader.fieldnames if name}

    def _pick(*candidates: str) -> str | None:
        for cand in candidates:
            if cand in norm_map:
                return norm_map[cand]
        for cand in candidates:
            for k, orig in norm_map.items():
                if cand in k:
                    return orig
        return None

    col_model = _pick("model", "model_id", "model_name", "snapshot_id", "deployment")
    col_in = _pick("input_tokens", "prompt_tokens", "n_context_tokens_total", "input_mtok", "prompt_mtok")
    col_out = _pick("output_tokens", "completion_tokens", "n_generated_tokens_total", "output_mtok", "completion_mtok")
    col_cache = _pick("cached_tokens", "cache_read_tokens", "cache_read_input_tokens", "prompt_tokens_cached")

    if not col_model or not col_in:
        raise ValueError("CSV 缺少必需列：至少需要模型列（model）和输入用量列（input_tokens / prompt_tokens）")

    in_is_mtok = "mtok" in col_in.lower()
    out_is_mtok = bool(col_out and "mtok" in col_out.lower())
    cache_is_mtok = bool(col_cache and "mtok" in col_cache.lower())

    agg: dict[str, dict[str, float]] = {}
    rows_parsed = 0
    total_in_raw = 0.0
    total_cache_raw = 0.0

    for row in reader:
        model = str(row.get(col_model) or "").strip()
        if not model:
            continue
        try:
            in_val = float(str(row.get(col_in) or "0").replace(",", "").strip() or 0.0)
        except ValueError:
            in_val = 0.0
        out_val = 0.0
        if col_out:
            try:
                out_val = float(str(row.get(col_out) or "0").replace(",", "").strip() or 0.0)
            except ValueError:
                out_val = 0.0
        cache_val = 0.0
        if col_cache:
            try:
                cache_val = float(str(row.get(col_cache) or "0").replace(",", "").strip() or 0.0)
            except ValueError:
                cache_val = 0.0

        in_m = in_val if in_is_mtok else in_val / 1_000_000.0
        out_m = out_val if out_is_mtok else out_val / 1_000_000.0
        cache_m = cache_val if cache_is_mtok else cache_val / 1_000_000.0

        entry = agg.setdefault(model, {"in_mtok": 0.0, "out_mtok": 0.0})
        entry["in_mtok"] += max(0.0, in_m)
        entry["out_mtok"] += max(0.0, out_m)
        total_in_raw += max(0.0, in_m)
        total_cache_raw += max(0.0, cache_m)
        rows_parsed += 1

    if not agg:
        raise ValueError("CSV 中未解析到有效的模型用量行")

    usage = [
        {
            "name": model,
            "input_mtok": round(vals["in_mtok"], 3),
            "output_mtok": round(vals["out_mtok"], 3),
        }
        for model, vals in sorted(agg.items(), key=lambda kv: -(kv[1]["in_mtok"] + kv[1]["out_mtok"]))
    ]
    detected_cache_ratio = (
        round(min(0.95, total_cache_raw / total_in_raw), 2)
        if (col_cache and total_in_raw > 0 and total_cache_raw > 0)
        else None
    )
    return {
        "usage": usage,
        "rows_parsed": rows_parsed,
        "models_count": len(usage),
        "detected_cache_hit_ratio": detected_cache_ratio,
    }


def calculate_finops_bill_impact(
    *,
    model_name: str,
    usage_basis: str,
    in_mtok: float,
    out_mtok: float,
    in_old: float,
    in_new: float,
    out_old: float | None,
    out_new: float | None,
    currency: str,
    is_1k_unit: bool,
    cache_hit_ratio: float = 0.0,
    long_context_ratio: float = 0.0,
    batch_ratio: float = 0.0,
    usd_cny_rate: float = 7.2,
    cache_discount_factor: float = 0.25,
    long_context_multiplier: float = 2.0,
    batch_discount_factor: float = 0.5,
) -> dict[str, Any]:
    """Computes FinOps-grade monthly billing impact with cache/long-ctx/batch modeling and confidence range."""
    sym = "¥" if currency == "CNY" else "$"
    unit_label = "千 Tokens" if is_1k_unit else "1M Tokens"
    mult = 1000.0 if is_1k_unit else 1.0
    fx = max(1.0, float(usd_cny_rate or 7.2))

    cache_r = max(0.0, min(0.95, float(cache_hit_ratio or 0.0)))
    long_r = max(0.0, min(1.0, float(long_context_ratio or 0.0)))
    batch_r = max(0.0, min(1.0, float(batch_ratio or 0.0)))

    # Effective multipliers (equal 1.0 when all three FinOps levers are 0 -> exact backward compatibility)
    in_cache_mult = (1.0 - cache_r) + cache_r * cache_discount_factor
    ctx_mult = (1.0 - long_r) + long_r * long_context_multiplier
    batch_mult = (1.0 - batch_r) + batch_r * batch_discount_factor

    def _cost(in_p: float, out_p: float | None, c_mult: float, l_mult: float, b_mult: float) -> float:
        in_part = in_p * in_mtok * mult * c_mult * l_mult * b_mult
        out_part = (out_p * out_mtok * mult * l_mult * b_mult) if out_p is not None else 0.0
        return in_part + out_part

    old_monthly = round(_cost(in_old, out_old, in_cache_mult, ctx_mult, batch_mult), 2)
    new_monthly = round(_cost(in_new, out_new, in_cache_mult, ctx_mult, batch_mult), 2)
    delta = round(new_monthly - old_monthly, 2)
    delta_pct = round(((new_monthly - old_monthly) / old_monthly * 100.0), 1) if old_monthly > 0 else 0.0

    # Confidence interval: conservative vs optimistic (+/-15% usage & cache variance)
    band_a = round(delta * 0.85, 2)
    band_b = round(delta * 1.15, 2)
    delta_low = min(band_a, band_b)
    delta_high = max(band_a, band_b)

    assumptions = [
        f"用量依据：{usage_basis}（月输入 {in_mtok:g}M / 月输出 {out_mtok:g}M Tokens）",
        f"Prompt 缓存命中率：{round(cache_r * 100)}%（命中部分按 {int(cache_discount_factor * 100)}% 折算）",
        f"长上下文 (>128K/200K) 占比：{round(long_r * 100)}%（长上下文按 {long_context_multiplier:g}x 阶梯计价）",
        f"Batch 异步批处理占比：{round(batch_r * 100)}%（批处理按 {int(batch_discount_factor * 100)}% 折算）",
        f"汇率基准：1 USD = {fx:g} CNY",
    ]

    verb = "预计每月节省" if delta < 0 else ("预计每月增加" if delta > 0 else "月账单无变化")
    range_note = f"（估算区间 {sym}{abs(delta_low):,.2f} ~ {sym}{abs(delta_high):,.2f}）" if delta != 0 else ""
    cost_summary = f"{usage_basis}（输入 {in_mtok:g}M / 输出 {out_mtok:g}M Tokens）估算：{verb} {sym}{abs(delta):,.2f}{range_note}"
    est_delta_usd = delta if currency == "USD" else round(delta / fx, 2)

    return {
        "est_delta_usd": est_delta_usd,
        "cost_summary": cost_summary,
        "cost_breakdown": {
            "model": model_name,
            "usage_basis": usage_basis,
            "currency": currency,
            "symbol": sym,
            "unit_label": unit_label,
            "input_old": in_old,
            "input_new": in_new,
            "input_delta_pct": round(((in_new - in_old) / in_old * 100.0), 1) if in_old > 0 else 0.0,
            "output_old": out_old,
            "output_new": out_new,
            "output_delta_pct": round(((out_new - out_old) / out_old * 100.0), 1)
            if (out_old and out_new is not None and out_old > 0)
            else None,
            "monthly_input_mtok": in_mtok,
            "monthly_output_mtok": out_mtok,
            "monthly_old_cost": old_monthly,
            "monthly_new_cost": new_monthly,
            "monthly_delta": delta,
            "monthly_delta_low": delta_low,
            "monthly_delta_high": delta_high,
            "monthly_delta_pct": delta_pct,
            "cache_hit_ratio": cache_r,
            "long_context_ratio": long_r,
            "batch_ratio": batch_r,
            "usd_cny_rate": fx,
            "assumptions": assumptions,
        },
    }
