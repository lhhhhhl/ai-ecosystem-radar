"""Local L0 Snapshot Collector (ETag/304 conditional requests, HTML/GitHub normalization, and offline simulator)."""
from __future__ import annotations

import hashlib
import os
import re
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml
from bs4 import BeautifulSoup

from radar_agent.gateway.store import LocalSQLiteStore
from radar_agent.models.schemas import DiffChunk


POPULAR_SOURCE_PRESETS: list[dict[str, Any]] = [
    {
        "target": "openai/openai-python",
        "name": "OpenAI Python SDK Releases",
        "vendor": "OpenAI",
        "category": "oss_framework",
        "description": "实时跟踪 OpenAI 官方 SDK 新版 API 与破坏性变更",
    },
    {
        "target": "anthropics/anthropic-sdk-python",
        "name": "Anthropic Python SDK Releases",
        "vendor": "Anthropic",
        "category": "oss_framework",
        "description": "跟踪 Claude SDK、Prompt Caching 与 Tool Use 更新",
    },
    {
        "target": "sgl-project/sglang",
        "name": "SGLang Releases",
        "vendor": "SGLang",
        "category": "oss_framework",
        "description": "高性能大模型推理引擎版本发布与性能参数更新",
    },
    {
        "target": "huggingface/transformers",
        "name": "HuggingFace Transformers Releases",
        "vendor": "HuggingFace",
        "category": "oss_framework",
        "description": "主流开源模型支持与推理接口变更",
    },
    {
        "target": "n8n-io/n8n",
        "name": "n8n Workflow Automation Releases",
        "vendor": "n8n",
        "category": "ai_product",
        "description": "AI Agent 工作流编排与节点集成更新",
    },
    {
        "target": "https://openai.com/news/rss.xml",
        "name": "OpenAI Official News RSS",
        "vendor": "OpenAI",
        "category": "llm_vendor",
        "source_type": "rss_feed",
        "description": "OpenAI 官方公告与新模型发布订阅",
    },
    {
        "target": "https://huggingface.co/blog/feed.xml",
        "name": "HuggingFace Official Blog RSS",
        "vendor": "HuggingFace",
        "category": "oss_framework",
        "source_type": "rss_feed",
        "description": "开源模型、基准评测与推理优化技术博客",
    },
    {
        "target": "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md",
        "name": "Claude Code CHANGELOG.md",
        "vendor": "Anthropic",
        "category": "ai_product",
        "source_type": "markdown_raw",
        "description": "直连官方 Markdown Changelog，实时跟踪新特性与变更",
    },
]


def default_sources_config_path() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "configs" / "sources.yaml"
        if candidate.exists():
            return candidate
    return Path.cwd() / "configs" / "sources.yaml"


def load_sources_config(path: Path | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cfg_path = path or default_sources_config_path()
    if not cfg_path.exists():
        return {}, []
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return data.get("defaults", {}), data.get("sources", [])


def default_source_packs_path() -> Path:
    return default_sources_config_path().parent / "source_packs.yaml"


def load_source_packs(path: Path | None = None) -> list[dict[str, Any]]:
    """Loads curated domain source packs and expands shorthand repo entries into full source dicts."""
    pack_path = path or default_source_packs_path()
    if not pack_path.exists():
        return []
    raw = yaml.safe_load(pack_path.read_text(encoding="utf-8")) or {}
    packs_out: list[dict[str, Any]] = []
    for p in raw.get("packs") or []:
        normalized_sources: list[dict[str, Any]] = []
        for s in p.get("sources") or []:
            repo = str(s.get("repo") or "").strip()
            stype = str(s.get("source_type") or "github_releases")
            url = str(s.get("url") or "").strip()
            if not url and repo:
                if stype == "github_regression_issues":
                    url = f"https://api.github.com/repos/{repo}/issues?state=open&sort=comments&direction=desc&per_page=8"
                else:
                    url = f"https://api.github.com/repos/{repo}/releases"
            normalized_sources.append(
                {
                    "id": str(s["id"]),
                    "name": str(s["name"]),
                    "vendor": str(s.get("vendor") or (repo.split("/")[0] if repo else "AI")),
                    "category": str(s.get("category") or "oss_framework"),
                    "tier": int(s.get("tier", 2)),
                    "source_type": stype,
                    "url": url,
                    "fallback_url": str(s.get("fallback_url") or ""),
                    "repo": repo,
                    "poll_interval_minutes": int(s.get("poll_interval_minutes", 120)),
                    "headless_fallback": bool(s.get("headless_fallback", False)),
                    "noise_selectors": s.get("noise_selectors") or ["nav", "header", "footer"],
                    "keywords_boost": s.get("keywords_boost") or ["breaking", "deprecated", "pricing", "release"],
                }
            )
        packs_out.append(
            {
                "id": str(p["id"]),
                "name": str(p["name"]),
                "description": str(p.get("description") or ""),
                "icon": str(p.get("icon") or "radio"),
                "sources": normalized_sources,
            }
        )
    return packs_out


def _looks_like_js_challenge(raw_html: str, parsed_md: str) -> bool:
    """Detects Cloudflare / WAF / SPA shell responses that should trigger fallback_url."""
    low = (raw_html or "")[:6000].lower()
    challenge_markers = (
        "just a moment...",
        "enable javascript and cookies to continue",
        "checking your browser before accessing",
        "cf-browser-verification",
        "challenge-platform",
        "attention required! | cloudflare",
        "please enable javascript to view this page",
    )
    if any(m in low for m in challenge_markers) and len(parsed_md.strip()) < 600:
        return True
    return len(parsed_md.strip()) < 80


def _html_to_normalized_markdown(raw_html: str, noise_selectors: list[str]) -> str:
    soup = BeautifulSoup(raw_html, "html.parser")
    # Some public docs include a complete Markdown version for non-JS clients.
    if (pre := soup.select_one("noscript > pre")) and re.search(r"(?m)^# ", pre.get_text()):
        return _public_markdown(pre.get_text())
    for tag_name in ("script", "style", "noscript", "svg"):
        for el in soup.find_all(tag_name):
            el.decompose()
    for sel in noise_selectors:
        try:
            for el in soup.select(sel):
                el.decompose()
        except Exception:
            pass

    # Prefer the article to site navigation. Some docs serve Markdown inside a single pre.
    soup = soup.select_one(".doc-article-content, [itemprop=articleBody]") or soup.find("main") or soup
    if not soup.find(["h1", "h2", "p", "table"]) and (pre := soup.find("pre")):
        return _public_markdown(pre.get_text())
    lines: list[str] = []
    for node in soup.select("h1, h2, h3, h4, p, li, table, [id^='pricing-row-'], [role=row]"):
        if node.get("role") == "row" and node.find_parent("table"):
            continue
        if node.name in ("p", "li") and node.find_parent(["table", "li"]) is not None:
            continue
        if node.name in ("h1", "h2", "h3", "h4"):
            lvl = int(node.name[1])
            txt = re.sub(r"\s+", " ", node.get_text(" ", strip=True))
            if txt:
                lines.append(f"{'#' * lvl} {txt}")
        elif node.get("role") == "row" or node.get("id", "").startswith("pricing-row-"):
            # Grid-based price lists have no <table>. Keep model, time bands and rates together.
            cells = [el.get_text(" ", strip=True) for el in node.find_all(recursive=False)]
            lines.append("| " + " | ".join(cells) + " |")
        elif node.name == "table":
            for tr in node.find_all("tr"):
                cells = [re.sub(r"\s+", " ", td.get_text(" ", strip=True)) for td in tr.find_all(["th", "td"])]
                if any(cells):
                    lines.append("| " + " | ".join(cells) + " |")
        else:
            txt = re.sub(r"\s+", " ", node.get_text(" ", strip=True))
            if txt and len(txt) > 3:
                lines.append(txt)
    return "\n".join(lines)


def _public_markdown(text: str) -> str:
    """Strip documentation tooling metadata and retain prices embedded in HTML tables."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    text = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S).lstrip()
    text = re.sub(r"\A> ## (?:Documentation Index|AI Agent Context)\n(?:>[^\n]*\n)*", "", text)
    text = re.sub(r"<table\b[^>]*>.*?</table>", lambda m: _html_to_normalized_markdown(m[0], []),
                  text, flags=re.I | re.S)
    text = re.sub(r"(?:<br\s*/?>)+", " ", text, flags=re.I)
    return re.sub(r"[ \t]{2,}", " ", text.replace(r"\-", "-")).strip()


def _github_json_to_markdown(raw_json: str) -> str:
    import json

    releases = json.loads(raw_json)
    if not isinstance(releases, list):
        return raw_json[:4000]
    parts: list[str] = []
    for rel in releases:
        tag = rel.get("tag_name") or rel.get("name") or "release"
        published = rel.get("published_at") or ""
        body = (rel.get("body") or "").strip()
        parts.append(f"## {tag} ({published[:10]})\n{body}")
    return "\n\n".join(parts)


TRACKED_CATALOG_PREFIXES = (
    "gpt-4o", "gpt-4.1", "gpt-4-turbo", "gpt-5", "o3", "o4-mini",
    "claude-3-5-sonnet", "claude-3.5-sonnet", "claude-3-7-sonnet", "claude-sonnet-4", "claude-opus-4", "claude-3-5-haiku",
    "deepseek-chat", "deepseek-reasoner", "deepseek/deepseek-chat", "deepseek/deepseek-reasoner",
    "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash",
    "qwen-plus", "qwen-max", "qwen3", "doubao", "glm-4", "mistral-large",
)


def _infer_vendor_from_model(model_id: str, provider: str = "") -> str:
    low = f"{provider} {model_id}".lower()
    if "openai" in low or low.startswith(("gpt-", "o1", "o3", "o4")):
        return "OpenAI"
    if "anthropic" in low or "claude" in low:
        return "Anthropic"
    if "deepseek" in low:
        return "DeepSeek"
    if "google" in low or "gemini" in low:
        return "Google"
    if "qwen" in low or "aliyun" in low or "dashscope" in low:
        return "Aliyun Bailian"
    if "doubao" in low or "volcengine" in low or "bytedance" in low:
        return "Volcengine Ark"
    if "glm" in low or "zhipu" in low:
        return "Zhipu AI"
    if "mistral" in low:
        return "Mistral"
    return (provider or model_id.split("/")[0] or "Unknown").capitalize()


def _infer_tier_class(model_id: str, input_per_mtok: float) -> str:
    low = model_id.lower()
    if any(k in low for k in ("o3", "o1", "reasoner", "r1", "thinking", "z1")):
        return "reasoning"
    if any(k in low for k in ("mini", "flash", "haiku", "turbo", "lite")) or input_per_mtok <= 0.6:
        return "fast_economy"
    return "flagship"


def parse_litellm_pricing_json(raw_json: str, source_id: str = "litellm-model-prices") -> tuple[str, list[dict[str, Any]]]:
    """Parses LiteLLM model_prices_and_context_window.json into Markdown + structured catalog entries."""
    import json

    data = json.loads(raw_json)
    if not isinstance(data, dict):
        return "", []
    records: list[dict[str, Any]] = []
    lines = ["## LiteLLM Global Model Pricing Snapshot"]
    seen: set[str] = set()
    for model_id, info in data.items():
        if model_id == "sample_spec" or not isinstance(info, dict):
            continue
        low = model_id.lower()
        if not any(low == p or low.startswith(p) for p in TRACKED_CATALOG_PREFIXES):
            continue
        in_tok = info.get("input_cost_per_token")
        out_tok = info.get("output_cost_per_token")
        if not isinstance(in_tok, (int, float)) or not isinstance(out_tok, (int, float)):
            continue
        norm_id = model_id.split("/")[-1].lower()
        if norm_id in seen:
            continue
        seen.add(norm_id)
        in_m = round(float(in_tok) * 1_000_000, 4)
        out_m = round(float(out_tok) * 1_000_000, 4)
        cache_tok = info.get("cache_read_input_token_cost")
        cache_m = round(float(cache_tok) * 1_000_000, 4) if isinstance(cache_tok, (int, float)) else None
        ctx = int(info.get("max_input_tokens") or info.get("max_tokens") or 128000)
        vendor = _infer_vendor_from_model(model_id, str(info.get("litellm_provider") or ""))
        dep_date = str(info.get("deprecation_date") or "")
        status = "deprecated" if dep_date else "active"
        records.append(
            {
                "model_id": norm_id,
                "vendor": vendor,
                "display_name": model_id,
                "tier_class": _infer_tier_class(norm_id, in_m),
                "input_per_mtok": in_m,
                "output_per_mtok": out_m,
                "cache_read_per_mtok": cache_m,
                "context_window": ctx,
                "currency": "USD",
                "status": status,
                "deprecation_date": dep_date,
                "source_id": source_id,
            }
        )
        cache_str = f" | Cache ${cache_m}/1M" if cache_m is not None else ""
        lines.append(f"| {norm_id} | {vendor} | ${in_m} / 1M | ${out_m} / 1M{cache_str} | {ctx} ctx |")
    return "\n".join(lines), records


def parse_openrouter_models_json(raw_json: str, source_id: str = "openrouter-models-catalog") -> tuple[str, list[dict[str, Any]]]:
    """Parses OpenRouter /api/v1/models JSON into Markdown + structured catalog entries."""
    import json

    payload = json.loads(raw_json)
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return "", []
    records: list[dict[str, Any]] = []
    lines = ["## OpenRouter Live Model Catalog"]
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "")
        norm_id = mid.split("/")[-1].lower()
        if not norm_id or norm_id in seen:
            continue
        if not any(norm_id == p or norm_id.startswith(p) for p in TRACKED_CATALOG_PREFIXES):
            continue
        pricing = item.get("pricing") or {}
        try:
            in_m = round(float(pricing.get("prompt", 0)) * 1_000_000, 4)
            out_m = round(float(pricing.get("completion", 0)) * 1_000_000, 4)
        except (TypeError, ValueError):
            continue
        if in_m <= 0 and out_m <= 0:
            continue
        seen.add(norm_id)
        ctx = int(item.get("context_length") or 128000)
        vendor = _infer_vendor_from_model(mid)
        records.append(
            {
                "model_id": norm_id,
                "vendor": vendor,
                "display_name": str(item.get("name") or mid),
                "tier_class": _infer_tier_class(norm_id, in_m),
                "input_per_mtok": in_m,
                "output_per_mtok": out_m,
                "cache_read_per_mtok": None,
                "context_window": ctx,
                "currency": "USD",
                "status": "active",
                "deprecation_date": "",
                "source_id": source_id,
            }
        )
        lines.append(f"| {norm_id} | {vendor} | ${in_m} / 1M | ${out_m} / 1M | {ctx} ctx |")
    return "\n".join(lines), records


def _github_regression_issues_to_markdown(raw_json: str) -> str:
    """Parses Layer-4 GitHub high-comment regression/bug issues into Markdown sections."""
    import json

    issues = json.loads(raw_json)
    if not isinstance(issues, list):
        return ""
    parts: list[str] = []
    for iss in issues:
        if not isinstance(iss, dict) or "pull_request" in iss:
            continue
        num = iss.get("number", "")
        title = (iss.get("title") or "").strip()
        comments = int(iss.get("comments") or 0)
        labels = [str(lb.get("name") or "") for lb in (iss.get("labels") or []) if isinstance(lb, dict)]
        url = iss.get("html_url") or ""
        body = re.sub(r"\s+", " ", (iss.get("body") or "")).strip()[:600]
        label_str = f" [{', '.join(labels[:4])}]" if labels else ""
        parts.append(
            f"## Issue #{num}: {title} ({comments} comments){label_str}\n"
            f"{body}\n"
            f"Source: {url}"
        )
        if len(parts) >= 6:
            break
    return "\n\n".join(parts)


def compute_source_health(source_type: str, fetch_mode: str, status_code: int, consecutive_failures: int, last_error: str = "") -> tuple[str, str]:
    """Explicit health contract so degraded fallbacks never silently look green."""
    if consecutive_failures > 0 or status_code == 0 or status_code >= 400:
        return "BROKEN", (last_error[:140] if last_error else f"最近一次抓取失败 (HTTP {status_code})")
    if fetch_mode.startswith("fallback"):
        if source_type == "pricing_table":
            return "DEGRADED_FALLBACK", "官网定价页受反爬或渲染限制，已降级为备用源（当前可能无法直接捕获价格表变动）"
        return "DEGRADED_FALLBACK", f"主地址不可达，当前通过备用源 ({fetch_mode}) 采集"
    if fetch_mode.startswith("simulate"):
        return "PENDING", "仅运行过演示巡检，尚未完成首次真实抓取"
    if fetch_mode:
        return "HEALTHY", f"采集正常 ({fetch_mode})"
    return "PENDING", "尚未执行抓取"


def _rss_atom_to_markdown(raw_xml: str, limit: int | None = None) -> str:
    """Parses RSS 2.0 (<item>) or Atom (<entry>) XML feeds into sectionized Markdown."""
    parts: list[str] = []

    def _strip_ns(tag: str) -> str:
        return tag.split("}", 1)[-1].lower()

    def _clean_html(text: str) -> str:
        if not text:
            return ""
        if "<" in text and ">" in text:
            soup = BeautifulSoup(text, "html.parser")
            return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
        return re.sub(r"\s+", " ", text).strip()

    try:
        root = ET.fromstring(raw_xml)
        items = [el for el in root.iter() if _strip_ns(el.tag) in ("item", "entry")]
        for item in items[:limit]:
            title = ""
            date_str = ""
            body = ""
            link = ""
            for child in item:
                cname = _strip_ns(child.tag)
                ctext = (child.text or "").strip()
                if cname == "title" and ctext:
                    title = ctext
                elif cname in ("pubdate", "updated", "published") and ctext:
                    date_str = ctext[:16]
                elif cname == "link":
                    href = (child.attrib.get("href") or ctext or "").strip()
                    if href and not link:
                        link = href
                elif cname in ("content", "description", "summary", "encoded") and ctext:
                    if len(ctext) > len(body):
                        body = ctext
            clean_body = _clean_html(body)
            header = title or "Update"
            if date_str:
                header = f"{header} ({date_str})"
            chunk_lines = [f"## {header}"]
            if clean_body:
                chunk_lines.append(clean_body)
            if link:
                chunk_lines.append(f"Source: {link}")
            if clean_body or title:
                parts.append("\n".join(chunk_lines))
        if parts:
            return "\n\n".join(parts)
    except ET.ParseError:
        pass

    # Permissive BeautifulSoup fallback for malformed XML feeds
    soup = BeautifulSoup(raw_xml, "html.parser")
    for item in soup.find_all(["item", "entry"])[:limit]:
        title_el = item.find("title")
        title = title_el.get_text(" ", strip=True) if title_el else "Update"
        date_el = item.find(["pubdate", "updated", "published"])
        date_str = (date_el.get_text(" ", strip=True)[:16]) if date_el else ""
        link_el = item.find("link")
        link = ""
        if link_el:
            link = (link_el.get("href") or link_el.get_text(" ", strip=True) or "").strip()
        body_el = item.find(["content", "encoded", "description", "summary"])
        clean_body = _clean_html(body_el.get_text(" ", strip=True) if body_el else "")
        header = f"{title} ({date_str})" if date_str else title
        chunk_lines = [f"## {header}"]
        if clean_body:
            chunk_lines.append(clean_body)
        if link:
            chunk_lines.append(f"Source: {link}")
        if clean_body or title:
            parts.append("\n".join(chunk_lines))
    return "\n\n".join(parts)


def normalize_custom_source_input(payload: dict[str, Any]) -> dict[str, Any]:
    """Converts user-friendly repo/RSS/URL input into a full SourceConfig dict."""
    raw_target = str(payload.get("target") or payload.get("url") or "").strip()
    if not raw_target:
        raise ValueError("请填写 GitHub 仓库 (如 owner/repo) 或订阅地址 URL")

    vendor = str(payload.get("vendor") or "").strip()
    category = str(payload.get("category") or "oss_framework").strip()
    if category not in ("llm_vendor", "oss_framework", "ai_product"):
        category = "oss_framework"

    explicit_type = str(payload.get("source_type") or "").strip()
    repo = str(payload.get("repo") or "").strip()
    url = raw_target
    source_type = explicit_type or "html_changelog"

    # Convert GitHub blob Markdown links (e.g. github.com/owner/repo/blob/main/CHANGELOG.md) to raw URL
    gh_blob_md = re.match(
        r"^https?://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/blob/([^/]+/.+\.md)$",
        raw_target,
        re.IGNORECASE,
    )
    # Support shorthand `owner/repo` (owner without dot) or full `https://github.com/owner/repo`
    gh_match = re.match(
        r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git|/releases.*|/tags.*|/commits.*|/)?$",
        raw_target,
    )
    is_bare_repo = (
        gh_match is not None
        and not raw_target.startswith("http")
        and "." not in gh_match.group(1).split("/")[0]
    )
    is_github_repo_url = (
        gh_match is not None
        and "github.com/" in raw_target
        and "/raw/" not in raw_target
        and "/blob/" not in raw_target
        and ".atom" not in raw_target
        and ".xml" not in raw_target
    )

    if gh_blob_md:
        repo = gh_blob_md.group(1)
        url = f"https://raw.githubusercontent.com/{repo}/{gh_blob_md.group(2)}"
        source_type = explicit_type or "markdown_raw"
        if not vendor:
            vendor = repo.split("/")[0]
    elif is_bare_repo or is_github_repo_url:
        assert gh_match is not None
        repo = gh_match.group(1)
        url = f"https://api.github.com/repos/{repo}/releases"
        source_type = "github_releases"
        if not vendor:
            vendor = repo.split("/")[0]
    else:
        if not re.match(r"^https?://", url, re.IGNORECASE):
            url = f"https://{url}"
        if explicit_type in ("rss_feed", "markdown_raw", "html_changelog", "pricing_table", "github_releases"):
            source_type = explicit_type
        elif any(k in url.lower() for k in (".xml", ".rss", ".atom", "/feed", "rss")):
            source_type = "rss_feed"
        elif url.lower().endswith(".md") or "raw.githubusercontent.com" in url.lower():
            source_type = "markdown_raw"

    name = str(payload.get("name") or "").strip()
    if not name:
        name = f"{repo} Releases" if repo else raw_target.replace("https://", "").replace("http://", "")[:48]
    if not vendor:
        vendor = repo.split("/")[0] if repo else re.sub(r"^www\.", "", raw_target.split("//")[-1].split("/")[0]).split(".")[0].capitalize()

    slug_base = re.sub(r"[^a-z0-9]+", "-", (payload.get("id") or repo or name).lower()).strip("-")[:36] or "custom"
    source_id = str(payload.get("id") or f"custom-{slug_base}-{uuid.uuid4().hex[:4]}")
    return {
        "id": source_id,
        "name": name,
        "vendor": vendor,
        "category": category,
        "source_type": source_type,
        "url": url,
        "fallback_url": str(payload.get("fallback_url") or "").strip(),
        "repo": repo,
        "poll_interval_minutes": int(payload.get("poll_interval_minutes", 60)),
        "headless_fallback": bool(payload.get("headless_fallback", False)),
        "noise_selectors": payload.get("noise_selectors") or ["nav", "header", "footer", "aside"],
        "keywords_boost": payload.get("keywords_boost") or ["breaking", "deprecated", "pricing", "release"],
    }


def _split_sections(md: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    cur_heading = "General"
    buf: list[str] = []
    for line in md.splitlines():
        if line.startswith("#"):
            if buf:
                sections[cur_heading] = "\n".join(buf).strip()
                buf = []
            cur_heading = line.lstrip("# ").strip() or "General"
        else:
            buf.append(line)
    if buf:
        sections[cur_heading] = "\n".join(buf).strip()
    return {k: v for k, v in sections.items() if v}


class _DomainRateLimiter:
    """Per-host rate limiter so scaling to 100+ sources avoids burst 429s against shared domains."""

    def __init__(self, rps_per_domain: float = 1.0) -> None:
        self.min_interval = 1.0 / max(0.1, float(rps_per_domain))
        self._guard = threading.Lock()
        self._domain_locks: dict[str, threading.Lock] = {}
        self._last_hit: dict[str, float] = {}

    def acquire(self, url: str) -> None:
        host = (urlsplit(url).hostname or "default").lower()
        with self._guard:
            lock = self._domain_locks.setdefault(host, threading.Lock())
        with lock:
            now = time.monotonic()
            prev = self._last_hit.get(host, 0.0)
            wait = self.min_interval - (now - prev)
            if wait > 0:
                time.sleep(min(wait, 2.5))
            self._last_hit[host] = time.monotonic()


class LocalL0L1Collector:
    """Runs live HTTP conditional fetching (with per-domain pacing) or deterministic offline simulation."""

    def __init__(self, sources_config_path: Path | None = None) -> None:
        self.defaults, self.sources = load_sources_config(sources_config_path)
        self.user_agent = self.defaults.get("user_agent", "AIEcosystemRadar/1.0")
        self.timeout_s = float(self.defaults.get("timeout_seconds", 15))
        self.max_workers = int(os.getenv("COLLECTOR_MAX_WORKERS", str(self.defaults.get("max_workers", 12))))
        self.rate_limiter = _DomainRateLimiter(rps_per_domain=float(self.defaults.get("rate_limit_rps", 1.0)))
        self.github_token = os.getenv("GITHUB_TOKEN", "").strip()
        self.headless_url = os.getenv("HEADLESS_RENDER_URL", "").strip()
        self.reader_url = os.getenv("READER_FALLBACK_URL", "").strip()

    def seed_store(self, store: LocalSQLiteStore) -> None:
        if self.sources:
            store.seed_sources(self.sources)

    def collect_simulate(
        self,
        store: LocalSQLiteStore,
        source_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Generates a deterministic multi-source sweep with ETag 304 cache hits, noise chunks, and signals."""
        all_sources = store.list_sources()
        if source_ids:
            allowed = set(source_ids)
            targets = [s for s in all_sources if s["id"] in allowed]
        else:
            targets = [s for s in all_sources if s.get("enabled", True)]

        hits_304 = 0
        fetched_200 = 0
        emitted_chunks: list[DiffChunk] = []

        # Mark unchanged sources as 304 conditional hits to demonstrate bandwidth savings
        changed_ids = {"deepseek-pricing", "openai-changelog", "vllm-releases", "cursor-changelog", "mcp-spec-releases", "aliyun-bailian-changelog"}
        for idx, src in enumerate(targets):
            sid = src["id"]
            if sid not in changed_ids:
                etag = src["etag"] or f'W/"radar-{sid}-v{idx + 1}"'
                store.update_source_fetch_state(
                    sid,
                    etag=etag,
                    last_modified="Wed, 26 Nov 2026 08:00:00 GMT",
                    status=304,
                    consecutive_failures=0,
                    last_error="",
                    last_fetch_mode="simulate_304",
                )
                hits_304 += 1
                continue

            fetched_200 += 1
            store.update_source_fetch_state(
                sid,
                etag=f'W/"radar-{sid}-live"',
                last_modified="Thu, 29 Nov 2026 01:30:00 GMT",
                status=200,
                consecutive_failures=0,
                last_error="",
                last_fetch_mode="simulate_200",
            )
            emitted_chunks.extend(self._simulated_chunks_for_source(src))

        return {
            "mode": "simulate",
            "sources_checked": len(targets),
            "http_304_hits": hits_304,
            "http_200_updates": fetched_200,
            "failures": 0,
            "chunks": emitted_chunks,
        }

    def _simulated_chunks_for_source(self, src: dict[str, Any]) -> list[DiffChunk]:
        sid = src["id"]
        common = dict(
            source_id=sid,
            source_name=src["name"],
            vendor=src["vendor"],
            category=src["category"],
            source_url=src["url"],
        )
        chunks: list[DiffChunk] = [
            DiffChunk(
                chunk_id=f"sim-noise-ts-{sid}-{uuid.uuid4().hex[:6]}",
                chunk_type="markdown_block",
                section_path="Page Chrome",
                change_op="MODIFIED",
                before_text="Updated 4 minutes ago\nSign in\nPrivacy Policy",
                after_text="Updated 11 minutes ago\nSign in\nPrivacy Policy",
                **common,
            ),
            DiffChunk(
                chunk_id=f"sim-noise-ws-{sid}-{uuid.uuid4().hex[:6]}",
                chunk_type="markdown_block",
                section_path="Sidebar Layout",
                change_op="MODIFIED",
                before_text="Developer documentation overview: authentication headers and retry behavior.",
                after_text="Developer documentation overview:\n\nauthentication headers  and retry behavior.",
                **common,
            ),
        ]

        if sid == "deepseek-pricing":
            chunks.append(
                DiffChunk(
                    chunk_id=f"sim-sig-{sid}-{uuid.uuid4().hex[:6]}",
                    chunk_type="pricing_cell",
                    section_path="Model Pricing > deepseek-chat",
                    change_op="MODIFIED",
                    before_text="| deepseek-chat | $0.27 / 1M | $1.10 / 1M |",
                    after_text="| deepseek-chat | $0.14 / 1M (-48.1% price cut) | $0.28 / 1M (-74.5%) |",
                    structured_diff={
                        "model": "deepseek-chat",
                        "input_old": 0.27,
                        "input_new": 0.14,
                        "input_delta_pct": -48.1,
                        "output_old": 1.10,
                        "output_new": 0.28,
                        "output_delta_pct": -74.5,
                    },
                    **common,
                )
            )
        elif sid == "openai-changelog":
            chunks.append(
                DiffChunk(
                    chunk_id=f"sim-sig-{sid}-{uuid.uuid4().hex[:6]}",
                    chunk_type="markdown_block",
                    section_path="Deprecations > gpt-4-turbo",
                    change_op="ADDED",
                    before_text="gpt-4-turbo remains available in legacy endpoints.",
                    after_text="Deprecation notice: gpt-4-turbo will be shut down on 2026-09-01. Migrate active workloads to gpt-4.1 or gpt-4o.",
                    **common,
                )
            )
        elif sid == "vllm-releases":
            chunks.append(
                DiffChunk(
                    chunk_id=f"sim-sig-{sid}-{uuid.uuid4().hex[:6]}",
                    chunk_type="github_release",
                    section_path="v0.14.0 Breaking Changes",
                    change_op="ADDED",
                    before_text="vLLM V0 engine available via VLLM_USE_V1=0 flag.",
                    after_text="Breaking change in vLLM v0.14.0: removed support for legacy V0 engine; V1 engine is mandatory.",
                    **common,
                )
            )
        elif sid == "mcp-spec-releases":
            chunks.append(
                DiffChunk(
                    chunk_id=f"sim-sig-{sid}-{uuid.uuid4().hex[:6]}",
                    chunk_type="github_release",
                    section_path="Spec 2026-05-01",
                    change_op="ADDED",
                    before_text="MCP specification 2025-11-25.",
                    after_text="MCP specification major release: Streamable HTTP transport is now generally available with OAuth 2.1 metadata.",
                    **common,
                )
            )
        elif sid == "cursor-changelog":
            chunks.append(
                DiffChunk(
                    chunk_id=f"sim-sig-{sid}-{uuid.uuid4().hex[:6]}",
                    chunk_type="markdown_block",
                    section_path="Editor Updates",
                    change_op="ADDED",
                    before_text="Single terminal pane in composer.",
                    after_text="Added keyboard shortcut customization for integrated terminal tab cycling inside Cursor IDE.",
                    **common,
                )
            )
        elif sid == "aliyun-bailian-changelog":
            chunks.append(
                DiffChunk(
                    chunk_id=f"sim-sig-{sid}-{uuid.uuid4().hex[:6]}",
                    chunk_type="pricing_cell",
                    section_path="通义千问模型定价 > qwen-plus",
                    change_op="MODIFIED",
                    before_text="| qwen-plus | ¥0.0008/千Tokens | ¥0.002/千Tokens |",
                    after_text="| qwen-plus | ¥0.0004/千Tokens (降价 50%) | ¥0.001/千Tokens (降价 50%) |",
                    structured_diff={
                        "model": "qwen-plus",
                        "input_old": 0.0008,
                        "input_new": 0.0004,
                        "input_delta_pct": -50.0,
                        "output_old": 0.002,
                        "output_new": 0.001,
                        "output_delta_pct": -50.0,
                    },
                    **common,
                )
            )
        return chunks

    def _parse_response_to_markdown(
        self,
        raw_text: str,
        url: str,
        source_type: str,
        noise_selectors: list[str],
        source_id: str = "",
    ) -> tuple[str, list[dict[str, Any]]]:
        url_l = url.lower()
        if source_type == "litellm_pricing_json":
            return parse_litellm_pricing_json(raw_text, source_id=source_id or "litellm-model-prices")
        if source_type == "openrouter_models_api":
            return parse_openrouter_models_json(raw_text, source_id=source_id or "openrouter-models-catalog")
        if source_type == "github_regression_issues":
            return _github_regression_issues_to_markdown(raw_text), []
        if source_type in ("rss_feed", "status_feed") or any(k in url_l for k in (".atom", ".rss", ".xml", "/feed")):
            return _rss_atom_to_markdown(raw_text), []
        if "github" in source_type and "api.github.com" in url_l:
            return _github_json_to_markdown(raw_text), []
        if source_type == "markdown_raw" or urlsplit(url_l).path.endswith((".md", "/llms.txt")):
            if not re.match(r"\s*<(?:!doctype html|html)\b", raw_text, re.I):
                return _public_markdown(raw_text), []
        return _html_to_normalized_markdown(raw_text, noise_selectors), []

    def _get_with_retry(self, client: httpx.Client, url: str, headers: dict[str, str], retries: int = 1) -> httpx.Response:
        req_headers = {
            "Accept": "application/atom+xml, application/rss+xml, application/xml, text/markdown, text/html;q=0.9, */*;q=0.8",
            **headers,
        }
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                self.rate_limiter.acquire(url)
                resp = client.get(url, headers=req_headers)
                if resp.status_code in (502, 503, 504) and attempt < retries:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                return resp
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def _fetch_source_content(
        self,
        src: dict[str, Any],
        use_conditional: bool = True,
    ) -> dict[str, Any]:
        """Fetches a single source with ETag/304, GitHub Atom chain, and JS-challenge/fallback recovery."""
        prev_mode = str(src.get("last_fetch_mode") or "")
        is_github_rel = src["source_type"] in ("github_releases", "github_breaking_prs") and bool(src.get("repo"))
        primary_url = src["url"]
        fetch_mode = "structured_api" if src["source_type"] in ("litellm_pricing_json", "openrouter_models_api", "github_regression_issues") else "http"
        if is_github_rel and not self.github_token:
            primary_url = f"https://github.com/{src['repo']}/releases.atom"
            fetch_mode = "github_atom"

        headers: dict[str, str] = {"User-Agent": self.user_agent}
        if "api.github.com" in primary_url and self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"

        # Only send conditional headers if previous fetch succeeded on the same primary mode
        if use_conditional and prev_mode in ("", fetch_mode):
            if src.get("etag"):
                headers["If-None-Match"] = src["etag"]
            if src.get("last_modified"):
                headers["If-Modified-Since"] = src["last_modified"]

        def _try_github_atom_chain(client: httpx.Client, repo: str) -> tuple[str, str, str, int, str]:
            for suffix, mode_name in (
                ("releases.atom", "github_atom"),
                ("tags.atom", "github_tags_atom"),
                ("commits.atom", "github_commits_atom"),
            ):
                feed_url = f"https://github.com/{repo}/{suffix}"
                atom_headers = {"User-Agent": self.user_agent}
                if use_conditional and prev_mode == mode_name:
                    if src.get("etag"):
                        atom_headers["If-None-Match"] = src["etag"]
                    if src.get("last_modified"):
                        atom_headers["If-Modified-Since"] = src["last_modified"]
                resp_f = self._get_with_retry(client, feed_url, atom_headers, retries=1)
                if resp_f.status_code == 304:
                    return "", src.get("etag", ""), src.get("last_modified", ""), 304, mode_name
                if resp_f.status_code >= 400:
                    continue
                parsed_md = _rss_atom_to_markdown(resp_f.text)
                if parsed_md.strip():
                    return (
                        parsed_md,
                        resp_f.headers.get("ETag", src.get("etag", "")),
                        resp_f.headers.get("Last-Modified", src.get("last_modified", "")),
                        resp_f.status_code,
                        mode_name,
                    )
            return "", src.get("etag", ""), src.get("last_modified", ""), 200, "github_atom"

        def _try_fallback(client: httpx.Client, fb_url: str) -> tuple[str, str, str, int, str]:
            fb_is_feed = any(k in fb_url.lower() for k in (".atom", ".rss", ".xml", "/feed"))
            fb_mode = "fallback_rss" if fb_is_feed else "fallback_http"
            fb_headers = {"User-Agent": self.user_agent}
            if use_conditional and prev_mode == fb_mode:
                if src.get("etag"):
                    fb_headers["If-None-Match"] = src["etag"]
                if src.get("last_modified"):
                    fb_headers["If-Modified-Since"] = src["last_modified"]
            fb_resp = self._get_with_retry(client, fb_url, fb_headers, retries=1)
            if fb_resp.status_code == 304:
                return "", src.get("etag", ""), src.get("last_modified", ""), 304, fb_mode
            fb_resp.raise_for_status()
            fb_raw = fb_resp.text
            fb_md, _fb_cat = self._parse_response_to_markdown(
                fb_raw,
                fb_url,
                "rss_feed" if fb_is_feed else "html_changelog",
                src.get("noise_selectors", []),
                source_id=src.get("id", ""),
            )
            return (
                fb_md,
                fb_resp.headers.get("ETag", src.get("etag", "")),
                fb_resp.headers.get("Last-Modified", src.get("last_modified", "")),
                fb_resp.status_code,
                fb_mode,
            )

        raw_text = ""
        md = ""
        catalog_records: list[dict[str, Any]] = []
        new_etag = src.get("etag", "")
        new_lm = src.get("last_modified", "")
        status_code = 200

        with httpx.Client(timeout=self.timeout_s, follow_redirects=True) as client:
            primary_exc: Exception | None = None
            try:
                resp = self._get_with_retry(client, primary_url, headers, retries=1)
                if resp.status_code == 304:
                    return {
                        "status": 304,
                        "md": "",
                        "raw_text": "",
                        "catalog_records": [],
                        "etag": src.get("etag", ""),
                        "last_modified": src.get("last_modified", ""),
                        "fetch_mode": fetch_mode,
                    }

                if resp.status_code in (403, 429) and is_github_rel:
                    md, new_etag, new_lm, status_code, fetch_mode = _try_github_atom_chain(client, src["repo"])
                    if status_code == 304:
                        return {
                            "status": 304,
                            "md": "",
                            "raw_text": "",
                            "catalog_records": [],
                            "etag": new_etag,
                            "last_modified": new_lm,
                            "fetch_mode": fetch_mode,
                        }
                    raw_text = md
                else:
                    resp.raise_for_status()
                    raw_text = resp.text
                    new_etag = resp.headers.get("ETag", src.get("etag", ""))
                    new_lm = resp.headers.get("Last-Modified", src.get("last_modified", ""))
                    status_code = resp.status_code
                    md, catalog_records = self._parse_response_to_markdown(
                        raw_text,
                        primary_url,
                        src["source_type"],
                        src.get("noise_selectors", []),
                        source_id=src.get("id", ""),
                    )
                    if is_github_rel and not md.strip():
                        md, new_etag, new_lm, status_code, fetch_mode = _try_github_atom_chain(client, src["repo"])
                        if status_code == 304:
                            return {
                                "status": 304,
                                "md": "",
                                "raw_text": "",
                                "catalog_records": [],
                                "etag": new_etag,
                                "last_modified": new_lm,
                                "fetch_mode": fetch_mode,
                            }
                        raw_text = md or raw_text
                    elif not md.strip() and src.get("headless_fallback") and self.headless_url:
                        hresp = client.post(self.headless_url, json={"url": primary_url})
                        hresp.raise_for_status()
                        raw_text = hresp.text
                        md = _html_to_normalized_markdown(raw_text, src.get("noise_selectors", []))
                        fetch_mode = "headless"
                    elif not md.strip() and src.get("headless_fallback") and self.reader_url:
                        r_url = f"{self.reader_url.rstrip('/')}/{primary_url}"
                        rresp = self._get_with_retry(client, r_url, {"User-Agent": self.user_agent}, retries=0)
                        if rresp.status_code < 400 and len(rresp.text.strip()) >= 80:
                            raw_text = rresp.text
                            md = raw_text
                            fetch_mode = "reader_proxy"
                    elif (not md.strip() and src["source_type"] == "pricing_table"
                          and primary_url.startswith("https://")
                          and any(s.get("headless_fallback") and s["url"] == primary_url for s in self.sources)):
                        # Only built-in pricing pages may launch an isolated browser.
                        from radar_agent.gateway.render import render_public_page
                        raw_text = render_public_page(primary_url, "table tbody tr td:visible", self.timeout_s)
                        md = _html_to_normalized_markdown(raw_text, src.get("noise_selectors", []))
                        if not any(line.startswith("| ") and re.search(r"\d", line) for line in md.splitlines()):
                            raise ValueError("No numeric price rows after rendering")
                        fetch_mode = "headless"
            except Exception as exc:
                primary_exc = exc
                if is_github_rel and src.get("repo"):
                    try:
                        gh_md, gh_etag, gh_lm, gh_status, gh_mode = _try_github_atom_chain(client, src["repo"])
                        if gh_status == 304:
                            return {
                                "status": 304,
                                "md": "",
                                "raw_text": "",
                                "catalog_records": [],
                                "etag": gh_etag,
                                "last_modified": gh_lm,
                                "fetch_mode": gh_mode,
                            }
                        if gh_md.strip():
                            md = gh_md
                            raw_text = gh_md
                            new_etag = gh_etag
                            new_lm = gh_lm
                            status_code = gh_status
                            fetch_mode = gh_mode
                            primary_exc = None
                    except Exception:
                        pass

            fb_url = (src.get("fallback_url") or "").strip()
            needs_fallback = primary_exc is not None or _looks_like_js_challenge(raw_text, md)
            if needs_fallback and fb_url:
                try:
                    fb_md, fb_etag, fb_lm, fb_status, fb_mode = _try_fallback(client, fb_url)
                    if fb_status == 304:
                        return {
                            "status": 304,
                            "md": "",
                            "raw_text": "",
                            "catalog_records": [],
                            "etag": fb_etag,
                            "last_modified": fb_lm,
                            "fetch_mode": fb_mode,
                        }
                    if fb_md.strip():
                        md = fb_md
                        raw_text = fb_md
                        new_etag = fb_etag
                        new_lm = fb_lm
                        status_code = fb_status
                        fetch_mode = fb_mode
                        primary_exc = None
                except Exception as fb_exc:
                    if primary_exc is None and not md.strip():
                        primary_exc = fb_exc

            if primary_exc is not None:
                raise primary_exc

            if (
                status_code == 200
                and src.get("source_type") in ("html_changelog", "pricing_table")
                and len(raw_text) >= 200
                and not md.strip()
            ):
                raise RuntimeError(
                    f"SPA/JS empty shell detected: HTTP 200 returned {len(raw_text)} raw bytes "
                    "but 0 normalized text bytes (requires headless renderer or fallback_url)"
                )

        return {
            "status": status_code,
            "md": md,
            "raw_text": raw_text,
            "catalog_records": catalog_records,
            "etag": new_etag,
            "last_modified": new_lm,
            "fetch_mode": fetch_mode,
        }

    def probe_source(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Tests reachability & parsing for a candidate custom source without persisting it."""
        src = normalize_custom_source_input(payload)
        try:
            fetched = self._fetch_source_content(src, use_conditional=False)
            secs = _split_sections(fetched["md"])
            preview = [
                {"section": k[:100], "excerpt": v[:220]}
                for k, v in list(secs.items())[:3]
            ]
            return {
                "ok": bool(fetched["md"].strip()),
                "source": src,
                "http_status": fetched["status"],
                "fetch_mode": fetched["fetch_mode"],
                "sections_count": len(secs),
                "preview": preview,
                "error": "" if fetched["md"].strip() else "抓取成功但未解析到有效内容",
            }
        except Exception as exc:
            return {
                "ok": False,
                "source": src,
                "http_status": 0,
                "fetch_mode": "",
                "sections_count": 0,
                "preview": [],
                "error": str(exc)[:240],
            }

    def collect_live(
        self,
        store: LocalSQLiteStore,
        source_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Executes concurrent conditional HTTP fetches against real configured sources."""
        all_sources = store.list_sources()
        if source_ids:
            allowed = set(source_ids)
            targets = [s for s in all_sources if s["id"] in allowed]
        else:
            targets = [s for s in all_sources if s.get("enabled", True)]

        hits_304 = 0
        fetched_200 = 0
        failures = 0
        emitted_chunks: list[DiffChunk] = []
        errors: list[dict[str, str]] = []

        def fetch_one(src: dict[str, Any]) -> tuple[str, int, list[DiffChunk], str | None]:
            try:
                fetched = self._fetch_source_content(src, use_conditional=True)
                status_code = fetched["status"]
                fetch_mode = fetched["fetch_mode"]
                new_etag = fetched["etag"]
                new_lm = fetched["last_modified"]
                if status_code == 304:
                    store.update_source_fetch_state(
                        src["id"],
                        etag=new_etag,
                        last_modified=new_lm,
                        status=304,
                        consecutive_failures=0,
                        last_error="",
                        last_fetch_mode=fetch_mode,
                    )
                    return src["id"], 304, [], None

                md = fetched["md"]
                raw_text = fetched["raw_text"]
                catalog_records = fetched.get("catalog_records") or []
                if catalog_records and hasattr(store, "upsert_model_catalog"):
                    store.upsert_model_catalog(catalog_records)
                content_hash = hashlib.sha256(md.encode("utf-8")).hexdigest()
                prev = store.get_latest_snapshot(src["id"])
                store.update_source_fetch_state(
                    src["id"],
                    etag=new_etag,
                    last_modified=new_lm,
                    status=status_code,
                    consecutive_failures=0,
                    last_error="",
                    last_fetch_mode=fetch_mode,
                )
                store.save_snapshot(
                    source_id=src["id"],
                    content_hash=content_hash,
                    normalized_md=md,
                    raw_bytes_len=len(raw_text.encode("utf-8")),
                    fetch_mode=fetch_mode,
                    http_status=status_code,
                )

                if prev and prev["content_hash"] == content_hash:
                    return src["id"], status_code, [], None

                chunks = self._diff_snapshots(src, prev["normalized_md"] if prev else "", md)
                return src["id"], status_code, chunks, None
            except Exception as exc:
                fails = int(src.get("consecutive_failures", 0)) + 1
                err_msg = str(exc)[:240]
                store.update_source_fetch_state(
                    src["id"],
                    etag=src["etag"],
                    last_modified=src["last_modified"],
                    status=0,
                    consecutive_failures=fails,
                    last_error=err_msg,
                    last_fetch_mode=src.get("last_fetch_mode", ""),
                )
                return src["id"], 0, [], err_msg

        worker_cnt = min(max(1, self.max_workers), max(1, len(targets)))
        with ThreadPoolExecutor(max_workers=worker_cnt) as pool:
            futures = [pool.submit(fetch_one, s) for s in targets]
            for fut in as_completed(futures):
                sid, status, chunks, err = fut.result()
                if err:
                    failures += 1
                    errors.append({"source_id": sid, "error": err})
                elif status == 304:
                    hits_304 += 1
                else:
                    fetched_200 += 1
                    emitted_chunks.extend(chunks)

        return {
            "mode": "live",
            "sources_checked": len(targets),
            "http_304_hits": hits_304,
            "http_200_updates": fetched_200,
            "failures": failures,
            "errors": errors,
            "chunks": emitted_chunks,
        }

    @staticmethod
    def _extract_entry_url(body: str, default_url: str) -> str:
        m = re.search(r"^Source:\s*(https?://\S+)", body, re.MULTILINE)
        return m.group(1).strip() if m else default_url

    def _diff_snapshots(self, src: dict[str, Any], prev_md: str, curr_md: str) -> list[DiffChunk]:
        readable_url = (
            f"https://github.com/{src['repo']}/releases"
            if "github" in src["source_type"] and src.get("repo")
            else src["url"]
        )
        if not prev_md:
            # First snapshot baseline: pick the first substantive section so page title headers don't mask real entries
            secs = _split_sections(curr_md)
            if not secs:
                return []
            first_sec, first_body = next(iter(secs.items()))
            for sec_name, sec_body in secs.items():
                if len(sec_body.strip()) >= 30:
                    first_sec, first_body = sec_name, sec_body
                    break
            return [
                DiffChunk(
                    chunk_id=f"live-{src['id']}-{uuid.uuid4().hex[:8]}",
                    source_id=src["id"],
                    source_name=src["name"],
                    vendor=src["vendor"],
                    category=src["category"],
                    source_url=self._extract_entry_url(first_body, readable_url),
                    chunk_type="github_release" if "github" in src["source_type"] else "markdown_block",
                    section_path=first_sec[:120],
                    change_op="ADDED",
                    before_text="",
                    after_text=first_body[:1500],
                )
            ]

        prev_secs = _split_sections(prev_md)
        curr_secs = _split_sections(curr_md)
        chunks: list[DiffChunk] = []
        for sec, curr_body in curr_secs.items():
            prev_body = prev_secs.get(sec, "")
            if prev_body == curr_body:
                continue
            chunks.append(
                DiffChunk(
                    chunk_id=f"live-{src['id']}-{uuid.uuid4().hex[:8]}",
                    source_id=src["id"],
                    source_name=src["name"],
                    vendor=src["vendor"],
                    category=src["category"],
                    source_url=self._extract_entry_url(curr_body, readable_url),
                    chunk_type="github_release" if "github" in src["source_type"] else "markdown_block",
                    section_path=sec[:120],
                    change_op="ADDED" if not prev_body else "MODIFIED",
                    before_text=prev_body[:1500],
                    after_text=curr_body[:1500],
                )
            )
            if len(chunks) >= 5:
                break
        return chunks
