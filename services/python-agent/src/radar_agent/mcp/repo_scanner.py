"""Repository Model ID & AI SDK Risk Scanner.

Scans a local codebase for hardcoded LLM model identifiers and AI SDK pins,
then cross-references them against AI Ecosystem Radar's deprecation calendar,
recent breaking/pricing events, and horizontal model pricing catalog.
"""
from __future__ import annotations

import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "target",
    "coverage",
    ".idea",
    ".vscode",
}

SCAN_EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".env",
    ".txt",
    ".sh",
    ".ps1",
    ".go",
    ".rs",
    ".java",
    ".kt",
}

SCAN_FILENAMES = {
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "requirements.txt",
    "pyproject.toml",
    "package.json",
    ".env",
    ".env.example",
    ".env.local",
    ".env.production",
}

# Canonical aliases for dated snapshots, legacy IDs, and common provider variants
MODEL_ALIASES: dict[str, str] = {
    "gpt-4-turbo-preview": "gpt-4-turbo",
    "gpt-4-turbo-2024-04-09": "gpt-4-turbo",
    "gpt-4-0125-preview": "gpt-4-turbo",
    "gpt-4-1106-preview": "gpt-4-turbo",
    "gpt-4-vision-preview": "gpt-4-turbo",
    "gpt-4-0613": "gpt-4-turbo",
    "gpt-4o-2024-05-13": "gpt-4o",
    "gpt-4o-2024-08-06": "gpt-4o",
    "gpt-4o-2024-11-20": "gpt-4o",
    "gpt-4o-mini-2024-07-18": "gpt-4o-mini",
    "gpt-4.1-2025-04-14": "gpt-4.1",
    "claude-3-5-sonnet-20241022": "claude-3.5-sonnet",
    "claude-3-5-sonnet-20240620": "claude-3.5-sonnet",
    "claude-3-5-sonnet-latest": "claude-3.5-sonnet",
    "claude-3-5-sonnet": "claude-3.5-sonnet",
    "claude-3-5-haiku-20241022": "claude-3.5-haiku",
    "claude-3-5-haiku-latest": "claude-3.5-haiku",
    "claude-3-5-haiku": "claude-3.5-haiku",
    "claude-sonnet-4-20250514": "claude-sonnet-4",
    "claude-3-opus-20240229": "claude-3-opus",
    "claude-3-sonnet-20240229": "claude-3-sonnet",
    "gemini-2.5-pro-preview": "gemini-2.5-pro",
    "gemini-2.5-flash-preview": "gemini-2.5-flash",
    "gemini-1.5-pro-latest": "gemini-1.5-pro",
    "gemini-1.5-flash-latest": "gemini-1.5-flash",
    "deepseek-v3": "deepseek-chat",
    "deepseek-r1": "deepseek-reasoner",
    "qwen-plus-latest": "qwen-plus",
    "qwen-max-latest": "qwen-max",
    "qwen-flash-latest": "qwen-flash",
    "doubao-1-5-pro": "doubao-1.5-pro",
}

# Well-known legacy/deprecated models that may not always appear in a minimal catalog seed
LEGACY_DEPRECATION_FALLBACKS: dict[str, dict[str, str]] = {
    "gpt-4-turbo": {
        "vendor": "OpenAI",
        "deadline": "2026-09-01",
        "migration_hint": "迁移至 gpt-4.1 或 gpt-4o（输入单价直降 75%+，且支持更长上下文与 Prompt Caching）。",
    },
    "gpt-3.5-turbo": {
        "vendor": "OpenAI",
        "deadline": "Legacy",
        "migration_hint": "建议迁移至 gpt-4o-mini（能力显著提升且单价更低）。",
    },
    "claude-3-opus": {
        "vendor": "Anthropic",
        "deadline": "Legacy",
        "migration_hint": "建议迁移至 claude-sonnet-4 或新一代 Claude 模型以降低延迟与成本。",
    },
    "claude-3-sonnet": {
        "vendor": "Anthropic",
        "deadline": "Deprecated",
        "migration_hint": "建议迁移至 claude-sonnet-4 或 claude-3.5-sonnet。",
    },
    "gemini-1.5-pro": {
        "vendor": "Google",
        "deadline": "Legacy",
        "migration_hint": "建议迁移至 gemini-2.5-pro，推理与隐式缓存成本更优。",
    },
    "gemini-1.0-pro": {
        "vendor": "Google",
        "deadline": "Deprecated",
        "migration_hint": "已停服/废弃，请迁移至 gemini-2.5-flash 或 gemini-2.5-pro。",
    },
}

TRACKED_AI_SDKS: dict[str, str] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google-genai": "Google",
    "google-generativeai": "Google",
    "vllm": "vLLM",
    "litellm": "LiteLLM",
    "langgraph": "LangChain",
    "langchain": "LangChain",
    "langchain-core": "LangChain",
    "mcp": "MCP",
    "ollama": "Ollama",
    "sglang": "SGLang",
    "dify": "Dify",
    "dashscope": "Aliyun Bailian",
    "volcengine-python-sdk": "Volcengine Ark",
}

_DEP_LINE_RE = re.compile(
    r"""^\s*["']?([a-zA-Z0-9][a-zA-Z0-9._-]{1,40})(?:\[[^\]]+\])?\s*([=<>!~^]+\s*[0-9a-zA-Z.*+-]+(?:\s*,\s*[=<>!~^]+\s*[0-9a-zA-Z.*+-]+)?)?"""
)
_PKG_JSON_DEP_RE = re.compile(r'"([@a-zA-Z0-9/_-]+)"\s*:\s*"([^"]+)"')


def _is_test_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lower()
    parts = norm.split("/")
    filename = parts[-1]
    return (
        any(p in ("tests", "test", "__tests__", "fixtures", "eval", "mocks") for p in parts[:-1])
        or filename.startswith("test_")
        or filename.endswith(("_test.py", ".test.ts", ".test.js", ".spec.ts", ".spec.js"))
    )


def _should_scan_file(path: Path) -> bool:
    name = path.name
    if name in SCAN_FILENAMES or name.startswith(".env."):
        return True
    return path.suffix.lower() in SCAN_EXTENSIONS


def _build_model_regex(catalog: list[dict[str, Any]]) -> tuple[re.Pattern[str], dict[str, str]]:
    """Build boundary-safe regex matching catalog model IDs and known aliases."""
    token_to_canonical: dict[str, str] = {}
    for m in catalog:
        mid = str(m.get("model_id") or "").strip().lower()
        if len(mid) >= 4:
            token_to_canonical[mid] = mid
    for legacy_id in LEGACY_DEPRECATION_FALLBACKS:
        token_to_canonical.setdefault(legacy_id.lower(), legacy_id.lower())
    for alias, canonical in MODEL_ALIASES.items():
        token_to_canonical[alias.lower()] = canonical.lower()

    # Sort longest first so "gpt-4o-mini" matches before "gpt-4o" and "gpt-4-turbo-preview" before "gpt-4-turbo"
    patterns = sorted(token_to_canonical.keys(), key=len, reverse=True)
    escaped = "|".join(re.escape(p) for p in patterns)
    regex = re.compile(rf"(?<![a-zA-Z0-9_.-])({escaped})(?![a-zA-Z0-9_.-])", re.IGNORECASE)
    return regex, token_to_canonical


def _extract_sdk_pins(rel_path: str, content: str) -> list[dict[str, Any]]:
    """Extract AI framework / SDK dependency pins from manifest files."""
    name = Path(rel_path).name.lower()
    pins: list[dict[str, Any]] = []
    if name == "package.json":
        for lineno, line in enumerate(content.splitlines(), start=1):
            m = _PKG_JSON_DEP_RE.search(line)
            if not m:
                continue
            pkg = m.group(1).lower().lstrip("@")
            pkg_short = pkg.split("/")[-1]
            if pkg_short in TRACKED_AI_SDKS:
                pins.append(
                    {
                        "package": m.group(1),
                        "vendor": TRACKED_AI_SDKS[pkg_short],
                        "version_spec": m.group(2),
                        "file": rel_path,
                        "line": lineno,
                    }
                )
        return pins

    if name in ("requirements.txt", "pyproject.toml") or name.startswith("requirements"):
        for lineno, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = _DEP_LINE_RE.match(stripped)
            if not m:
                continue
            pkg = m.group(1).lower()
            spec = (m.group(2) or "").strip()
            if pkg in TRACKED_AI_SDKS and (spec or name.startswith("requirements")):
                pins.append(
                    {
                        "package": pkg,
                        "vendor": TRACKED_AI_SDKS[pkg],
                        "version_spec": spec or "unpinned",
                        "file": rel_path,
                        "line": lineno,
                    }
                )
    return pins


def _infer_vendor_from_model_id(model_id: str) -> str:
    m = model_id.lower()
    if m.startswith(("gpt-", "o1", "o3", "o4", "chatgpt-")):
        return "OpenAI"
    if m.startswith("claude-"):
        return "Anthropic"
    if m.startswith("gemini-"):
        return "Google"
    if m.startswith("deepseek-"):
        return "DeepSeek"
    if m.startswith("qwen"):
        return "Aliyun Bailian"
    if m.startswith("doubao"):
        return "Volcengine Ark"
    if m.startswith("glm"):
        return "Zhipu AI"
    if m.startswith(("kimi", "moonshot")):
        return "Moonshot"
    if m.startswith("mistral"):
        return "Mistral"
    return "Unknown"


def _render_audit_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        f"# AI Ecosystem Radar — 代码库模型与依赖风险体检报告",
        "",
        f"- **扫描路径**：`{report['repo_path']}`",
        f"- **扫描文件数**：`{summary['scanned_files']}` 份（命中模型 `{summary['models_found']}` 个、AI SDK `{summary['sdks_found']}` 个）",
        f"- **风险汇总**：🔴 紧急下线/废弃 `{summary['critical_count']}` ｜ 🟡 变更/可降本优化 `{summary['warning_count']}` ｜ 🟢 正常 `{summary['info_count']}`",
    ]
    if summary.get("max_monthly_savings_usd", 0) > 0:
        u = report["usage_assumptions"]
        lines.append(
            f"- **潜在月度降本空间**（按每模型 `{u['in_mtok']}M` 输入 / `{u['out_mtok']}M` 输出 / `{int(u['cache_hit_ratio'] * 100)}%` 缓存估算）：最高约 **`${summary['max_monthly_savings_usd']:.2f}/月`**"
        )
    lines.append("")

    if not report["findings"]:
        lines.append("_未在当前仓库的非忽略文件中检出已知大模型 ID。_")
    else:
        lines.append("## 1. 检出模型与风险明细")
        lines.append("")
        lines.append("| 风险等级 | 模型 ID | 厂商 | 命中位置 (非测试/测试) | 风险说明与迁移/降本建议 |")
        lines.append("|---|---|---|---|---|")
        badge_map = {"CRITICAL": "🔴 紧急", "WARNING": "🟡 关注", "INFO": "🟢 正常"}
        for item in report["findings"]:
            locs = item["locations"][:3]
            loc_str = ", ".join(f"`{l['file']}:{l['line']}`" for l in locs)
            if len(item["locations"]) > 3:
                loc_str += f" 等共 {len(item['locations'])} 处"
            notes = []
            if item.get("deprecation"):
                dep = item["deprecation"]
                dl = dep.get("deadline") or "待明确"
                notes.append(f"下线截止 `{dl}`：{dep.get('migration_hint') or '建议尽快迁移'}")
            if item.get("related_events"):
                ev = item["related_events"][0]
                notes.append(f"关联动态 [{ev['severity']}] {ev['title']}")
            if item.get("cheaper_alternatives"):
                alt = item["cheaper_alternatives"][0]
                if alt.get("monthly_savings_usd", 0) > 0:
                    notes.append(
                        f"同档位替代 `{alt['model_id']}` 预计月省 `${alt['monthly_savings_usd']:.2f}` (-{alt['savings_pct']}%)"
                    )
            if not notes:
                notes.append("当前状态正常，暂未命中下线或高危告警。")
            lines.append(
                f"| {badge_map.get(item['risk_level'], item['risk_level'])} | `{item['model_id']}` | {item['vendor']} | {loc_str} | {'；'.join(notes)} |"
            )

    if report["sdk_dependencies"]:
        lines.extend(["", "## 2. 检出 AI SDK / 框架依赖", ""])
        lines.append("| 依赖包 | 归属生态 | 版本约束 | 所在文件 | 关联近期动态 |")
        lines.append("|---|---|---|---|---|")
        for dep in report["sdk_dependencies"]:
            ev_text = (
                f"[{dep['related_events'][0]['severity']}] {dep['related_events'][0]['title']}"
                if dep.get("related_events")
                else "暂无高优破坏性告警"
            )
            lines.append(
                f"| `{dep['package']}` | {dep['vendor']} | `{dep['version_spec']}` | `{dep['file']}:{dep['line']}` | {ev_text} |"
            )

    return "\n".join(lines) + "\n"


def scan_repository_models(
    repo_path: str | Path,
    *,
    catalog: list[dict[str, Any]],
    deprecations: dict[str, Any],
    events: list[dict[str, Any]],
    compare_fn: Any = None,
    in_mtok: float = 200.0,
    out_mtok: float = 50.0,
    cache_hit_ratio: float = 0.3,
    include_tests: bool = True,
    max_files: int = 400,
    max_file_bytes: int = 256 * 1024,
) -> dict[str, Any]:
    """Scan a repository directory for LLM models & AI SDK pins and enrich with Radar intelligence."""
    root = Path(repo_path).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"Repository path does not exist: {root}")
    if not root.is_dir():
        raise ValueError(f"Repository path must be a directory: {root}")

    model_regex, token_to_canonical = _build_model_regex(catalog)
    catalog_by_id = {str(m.get("model_id", "")).lower(): m for m in catalog}

    # Index deprecation calendar items by entity/model name
    dep_by_model: dict[str, dict[str, Any]] = {}
    for item in deprecations.get("items") or []:
        ent = str(item.get("entity") or "").strip().lower()
        if ent:
            dep_by_model[ent] = item
    for m in catalog:
        if m.get("status") == "deprecated":
            mid = str(m["model_id"]).lower()
            dep_by_model.setdefault(
                mid,
                {
                    "vendor": m.get("vendor", ""),
                    "entity": mid,
                    "deadline": m.get("deprecation_date") or "Deprecated",
                    "days_remaining": None,
                    "traffic_light": "RED",
                    "migration_hint": "该模型在目录中已标记废弃，建议评估同档位替代模型。",
                },
            )

    matches_by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sdk_pins: list[dict[str, Any]] = []
    scanned_files = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            if scanned_files >= max_files:
                break
            fpath = Path(dirpath) / fname
            if not _should_scan_file(fpath):
                continue
            try:
                if fpath.stat().st_size > max_file_bytes:
                    continue
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            rel_path = str(fpath.relative_to(root)).replace("\\", "/")
            is_test = _is_test_path(rel_path)
            if is_test and not include_tests:
                continue
            scanned_files += 1

            sdk_pins.extend(_extract_sdk_pins(rel_path, content))

            for lineno, line in enumerate(content.splitlines(), start=1):
                if not line.strip():
                    continue
                seen_on_line: set[str] = set()
                for m in model_regex.finditer(line):
                    raw_tok = m.group(1)
                    canonical = token_to_canonical.get(raw_tok.lower(), raw_tok.lower())
                    if canonical in seen_on_line:
                        continue
                    seen_on_line.add(canonical)
                    matches_by_model[canonical].append(
                        {
                            "file": rel_path,
                            "line": lineno,
                            "matched_text": raw_tok,
                            "in_test_file": is_test,
                            "snippet": line.strip()[:140],
                        }
                    )
        if scanned_files >= max_files:
            break

    findings: list[dict[str, Any]] = []
    critical_count = 0
    warning_count = 0
    info_count = 0
    max_monthly_savings = 0.0

    for model_id, locations in sorted(matches_by_model.items()):
        cat_entry = catalog_by_id.get(model_id)
        legacy_dep = LEGACY_DEPRECATION_FALLBACKS.get(model_id)
        dep_info = dep_by_model.get(model_id)
        if dep_info is None and legacy_dep is not None:
            dep_info = {
                "vendor": legacy_dep["vendor"],
                "entity": model_id,
                "deadline": legacy_dep["deadline"],
                "days_remaining": None,
                "traffic_light": "RED",
                "migration_hint": legacy_dep["migration_hint"],
            }

        vendor = (
            (cat_entry or {}).get("vendor")
            or (dep_info or {}).get("vendor")
            or _infer_vendor_from_model_id(model_id)
        )

        # Match active Radar events that directly affect this model:
        # for deprecations, only check primary entity or title so recommended replacement targets aren't falsely flagged.
        related_events = []
        for ev in events:
            ents = [str(e).lower() for e in (ev.get("entities") or [])]
            title_l = str(ev.get("title", "")).lower()
            is_dep_ev = ev.get("change_type") == "deprecation"
            primary_ent = ents[0] if ents else ""
            matched = (model_id == primary_ent or model_id in title_l) if is_dep_ev else (model_id in ents or model_id in title_l)
            if matched:
                related_events.append(
                    {
                        "id": ev.get("id", ""),
                        "severity": ev.get("severity", ""),
                        "change_type": ev.get("change_type", ""),
                        "title": ev.get("title", ""),
                        "summary": ev.get("summary", ""),
                        "action_deadline": ev.get("action_deadline", ""),
                    }
                )

        cheaper_alternatives: list[dict[str, Any]] = []
        est_monthly_cost_usd: float | None = None
        if compare_fn is not None and cat_entry is not None:
            cmp_res = compare_fn(
                model_id,
                in_mtok=in_mtok,
                out_mtok=out_mtok,
                cache_hit_ratio=cache_hit_ratio,
                same_tier_only=True,
            )
            if cmp_res.get("target"):
                est_monthly_cost_usd = cmp_res["target"].get("est_monthly_cost_usd")
            for alt in (cmp_res.get("alternatives") or [])[:3]:
                if float(alt.get("monthly_savings_usd") or 0.0) > 0:
                    cheaper_alternatives.append(
                        {
                            "model_id": alt["model_id"],
                            "vendor": alt["vendor"],
                            "est_monthly_cost_usd": alt["est_monthly_cost_usd"],
                            "monthly_savings_usd": alt["monthly_savings_usd"],
                            "savings_pct": alt["savings_pct"],
                        }
                    )

        has_prod_usage = any(not loc["in_test_file"] for loc in locations)
        has_breaking_or_p0 = any(
            ev["severity"] == "P0" or ev["change_type"] in ("deprecation", "breaking_change", "security")
            for ev in related_events
        )
        top_savings = cheaper_alternatives[0]["monthly_savings_usd"] if cheaper_alternatives else 0.0

        if dep_info is not None:
            risk_level = "CRITICAL"
            critical_count += 1
        elif has_breaking_or_p0 or top_savings >= 100.0:
            risk_level = "WARNING"
            warning_count += 1
        else:
            risk_level = "INFO"
            info_count += 1

        if has_prod_usage and top_savings > max_monthly_savings:
            max_monthly_savings = round(top_savings, 2)

        findings.append(
            {
                "model_id": model_id,
                "vendor": vendor,
                "risk_level": risk_level,
                "prod_reference_count": sum(1 for loc in locations if not loc["in_test_file"]),
                "test_reference_count": sum(1 for loc in locations if loc["in_test_file"]),
                "est_monthly_cost_usd": est_monthly_cost_usd,
                "deprecation": dep_info,
                "related_events": related_events[:3],
                "cheaper_alternatives": cheaper_alternatives,
                "locations": locations[:20],
            }
        )

    risk_rank = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
    findings.sort(key=lambda x: (risk_rank.get(x["risk_level"], 9), -x["prod_reference_count"], x["model_id"]))

    # Enrich SDK dependency pins with matching events
    enriched_sdks: list[dict[str, Any]] = []
    for pin in sdk_pins:
        pkg_l = pin["package"].lower()
        vendor_l = pin["vendor"].lower()
        rel_evs = []
        for ev in events:
            ev_v = str(ev.get("vendor", "")).lower()
            blob = f"{ev.get('title', '')} {ev.get('summary', '')}".lower()
            if pkg_l in blob or (vendor_l and vendor_l == ev_v and ev.get("change_type") in ("breaking_change", "deprecation", "security")):
                rel_evs.append(
                    {
                        "id": ev.get("id", ""),
                        "severity": ev.get("severity", ""),
                        "change_type": ev.get("change_type", ""),
                        "title": ev.get("title", ""),
                    }
                )
        enriched_sdks.append({**pin, "related_events": rel_evs[:2]})

    overall_risk = "CRITICAL" if critical_count > 0 else ("WARNING" if warning_count > 0 else "OK")
    report = {
        "repo_path": str(root),
        "overall_risk": overall_risk,
        "summary": {
            "scanned_files": scanned_files,
            "models_found": len(findings),
            "sdks_found": len(enriched_sdks),
            "critical_count": critical_count,
            "warning_count": warning_count,
            "info_count": info_count,
            "prod_critical_count": sum(
                1 for f in findings if f["risk_level"] == "CRITICAL" and f["prod_reference_count"] > 0
            ),
            "max_monthly_savings_usd": max_monthly_savings,
        },
        "usage_assumptions": {
            "in_mtok": in_mtok,
            "out_mtok": out_mtok,
            "cache_hit_ratio": cache_hit_ratio,
        },
        "findings": findings,
        "sdk_dependencies": enriched_sdks,
    }
    report["markdown_report"] = _render_audit_markdown(report)
    return report
