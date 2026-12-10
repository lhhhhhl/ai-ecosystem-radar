"""Zero-dependency Bilingual Hybrid Retriever: Okapi BM25 + Subword TF-IDF Cosine Vector + RRF Fusion.

Supports comparing three retrieval strategies side-by-side (`bm25`, `vector`, `hybrid_rrf`)
over AI Ecosystem Radar's unified corpus (events, model pricing catalog, persisted timelines,
and recent raw snapshots).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

# Lightweight domain synonym groups to bridge Chinese/English phrasing gaps
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("降价", "调价", "价格", "单价", "费用", "便宜", "省钱", "pricing", "price", "cost", "cut"),
    ("下线", "废弃", "停服", "弃用", "截止", "deprecation", "deprecated", "sunset", "shutdown", "discontinued"),
    ("缓存", "命中", "prompt caching", "caching", "cache", "cached"),
    ("破坏", "兼容", "升级", "回归", "breaking", "regression", "v0", "v1", "incompatible"),
    ("比价", "替代", "选型", "对比", "compare", "alternative", "cheaper"),
    ("推理", "深度思考", "reasoner", "reasoning", "r1"),
    ("旗舰", "主力", "flagship"),
    ("轻量", "经济", "高并发", "fast_economy", "mini", "flash"),
    ("故障", "报错", "异常", "outage", "incident", "errors"),
    ("开源", "框架", "vllm", "langgraph", "litellm", "dify", "mcp"),
)

_EN_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._+-]{1,40}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

_STOPWORDS: set[str] = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "will", "have",
    "has", "into", "about", "what", "which", "when", "how", "can", "all", "our", "your",
    "的", "了", "是", "在", "和", "有", "与", "及", "或", "吗", "呢", "啊", "这", "那", "些",
    "什么", "哪些", "多少", "如何", "怎么", "目前", "最近", "近期", "现在", "我们", "一下",
}


def tokenize_sparse(text: str, *, expand_synonyms: bool = False) -> list[str]:
    """Extract normalized EN words/slugs + CJK bigrams/trigrams for BM25 lexical matching."""
    low = (text or "").lower()
    tokens: list[str] = []

    for tok in _EN_TOKEN_RE.findall(low):
        if tok in _STOPWORDS:
            continue
        tokens.append(tok)
        # Also index sub-parts of hyphenated model IDs (e.g. "gpt-4-turbo" -> "gpt", "turbo")
        if "-" in tok:
            for part in tok.split("-"):
                if len(part) >= 2 and part not in _STOPWORDS:
                    tokens.append(part)

    for run in _CJK_RUN_RE.findall(low):
        if len(run) == 1:
            if run not in _STOPWORDS:
                tokens.append(run)
            continue
        # Add sliding bigrams and trigrams for Chinese segmentation without external jieba dependency
        for n in (2, 3):
            if len(run) >= n:
                for i in range(len(run) - n + 1):
                    gram = run[i : i + n]
                    if gram not in _STOPWORDS:
                        tokens.append(gram)

    if expand_synonyms:
        tok_set = set(tokens)
        extras: list[str] = []
        for group in _SYNONYM_GROUPS:
            if any(term in low or term in tok_set for term in group):
                for term in group:
                    if term not in tok_set:
                        extras.append(term)
        tokens.extend(extras)

    return tokens


def tokenize_dense_subwords(text: str) -> list[str]:
    """Extract character 2-4 grams + semantic concept tags for dense TF-IDF cosine vector matching."""
    low = re.sub(r"\s+", " ", (text or "").strip().lower())
    grams: list[str] = []

    # Concept buckets give semantic alignment across Chinese/English paraphrases
    for idx, group in enumerate(_SYNONYM_GROUPS):
        if any(term in low for term in group):
            grams.append(f"__concept_{idx}__")
            grams.append(f"__concept_{idx}__")

    # Word & model-slug n-grams
    for tok in _EN_TOKEN_RE.findall(low):
        if tok in _STOPWORDS:
            continue
        grams.append(f"w:{tok}")
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                grams.append(f"c3:{tok[i : i + 3]}")

    for run in _CJK_RUN_RE.findall(low):
        for i in range(len(run)):
            ch = run[i]
            if ch not in _STOPWORDS:
                grams.append(f"zh1:{ch}")
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in _STOPWORDS:
                grams.append(f"zh2:{bg}")

    return grams


def build_knowledge_corpus(
    *,
    events: list[dict[str, Any]],
    catalog: list[dict[str, Any]],
    timeline_points: list[dict[str, Any]],
    snapshots: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build a unified, deduplicated document corpus from Radar's four knowledge tables."""
    docs: list[dict[str, Any]] = []

    for ev in events:
        prov = (ev.get("provenance") or [{}])[0]
        rd = ev.get("rd_impact") or {}
        pm = ev.get("pm_impact") or {}
        ents = ", ".join(str(e) for e in (ev.get("entities") or []))
        text = " ".join(
            [
                str(ev.get("vendor") or ""),
                str(ev.get("title") or ""),
                str(ev.get("change_type") or ""),
                str(ev.get("severity") or ""),
                ents,
                str(ev.get("summary") or ""),
                str(ev.get("action_deadline") or ""),
                str(rd.get("summary") or ""),
                " ".join(str(s) for s in (rd.get("migration_steps") or [])),
                str(pm.get("summary") or ""),
                str(prov.get("after_excerpt") or ""),
            ]
        )
        docs.append(
            {
                "doc_id": f"event:{ev.get('id', '')}",
                "kind": "event",
                "title": f"[{ev.get('severity', '')}] {ev.get('title', '')}",
                "vendor": str(ev.get("vendor") or ""),
                "source_name": str(prov.get("source_name") or ev.get("vendor") or ""),
                "source_url": str(prov.get("source_url") or ""),
                "date": str(ev.get("first_seen_at") or "")[:10],
                "event_id": str(ev.get("id") or ""),
                "entities": [str(e).lower() for e in (ev.get("entities") or [])],
                "excerpt": (
                    f"{ev.get('summary', '')} "
                    f"{('下线/截止：' + str(ev.get('action_deadline'))) if ev.get('action_deadline') else ''}"
                ).strip()[:280],
                "text": text,
            }
        )

    tier_zh_map = {
        "flagship": "旗舰通用",
        "fast_economy": "高速经济 轻量 高并发",
        "reasoning": "深度推理 深度思考",
    }
    for m in catalog:
        cache_txt = (
            f"缓存读取 ${m['cache_read_per_mtok']}/1M (支持 Prompt Caching)"
            if m.get("cache_read_per_mtok") is not None
            else "暂未标注缓存折扣"
        )
        dep_txt = (
            f"状态：已废弃/下线（{m['deprecation_date']}）"
            if m.get("status") == "deprecated" or m.get("deprecation_date")
            else "状态：在售 active"
        )
        ctx_win = int(m.get("context_window") or 0)
        ctx_k = f"{ctx_win // 1000}K" + (" 百万上下文 超长上下文" if ctx_win >= 1000000 else "")
        tier_raw = str(m.get("tier_class") or "")
        tier_desc = f"{tier_raw} ({tier_zh_map.get(tier_raw, tier_raw)})"
        excerpt = (
            f"输入 ${m.get('input_per_mtok')}/1M，输出 ${m.get('output_per_mtok')}/1M，"
            f"{cache_txt}，上下文 {ctx_win:,}（{ctx_k}），档位 {tier_desc}，{dep_txt}"
        )
        text = f"{m.get('vendor')} {m.get('model_id')} {m.get('display_name')} {m.get('tier_class')} {excerpt}"
        docs.append(
            {
                "doc_id": f"catalog:{m.get('model_id', '')}",
                "kind": "catalog",
                "title": f"{m.get('vendor')} · {m.get('display_name')} ({m.get('model_id')}) 价目表",
                "vendor": str(m.get("vendor") or ""),
                "source_name": "内置模型价目目录",
                "source_url": "",
                "date": str(m.get("updated_at") or "")[:10],
                "event_id": "",
                "entities": [str(m.get("model_id") or "").lower()],
                "excerpt": excerpt,
                "text": text,
            }
        )

    for tp in timeline_points:
        excerpt = f"{tp.get('event_date', '')}：{tp.get('label', '')} {tp.get('metric_value', '')}".strip()
        text = f"{tp.get('vendor', '')} {tp.get('entity', '')} {tp.get('metric_type', '')} {excerpt}"
        tp_id = tp.get("id") or f"{tp.get('vendor', '')}:{tp.get('entity', '')}:{tp.get('event_date', '')}"
        docs.append(
            {
                "doc_id": f"timeline:{tp_id}",
                "kind": "timeline",
                "title": f"{tp.get('vendor', '')} · {tp.get('entity', '')} 历史演进节点",
                "vendor": str(tp.get("vendor") or ""),
                "source_name": "持久化时间线记忆",
                "source_url": "",
                "date": str(tp.get("event_date") or ""),
                "event_id": str(tp.get("event_id") or ""),
                "entities": [str(tp.get("entity") or "").lower()],
                "excerpt": excerpt,
                "text": text,
            }
        )

    for sn in (snapshots or [])[:30]:
        md = str(sn.get("normalized_md") or "").strip()
        if not md:
            continue
        snippet = re.sub(r"\s+", " ", md)[:280]
        sid = str(sn.get("source_id") or "")
        docs.append(
            {
                "doc_id": f"snapshot:{sn.get('id', sid)}",
                "kind": "snapshot",
                "title": f"实时采集快照 · {sid}",
                "vendor": sid.split("-")[0] if "-" in sid else sid,
                "source_name": sid,
                "source_url": "",
                "date": str(sn.get("fetched_at") or "")[:10],
                "event_id": "",
                "entities": [sid.lower()],
                "excerpt": snippet,
                "text": f"{sid} {md[:1200]}",
            }
        )

    return docs


class HybridKnowledgeRetriever:
    """In-memory Okapi BM25 + L2-normalized Subword TF-IDF Vector + RRF Hybrid Retriever."""

    def __init__(self, docs: list[dict[str, Any]], *, k1: float = 1.5, b: float = 0.75, rrf_k: int = 20) -> None:
        self.docs = list(docs)
        self.k1 = k1
        self.b = b
        self.rrf_k = rrf_k
        self._n = len(self.docs)

        # Build BM25 inverted statistics
        self._bm25_tfs: list[Counter[str]] = []
        self._bm25_lens: list[int] = []
        bm25_df: Counter[str] = Counter()

        # Build dense subword TF-IDF vector index
        self._vec_tfs: list[Counter[str]] = []
        vec_df: Counter[str] = Counter()

        for d in self.docs:
            text = f"{d.get('title', '')} {d.get('text', '')}"
            sp_toks = tokenize_sparse(text, expand_synonyms=False)
            tf = Counter(sp_toks)
            self._bm25_tfs.append(tf)
            self._bm25_lens.append(len(sp_toks))
            for t in tf:
                bm25_df[t] += 1

            v_toks = tokenize_dense_subwords(text)
            vtf = Counter(v_toks)
            self._vec_tfs.append(vtf)
            for t in vtf:
                vec_df[t] += 1

        self._avgdl = (sum(self._bm25_lens) / self._n) if self._n else 1.0
        self._bm25_idf: dict[str, float] = {
            t: math.log(1.0 + (self._n - df + 0.5) / (df + 0.5)) for t, df in bm25_df.items()
        }
        self._vec_idf: dict[str, float] = {
            t: math.log((self._n + 1.0) / (df + 1.0)) + 1.0 for t, df in vec_df.items()
        }

        # Precompute L2-normalized document TF-IDF vectors
        self._doc_vectors: list[dict[str, float]] = []
        for vtf in self._vec_tfs:
            raw_vec = {t: (1.0 + math.log(cnt)) * self._vec_idf.get(t, 1.0) for t, cnt in vtf.items()}
            norm = math.sqrt(sum(v * v for v in raw_vec.values())) or 1.0
            self._doc_vectors.append({t: v / norm for t, v in raw_vec.items()})

    def _score_bm25(self, query: str) -> list[tuple[int, float]]:
        q_toks = tokenize_sparse(query, expand_synonyms=True)
        if not q_toks or not self._n:
            return []
        q_counts = Counter(q_toks)
        scored: list[tuple[int, float]] = []
        for idx, tf in enumerate(self._bm25_tfs):
            dl = self._bm25_lens[idx]
            score = 0.0
            for term, qf in q_counts.items():
                f = tf.get(term, 0)
                if f <= 0:
                    continue
                idf = self._bm25_idf.get(term, 0.0)
                num = f * (self.k1 + 1.0)
                den = f + self.k1 * (1.0 - self.b + self.b * (dl / self._avgdl))
                score += idf * (num / den) * (1.0 + 0.1 * min(qf - 1, 3))
            if score > 0:
                scored.append((idx, score))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored

    def _score_vector(self, query: str) -> list[tuple[int, float]]:
        q_grams = tokenize_dense_subwords(query)
        if not q_grams or not self._n:
            return []
        q_tf = Counter(q_grams)
        q_vec = {t: (1.0 + math.log(cnt)) * self._vec_idf.get(t, 1.0) for t, cnt in q_tf.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
        q_vec = {t: v / q_norm for t, v in q_vec.items()}

        scored: list[tuple[int, float]] = []
        for idx, d_vec in enumerate(self._doc_vectors):
            dot = 0.0
            for t, qv in q_vec.items():
                dv = d_vec.get(t)
                if dv is not None:
                    dot += qv * dv
            if dot > 0.01:
                scored.append((idx, dot))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored

    def search(
        self,
        query: str,
        *,
        top_k: int = 6,
        strategy: str = "hybrid_rrf",
        kind_filter: str = "",
        bm25_weight: float = 1.0,
        vector_weight: float = 1.0,
    ) -> list[dict[str, Any]]:
        """Retrieve ranked documents via `bm25`, `vector`, or `hybrid_rrf`."""
        q = (query or "").strip()
        if not q or not self._n:
            return []

        bm25_list = self._score_bm25(q)
        vec_list = self._score_vector(q)

        bm25_rank = {idx: r for r, (idx, _) in enumerate(bm25_list, start=1)}
        bm25_score = {idx: sc for idx, sc in bm25_list}
        vec_rank = {idx: r for r, (idx, _) in enumerate(vec_list, start=1)}
        vec_score = {idx: sc for idx, sc in vec_list}

        candidates: set[int]
        if strategy == "bm25":
            candidates = set(bm25_rank.keys())
        elif strategy == "vector":
            candidates = set(vec_rank.keys())
        else:
            candidates = set(bm25_rank.keys()) | set(vec_rank.keys())

        q_low = q.lower()
        ranked: list[tuple[float, int]] = []
        for idx in candidates:
            doc = self.docs[idx]
            if kind_filter and doc.get("kind") != kind_filter:
                continue

            if strategy == "bm25":
                final = bm25_score.get(idx, 0.0)
            elif strategy == "vector":
                final = vec_score.get(idx, 0.0)
            else:
                # Reciprocal Rank Fusion + exact entity anchor bonus
                final = 0.0
                if idx in bm25_rank:
                    final += bm25_weight / (self.rrf_k + bm25_rank[idx])
                if idx in vec_rank:
                    final += vector_weight / (self.rrf_k + vec_rank[idx])
                # Slight boost when query explicitly names the document's primary model/entity
                if any(ent and len(ent) >= 3 and ent in q_low for ent in (doc.get("entities") or [])):
                    final += 0.005

            if final > 0:
                ranked.append((final, idx))

        ranked.sort(key=lambda x: x[0], reverse=True)

        results: list[dict[str, Any]] = []
        for rank_pos, (score, idx) in enumerate(ranked[: max(1, top_k)], start=1):
            doc = self.docs[idx]
            results.append(
                {
                    **doc,
                    "rank": rank_pos,
                    "score": round(score, 5),
                    "bm25_rank": bm25_rank.get(idx),
                    "bm25_score": round(bm25_score.get(idx, 0.0), 4),
                    "vector_rank": vec_rank.get(idx),
                    "vector_score": round(vec_score.get(idx, 0.0), 4),
                    "retrieval_strategy": strategy,
                }
            )
        return results
