"""Which stored files a package type holds (portable package profiles). Pure policy over facts the projection already has.

A profile only narrows what a package holds. Whether a file may leave at all is still decided by its scope: approval,
rights and storage checks are the same for every profile.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

from .projection import IMPORTED, WorkspaceArtifact

PackageProfile = Literal["everything", "brand_environment", "style_guide", "design_system", "brand_reuse"]
OWN_BRAND = "vnexus-genome:"  # ids the server gives this project's approved brands; a stored file can never have one
RECIPE = "implementation_recipe"
_BOOK = ("vnexus_brandbook_book", "vnexus_brandbook_pdf")
_BOOK_PARTS = "vnexus_brandbook_"


@dataclass(frozen=True)
class ProfileRule:
    label: str
    holds: str
    with_context: bool
    types: frozenset[str] = frozenset()
    subtypes: frozenset[str] = frozenset()
    everything: bool = False
    brand: bool = False


PROFILES: dict[str, ProfileRule] = {
    "everything": ProfileRule("Everything", "every file of the project", False, everything=True),
    "brand_environment": ProfileRule("Brand environment", "every file of the project, with context files for people and AI tools", True, everything=True),
    "style_guide": ProfileRule("Style guide", "the brand guidelines and the logo files they use", False,
                               types=frozenset({"brand_guidelines_doc", "identity_guidelines"})),
    "design_system": ProfileRule("Design system", "design tokens, component specifications and icons, with context files", True,
                                 types=frozenset({"design_token_set", "design_system_spec"}), subtypes=frozenset({"icon_family"})),
    "brand_reuse": ProfileRule("Brand for reuse", "the approved brand, its logo files and saved recipes, with context files", True,
                               subtypes=frozenset({RECIPE}), brand=True),
}


def is_own_brand(item: WorkspaceArtifact) -> bool:
    """This project's approved brand, not a file that says it is one (an upload, or a brand from another project)."""
    return item.artifact_id.startswith(OWN_BRAND)


def _matches(rule: ProfileRule, item: WorkspaceArtifact) -> bool:
    subtype = item.subtype or ""
    if is_own_brand(item):
        return rule.brand
    subtype = subtype.removeprefix(IMPORTED)
    if subtype in rule.subtypes:
        return True
    if subtype.startswith(_BOOK_PARTS) and item.artifact_type == "brand_guidelines_doc":
        return subtype in _BOOK and "brand_guidelines_doc" in rule.types  # the book itself, not its working records
    return item.artifact_type in rule.types


def select(profile: PackageProfile, items: Iterable[WorkspaceArtifact]) -> set[str]:
    """Ids of the files this package type holds, before approval is considered."""
    listed, rule = list(items), PROFILES[profile]
    if rule.everything:
        return {a.artifact_id for a in listed}
    chosen = {a.artifact_id for a in listed if _matches(rule, a)}
    if not chosen:
        return set()
    # A brand is unusable without the exact logo files it is pinned to, and a guide names them.
    pinned = {ref for a in listed if is_own_brand(a) for ref in a.dependency_refs}
    return chosen | (pinned & {a.artifact_id for a in listed} if profile in {"brand_reuse", "style_guide"} else set())


__all__ = ["OWN_BRAND", "PROFILES", "RECIPE", "PackageProfile", "ProfileRule", "is_own_brand", "select"]
