"""Deterministic Python mirror of Go L1 Diff & SimHash Denoiser.

Used by:
1. L4 offline golden evaluation benchmark (to measure end-to-end L1 + L2 metrics).
2. Local dev bridge when Go binary is not yet compiled on the developer machine.
"""
from __future__ import annotations

import re
from collections import Counter
from radar_agent.models.schemas import DiffChunk, L1Decision

RE_RELATIVE_TIME = re.compile(
    r"\b(updated|modified|published|last edited)\s+\d+\s+(seconds?|minutes?|hours?|days?)\s+ago\b",
    re.IGNORECASE,
)
RE_BUILD_HASH = re.compile(
    r"(build|commit|sha|version-hash|nonce)[:=]\s*[0-9a-f]{7,40}",
    re.IGNORECASE,
)
RE_COPYRIGHT = re.compile(r"(©|copyright)\s*20\d{2}(\s*[-–]\s*20\d{2})?", re.IGNORECASE)
RE_TRACKING = re.compile(r"[?&](utm_[a-z_]+|ref|fbclid|gclid)=[^&\s]+", re.IGNORECASE)
RE_MULTI_SPACE = re.compile(r"[ \t]+")
RE_SENSITIVE_NUM = re.compile(r"(\$|¥|€|%|\bv?\d+\.\d+|\b202[5-9]-\d{2}-\d{2}\b|\b\d+\s?(rpm|tpm|k|m)\b)", re.IGNORECASE)
RE_BOILERPLATE_ONLY = re.compile(
    r"^(home|docs|pricing|blog|careers|privacy policy|terms of service|sign in|log in|cookie preferences|accept all cookies|subscribe to newsletter|all rights reserved|back to top|was this page helpful\??|yes|no|edit this page|\s|[|/•·-])+$",
    re.IGNORECASE,
)

DOMAIN_SENSITIVE_TERMS = (
    "deprecat", "sunset", "discontinu", "breaking", "remov", "price", "pricing",
    "cost", "discount", "quota", "limit", "rpm", "tpm", "billing", "security",
    "cve", "migration", "model", "gpt", "claude", "deepseek", "gemini", "qwen",
    "doubao", "mcp", "vllm", "langgraph", "litellm", "ollama", "dify", "cursor",
    "perplexity", "coze", "sonar", "cache", "context", "sdk", "api", "release",
    "降价", "涨价", "下线", "废弃", "限流", "计费", "破坏性", "迁移", "停用", "资源点", "套餐",
)


def clean_boilerplate(text: str) -> str:
    s = RE_RELATIVE_TIME.sub("", text)
    s = RE_BUILD_HASH.sub("", s)
    s = RE_COPYRIGHT.sub("", s)
    s = RE_TRACKING.sub("", s)
    lines = []
    for raw in s.replace("\r\n", "\n").split("\n"):
        cleaned = RE_MULTI_SPACE.sub(" ", raw).strip()
        if not cleaned or RE_BOILERPLATE_ONLY.match(cleaned):
            continue
        lines.append(cleaned)
    return "\n".join(lines)


def _fnv1a_64(token: str) -> int:
    h = 0xCBF29CE484222325
    for b in token.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def tokenize(text: str) -> list[str]:
    clean = clean_boilerplate(text).lower()
    return re.findall(r"[a-z0-9\u4e00-\u9fff$%._-]+", clean)


def compute_simhash(text: str) -> int:
    tokens = tokenize(text)
    if not tokens:
        return 0
    weights = [0] * 64
    for tok in tokens:
        h = _fnv1a_64(tok)
        for i in range(64):
            weights[i] += 1 if ((h >> i) & 1) else -1
    fp = 0
    for i in range(64):
        if weights[i] > 0:
            fp |= 1 << i
    return fp


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _normalize_alnum(text: str) -> str:
    clean = clean_boilerplate(text).lower()
    return "".join(re.findall(r"[a-z0-9\u4e00-\u9fff$%.]+", clean))


def _symmetric_token_diff(before: str, after: str) -> list[str]:
    ca = Counter(tokenize(before))
    cb = Counter(tokenize(after))
    diff: list[str] = []
    for k, v in ca.items():
        if cb.get(k, 0) != v:
            diff.append(k)
    for k in cb:
        if k not in ca:
            diff.append(k)
    return diff


def _has_sensitive_delta(diff_tokens: list[str], before: str, after: str) -> bool:
    joined = " ".join(diff_tokens).lower()
    if RE_SENSITIVE_NUM.search(joined):
        return True
    b_nums = "|".join(m.group(0).lower() for m in RE_SENSITIVE_NUM.finditer(before))
    a_nums = "|".join(m.group(0).lower() for m in RE_SENSITIVE_NUM.finditer(after))
    if b_nums != a_nums:
        return True
    return any(term in joined for term in DOMAIN_SENSITIVE_TERMS)


class L1Denoiser:
    """Zero-LLM-cost deterministic noise filter matching services/go-core/internal/l1."""

    def __init__(self, simhash_threshold: int = 3, min_substantive_tokens: int = 4) -> None:
        self.simhash_threshold = simhash_threshold
        self.min_substantive_tokens = min_substantive_tokens

    def evaluate_chunk(self, chunk: DiffChunk) -> DiffChunk:
        # Pricing cell numeric diffs with explicit delta always pass L1
        if chunk.chunk_type == "pricing_cell" and chunk.structured_diff:
            return chunk.model_copy(
                update={"l1_decision": "PASSED", "l1_reason": "pricing_cell_numeric_change", "simhash_dist": 64}
            )

        b_clean = clean_boilerplate(chunk.before_text)
        a_clean = clean_boilerplate(chunk.after_text)

        # 1. Boilerplate-only change (both become empty or identical after nav/timestamp strip)
        if not b_clean and not a_clean:
            return chunk.model_copy(
                update={
                    "l1_decision": "FILTERED_BOILERPLATE",
                    "l1_reason": "empty_after_boilerplate_strip",
                    "simhash_dist": 0,
                }
            )
        if b_clean == a_clean:
            return chunk.model_copy(
                update={
                    "l1_decision": "FILTERED_BOILERPLATE",
                    "l1_reason": "identical_after_timestamp_and_nav_strip",
                    "simhash_dist": 0,
                }
            )

        # 2. Pure whitespace / punctuation / markdown formatting tweak
        if _normalize_alnum(chunk.before_text) == _normalize_alnum(chunk.after_text):
            return chunk.model_copy(
                update={
                    "l1_decision": "FILTERED_WHITESPACE",
                    "l1_reason": "identical_alnum_formatting_only",
                    "simhash_dist": 0,
                }
            )

        dist = 64
        if b_clean and a_clean:
            dist = hamming_distance(compute_simhash(b_clean), compute_simhash(a_clean))

        diff_tokens = _symmetric_token_diff(chunk.before_text, chunk.after_text)
        has_sensitive = _has_sensitive_delta(diff_tokens, b_clean, a_clean)

        # 3. SimHash near-duplicate with no numeric/domain-sensitive delta
        if b_clean and a_clean and dist <= self.simhash_threshold and not has_sensitive:
            return chunk.model_copy(
                update={
                    "l1_decision": "FILTERED_SIMHASH",
                    "l1_reason": f"simhash_distance={dist}<={self.simhash_threshold}_no_sensitive_delta",
                    "simhash_dist": dist,
                }
            )

        # 4. Trivial typo / copy-edit rule filter
        if b_clean and a_clean and len(diff_tokens) < self.min_substantive_tokens and not has_sensitive:
            return chunk.model_copy(
                update={
                    "l1_decision": "FILTERED_TYPO",
                    "l1_reason": f"diff_tokens={len(diff_tokens)}<{self.min_substantive_tokens}_non_sensitive",
                    "simhash_dist": dist,
                }
            )

        decision: L1Decision = "PASSED"
        return chunk.model_copy(
            update={
                "l1_decision": decision,
                "l1_reason": "substantive_change_detected",
                "simhash_dist": dist,
            }
        )
