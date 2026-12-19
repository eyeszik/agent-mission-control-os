"""Site-level SEO checks over a supplied page set: indexability, canonical inventory, structured data.

Each check answers one framework task and reads only what it is given (no
network fetch, no HTTP status, no response headers):

* ``seo_indexability_audit`` — robots meta directives, a supplied ``robots.txt``
  (parsed with ``urllib.robotparser``, never fetched), canonicals that point
  away from the page, and pages no other supplied page links to. Whether a page
  is actually indexed needs a webmaster-console provider, so ``index_status``
  is always ``NOT_MEASURED``.
* ``seo_canonical_inventory`` — every page's canonical, multiple or missing
  canonicals, and titles, descriptions, h1s or visible text duplicated across
  pages. Redirects need HTTP and are listed as not verified.
* ``structured_data_audit`` — JSON-LD blocks that do not parse, lack ``@type``
  or a schema.org context, and checked values (name, headline, price, rating …)
  that do not appear in the page's visible text. Numbers match whole numbers
  (``4.9`` is not found in ``14.99``) and text matches whole words; markup nested
  past the depth limit fails rather than passing unchecked. Rich-result
  eligibility is a search engine's decision and is never claimed.

Relative canonicals and links resolve against the page they are written on.

Every report lists what it did not verify; a validator refuses one that does not.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any
from urllib.robotparser import RobotFileParser
from urllib.parse import urljoin, urlsplit

from ..verifiers import Verdict, parse_dom

NOT_MEASURED = "NOT_MEASURED"
_HIDDEN = frozenset({"script", "style", "template", "head", "noscript"})
_CHECKED_KEYS = frozenset({"name", "headline", "description", "price", "ratingValue", "reviewCount", "telephone",
                           "streetAddress"})
_MAX_DEPTH = 8
_SCHEMA_ORG_HOSTS = frozenset({"schema.org", "www.schema.org"})
_WS = re.compile(r"\s+")
_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_NUMBER_TOKEN = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")


class _VisibleText(HTMLParser):
    """Text a reader sees in the body; script, style, template, noscript and head are skipped."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "body":  # an unclosed <head> must not hide the body
            self._hidden = [t for t in self._hidden if t != "head"]
        if tag in _HIDDEN:
            self._hidden.append(tag)

    def handle_endtag(self, tag):
        if self._hidden and self._hidden[-1] == tag:
            self._hidden.pop()

    def handle_data(self, data):
        if not self._hidden:
            self.parts.append(data)


def visible_text(html: str) -> str:
    parser = _VisibleText()
    parser.feed(html)
    parser.close()
    return _norm(" ".join(parser.parts))


def _norm(text: str) -> str:
    return _WS.sub(" ", text).strip().lower()


def _path(path: str) -> str:
    return path if path.startswith("/") else "/" + path


def _resolve(page: str, href: str) -> str:
    """The path ``href`` names when written on ``page``: relative hrefs resolve against the page, not the root."""
    return _path(urlsplit(urljoin(page, href.strip())).path)


def _finding(page: str, rule: str, severity: str, detail: str) -> dict[str, str]:
    return {"page": page, "rule": rule, "severity": severity, "detail": detail}


def _pages(payload: dict[str, Any]) -> dict[str, str]:
    pages = payload.get("inputs", {}).get("pages")
    if not isinstance(pages, dict) or not pages or not all(isinstance(v, str) for v in pages.values()):
        raise ValueError("inputs.pages must map paths to HTML")
    return {_path(p): html for p, html in pages.items()}


def _report(kind: str, pages: dict[str, str], findings: list[dict[str, str]], not_verified: list[str],
            **extra: Any) -> dict[str, Any]:
    ordered = sorted(findings, key=lambda f: (f["page"], f["rule"], f["detail"]))
    report = {"kind": kind, "pages": sorted(pages), "findings": ordered, "not_verified": not_verified,
              "passed": not any(f["severity"] == "error" for f in ordered), **extra}
    return {"content": json.dumps(report, sort_keys=True, indent=2), "mime_type": "application/json", "subtype": kind}


def _canonicals(dom: Any) -> list[str]:
    return [a.get("href", "") for t, a in dom.elements if t == "link" and "canonical" in a.get("rel", "").lower().split()]


def _internal_targets(page: str, dom: Any) -> set[str]:
    out = set()
    for tag, attrs in dom.elements:
        href = attrs.get("href", "") if tag == "a" else ""
        parts = urlsplit(href)
        if href and not parts.scheme and not parts.netloc and not href.startswith(("#", "mailto:", "tel:")):
            out.add(_resolve(page, href))
    return out


# ------------------------------------------------------------ indexability (AGM-11-001)

def _robots_meta(path: str, dom: Any) -> list[dict[str, str]]:
    out = []
    for tag, attrs in dom.elements:
        name = attrs.get("name", "").lower()
        if tag != "meta" or name not in {"robots", "googlebot"}:
            continue
        directives = {d.strip().lower() for d in attrs.get("content", "").split(",")}
        if directives & {"noindex", "none"}:
            out.append(_finding(path, "robots-noindex", "error", f"<meta name={name}> excludes the page from indexing"))
        if directives & {"nofollow", "none"}:
            out.append(_finding(path, "robots-nofollow", "warning", f"<meta name={name}> asks crawlers not to follow links"))
    return out


def _canonical_away(path: str, dom: Any) -> list[dict[str, str]]:
    targets = [_resolve(path, h) for h in _canonicals(dom) if h.strip()]
    if len(targets) == 1 and targets[0] != path:
        return [_finding(path, "canonical-elsewhere", "warning", f"canonical points to {targets[0]}, not this page")]
    return []


def _robots_txt(pages: dict[str, str], robots: str | None) -> list[dict[str, str]]:
    if robots is None:
        return []
    parser = RobotFileParser()
    parser.parse(robots.splitlines())
    return [_finding(p, "robots-txt-disallow", "error", "the supplied robots.txt disallows this path for user-agent *")
            for p in sorted(pages) if not parser.can_fetch("*", p)]


def _orphans(pages: dict[str, str], doms: dict[str, Any]) -> list[dict[str, str]]:
    if len(pages) < 2:
        return []
    inbound = {p: {s for s, d in doms.items() if s != p and p in _internal_targets(s, d)} for p in pages}
    return [_finding(p, "orphan-page", "warning", "no other supplied page links here") for p, src in inbound.items() if not src]


def seo_indexability_audit(payload: dict[str, Any]) -> dict[str, Any]:
    pages = _pages(payload)
    robots = payload.get("inputs", {}).get("robots_txt")
    if robots is not None and not isinstance(robots, str):
        raise ValueError("inputs.robots_txt must be text")
    doms = {p: parse_dom(html) for p, html in pages.items()}
    findings = [f for p, d in doms.items() for f in (*_robots_meta(p, d), *_canonical_away(p, d))]
    findings += _robots_txt(pages, robots) + _orphans(pages, doms)
    not_verified = ["HTTP status codes", "X-Robots-Tag response headers", "the live robots.txt (only a supplied one is read)",
                    "actual index coverage"]
    return _report("seo_indexability_audit", pages, findings, not_verified,
                   robots_txt="SUPPLIED" if robots is not None else "NOT_SUPPLIED",
                   index_status={"status": NOT_MEASURED, "detail": "index coverage needs a webmaster-console provider"})


# ------------------------------------------------------------ canonical inventory (AGM-11-002)

def _canonical_entry(path: str, dom: Any, known: set[str]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    hrefs = [h for h in _canonicals(dom) if h.strip()]
    target = _resolve(path, hrefs[0]) if len(hrefs) == 1 else None
    findings = []
    if not hrefs:
        findings.append(_finding(path, "canonical-missing", "warning", "no rel=canonical link"))
    elif len(hrefs) > 1:
        findings.append(_finding(path, "canonical-multiple", "error", f"{len(hrefs)} conflicting rel=canonical links"))
    elif target not in known:
        findings.append(_finding(path, "canonical-target-unverified", "info", f"{target} is not in the supplied page set"))
    return {"page": path, "canonical": hrefs, "resolved_path": target}, findings


def _signature(html: str, dom: Any) -> dict[str, str]:
    def first(tag: str) -> str:
        return next((_norm(text) for t, _, text in dom.text_by_tag if t == tag and text.strip()), "")
    desc = next((_norm(a.get("content", "")) for t, a in dom.elements
                 if t == "meta" and a.get("name", "").lower() == "description"), "")
    body = visible_text(html)
    return {"title": first("title"), "meta-description": desc, "h1": first("h1"),
            "visible-text": hashlib.sha256(body.encode()).hexdigest() if body else ""}


def _duplicates(signatures: dict[str, dict[str, str]], entries: dict[str, dict]) -> list[dict[str, str]]:
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for page, sig in signatures.items():
        for field, value in sig.items():
            if value:
                groups[(field, value)].append(page)
    out = []
    for (field, _), members in sorted(groups.items()):
        if len(members) < 2:
            continue
        consolidated = len({entries[m]["resolved_path"] for m in members}) == 1 and entries[members[0]]["resolved_path"]
        severity = "info" if consolidated else ("error" if field == "visible-text" else "warning")
        out += [_finding(m, f"duplicate-{field}", severity, f"same {field} as {', '.join(x for x in members if x != m)}"
                         + ("; all canonicalize to one URL" if consolidated else "")) for m in members]
    return out


def seo_canonical_inventory(payload: dict[str, Any]) -> dict[str, Any]:
    pages = _pages(payload)
    known = set(pages)
    entries, findings, signatures = {}, [], {}
    for path, html in sorted(pages.items()):
        dom = parse_dom(html)
        entries[path], found = _canonical_entry(path, dom, known)
        findings += found
        signatures[path] = _signature(html, dom)
    findings += _duplicates(signatures, entries)
    not_verified = ["HTTP redirects and their chains", "URL parameter and trailing-slash variants", "hreflang alternates",
                    "canonical hosts (only paths are compared)"]
    return _report("seo_canonical_inventory", pages, findings, not_verified,
                   canonicals=[entries[p] for p in sorted(entries)])


# ------------------------------------------------------------ structured data (AGM-11-006)

def _items(block: Any) -> list[tuple[Any, Any]]:
    """Each item with the @context it inherits; a @graph's members take their own wrapper's context."""
    roots = block if isinstance(block, list) else [block]
    out = []
    for root in roots:
        graph = root.get("@graph") if isinstance(root, dict) else None
        context = root.get("@context") if isinstance(root, dict) else None
        out.extend((item, context) for item in (graph if isinstance(graph, list) else [root]))
    return out


def _leaves(node: Any, prefix: str = "", depth: int = 0) -> tuple[list[tuple[str, str]], bool]:
    """Checked values under ``node`` and whether the depth limit cut any branch off (never a silent pass)."""
    if not isinstance(node, (dict, list)):
        return [], False
    if depth > _MAX_DEPTH:
        return [], True
    pairs = node.items() if isinstance(node, dict) else ((str(i), v) for i, v in enumerate(node))
    out, truncated = [], False
    for k, v in pairs:
        here = f"{prefix}.{k}" if prefix else k
        if k in _CHECKED_KEYS and isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip():
            out.append((here, str(v)))
        found, cut = _leaves(v, here, depth + 1)
        out, truncated = out + found, truncated or cut
    return out, truncated


def _numbers(text: str) -> set[Decimal]:
    return {Decimal(t.replace(",", "")) for t in _NUMBER_TOKEN.findall(text)}


def _is_visible(value: str, seen: str) -> bool:
    """A number must equal a whole number on the page (4.9 is not in 14.99); text must match whole words."""
    value = _norm(value)
    if _NUMBER.match(value):
        try:
            return Decimal(value) in _numbers(seen)
        except InvalidOperation:
            return False
    return re.search(rf"(?<!\w){re.escape(value)}(?!\w)", seen) is not None


def _schema_org(context: Any) -> bool:
    """A schema.org context by parsed host, not substring (``https://evil.test/schema.org`` is not one)."""
    if not isinstance(context, str):
        return False
    parts = urlsplit(context.strip())
    return parts.scheme in {"http", "https"} and (parts.hostname or "") in _SCHEMA_ORG_HOSTS


def _check_item(path: str, index: int, item: Any, context: Any, seen: str) -> list[dict[str, str]]:
    where = f"JSON-LD item {index}"
    if not isinstance(item, dict) or not item.get("@type"):
        return [_finding(path, "jsonld-type-missing", "error", f"{where} has no @type")]
    out = []
    ctx = item.get("@context", context)
    if not _schema_org(ctx):
        out.append(_finding(path, "jsonld-context", "warning", f"{where} ({item['@type']}) has no schema.org @context"))
    leaves, truncated = _leaves(item)
    out += [_finding(path, "jsonld-not-visible", "error",
                     f"{where} {key} = {value[:80]!r} does not appear in the visible page text")
            for key, value in leaves if not _is_visible(value, seen)]
    if truncated:
        out.append(_finding(path, "jsonld-too-deep", "error",
                            f"{where} nests deeper than {_MAX_DEPTH} levels; values below that were not checked"))
    return out


def _page_structured_data(path: str, html: str) -> tuple[int, list[dict[str, str]]]:
    blocks = [text for tag, attrs, text in parse_dom(html).text_by_tag
              if tag == "script" and attrs.get("type", "").strip().lower() == "application/ld+json"]
    seen, findings, count = visible_text(html), [], 0
    for b, raw in enumerate(blocks):
        try:
            block = json.loads(raw)
        except (ValueError, RecursionError):
            findings.append(_finding(path, "jsonld-invalid", "error", f"JSON-LD block {b} does not parse"))
            continue
        for item, context in _items(block):
            count += 1
            findings += _check_item(path, count, item, context, seen)
    if not blocks:
        findings.append(_finding(path, "jsonld-absent", "info", "no JSON-LD on this page; nothing to validate"))
    return count, findings


def structured_data_audit(payload: dict[str, Any]) -> dict[str, Any]:
    pages = _pages(payload)
    counts, findings = {}, []
    for path, html in sorted(pages.items()):
        counts[path], found = _page_structured_data(path, html)
        findings += found
    not_verified = ["microdata and RDFa", "schema.org vocabulary and required properties per type",
                    "rich-result eligibility (a search engine's decision)", "text hidden by CSS"]
    return _report("structured_data_audit", pages, findings, not_verified, items_per_page=counts)


# ------------------------------------------------------------ validators

def validate_declares_limits(output: dict[str, Any], payload: dict[str, Any]) -> Verdict:
    report = json.loads(output["content"])
    limits = report.get("not_verified")
    ok = isinstance(limits, list) and bool(limits) and all(isinstance(x, str) and x for x in limits)
    return Verdict("report_declares_limits", ok,
                   "report lists what it did not verify" if ok else "report does not list what it did not verify")


def validate_index_status_not_claimed(output: dict[str, Any], payload: dict[str, Any]) -> Verdict:
    status = json.loads(output["content"]).get("index_status", {})
    ok = status.get("status") == NOT_MEASURED and set(status) <= {"status", "detail"}
    return Verdict("seo_index_status_not_claimed", ok,
                   "index coverage reported as NOT_MEASURED" if ok else "index coverage carries values without a provider")


__all__ = [
    "seo_canonical_inventory",
    "seo_indexability_audit",
    "structured_data_audit",
    "validate_declares_limits",
    "validate_index_status_not_claimed",
    "visible_text",
]
