"""Is this request about marketing at all?

BM25 sums over matched terms, so a long request about anything collects enough
score to look confident. This gate asks a different question: are the request's
words more typical of the method registry than of ordinary text? It is the mean,
over the distinct words known to either side, of

    log( P(word | method text) / P(word | background text) )

Both sides are word frequencies, not document frequencies: the 53 method
documents are long and background texts are short, so counting documents made
every everyday word look like marketing. The background is a committed table of
word counts from permissively licensed public text (``blind.py`` builds it).
Deterministic, no model call.
The cut-off was chosen on the tuning prompts and a tuning draw of non-marketing
prompts only; ``data/blind_cases.json`` judges it.
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping

from services.langgraph.agency.skills.marketing.source import DATA_DIR, canonical_hash, strict_json_loads

BACKGROUND_PATH = DATA_DIR / "background_terms.json"
BACKGROUND_SCHEMA = "amc-marketing-background-terms/v2"
SMOOTHING = 0.1
# 0 would mean "equally likely under both". Two tuning prompts that describe a
# marketing problem without marketing words score just under it (lowest -0.14),
# so the cut-off keeps every tuning prompt the ranking accepts.
DOMAIN_MIN = -0.2


class BackgroundIntegrityError(RuntimeError):
    pass


def load_background(path: Path | str = BACKGROUND_PATH) -> dict[str, Any]:
    body = strict_json_loads(Path(path).read_text(encoding="utf-8"))
    rest = {k: v for k, v in body.items() if k != "background_hash"}
    if body.get("schema") != BACKGROUND_SCHEMA or body.get("background_hash") != canonical_hash(rest):
        raise BackgroundIntegrityError(f"{Path(path).name}: seal mismatch")
    return body


@lru_cache(maxsize=1)
def _background() -> tuple[Mapping[str, int], int]:
    body = load_background()
    return body["tf"], body["tokens"]


def _log_share(count: int, total: int, vocabulary: int) -> float:
    return math.log((count + SMOOTHING) / (total + SMOOTHING * vocabulary))


def domain_score(tokens: Iterable[str], method_tf: Mapping[str, int]) -> float:
    """Mean log-odds over distinct known words; 0.0 when no word is known."""
    background, total = _background()
    known = [t for t in set(tokens) if method_tf.get(t) or background.get(t)]
    if not known:
        return 0.0
    vocabulary = len(background.keys() | method_tf.keys())
    method_total = sum(method_tf.values())
    odds = sum(_log_share(method_tf.get(t, 0), method_total, vocabulary)
               - _log_share(background.get(t, 0), total, vocabulary) for t in known)
    return round(odds / len(known), 6)
