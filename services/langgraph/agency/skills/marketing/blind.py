"""Unseen routing set: independent non-marketing prompts and unused upstream evals.

The frozen holdout was read once, so it can no longer judge a change to the
router's abstention. This set is drawn by seed from data no routing code had
used, and was committed before the abstention change it judges:

* ``negative``  non-marketing prompts from public evaluation datasets. Several
                are licensed non-commercial or share-alike, so only the package
                hash, row number and prompt hash are committed; the text is
                rebuilt from the pinned wheels.
* ``dev``       a disjoint draw from the same datasets, for tuning.
* ``confirm``   a second unseen draw (negative and positive), frozen before the
                gate's second version, because the first had been scored.
* ``positive``  prompts from upstream ``skills/*/evals/evals.json`` (MIT),
                labelled with the owning method.
* ``background``term document frequencies from the permissively licensed rows
                that are in neither draw, plus software documentation (docstrings
                of pinned packages), so developer requests do not read as marketing.
"""

from __future__ import annotations

import ast
import gzip
import json
import random
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterator, Mapping

from services.langgraph.agency.skills.marketing.domain import BACKGROUND_PATH, BACKGROUND_SCHEMA
from services.langgraph.agency.skills.marketing.router import tokenize
from services.langgraph.agency.skills.marketing.source import (
    DATA_DIR,
    canonical_hash,
    iter_source,
    load_ledger,
    sha256_bytes,
    strict_json_loads,
)

BLIND_PATH = DATA_DIR / "blind_cases.json"
BLIND_SCHEMA = "amc-marketing-blind-cases/v1"
SEED = "amc-blind-2026-12"
PER_DATASET = 12
PER_METHOD = 2
MAX_CHARS = 600

WHEELS = {
    "langtest-2.8.0-py3-none-any.whl": "6b541d9f087a091009d787a5494d2aadf745c5b4959a29e9944931f1eaa9315c",
    "human_eval-1.0.3-py3-none-any.whl": "b4e2844c8655a2db4780f6092834cb6ab15c130c56ba0516b15028ccc413dbce",
}
# Software English for the background table only; parsed with ast, never run.
TEXT_WHEELS = {
    "django-5.2.1-py3-none-any.whl": "a9b680e84f9a0e71da83e399f1e922e1ab37b2173ced046b541c72e1589a5961",
    "sqlalchemy-2.0.41-py3-none-any.whl": "57df5dc6fdb5ed1a88a1ed2195fd31927e705cad62dedd86b46972752a80f576",
}
_LT = "langtest-2.8.0-py3-none-any.whl"
_HE = "human_eval-1.0.3-py3-none-any.whl"
# (name, wheel, member, text fields, permissive licence)
DATASETS = (
    ("causal-judgment", _LT, "langtest/data/Bigbench/Causal-judgment/test.jsonl", ("passage", "question"), True),
    ("narrative", _LT, "langtest/data/Bigbench/Abstract-narrative-understanding/test.jsonl", ("question",), True),
    ("commonsense", _LT, "langtest/data/CommonsenseQA/test.jsonl", ("question",), True),
    ("mmlu", _LT, "langtest/data/MMLU/test.jsonl", ("question",), True),
    ("hellaswag", _LT, "langtest/data/HellaSwag/test.jsonl", ("question",), True),
    ("humaneval", _HE, "human_eval/data/HumanEval.jsonl.gz", ("prompt",), True),
    ("boolq", _LT, "langtest/data/BoolQ/test.jsonl", ("question",), False),
    ("contracts", _LT, "langtest/data/Consumer-Contracts/test.jsonl", ("question",), False),
    ("liveqa", _LT, "langtest/data/LiveQA/test.jsonl", ("question",), False),
    ("logiqa", _LT, "langtest/data/LogiQA/test.jsonl", ("passage", "question"), False),
    ("asdiv", _LT, "langtest/data/ASDiv/test.jsonl", ("passage", "question"), False),
    ("fiqa", _LT, "langtest/data/Fiqa/test.jsonl", ("question",), False),
)


class BlindSetError(RuntimeError):
    pass


def _pinned(wheels: Path, wheel: str, digest: str) -> Path:
    path = wheels / wheel
    if not path.is_file() or sha256_bytes(path.read_bytes()) != digest:
        raise BlindSetError(f"{wheel}: missing or not the pinned file")
    return path


def _rows(wheels: Path, wheel: str, member: str) -> list[dict[str, Any]]:
    with zipfile.ZipFile(_pinned(wheels, wheel, WHEELS[wheel])) as archive:
        raw = archive.read(member)
    text = (gzip.decompress(raw) if member.endswith(".gz") else raw).decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _text(row: Mapping[str, Any], fields: tuple[str, ...]) -> str:
    parts = [str(row[f]).strip() for f in fields if row.get(f) not in (None, "", "-")]
    return " ".join(parts)[:MAX_CHARS].strip()


def _docstrings(wheels: Path) -> Iterator[str]:
    for wheel, digest in sorted(TEXT_WHEELS.items()):
        with zipfile.ZipFile(_pinned(wheels, wheel, digest)) as archive:
            for member in sorted(n for n in archive.namelist() if n.endswith(".py")):
                yield from _module_docstrings(archive.read(member).decode("utf-8"))


def _module_docstrings(code: str) -> Iterator[str]:
    documented = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, documented) and (text := ast.get_docstring(node)):
            yield text


def _draws(name: str, total: int) -> tuple[list[int], list[int], list[int]]:
    order = random.Random(f"{SEED}:{name}").sample(range(total), total)
    return tuple(order[i * PER_DATASET:(i + 1) * PER_DATASET] for i in range(3))


def _entry(name: str, wheel: str, member: str, row: int, text: str) -> dict[str, Any]:
    return {"id": f"{name}-{row}", "wheel": wheel, "member": member, "row": row,
            "prompt_sha256": sha256_bytes(text.encode("utf-8"))}


def iter_datasets(wheels: Path) -> Iterator[tuple[tuple, list[str]]]:
    for spec in DATASETS:
        yield spec, [_text(r, spec[3]) for r in _rows(wheels, spec[1], spec[2])]


def _positives(source: Path | str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    trusted = {r["path"]: r["sha256"] for r in load_ledger()["records"]}
    first: list[dict[str, Any]] = []
    second: list[dict[str, Any]] = []
    for item in iter_source(source):
        if not (item.path.startswith("skills/") and item.path.endswith("/evals/evals.json")):
            continue
        if trusted.get(item.path) != sha256_bytes(item.content):
            raise BlindSetError(f"{item.path}: bytes differ from the source ledger")
        one, two = _method_positives(item.path.split("/")[1], strict_json_loads(item.content))
        first.extend(one)
        second.extend(two)
    return sorted(first, key=lambda c: c["id"]), sorted(second, key=lambda c: c["id"])


def _method_positives(method: str, body: Mapping[str, Any]) -> tuple[list, list]:
    evals = body["evals"]
    picked = random.Random(f"{SEED}:{method}").sample(evals, min(PER_METHOD, len(evals)))
    rest = [e for e in evals if e not in picked]
    later = random.Random(f"{SEED}:{method}:confirm").sample(rest, min(PER_METHOD, len(rest)))
    return _positive_cases(method, picked), _positive_cases(method, later)


def _positive_cases(method: str, evals: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": f"{method}-eval-{e['id']}", "expect": [method], "prompt": e["prompt"],
             "prompt_sha256": sha256_bytes(e["prompt"].encode("utf-8"))} for e in evals]


def build_blind(source: Path | str, wheels: Path | str) -> tuple[dict[str, Any], dict[str, Any]]:
    negative, dev, confirm, frequencies, documents = [], [], [], Counter(), 0
    for (name, wheel, member, _, permissive), texts in iter_datasets(Path(wheels)):
        held, tuning, later = _draws(name, len(texts))
        confirm += [_entry(name, wheel, member, i, texts[i]) for i in later]
        negative += [_entry(name, wheel, member, i, texts[i]) for i in held]
        dev += [_entry(name, wheel, member, i, texts[i]) for i in tuning]
        if permissive:
            drawn = set(held) | set(tuning) | set(later)
            for index, text in enumerate(texts):
                if index not in drawn:
                    documents += 1
                    frequencies.update(set(tokenize(text)))
    for text in _docstrings(Path(wheels)):
        documents += 1
        frequencies.update(set(tokenize(text)))
    positive, later_positive = _positives(source)
    second = {"negative": confirm, "positive": later_positive}
    return _sealed_cases(negative, dev, positive, second), _sealed_background(frequencies, documents)


def _seal(body: dict[str, Any], key: str) -> dict[str, Any]:
    body[key] = canonical_hash({k: v for k, v in body.items() if k != key})
    return body


def _sealed_cases(negative: list, dev: list, positive: list, confirm: dict) -> dict[str, Any]:
    return _seal({"schema": BLIND_SCHEMA, "seed": SEED, "wheels": WHEELS,
                  "positive_license": "MIT (upstream eval prompts, Copyright (c) 2025 Corey Haines)",
                  "negative": negative, "dev": dev, "positive": positive, "confirm": confirm}, "blind_hash")


def _sealed_background(frequencies: Counter, documents: int) -> dict[str, Any]:
    kept = {term: count for term, count in sorted(frequencies.items()) if count >= 3}
    return _seal({"schema": BACKGROUND_SCHEMA, "documents": documents,
                  "sources": "term counts from BIG-bench (Apache-2.0), CommonsenseQA, MMLU, HellaSwag, HumanEval (MIT), "
                             "and docstrings of Django (BSD-3-Clause) and SQLAlchemy (MIT)",
                  "df": kept}, "background_hash")


def render(body: Mapping[str, Any]) -> str:
    return json.dumps(body, indent=None, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"


def _load(path: Path, schema: str, key: str) -> dict[str, Any]:
    body = strict_json_loads(path.read_text(encoding="utf-8"))
    rest = {k: v for k, v in body.items() if k != key}
    if body.get("schema") != schema or body.get(key) != canonical_hash(rest):
        raise BlindSetError(f"{path.name}: seal mismatch")
    return body


def load_blind(path: Path | str = BLIND_PATH) -> dict[str, Any]:
    return _load(Path(path), BLIND_SCHEMA, "blind_hash")


def resolve_prompts(entries: list[Mapping[str, Any]], wheels: Path | str) -> list[str]:
    """Rebuild the text behind manifest entries, refusing any that changed."""
    specs = {(d[1], d[2]): d[3] for d in DATASETS}
    cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
    out = []
    for entry in entries:
        key = (entry["wheel"], entry["member"])
        if key not in cache:
            cache[key] = _rows(Path(wheels), *key)
        text = _text(cache[key][entry["row"]], specs[key])
        if sha256_bytes(text.encode("utf-8")) != entry["prompt_sha256"]:
            raise BlindSetError(f"{entry['id']}: prompt differs from the manifest")
        out.append(text)
    return out
