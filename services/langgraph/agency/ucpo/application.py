"""A functional application page inside a generated site: contract, journeys and source (A08).

One typed collection (create, list, edit, filter, delete) compiled from ``WebsiteBrief.application``. It is
``FRONTEND_ONLY``: records live in the visitor's browser behind a ``Repository`` interface, and the server side is
declared as not implemented instead of being implied. The page says so to its visitors.

Every behaviour is a *journey*: steps compiled here, stored in the IR, required by the release contract and executed in
real Chromium by ``qa_runner.cjs``. The generated page never reports its own success.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from .contracts import AppField, ApplicationBrief, ApplicationSpec, JourneySpec, Requirement

BOUNDARY_TEXT = ("Entries stay in this browser only. No server receives them, and clearing the browser's data removes them.")
UNREADABLE_TEXT = "Saved entries could not be read. They have been left unchanged."
REFUSED_TEXT = "Not saved. The entry could not be stored."
BACKEND_BOUNDARY = {
    "status": "NOT_IMPLEMENTED", "interface": "lib/repository.ts#Repository", "operations": ["list", "save", "remove", "reset"],
    "required_before_integration": ["authentication", "authorization per record", "server-side validation", "durable storage",
                                    "concurrent-edit rules", "retention and privacy review"],
}
_JSON_TYPE = {"text": {"type": "string", "minLength": 1, "maxLength": 500}, "number": {"type": "number"},
              "date": {"type": "string", "format": "date"}}


def data_contract(app: ApplicationBrief) -> dict[str, Any]:
    """JSON Schema of one stored record's values. The page validates the same rules on save and on load."""
    props = {f.name: {"enum": list(f.options)} if f.kind == "choice" else dict(_JSON_TYPE[f.kind]) for f in app.fields}
    return {"type": "object", "additionalProperties": False, "properties": props,
            "required": [f.name for f in app.fields if f.required]}


# ------------------------------------------------------------------------------ journeys


def _sample(app: ApplicationBrief, which: str) -> list[dict[str, str]]:
    """Clearly synthetic values, distinct per field so a mix-up between fields is visible."""
    second = which == "B"
    values = {"number": "34" if second else "12", "date": "2031-02-20" if second else "2030-01-15"}
    out = []
    for i, f in enumerate(app.fields):
        value = f.options[1 if second else 0] if f.kind == "choice" else values.get(f.kind, f"Sample {which}{i + 1}")
        out.append({"label": f.label, "kind": f.kind, "value": value})
    return out


def _fill(entries: list[dict[str, str]]) -> list[dict[str, Any]]:
    return [{"op": "fill", **e} for e in entries]


def journeys(app: ApplicationBrief, storage_key: str) -> tuple[JourneySpec, ...]:
    a, b = _sample(app, "A"), _sample(app, "B")
    first, name_a, name_b = app.fields[0].label, a[0]["value"], b[0]["value"]
    save, opened = {"op": "click", "name": f"Save {app.noun}"}, {"op": "open"}
    changed = "Changed" + "x" * 120          # one unbroken word: it must wrap, not push the page sideways
    create = [*_fill(a), save, {"op": "rows", "count": 1}]
    whole = {"op": "row_has", "texts": [e["value"] for e in a]}
    stored = lambda n: {"op": "stored", "key": storage_key, "count": n}  # noqa: E731 - reads the browser's storage, not the page
    listed = {"op": "heading_focused", "text": "Saved entries"}  # the control just used is gone; focus must not fall to the page
    number = next((f for f in app.fields if f.kind == "number"), None)
    invalid = [opened, save, {"op": "invalid", "label": first}, {"op": "rows", "count": 0}, stored(None), {"op": "audit", "state": "errors"}]
    if number:
        invalid += [*_fill(a), {"op": "fill", "label": number.label, "kind": "number", "value": "abc"}, save,
                    {"op": "invalid", "label": number.label}, {"op": "rows", "count": 0}]
    steps: dict[str, tuple[str, list[dict[str, Any]]]] = {
        "empty": ("With nothing saved, the page says so", [opened, {"op": "text", "text": app.empty_text}, {"op": "rows", "count": 0}]),
        "invalid": ("A missing or malformed value is refused, explained and focused; nothing is saved", invalid),
        "create": ("A valid entry is saved, announced and shown in full",
                   [opened, *create, whole, {"op": "status", "text": "Saved."}, stored(1), {"op": "audit", "state": "one entry"}]),
        "persist": ("A saved entry is still there after a reload", [opened, *create, {"op": "reload"}, {"op": "rows", "count": 1}, whole]),
        "edit": ("An entry can be changed; the old value is gone",
                 [opened, *create, {"op": "click", "name": f"Edit {name_a}"}, {"op": "field_focused", "label": first},
                  {"op": "click", "name": "Cancel editing"}, listed, {"op": "click", "name": f"Edit {name_a}"}, *({"op": "value", **e} for e in a),
                  {"op": "fill", "label": first, "kind": "text", "value": changed}, save, listed, {"op": "rows", "count": 1},
                  {"op": "row_has", "texts": [changed]}, {"op": "absent", "text": name_a}, stored(1), {"op": "audit", "state": "long entry"}]),
        "filter": ("The filter narrows the list and says when nothing matches",
                   [opened, *create, *_fill(b), save, {"op": "rows", "count": 2},
                    {"op": "fill", "label": "Filter", "kind": "text", "value": name_b.lower()}, {"op": "rows", "count": 1},
                    {"op": "row_has", "texts": [name_b]}, {"op": "fill", "label": "Filter", "kind": "text", "value": "zzzz"},
                    {"op": "rows", "count": 0}, {"op": "text", "text": "Nothing matches the filter."},
                    {"op": "fill", "label": "Filter", "kind": "text", "value": ""}, {"op": "rows", "count": 2}]),
        "delete": ("Deleting asks first, can be declined, and lasts",
                   [opened, *create, {"op": "click", "name": f"Delete {name_a}"}, {"op": "focused", "name": f"Keep {name_a}"},
                    {"op": "audit", "state": "confirm delete"}, {"op": "click", "name": f"Keep {name_a}"}, {"op": "rows", "count": 1},
                    {"op": "click", "name": f"Delete {name_a}"}, {"op": "click", "name": f"Confirm delete {name_a}"},
                    {"op": "rows", "count": 0}, stored(0), {"op": "reload"}, {"op": "rows", "count": 0}]),
        "keyboard": ("An entry can be created with the keyboard alone",
                     [opened, {"op": "type_form", "entries": a}, {"op": "rows", "count": 1}, whole]),
        "unreadable": ("Unreadable saved data is reported and never overwritten without a decision",
                       [opened, {"op": "seed", "key": storage_key, "value": "{broken"}, {"op": "text", "text": UNREADABLE_TEXT},
                        *_fill(a), save, {"op": "status", "text": REFUSED_TEXT}, {"op": "raw", "key": storage_key, "value": "{broken"},
                        {"op": "click", "name": "Discard unreadable entries"}, listed, *create]),
        "refused": ("When the browser refuses to store, the page says the entry was not saved",
                    [opened, {"op": "refuse_storage"}, *_fill(a), save, {"op": "status", "text": REFUSED_TEXT}, {"op": "rows", "count": 0},
                     {"op": "value", **a[0]}]),
    }
    return tuple(JourneySpec(journey_id=k, statement=text, steps=tuple(s), req_ref=f"req.app.journey.{k}")
                 for k, (text, s) in steps.items())


def compile_application(app: ApplicationBrief) -> ApplicationSpec:
    key = f"amc-app.{app.slug}.v1"
    texts = {"req.app.description": app.description, "req.app.empty": app.empty_text, "req.app.boundary": BOUNDARY_TEXT,
             **{f"req.app.field.{f.name}": f.label for f in app.fields}}
    return ApplicationSpec(page_id=app.slug, route=f"/{app.slug}/", noun=app.noun, fields=app.fields, storage_key=key, texts=texts,
                           data_contract=data_contract(app), backend_boundary=BACKEND_BOUNDARY, journeys=journeys(app, key))


def requirements(app: Optional[ApplicationBrief]) -> list[Requirement]:
    if app is None:
        return []
    spec = compile_application(app)
    source = {"req.app.boundary": "contract:amc-ucpo-application/v1"}
    out = [Requirement(req_id=k, kind="APP_TEXT", statement=f"{spec.route} shows {text!r}", stages=("ir", "source", "rendered"),
                       subject={"page": spec.page_id, "route": spec.route, "text": text}, source_ref=source.get(k, "brief.application"))
           for k, text in spec.texts.items()]
    return out + [Requirement(req_id=j.req_ref, kind="APP_JOURNEY", statement=j.statement, stages=("ir", "source", "rendered"),
                              subject={"page": spec.page_id, "route": spec.route, "journey": j.journey_id, "steps": len(j.steps)},
                              source_ref="contract:amc-ucpo-application/v1") for j in spec.journeys]


def stage_verdict(r: Requirement, spec: Optional[dict[str, Any]]) -> tuple[str, str]:
    """Does this stage's application (IR, or the generated contract file) still carry the requirement?"""
    if spec is None:
        return "FAIL", "missing: no application"
    if r.kind == "APP_TEXT":
        found = spec["texts"].get(r.req_id)
        return ("FAIL", "missing") if found is None else (("PASS", "") if found == r.subject["text"] else ("FAIL", f"changed: {found!r}"))
    steps = next((j["steps"] for j in spec["journeys"] if j["req_ref"] == r.req_id), None)
    if steps is None:
        return "FAIL", "missing"
    return ("PASS", "") if len(steps) == r.subject["steps"] else ("FAIL", "changed: journey steps differ")


def runner_journeys(spec: Optional[ApplicationSpec]) -> list[dict[str, Any]]:
    """What the browser runner executes. Empty when the site has no application."""
    return [{"id": j.journey_id, "route": spec.route, "steps": [dict(s) for s in j.steps], "req": j.req_ref}
            for j in spec.journeys] if spec else []


def contract_file(spec: ApplicationSpec) -> dict[str, Any]:
    return {"schema_version": "amc-ucpo-application/v1", "classification": spec.classification, "page_id": spec.page_id,
            "route": spec.route, "noun": spec.noun, "storage_key": spec.storage_key, "texts": spec.texts,
            "fields": [f.model_dump(mode="json") for f in spec.fields], "record": spec.data_contract,
            "backend_boundary": spec.backend_boundary, "journeys": [j.model_dump(mode="json") for j in spec.journeys]}


# ------------------------------------------------------------------------------ source

APP_CSS = """
/* Application page. Colours come only from the token variables. */
.app { display: grid; gap: var(--amc-space-s5); padding: clamp(2rem, 6vw, 5rem) clamp(1rem, 5vw, 4rem); max-width: 72rem;
  background: var(--amc-color-paper); color: var(--amc-color-ink); overflow-wrap: anywhere; }
.app h1 { margin: 0; max-width: 18ch; font-family: var(--amc-font-display); font-weight: var(--amc-weight-display);
  letter-spacing: -0.03em; line-height: 1.05; font-size: clamp(2rem, 6vw, 4rem); }
.app h2 { margin: 0 0 var(--amc-space-s3); font-size: 1.5rem; }
.app h2:focus { outline: none; }
.app p { margin: 0; max-width: 62ch; }
.app__note { border-top: 1px solid var(--amc-color-ink); padding-top: var(--amc-space-s2); }
.app__form { display: grid; gap: var(--amc-space-s3); max-width: 36rem; }
.app__field { display: grid; gap: var(--amc-space-s1); }
.app__field label { font-weight: 700; }
.app input, .app select { width: 100%; min-height: var(--amc-target-min); padding: 0.6rem 0.75rem; font: inherit;
  color: var(--amc-color-ink); background: var(--amc-color-paper); border: 1px solid var(--amc-color-ink); border-radius: 0; }
/* :focus-within: a date field's own calendar button is a stop inside the field, and the field must still show it. */
.app input:focus-within, .app select:focus { outline: var(--amc-focus-ring) solid var(--amc-color-ink); outline-offset: 3px; }
.app [aria-invalid="true"] { border-width: 3px; }
.app__error { font-weight: 700; }
.app__actions { display: flex; flex-wrap: wrap; gap: var(--amc-space-s2); }
.app button { min-height: var(--amc-target-min); padding: 0.6rem 1.1rem; font: inherit; font-weight: 700; cursor: pointer;
  color: var(--amc-color-ink); background: var(--amc-color-paper); border: 1px solid var(--amc-color-ink); border-radius: 0; }
.app button.app__primary { color: var(--app-cta-fg); background: var(--app-cta-bg); }
.app__list { display: grid; gap: var(--amc-space-s3); margin: var(--amc-space-s3) 0 0; padding: 0; list-style: none; }
.app__list li { display: grid; gap: var(--amc-space-s2); border-top: 1px solid var(--amc-color-ink); padding-top: var(--amc-space-s3); }
.app__list dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(12rem, 100%), 1fr)); gap: var(--amc-space-s2); margin: 0; }
.app__list dt { font-size: 0.875rem; }
.app__list dd { margin: 0; font-weight: 700; }
"""

CONTRACT_TS = '''import contract from "../content/app-contract.json";

export type Field = { name: string; label: string; kind: "text" | "number" | "date" | "choice"; required: boolean; options: string[] };
export type Value = string | number;
export type Values = Record<string, Value>;
export type Entry = { id: number; values: Values };
export type Draft = Record<string, string>;
export type AppContract = { page_id: string; noun: string; storage_key: string; texts: Record<string, string>; fields: Field[] };

export const app = contract as unknown as AppContract;

function isDate(text: string): boolean {
  const time = Date.parse(`${text}T00:00:00Z`);
  return /^\\d{4}-\\d{2}-\\d{2}$/.test(text) && !Number.isNaN(time) && new Date(time).toISOString().startsWith(text);
}

/** Why this text is not acceptable for the field, or null. */
export function problem(field: Field, text: string): string | null {
  if (!text) return field.required ? `${field.label} is required.` : null;
  if (field.kind === "number" && !Number.isFinite(Number(text))) return `${field.label} must be a number.`;
  if (field.kind === "date" && !isDate(text)) return `${field.label} must be a date.`;
  if (field.kind === "choice" && !field.options.includes(text)) return `${field.label} must be one of the choices.`;
  if (text.length > 500) return `${field.label} must be at most 500 characters.`;
  return null;
}

export function toValues(draft: Draft): Values {
  const out: Values = {};
  for (const field of app.fields) {
    const text = (draft[field.name] ?? "").trim();
    if (text) out[field.name] = field.kind === "number" ? Number(text) : text;
  }
  return out;
}

export function toDraft(values: Values): Draft {
  return Object.fromEntries(app.fields.map((f) => [f.name, f.name in values ? String(values[f.name]) : ""]));
}

/** Stored data is untrusted: every record is checked against the same rules as the form. */
export function parseEntries(raw: string): Entry[] | null {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!Array.isArray(data)) return null;
  const known = new Set(app.fields.map((f) => f.name));
  const ids = new Set<number>();
  for (const row of data as unknown[]) {
    if (typeof row !== "object" || row === null) return null;
    const { id, values } = row as { id?: unknown; values?: unknown };
    if (typeof id !== "number" || !Number.isInteger(id) || ids.has(id) || typeof values !== "object" || values === null) return null;
    ids.add(id);
    const stored = values as Record<string, unknown>;
    if (Object.keys(stored).some((k) => !known.has(k))) return null;
    for (const field of app.fields) {
      const value = stored[field.name];
      if (value !== undefined && typeof value !== (field.kind === "number" ? "number" : "string")) return null;
      if (problem(field, value === undefined ? "" : String(value))) return null;
    }
  }
  return data as Entry[];
}
'''

REPOSITORY_TS = '''import { app, parseEntries, type Entry, type Values } from "./app-contract";

export type Listing = { entries: Entry[]; unreadable: boolean };

/** The backend boundary. Asynchronous, so a server-backed implementation can replace this one without changing the page. */
export interface Repository {
  list(): Promise<Listing>;
  /** Creates when id is null. False means nothing was stored. */
  save(id: number | null, values: Values): Promise<boolean>;
  remove(id: number): Promise<boolean>;
  reset(): Promise<boolean>;
}

function write(entries: Entry[]): boolean {
  try {
    window.localStorage.setItem(app.storage_key, JSON.stringify(entries));
    return true;
  } catch {
    return false;
  }
}

function read(): Listing {
  let raw: string | null;
  try {
    raw = window.localStorage.getItem(app.storage_key);
  } catch {
    return { entries: [], unreadable: true };
  }
  if (raw === null) return { entries: [], unreadable: false };
  const entries = parseEntries(raw);
  return entries ? { entries, unreadable: false } : { entries: [], unreadable: true };
}

/** This browser only. Each change re-reads first, so another tab's entries are kept. */
export const browserRepository: Repository = {
  async list() {
    return read();
  },
  async save(id, values) {
    const { entries, unreadable } = read();
    if (unreadable) return false;
    if (id === null) return write([...entries, { id: entries.reduce((n, e) => Math.max(n, e.id), 0) + 1, values }]);
    if (!entries.some((e) => e.id === id)) return false;
    return write(entries.map((e) => (e.id === id ? { id, values } : e)));
  },
  async remove(id) {
    const { entries, unreadable } = read();
    return !unreadable && write(entries.filter((e) => e.id !== id));
  },
  async reset() {
    return write([]);
  },
};
'''

APP_VIEW = '''"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { app, problem, toDraft, toValues, type Draft, type Entry, type Field } from "../lib/app-contract";
import { browserRepository as repository, type Listing } from "../lib/repository";

const UNREADABLE = __UNREADABLE__;
const REFUSED = __REFUSED__;
const nameOf = (entry: Entry) => String(entry.values[app.fields[0].name]);
const matches = (entry: Entry, query: string) =>
  Object.values(entry.values).some((v) => String(v).toLowerCase().includes(query.trim().toLowerCase()));

function FieldInput({ field, value, error, onChange }: { field: Field; value: string; error?: string; onChange: (v: string) => void }) {
  const id = `field-${field.name}`;
  const shared = { id, value, "aria-required": field.required, "aria-invalid": error ? true : undefined,
    "aria-describedby": error ? `${id}-hint ${id}-error` : `${id}-hint` };
  return (
    <div className="app__field">
      <label htmlFor={id} data-req={`req.app.field.${field.name}`}>{field.label}</label>
      {field.kind === "choice" ? (
        <select {...shared} onChange={(e) => onChange(e.target.value)}>
          <option value="">Choose one</option>
          {field.options.map((option) => <option key={option} value={option}>{option}</option>)}
        </select>
      ) : (
        <input {...shared} type={field.kind === "date" ? "date" : "text"} inputMode={field.kind === "number" ? "decimal" : undefined}
          autoComplete="off" onChange={(e) => onChange(e.target.value)} />
      )}
      <span id={`${id}-hint`}>{field.required ? "Required" : "Optional"}</span>
      {error ? <span id={`${id}-error`} className="app__error">{error}</span> : null}
    </div>
  );
}

function EntryForm({ editing, onSave, onCancel }: { editing: Entry | null; onSave: (d: Draft) => Promise<boolean>; onCancel: () => void }) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(editing ? editing.values : {}));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const changing = editing !== null;
  useEffect(() => {
    if (changing) document.getElementById(`field-${app.fields[0].name}`)?.focus();
  }, [changing]);
  async function submit(event: FormEvent) {
    event.preventDefault();
    const found: Record<string, string> = {};
    for (const field of app.fields) {
      const message = problem(field, (draft[field.name] ?? "").trim());
      if (message) found[field.name] = message;
    }
    setErrors(found);
    const firstBad = app.fields.find((f) => found[f.name]);
    if (firstBad) document.getElementById(`field-${firstBad.name}`)?.focus();
    else if (await onSave(draft)) setDraft(toDraft({}));
  }
  return (
    <section aria-labelledby="form-title">
      <h2 id="form-title">{editing ? `Edit ${app.noun}` : `Add ${app.noun}`}</h2>
      <form className="app__form" noValidate onSubmit={submit}>
        {app.fields.map((field) => (
          <FieldInput key={field.name} field={field} value={draft[field.name] ?? ""} error={errors[field.name]}
            onChange={(value) => setDraft((d) => ({ ...d, [field.name]: value }))} />
        ))}
        <div className="app__actions">
          <button type="submit" className="app__primary">{`Save ${app.noun}`}</button>
          {editing ? <button type="button" onClick={onCancel}>Cancel editing</button> : null}
        </div>
      </form>
    </section>
  );
}

function EntryRow({ entry, onEdit, onDelete }: { entry: Entry; onEdit: () => void; onDelete: () => void }) {
  const [asking, setAsking] = useState(false);
  const keep = useRef<HTMLButtonElement>(null);
  const remove = useRef<HTMLButtonElement>(null);
  const declined = useRef(false);
  useEffect(() => {
    if (asking) keep.current?.focus();
    else if (declined.current) remove.current?.focus();
    declined.current = asking;
  }, [asking]);
  const name = nameOf(entry);
  return (
    <li data-app-row={entry.id}>
      <dl>
        {app.fields.filter((f) => f.name in entry.values).map((f) => (
          <div key={f.name}><dt>{f.label}</dt><dd>{String(entry.values[f.name])}</dd></div>
        ))}
      </dl>
      {asking ? (
        <div className="app__actions" role="group" aria-label={`Delete ${name}?`}>
          <button type="button" onClick={onDelete}>{`Confirm delete ${name}`}</button>
          <button type="button" ref={keep} onClick={() => setAsking(false)}>{`Keep ${name}`}</button>
        </div>
      ) : (
        <div className="app__actions">
          <button type="button" onClick={onEdit}>{`Edit ${name}`}</button>
          <button type="button" ref={remove} onClick={() => setAsking(true)}>{`Delete ${name}`}</button>
        </div>
      )}
    </li>
  );
}

export function AppView({ title }: { title: string }) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [editing, setEditing] = useState<Entry | null>(null);
  const [query, setQuery] = useState("");
  const [message, setMessage] = useState("");
  const listTitle = useRef<HTMLHeadingElement>(null);
  const toList = () => listTitle.current?.focus();  // the control just used is gone
  const refresh = useCallback(async () => setListing(await repository.list()), []);
  useEffect(() => {
    void refresh();
    const other = () => void refresh();
    window.addEventListener("storage", other);
    return () => window.removeEventListener("storage", other);
  }, [refresh]);

  async function save(draft: Draft): Promise<boolean> {
    const ok = await repository.save(editing ? editing.id : null, toValues(draft));
    setMessage(ok ? (editing ? "Changes saved." : "Saved.") : REFUSED);
    if (ok) setEditing(null);
    await refresh();
    if (ok && editing) toList();
    return ok;
  }
  async function remove(entry: Entry) {
    const ok = await repository.remove(entry.id);
    setMessage(ok ? "Deleted." : "Not deleted. The change could not be stored.");
    if (ok && editing?.id === entry.id) setEditing(null);
    await refresh();
    toList();
  }
  async function discard() {
    const ok = await repository.reset();
    setMessage(ok ? "Unreadable entries discarded." : REFUSED);
    await refresh();
    if (ok) toList();
  }

  const entries = listing?.entries ?? [];
  const shown = query.trim() ? entries.filter((e) => matches(e, query)) : entries;
  return (
    <div className="app">
      <h1>{title}</h1>
      <p data-req="req.app.description">{app.texts["req.app.description"]}</p>
      <p className="app__note" data-req="req.app.boundary">{app.texts["req.app.boundary"]}</p>
      <p role="status">{message}</p>
      <EntryForm key={editing ? editing.id : "new"} editing={editing} onSave={save} onCancel={() => { setEditing(null); toList(); }} />
      <section aria-labelledby="list-title">
        <h2 id="list-title" ref={listTitle} tabIndex={-1}>Saved entries</h2>
        {listing === null ? <p>Loading saved entries.</p> : null}
        {listing?.unreadable ? (
          <div className="app__field">
            <p className="app__error">{UNREADABLE}</p>
            <div className="app__actions"><button type="button" onClick={discard}>Discard unreadable entries</button></div>
          </div>
        ) : null}
        {listing && !listing.unreadable && !entries.length ? <p data-req="req.app.empty">{app.texts["req.app.empty"]}</p> : null}
        {entries.length ? (
          <div className="app__field">
            <label htmlFor="app-filter">Filter</label>
            <input id="app-filter" type="text" autoComplete="off" value={query} onChange={(e) => setQuery(e.target.value)} />
          </div>
        ) : null}
        {entries.length && !shown.length ? <p>Nothing matches the filter.</p> : null}
        <ul className="app__list">
          {shown.map((entry) => (
            <EntryRow key={entry.id} entry={entry} onEdit={() => { setMessage(""); setEditing(entry); }} onDelete={() => void remove(entry)} />
          ))}
        </ul>
      </section>
    </div>
  );
}
'''.replace("__UNREADABLE__", json.dumps(UNREADABLE_TEXT)).replace("__REFUSED__", json.dumps(REFUSED_TEXT))

APP_PAGE = '''import { page, site } from "../lib/site";
import { AppView } from "./AppView";
import { SiteFooter } from "./SiteFooter";
import { SiteHeader } from "./SiteHeader";

export function AppPage({ pageId }: { pageId: string }) {
  const p = page(pageId);
  return (
    <>
      <SiteHeader current={pageId} />
      <main id="main" tabIndex={-1} data-req={p.req} data-page={pageId} data-site={site.organization ? "ucpo" : ""}>
        <AppView title={p.title} />
      </main>
      <SiteFooter />
    </>
  );
}
'''


def route_file(page_id: str) -> str:
    return ('import type { Metadata } from "next";\nimport { AppPage } from "../../components/AppPage";\n'
            'import { pageMetadata } from "../../components/PageView";\n\n'
            f'export const metadata: Metadata = pageMetadata({json.dumps(page_id)});\n\n'
            f'export default function Page() {{\n  return <AppPage pageId={{{json.dumps(page_id)}}} />;\n}}\n')


def source_files(spec: ApplicationSpec) -> dict[str, tuple[str, str, list[str]]]:
    """path -> (text, role, requirement ids). Added to the site's tree and scanned with it."""
    text_refs, journey_refs = sorted(spec.texts), [j.req_ref for j in spec.journeys]
    return {
        "content/app-contract.json": (json.dumps(contract_file(spec), indent=2, sort_keys=True, ensure_ascii=False) + "\n", "contract",
                                      text_refs + journey_refs),
        "lib/app-contract.ts": (CONTRACT_TS, "component", ["req.app.journey.invalid", "req.app.journey.unreadable"]),
        "lib/repository.ts": (REPOSITORY_TS, "component", ["req.app.journey.persist", "req.app.journey.refused"]),
        "components/AppView.tsx": (APP_VIEW, "component", text_refs + journey_refs),
        "components/AppPage.tsx": (APP_PAGE, "component", [f"req.page.{spec.page_id}"]),
    }


__all__ = ["APP_CSS", "BACKEND_BOUNDARY", "BOUNDARY_TEXT", "AppField", "compile_application", "contract_file", "data_contract",
           "journeys", "requirements", "route_file", "runner_journeys", "source_files", "stage_verdict"]
