"""Which selected direction a pinned genome master came from (A05).

``freeze`` writes the claim into the genome draft's provenance, so the approved version carries it. It is read back only
while the genome still pins the same bytes: a master changed by hand afterwards has no direction to name.
"""

from __future__ import annotations

from typing import Iterable, Optional

from ..genome import GenomeProvenance, ProvenanceKind

PREFIX = "vnexus-direction:"


def with_direction(provenance: Iterable[GenomeProvenance], keys: tuple[str, ...], *, intent_id: str, candidate_id: str,
                   sha256: str) -> tuple[GenomeProvenance, ...]:
    kept = [p for p in provenance if p.key not in keys]
    return (*kept, *(GenomeProvenance(key=k, kind=ProvenanceKind.IMPORTED, source_ref=f"{PREFIX}{intent_id}:{candidate_id}",
                                      note=f"sha256 {sha256}") for k in keys))


def direction_of(provenance: Iterable[GenomeProvenance], key: str, sha256: str) -> Optional[dict[str, str]]:
    for p in provenance:
        if p.key == key and p.source_ref.startswith(PREFIX) and p.note == f"sha256 {sha256}":
            intent_id, _, candidate_id = p.source_ref.removeprefix(PREFIX).partition(":")
            return {"intent_id": intent_id, "candidate_id": candidate_id}
    return None


__all__ = ["PREFIX", "direction_of", "with_direction"]
