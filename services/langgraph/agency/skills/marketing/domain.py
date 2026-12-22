"""Is this request about marketing at all?

BM25 sums over matched terms, so a long request about anything collects enough
score to look confident. This gate asks a different question: are the request's
words more typical of the method registry than of ordinary text? It is the mean,
over the distinct words known to either side, of

    log( P(word | method documents) / P(word | background text) )

The background is a committed table of document frequencies from permissively
licensed public datasets (``blind.py`` builds it). Deterministic, no model call.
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
BACKGROUND_SCHEMA = "amc-marketing-background-terms/v1"
SMOOTHING = 0.1
# The lowest tuning prompt the ranking accepts scores 2.27.
DOMAIN_MIN = 2.0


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
    return body["df"], body["documents"]


def _log_share(count: int, documents: int) -> float:
    return math.log((count + SMOOTHING) / (documents + 2 * SMOOTHING))


def domain_score(tokens: Iterable[str], method_df: Mapping[str, int], method_count: int) -> float:
    """Mean log-odds over distinct known words; 0.0 when no word is known."""
    background, documents = _background()
    known = [t for t in set(tokens) if method_df.get(t) or background.get(t)]
    if not known:
        return 0.0
    total = sum(_log_share(method_df.get(t, 0), method_count) - _log_share(background.get(t, 0), documents)
                for t in known)
    return round(total / len(known), 6)
