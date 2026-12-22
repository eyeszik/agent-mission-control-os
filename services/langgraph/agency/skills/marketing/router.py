"""Deterministic marketing-method routing: hard filters, then ranking.

Hard filters run first and are reported with reason codes; ranking only ever
orders methods that survived them:

* ``AUTHORITY``   the requesting N3 role must hold the method's capability;
* ``PHASE``       the method must be allowed in the requested phase;
* ``IDENTITY``    a method that writes brand-voiced output needs an approved
                  identity (``identity_ready is True``); unknown is not approved;
* ``INPUT``       a required input explicitly absent excludes the method
                  (``available_inputs=None`` means "not stated": the method stays
                  eligible and is reported ``INPUTS_UNVERIFIED``, never ``READY``).

Ranking is BM25 over each method's own scope text, id and headings. There is
no model call, so the same request always selects the same methods. Semantic
reranking is deliberately absent until it shows a measured gain on the frozen
evaluation (``data/acceptance.json``).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Iterable, Mapping

from services.langgraph.agency.kernel.roles import get_role
from services.langgraph.agency.skills.marketing.domain import DOMAIN_MIN, domain_score
from services.langgraph.agency.skills.marketing.registry import MarketingMethod, method_registry
from services.langgraph.agency.skills.marketing.source import sha256_bytes

ROUTER_VERSION = "amc-marketing-router/v2"
BM25_K1 = 1.2
BM25_B = 0.75
ID_WEIGHT = 3
SCOPE_WEIGHT = 2
HEADING_WEIGHT = 1
EXAMPLE_WEIGHT = 1
# Abstain unless the request reads as marketing (domain.py) *and* the best method
# scores at least ABSTAIN_BELOW *and* shares at least MIN_DISTINCT_TERMS
# distinctive (idf > DISTINCT_IDF) terms with it. Set on tuning data only.
ABSTAIN_BELOW = 8.0
MIN_DISTINCT_TERMS = 2
DISTINCT_IDF = 1.0
COMPOSE_RATIO = 0.8
MAX_METHODS = 3

_STOP = frozenset(
    "a an and are as at be but by can do does for from has have how i if in into is it its me my of on or our "
    "so that the their them then there these they this to us was we what when where which who why will with "
    "would you your should could get got just about after before than any all more most some such only also "
    "very want wants asks ask user users not no".split()
)
_TOKEN = re.compile(r"[a-z0-9]+")


def _stem(word: str) -> str:
    for suffix in ("ations", "ation", "ings", "ing", "ers", "ies", "ed", "es", "er", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


# --------------------------------------------------------------------------- request / result


@dataclass(frozen=True)
class RoutingRequest:
    objective: str
    role_id: str | None = None
    phase: str | None = None
    identity_ready: bool | None = None
    available_inputs: frozenset[str] | None = None
    max_methods: int = MAX_METHODS


@dataclass(frozen=True)
class Exclusion:
    method_id: str
    reason: str
    detail: str


@dataclass(frozen=True)
class Selection:
    method_id: str
    score: float
    readiness: str  # READY | INPUTS_UNVERIFIED
    capability: str


@dataclass(frozen=True)
class RoutingResult:
    status: str  # SELECTED | NO_MATCH | MISSING_INPUT | IDENTITY_NOT_APPROVED | NO_ELIGIBLE_METHOD
    selected: tuple[Selection, ...]
    excluded: tuple[Exclusion, ...]
    filters_applied: tuple[str, ...]
    ranked: tuple[tuple[str, float], ...] = field(default=())
    router_version: str = ROUTER_VERSION

    @property
    def method_ids(self) -> tuple[str, ...]:
        return tuple(s.method_id for s in self.selected)

    def to_dict(self) -> dict[str, object]:
        return {
            "router_version": self.router_version, "status": self.status,
            "selected": [s.__dict__ for s in self.selected],
            "excluded": [e.__dict__ for e in self.excluded],
            "filters_applied": list(self.filters_applied),
            "ranked": [{"method_id": m, "score": s} for m, s in self.ranked],
        }


# --------------------------------------------------------------------------- hard filters


def _filter_reason(method: MarketingMethod, request: RoutingRequest, held: frozenset[str] | None) -> Exclusion | None:
    if held is not None and method.capability.value not in held:
        return Exclusion(method.id, "AUTHORITY", f"role {request.role_id!r} lacks capability {method.capability.value!r}")
    if request.phase is not None and request.phase not in method.allowed_phases:
        return Exclusion(method.id, "PHASE", f"allowed in {', '.join(method.allowed_phases)}")
    if method.identity_required and request.identity_ready is not True:
        return Exclusion(method.id, "IDENTITY", "needs an approved identity before brand-voiced output")
    if request.available_inputs is not None:
        missing = [i for i in method.required_inputs if i not in request.available_inputs]
        if missing:
            return Exclusion(method.id, "INPUT", "missing required inputs: " + ", ".join(missing))
    return None


def _held_capabilities(role_id: str | None) -> frozenset[str] | None:
    if role_id is None:
        return None
    return frozenset(c.value for c in get_role(role_id).capabilities)  # raises RoleContractError if unknown


def _applied(request: RoutingRequest) -> tuple[str, ...]:
    out = ["IDENTITY"]
    if request.role_id is not None:
        out.insert(0, "AUTHORITY")
    if request.phase is not None:
        out.append("PHASE")
    if request.available_inputs is not None:
        out.append("INPUT")
    return tuple(out)


# --------------------------------------------------------------------------- ranking


def _document(method: MarketingMethod, held: frozenset[str]) -> list[str]:
    examples = [e for e in method.routing_examples if not held or sha256_bytes(e.encode("utf-8")) not in held]
    return (tokenize(method.id.replace("-", " ")) * ID_WEIGHT
            + tokenize(method.description) * SCOPE_WEIGHT
            + tokenize(" ".join(method.routing_headings)) * HEADING_WEIGHT
            + tokenize(" ".join(examples)) * EXAMPLE_WEIGHT)


@dataclass(frozen=True)
class _Index:
    docs: Mapping[str, Counter[str]]
    lengths: Mapping[str, int]
    idf: Mapping[str, float]
    avg_length: float
    tf: Mapping[str, int]


@lru_cache(maxsize=2)
def _index(held: frozenset[str] = frozenset()) -> _Index:
    """The ranking index. ``held`` drops those example prompts (by SHA-256) so an
    evaluation can score them as unseen; live routing always passes none."""
    docs = {m.id: Counter(_document(m, held)) for m in method_registry().values()}
    lengths = {k: sum(v.values()) for k, v in docs.items()}
    df: Counter[str] = Counter(t for d in docs.values() for t in d)
    n = len(docs)
    idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
    return _Index(docs, lengths, idf, sum(lengths.values()) / n, sum(docs.values(), Counter()))


def score(query_tokens: Iterable[str], method_id: str, index: _Index | None = None) -> float:
    index = index or _index()
    doc, length = index.docs[method_id], index.lengths[method_id]
    total = 0.0
    for term in set(query_tokens):
        tf = doc.get(term, 0)
        if tf:
            norm = tf + BM25_K1 * (1 - BM25_B + BM25_B * length / index.avg_length)
            total += index.idf[term] * tf * (BM25_K1 + 1) / norm
    return round(total, 6)


def rank(objective: str, method_ids: Iterable[str], index: _Index | None = None) -> list[tuple[str, float]]:
    tokens = tokenize(objective)
    return sorted(((m, score(tokens, m, index)) for m in method_ids), key=lambda item: (-item[1], item[0]))


def distinct_matches(objective: str, method_id: str, index: _Index | None = None) -> int:
    index = index or _index()
    doc = index.docs[method_id]
    return len({t for t in tokenize(objective) if t in doc and index.idf[t] > DISTINCT_IDF})


def reads_as_marketing(objective: str, index: _Index | None = None) -> bool:
    index = index or _index()
    return domain_score(tokenize(objective), index.tf) >= DOMAIN_MIN


def _confident(objective: str, best: tuple[str, float], index: _Index | None = None) -> bool:
    return (best[1] >= ABSTAIN_BELOW and distinct_matches(objective, best[0], index) >= MIN_DISTINCT_TERMS
            and reads_as_marketing(objective, index))


def _compose(ranked: list[tuple[str, float]], limit: int) -> list[tuple[str, float]]:
    top = ranked[0][1]
    return [item for item in ranked[:limit] if item[1] >= top * COMPOSE_RATIO]


# --------------------------------------------------------------------------- entry point


def route_marketing_methods(request: RoutingRequest, *, held_examples: frozenset[str] = frozenset()) -> RoutingResult:
    methods = method_registry()
    held = _held_capabilities(request.role_id)
    excluded = [x for x in (_filter_reason(m, request, held) for m in methods.values()) if x]
    eligible = sorted(set(methods) - {x.method_id for x in excluded})
    index = _index(held_examples)
    ranked_all = rank(request.objective, methods, index)
    ranked = [item for item in ranked_all if item[0] in eligible]
    base = dict(excluded=tuple(sorted(excluded, key=lambda x: x.method_id)), filters_applied=_applied(request),
                ranked=tuple(ranked_all[:10]))
    if ranked_all and not eligible:
        # Hard filters precede ranking: with nothing eligible the answer is the
        # filter that blocked the best match, whatever its relevance.
        return RoutingResult(status=_blocked_status(ranked_all[0][0], excluded), selected=(), **base)
    if not ranked_all or not _confident(request.objective, ranked_all[0], index):
        return RoutingResult(status="NO_MATCH", selected=(), **base)
    if not ranked or ranked[0][0] != ranked_all[0][0]:
        return RoutingResult(status=_blocked_status(ranked_all[0][0], excluded), selected=(), **base)
    readiness = "READY" if request.available_inputs is not None else "INPUTS_UNVERIFIED"
    chosen = tuple(Selection(m, s, readiness, methods[m].capability.value)
                   for m, s in _compose(ranked, max(1, request.max_methods)))
    return RoutingResult(status="SELECTED", selected=chosen, **base)


def _blocked_status(best_method: str, excluded: list[Exclusion]) -> str:
    """The best textual match was filtered out: say why, instead of quietly
    substituting a weaker method."""
    reason = next((x.reason for x in excluded if x.method_id == best_method), None)
    return {"INPUT": "MISSING_INPUT", "IDENTITY": "IDENTITY_NOT_APPROVED"}.get(reason or "", "NO_ELIGIBLE_METHOD")
