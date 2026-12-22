#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NeuroSchema (https://neuroschema.org) client for the BrainKB MCP tools.

NeuroSchema is a catalog of neuroscience ontologies, schemas, vocabularies, atlases
and data standards, each scored automatically (0-100, grades A-E) on FAIR principles,
ontology quality, maintenance and adoption. It has no query API: the site publishes
static JSON files (https://neuroschema.org/api-docs/), open to anyone, no key. This
module reads those files and answers the questions the server's tools ask.

The catalog grows with contributions, so nothing here assumes its size or contents:

  * Search runs over /search-index.json, the compact list (about 0.5 kB a resource).
    /catalog.json, which carries every full record, is never fetched.
  * A full record is fetched on demand, one resource at a time, from
    /o/<id>/entry.json, and kept in a bounded LRU.
  * Categories, kinds, formats, species and grades are whatever the data holds at the
    time; none are listed in this file.
  * Every list a tool returns is paged.

Files are cached in memory for NEUROSCHEMA_CACHE_TTL_SEC and then revalidated with
If-None-Match, so an unchanged file costs a 304. If the site cannot be reached, the
last copy is served and the result says so (`stale`).

Configuration (env, all optional):
  NEUROSCHEMA_URL            Site to read (default https://neuroschema.org). Fixed by
                             the deployment, never taken from a caller.
  NEUROSCHEMA_CACHE_TTL_SEC  Seconds before a cached file is revalidated (default 600,
                             the site's own Cache-Control max-age).
  NEUROSCHEMA_ENTRY_CACHE    Full records kept in memory (default 256).
  NEUROSCHEMA_MAX_FILE_BYTES Largest file accepted (default 50 MB).

No MCP imports: importable and testable on its own (test_neuroschema.py).
"""
from __future__ import annotations

import difflib
import html
import json
import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, urlencode

import httpx


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


BASE_URL = (os.getenv("NEUROSCHEMA_URL") or "https://neuroschema.org").rstrip("/")
_TTL = max(0, _int_env("NEUROSCHEMA_CACHE_TTL_SEC", 600))
_ENTRY_CACHE = max(1, _int_env("NEUROSCHEMA_ENTRY_CACHE", 256))
_MAX_BYTES = max(1, _int_env("NEUROSCHEMA_MAX_FILE_BYTES", 50_000_000))
_RETRY_AFTER_FAILURE = 30  # seconds a stale copy is served before the site is tried again
MAX_PAGE = 100

_ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")        # catalog ids (catalog.schema.json)
_RUN_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]*$")   # run ids, e.g. 2026-10-27T21-18-26Z

_http = httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False,
                     headers={"User-Agent": "brainkb-mcp", "Accept": "application/json"})


class NeuroSchemaError(RuntimeError):
    """The site could not be read and there is no cached copy to fall back on."""

    def __init__(self, detail: str, status_code: int = 502) -> None:
        super().__init__(detail)
        self.status_code = status_code


class _Doc:
    __slots__ = ("data", "etag", "checked", "stale", "derived")

    def __init__(self, data: Any, etag: Optional[str], checked: float) -> None:
        self.data, self.etag, self.checked = data, etag, checked
        self.stale = False
        self.derived: Dict[str, Any] = {}  # indexes built from data; dropped with it


_lock = threading.Lock()
_docs: "OrderedDict[str, _Doc]" = OrderedDict()
_path_locks: Dict[str, threading.Lock] = {}
# The few site-wide files are never evicted; per-resource records and run snapshots are.
_PINNED = ("/search-index.json", "/ecosystem.json", "/contributors.json", "/runs/index.json")


def reset() -> None:
    """Forget every cached file (tests)."""
    with _lock:
        _docs.clear()


def _fetch(path: str) -> Optional[_Doc]:
    """The file at `path`, from cache when fresh. None if the site answers 404."""
    now = time.monotonic()
    with _lock:
        doc = _docs.get(path)
        if doc is not None:
            _docs.move_to_end(path)
            if now - doc.checked < _TTL:
                return doc
        plock = _path_locks.setdefault(path, threading.Lock())
    with plock:  # one refresh per file at a time; the others wait and reuse it
        with _lock:
            doc = _docs.get(path)
            if doc is not None and time.monotonic() - doc.checked < _TTL:
                return doc
        try:
            headers = {"If-None-Match": doc.etag} if doc is not None and doc.etag else {}
            with _http.stream("GET", f"{BASE_URL}{path}", headers=headers) as resp:
                if resp.status_code == 304 and doc is not None:
                    doc.checked, doc.stale = time.monotonic(), False
                    return doc
                if resp.status_code == 404:
                    with _lock:
                        _docs.pop(path, None)
                    return None
                if resp.status_code != 200:
                    raise NeuroSchemaError(f"{BASE_URL}{path} answered HTTP {resp.status_code}.")
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > _MAX_BYTES:
                        raise NeuroSchemaError(f"{BASE_URL}{path} is larger than {_MAX_BYTES} bytes "
                                               "(NEUROSCHEMA_MAX_FILE_BYTES).")
                new = _Doc(json.loads(bytes(body)), resp.headers.get("etag"), time.monotonic())
        except (httpx.HTTPError, ValueError, NeuroSchemaError) as e:
            if doc is not None:
                # Serve the last copy, and wait a little before trying the site again.
                doc.stale = True
                doc.checked = time.monotonic() - max(0, _TTL - _RETRY_AFTER_FAILURE)
                return doc
            if isinstance(e, NeuroSchemaError):
                raise
            raise NeuroSchemaError(f"Could not read {BASE_URL}{path}: {e}") from e
        with _lock:
            _docs[path] = new
            evictable = [p for p in _docs if p not in _PINNED]
            for p in evictable[:max(0, len(evictable) - _ENTRY_CACHE)]:
                del _docs[p]
                _path_locks.pop(p, None)
        return new


def _need(path: str) -> _Doc:
    doc = _fetch(path)
    if doc is None:
        raise NeuroSchemaError(f"{BASE_URL}{path} was not found.", 404)
    return doc


def _derived(doc: _Doc, key: str, build: Callable[[Any], Any]) -> Any:
    if key not in doc.derived:
        doc.derived[key] = build(doc.data)
    return doc.derived[key]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def compact(obj: Any) -> Any:
    """Drop empty values (None, '', [], {}), for compact results. False and 0 stay."""
    if isinstance(obj, dict):
        out = {k: compact(v) for k, v in obj.items()}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    if isinstance(obj, list):
        return [compact(v) for v in obj]
    return obj


def _page(items: List[Any], limit: int, offset: int) -> Tuple[List[Any], Dict[str, Any]]:
    limit = max(1, min(int(limit or 25), MAX_PAGE))
    offset = max(0, int(offset or 0))
    rows = items[offset:offset + limit]
    more = offset + len(rows) < len(items)
    page = {"offset": offset, "limit": limit, "returned": len(rows), "total": len(items),
            "has_more": more, "next_offset": offset + len(rows) if more else None}
    return rows, page


def _tally(values: Iterable[Any]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for v in values:
        if v not in (None, ""):
            out[str(v)] = out.get(str(v), 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0].lower())))


def _entry_url(entry_id: str) -> str:
    return f"{BASE_URL}/o/{entry_id}/"


def _with_source(out: Dict[str, Any], *docs: _Doc) -> Dict[str, Any]:
    out["source"] = BASE_URL
    if any(d.stale for d in docs):
        out["stale"] = ("NeuroSchema could not be reached just now; this is the last copy "
                        "read from it and may be out of date.")
    return out


def _error(detail: str, status: int = 404, **extra: Any) -> Dict[str, Any]:
    return {"error": True, "status_code": status, "detail": detail, **extra}


# --------------------------------------------------------------------------- #
# the search index
# --------------------------------------------------------------------------- #

def _index() -> _Doc:
    doc = _need("/search-index.json")
    if not isinstance(doc.data, list):
        raise NeuroSchemaError("NeuroSchema's search index is not a list; its format has changed.")
    return doc


def _names(rows: List[dict]) -> Dict[str, dict]:
    """Every way to name a resource (id, acronym, full name) -> its index row."""
    out: Dict[str, dict] = {}
    for key in ("id", "acronym", "name"):  # an id wins over another row's acronym or name
        for r in rows:
            for k in {_norm(r.get(key)), str(r.get(key) or "").lower()}:
                if k and k not in out:
                    out[k] = r
    return out


def resolve(resource: str) -> Optional[dict]:
    """The index row a caller means by an id, acronym or name (case and punctuation
    ignored), or None."""
    doc = _index()
    names = _derived(doc, "names", _names)
    text = str(resource or "").strip()
    return names.get(text.lower()) or names.get(_norm(text))


def _suggest(resource: str, n: int = 5) -> List[dict]:
    """Resources whose id, acronym or name is spelled nearly like `resource`."""
    names = _derived(_index(), "names", _names)
    out: List[dict] = []
    for k in difflib.get_close_matches(_norm(resource), list(names), n=n * 2, cutoff=0.75):
        r = names[k]
        if all(r["id"] != x["id"] for x in out):
            out.append({"id": r["id"], "acronym": r.get("acronym"), "name": r.get("name")})
    return out[:n]


def _unknown(resource: str) -> Dict[str, Any]:
    out = _error(f"No NeuroSchema resource is called {resource!r}. Use "
                 "brainkb_neuroschema_search to find one.")
    try:
        if (close := _suggest(resource)):
            out["did_you_mean"] = compact(close)
    except NeuroSchemaError:
        pass
    return out


def _haystack(r: dict) -> List[Tuple[str, int]]:
    """A row's searchable text by field, with the weight a match in it carries."""
    join = lambda v: _norm(" ".join(map(str, v))) if isinstance(v, list) else _norm(v)  # noqa: E731
    return [(_norm(r.get("id")), 8), (join(r.get("acronym")), 8), (join(r.get("name")), 6),
            (join(r.get("tags")), 4), (join(r.get("modules")), 3), (join(r.get("category")), 3),
            (join(r.get("kind")), 3), (join(r.get("formats")), 2), (join(r.get("species")), 2),
            (join(r.get("maintainer")), 2), (join(r.get("description")), 1)]


def _search_rows(rows: List[dict], q: str) -> List[dict]:
    """Rows matching the query, best first. Every word must match the start of a word
    somewhere in the row. An exact id, acronym or name comes
    first, then names starting with the query, then by weighted field matches."""
    text = _norm(q)
    words = text.split()
    if not words:
        return []
    scored = []
    for r in rows:
        hay = _haystack(r)
        score, hit = 0, 0
        for w in words:
            best = max((wt for field, wt in hay if f" {w}" in f" {field}"), default=0)
            score += best
            hit += best > 0
        if hit < len(words):
            continue
        name = _norm(r.get("name"))
        tier = 0 if text in (_norm(r.get("id")), _norm(r.get("acronym")), name) else \
            1 if name.startswith(text) else 2
        scored.append((tier, -hit, -score, -(r.get("score") or -1), name, r))
    scored.sort(key=lambda x: x[:5])
    return [x[5] for x in scored]


def _matches(value: Any, wanted: str) -> bool:
    """A filter value against a row's field (a label or a list of labels): equal, or
    the wanted words all appear in it, so 'anatomy' finds 'Anatomy & Brain Regions' and
    'data-standard' finds 'Data standard'."""
    w = _norm(wanted)
    if not w:
        return True
    for v in value if isinstance(value, list) else [value]:
        label = _norm(v)
        if label == w or all(f" {x}" in f" {label}" for x in w.split()):
            return True
    return False


_SORTS: Dict[str, Callable[[dict], Any]] = {
    "score": lambda r: (r.get("score") is None, -(r.get("score") or 0), _norm(r.get("name"))),
    "fair": lambda r: (r.get("fair") is None, -(r.get("fair") or 0), _norm(r.get("name"))),
    "name": lambda r: _norm(r.get("name")),
}


def _summary(r: dict) -> dict:
    return {**{k: r.get(k) for k in ("id", "acronym", "name", "description", "category", "kind",
                                     "grade", "score", "fair", "version", "formats", "species",
                                     "tags", "maintainer")},
            "legacy": True if r.get("legacy") else None,
            "url": _entry_url(r["id"])}


def search(q: str = "", category: str = "", kind: str = "", grade: str = "", format: str = "",
           species: str = "", tag: str = "", include_legacy: bool = True, sort: str = "",
           limit: int = 25, offset: int = 0) -> Dict[str, Any]:
    doc = _index()
    sort = (sort or "").strip().lower()
    if sort and sort != "relevance" and sort not in _SORTS:
        return _error(f"Unknown sort {sort!r}.", 400, allowed=["relevance", *_SORTS])
    rows = _search_rows(doc.data, q) if _norm(q) else list(doc.data)
    g = (grade or "").strip().lower()

    def keep(r: dict) -> bool:
        if not include_legacy and r.get("legacy"):
            return False
        if g and ((r.get("grade") is not None) if g == "none" else str(r.get("grade") or "").lower() != g):
            return False
        return (_matches(r.get("category"), category) and _matches(r.get("kind"), kind)
                and _matches(r.get("formats"), format) and _matches(r.get("species"), species)
                and _matches(r.get("tags"), tag))

    rows = [r for r in rows if keep(r)]
    if sort in _SORTS or not _norm(q):
        rows.sort(key=_SORTS[sort if sort in _SORTS else "score"])
    items, page = _page(rows, limit, offset)
    out: Dict[str, Any] = {"items": [compact(_summary(r)) for r in items], "page": page}
    if not rows:
        out["hint"] = ("Nothing matched. Every word of `q` must match, and each filter must "
                       "match a value the catalog uses: brainkb_neuroschema_overview lists "
                       "the categories, kinds, formats and species.")
    return _with_source(out, doc)


def overview() -> Dict[str, Any]:
    doc = _index()
    rows = doc.data
    scores = [r["score"] for r in rows if isinstance(r.get("score"), (int, float))]
    out: Dict[str, Any] = {
        "about": ("NeuroSchema catalogs neuroscience ontologies, schemas, vocabularies, atlases "
                  "and data standards, and scores each one (0-100, grades A-E) on FAIR "
                  "principles, ontology quality, maintenance and adoption."),
        "resources": len(rows),
        "evaluated": len(scores),
        "average_score": round(sum(scores) / len(scores), 1) if scores else None,
        "legacy": sum(1 for r in rows if r.get("legacy")),
        "grades": _tally(r.get("grade") or "none" for r in rows),
        "categories": _tally(r.get("category") for r in rows),
        "kinds": _tally(r.get("kind") for r in rows),
        "formats": _tally(f for r in rows for f in r.get("formats") or []),
        "species": _tally(s for r in rows for s in r.get("species") or []),
        "next": ("brainkb_neuroschema_search filters on any of these values; "
                 "brainkb_neuroschema_get gives one resource's full evaluation."),
    }
    docs = [doc]
    try:  # the rest is context: leave it out rather than fail the overview
        runs = _need("/runs/index.json")
        docs.append(runs)
        latest = (runs.data.get("runs") or [None])[0]
        if latest:
            out["latest_run"] = {k: latest.get(k) for k in ("id", "finishedAt", "scope", "entryCount")}
            out["evaluation_runs"] = len(runs.data["runs"])
    except (NeuroSchemaError, AttributeError, TypeError):
        pass
    try:
        eco = _need("/ecosystem.json")
        docs.append(eco)
        if eco.data.get("rubric"):
            out["rubric"] = {"criteria": eco.data["rubric"], "fair_max": eco.data.get("fairMax"),
                             "details": f"{BASE_URL}/evaluation/"}
    except (NeuroSchemaError, AttributeError, TypeError):
        pass
    return _with_source(out, *docs)


# --------------------------------------------------------------------------- #
# one resource
# --------------------------------------------------------------------------- #

def _entry(resource: str) -> Tuple[Optional[dict], Optional[_Doc], Optional[Dict[str, Any]]]:
    """(record, its doc, None), or (None, None, error result)."""
    row = resolve(resource)
    entry_id = row["id"] if row else str(resource or "").strip().lower()
    if not _ID_RE.match(entry_id):  # also keeps the path we request well-formed
        return None, None, _unknown(resource)
    doc = _fetch(f"/o/{entry_id}/entry.json")
    if doc is None or not isinstance(doc.data, dict):
        return None, None, _unknown(resource)
    return doc.data, doc, None


_EVAL_KEYS = ("score", "grade", "fair", "earned", "possible", "gross", "penalty", "breakdown",
              "qualityApplies", "qualityPartial", "consistent", "registries", "adopterCount",
              "reuseCount", "importCount", "lastActivity", "evaluatedAt", "runId")
_RECORD_SKIP = ("evaluation", "history", "changes", "provenance", "usedBy")


def _lc_unique(values: Iterable[Any]) -> List[str]:
    out: List[str] = []
    for v in values:
        v = str(v or "").lower()
        if v and v not in out:
            out.append(v)
    return out


def _linked(keys: List[str]) -> List[dict]:
    """Ontology prefixes -> catalog resources where NeuroSchema has them."""
    out = []
    for k in keys:
        row = resolve(k)
        out.append({"key": k, "id": row["id"], "url": _entry_url(row["id"])} if row else {"key": k})
    return out


def get(resource: str, include_evidence: bool = False, include_steps: bool = True) -> Dict[str, Any]:
    e, doc, err = _entry(resource)
    if err:
        return err
    ev = e.get("evaluation") or None
    out: Dict[str, Any] = {
        "resource": {k: v for k, v in e.items() if k not in _RECORD_SKIP},
        "url": e.get("url") or _entry_url(e["id"]),
    }
    if not ev:
        out["evaluation"] = None
        out["note"] = "Not evaluated yet: it was added after the latest evaluation run."
    else:
        evaluation = {k: ev.get(k) for k in _EVAL_KEYS}
        version = ev.get("evaluatedVersion") or {}
        evaluation["evaluatedVersion"] = {k: v for k, v in version.items() if k != "all"}
        if not include_steps and isinstance(evaluation.get("breakdown"), dict):
            evaluation["breakdown"] = {k: {"score": b.get("score"), "max": b.get("max"),
                                           "notes": b.get("notes")}
                                       for k, b in evaluation["breakdown"].items() if isinstance(b, dict)}
        out["evaluation"] = evaluation
        out["license"] = (e.get("license") or (ev.get("obo") or {}).get("license")
                          or (ev.get("github") or {}).get("license"))
        out["quality"] = {k: ev.get(k) for k in ("quality", "oops", "dashboardComparison")}
        out["adopters"] = ev.get("adopters") or e.get("usedBy")
        ols, bio, dash = (ev.get(k) or {} for k in ("ols", "bioregistry", "dashboard"))
        out["imports"] = _linked(_lc_unique([*(ols.get("importsFrom") or []),
                                             *(bio.get("dependsOn") or [])]))
        out["reusedBy"] = _linked(_lc_unique([*(dash.get("usedBy") or []), *(ols.get("exportsTo") or []),
                                              *(bio.get("appearsIn") or [])]))
        if include_evidence:
            out["evidence"] = {k: v for k, v in ev.items()
                               if k not in _EVAL_KEYS and k not in ("adopters", "evaluatedVersion")}
            out["evaluation"]["evaluatedVersion"] = version
            out["provenance"] = e.get("provenance")
    changes = sorted(e.get("changes") or [], key=lambda c: str(c.get("at") or ""), reverse=True)
    out["runs"] = len(e.get("history") or [])
    out["recentChanges"] = changes[:10]
    return _with_source(compact(out), doc)


def history(resource: str, limit: int = 25, offset: int = 0) -> Dict[str, Any]:
    e, doc, err = _entry(resource)
    if err:
        return err
    runs = sorted(e.get("history") or [], key=lambda h: str(h.get("at") or h.get("runId") or ""),
                  reverse=True)
    changes = sorted(e.get("changes") or [], key=lambda c: str(c.get("at") or ""), reverse=True)
    rows, page = _page(runs, limit, offset)
    out = {"resource": {"id": e["id"], "acronym": e.get("acronym"), "name": e.get("name"),
                        "url": e.get("url") or _entry_url(e["id"])},
           "runs": compact(rows), "page": page,
           "changes": changes[:50], "changes_total": len(changes),
           "order": "newest first"}
    return _with_source(out, doc)


# --------------------------------------------------------------------------- #
# evaluation runs
# --------------------------------------------------------------------------- #

def runs(run_id: str = "", limit: int = 25, offset: int = 0) -> Dict[str, Any]:
    if not run_id:
        doc = _need("/runs/index.json")
        rows, page = _page(list((doc.data or {}).get("runs") or []), limit, offset)
        return _with_source({"runs": rows, "page": page, "order": "newest first",
                             "next": "Pass run_id for the resources one run evaluated."}, doc)
    run_id = str(run_id).strip()
    doc = _fetch(f"/runs/{run_id}.json") if _RUN_RE.match(run_id) else None
    if doc is None or not isinstance(doc.data, dict):
        return _error(f"No evaluation run {run_id!r}. Call brainkb_neuroschema_runs() for the ids.")
    entries = doc.data.get("entries") or {}
    items = [{"id": k, **{f: (v or {}).get(f) for f in ("score", "grade", "fair", "lastActivity")},
              "version": ((v or {}).get("evaluatedVersion") or {}).get("label"),
              "url": _entry_url(k)} for k, v in entries.items()] if isinstance(entries, dict) else []
    items.sort(key=lambda x: (x["score"] is None, -(x["score"] or 0), x["id"]))
    rows, page = _page(items, limit, offset)
    return _with_source({"run": doc.data.get("run"), "evaluated": compact(rows), "page": page}, doc)


# --------------------------------------------------------------------------- #
# the ecosystem graph
# --------------------------------------------------------------------------- #

_SCOPE_LABEL = {"bridge": "bridge between communities", "within": "within the same community",
                "shared": "shared infrastructure"}
_SCOPE_ORDER = {"bridge": 0, "within": 1, "shared": 2}
_SOURCE_LABEL = {"curated": "curated", "rrid": "RRID", "fairsharing": "FAIRsharing"}


def _graph() -> _Doc:
    doc = _need("/ecosystem.json")
    if not isinstance(doc.data, dict) or not isinstance(doc.data.get("nodes"), list):
        raise NeuroSchemaError("NeuroSchema's ecosystem graph has no nodes; its format has changed.")
    return doc


def _node_names(g: dict) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for key in ("id", "label", "name", "entry"):
        for n in g["nodes"]:
            k = _norm(n.get(key))
            if k and k not in out:
                out[k] = n
    return out


def _node_summary(n: dict, labels: Dict[str, Dict[str, str]]) -> dict:
    return {"id": n["id"], "label": n.get("label"), "name": n.get("name"),
            "layer": labels["layer"].get(n.get("layer"), n.get("layer")),
            "communities": [labels["community"].get(c, c) for c in n.get("communities") or []],
            "in_catalog": bool(n.get("entry")),
            "url": _entry_url(n["entry"]) if n.get("entry") else None,
            "homepage": n.get("homepage"), "grade": n.get("grade"), "score": n.get("score")}


def _source_text(r: dict) -> str:
    if r.get("origin") == "neuroschema":
        return "NeuroSchema evaluation"
    sources = r.get("sources") or []
    s = ", ".join(_SOURCE_LABEL.get(x, x) for x in sources)
    conf = f" · {r['confidence']} confidence" if r.get("confidence") else ""
    verified = (" · verified" if r.get("verified") else " · not yet verified") if "curated" in sources else ""
    return f"BBQS standards paper ({s}){conf}{verified}"


def _labels(g: dict) -> Dict[str, Dict[str, str]]:
    return {"layer": {x["id"]: x.get("label", x["id"]) for x in g.get("layers") or []},
            "community": {x["id"]: x.get("label", x["id"]) for x in g.get("communities") or []}}


def connections(resource: str = "", layer: str = "", scope: str = "",
                limit: int = 25, offset: int = 0) -> Dict[str, Any]:
    doc = _graph()
    g = doc.data
    labels = _derived(doc, "labels", _labels)
    by_id = _derived(doc, "by_id", lambda d: {n["id"]: n for n in d["nodes"]})
    edges = [e for e in g.get("edges") or [] if e.get("s") in by_id and e.get("t") in by_id]
    scope = (scope or "").strip().lower()
    if scope and scope not in _SCOPE_ORDER:
        return _error(f"Unknown scope {scope!r}.", 400, allowed=list(_SCOPE_ORDER))

    if not resource:  # the graph in numbers, and its most connected resources
        deg: Dict[str, List[int]] = {n: [0, 0] for n in by_id}
        for e in edges:
            for x in (e["s"], e["t"]):
                deg[x][0] += 1
                deg[x][1] += e.get("scope") == "bridge"
        pool = [n for n in g["nodes"] if _matches(labels["layer"].get(n.get("layer"), n.get("layer")), layer)
                or _matches(n.get("layer"), layer)]
        pool.sort(key=lambda n: (-deg[n["id"]][0], -deg[n["id"]][1], _norm(n.get("label"))))
        rows, page = _page(pool, limit, offset)
        out = {
            "resources": len(g["nodes"]), "links": len(edges),
            "bridges": sum(1 for e in edges if e.get("scope") == "bridge"),
            "in_catalog": sum(1 for n in g["nodes"] if n.get("entry")),
            "layers": _tally(labels["layer"].get(n.get("layer"), n.get("layer")) for n in g["nodes"]),
            "communities": _tally(labels["community"].get(c, c) for n in g["nodes"]
                                  for c in (n.get("communities") or [])[:1]),
            "most_connected": [compact({**_node_summary(n, labels), "links": deg[n["id"]][0],
                                        "bridge_links": deg[n["id"]][1]}) for n in rows],
            "page": page,
            "relations": g.get("relations"),
            "paper": g.get("bbqsSource"),
            "next": "Pass resource= (an id, acronym or name) for what one resource links to.",
        }
        return _with_source(compact(out), doc)

    node = _find_node(doc, resource)
    if node is None:
        return _error(f"{resource!r} is not in NeuroSchema's ecosystem graph. Call "
                      "brainkb_neuroschema_connections() for the resources that are.")
    names = {n["id"]: n.get("label") or n["id"] for n in g["nodes"]}
    verbs = g.get("relations") or {}
    links = []
    for e in edges:
        if node["id"] not in (e["s"], e["t"]) or (scope and e.get("scope") != scope):
            continue
        other = by_id[e["t"] if e["s"] == node["id"] else e["s"]]
        if not (_matches(labels["layer"].get(other.get("layer"), other.get("layer")), layer)
                or _matches(other.get("layer"), layer)):
            continue
        rels = []
        for r in e.get("rels") or []:
            verb = verbs.get(r.get("relation")) or str(r.get("relation") or "is linked to").replace("_", " ")
            rels.append({"text": f"{names.get(r.get('from'), r.get('from'))} {verb} "
                                 f"{names.get(r.get('to'), r.get('to'))}",
                         "relation": r.get("relation"), "source": _source_text(r),
                         "evidence": r.get("evidence")})
        links.append({**_node_summary(other, labels), "scope": _SCOPE_LABEL.get(e.get("scope"), e.get("scope")),
                      "_scope": e.get("scope"), "relations": rels})
    links.sort(key=lambda x: (_SCOPE_ORDER.get(x["_scope"], 9), _norm(x["label"])))
    by_scope = _tally(x["_scope"] for x in links)
    rows, page = _page(links, limit, offset)
    for x in rows:
        del x["_scope"]
    out = {"resource": compact(_node_summary(node, labels)), "by_scope": by_scope,
           "connections": compact(rows), "page": page,
           "graph_url": f"{BASE_URL}/ecosystem/?focus={node['id']}",
           "embed": "brainkb_neuroschema_embed gives an iframe or picture of this for another site.",
           "order": "bridges between communities first"}
    return _with_source(out, doc)


def _find_node(doc: _Doc, resource: str) -> Optional[dict]:
    node = _derived(doc, "names", _node_names).get(_norm(resource))
    if node is None:
        row = resolve(resource)  # a catalog resource by another of its names
        node = next((n for n in doc.data["nodes"] if row and n.get("entry") == row["id"]), None)
    return node


def _group_ids(groups: List[dict], wanted: str, what: str) -> Tuple[List[str], Optional[Dict[str, Any]]]:
    """Comma-separated community or layer names (ids or labels) -> their ids."""
    by_name: Dict[str, str] = {}
    for g in groups:
        for k in (g.get("id"), g.get("label")):
            by_name.setdefault(_norm(k), g["id"])
    out: List[str] = []
    for name in filter(None, (x.strip() for x in str(wanted or "").split(","))):
        gid = by_name.get(_norm(name))
        if gid is None:
            return [], _error(f"Unknown {what} {name!r}.", 400,
                              allowed=[{"id": g["id"], "label": g.get("label")} for g in groups])
        if gid not in out:
            out.append(gid)
    return out, None


_TEXT_SIZES = (1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5, 6, 8, 10)  # the steps the site accepts


def embed(resource: str = "", select: bool = False, hide_communities: str = "", hide_layers: str = "",
          controls: bool = False, theme: str = "", label_text: float = 1, header_text: float = 1,
          height: int = 520) -> Dict[str, Any]:
    """Snippets that show the ecosystem graph on another site (/api-docs/#embed): the
    interactive graph for an <iframe>, and a self-contained SVG for an <img> or Markdown."""
    doc = _graph()
    g = doc.data
    theme = (theme or "").strip().lower()
    if theme not in ("", "light", "dark"):
        return _error(f"Unknown theme {theme!r}.", 400, allowed=["light", "dark"])
    for name, size in (("label_text", label_text), ("header_text", header_text)):
        if size not in _TEXT_SIZES:
            return _error(f"{name} must be one of the site's text sizes.", 400, allowed=list(_TEXT_SIZES))
    cols, err = _group_ids(g.get("communities") or [], hide_communities, "community")
    rows, err = (cols, err) if err else _group_ids(g.get("layers") or [], hide_layers, "layer")
    if err:
        return err
    node = None
    if resource:
        node = _find_node(doc, resource)
        if node is None:
            return _error(f"{resource!r} is not in NeuroSchema's ecosystem graph. Call "
                          "brainkb_neuroschema_connections() for the resources that are.")
    linked = bool(node) and any(node["id"] in (e.get("s"), e.get("t")) for e in g.get("edges") or [])

    q: Dict[str, Any] = {}
    if node and linked:
        q["only"] = node["id"]
    if node and (select or not linked):
        q["focus"] = node["id"]
    if cols:
        q["hideCols"] = ",".join(cols)
    if rows:
        q["hideRows"] = ",".join(rows)
    if label_text != 1:
        q["labelText"] = label_text
    if header_text != 1:
        q["headText"] = header_text
    page_q = urlencode(q, safe=",")
    if controls:
        q["controls"] = 1
    if theme:
        q["theme"] = theme
    embed_q = urlencode(q, safe=",")
    eco = f"{BASE_URL}/ecosystem/"
    embed_url = f"{eco}embed/" + (f"?{embed_q}" if embed_q else "")
    page_url = eco + (f"?{page_q}" if page_q else "")
    # Only a resource with links has a picture of its own; otherwise the whole graph.
    figure_url = f"{eco}figure/{quote(node['id'], safe='') if linked else 'all'}.svg"
    label = (node.get("label") or node["id"]) if node else None
    title = f"{label} in the NeuroSchema ecosystem graph" if label else "NeuroSchema ecosystem graph"
    alt = (f"{label} and the standards, archives and vocabularies it connects to (NeuroSchema)" if linked
           else "The neuroscience data standards ecosystem (NeuroSchema)")
    a = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    height = max(200, min(int(height or 520), 2000))
    md_alt = alt.replace("[", "(").replace("]", ")")
    notes = ["Both are rebuilt with the NeuroSchema site, so they stay current without copying anything.",
             "Please keep the link back to NeuroSchema, so readers can reach the sources behind each link."]
    if hide_communities or hide_layers or label_text != 1 or header_text != 1:
        notes.append("The picture uses the site's own layout: hidden communities and layers and text "
                     "sizes apply to the interactive graph only.")
    if node and not linked:
        notes.append(f"{label} has no links in the graph, so the picture is of the whole graph and the "
                     "interactive graph opens with it selected.")
    out = {
        "resource": compact(_node_summary(node, _derived(doc, "labels", _labels))) if node else None,
        "iframe": {
            "use": "Web pages. Interactive: pan, zoom, hover, click a resource for its links and sources. "
                   "No header, analytics or cookies. It fills the iframe, so size the iframe.",
            "url": embed_url,
            "html": (f'<iframe src="{a(embed_url)}" title="{a(title)}" width="100%" height="{height}" '
                     'style="border:1px solid #d9d6cc;border-radius:8px" loading="lazy"></iframe>'),
        },
        "picture": {
            "use": "Markdown, READMEs and slides, where an iframe is not allowed. A self-contained SVG.",
            "url": figure_url,
            "html": f'<a href="{a(page_url)}"><img src="{a(figure_url)}" alt="{a(alt)}"></a>',
            "markdown": f"[![{md_alt}]({figure_url})]({page_url})",
        },
        "page_url": page_url,
        "notes": notes,
        "docs": f"{BASE_URL}/api-docs/#embed",
    }
    return _with_source(compact(out), doc)


# --------------------------------------------------------------------------- #
# contributors
# --------------------------------------------------------------------------- #

def contributors(person: str = "", resource: str = "", limit: int = 25, offset: int = 0) -> Dict[str, Any]:
    if resource:
        e, doc, err = _entry(resource)
        if err:
            return err
        out = {"resource": {"id": e["id"], "acronym": e.get("acronym"), "name": e.get("name"),
                            "url": e.get("url") or _entry_url(e["id"])},
               "maintainer": e.get("maintainer"),
               "credited": e.get("contributors") or [],
               "note": ("Credits are for the catalog record (who added or updated it on "
                        "NeuroSchema), not authorship of the resource itself.")}
        return _with_source(compact(out), doc)

    doc = _need("/contributors.json")
    people = list((doc.data or {}).get("contributors") or [])
    if person:
        p = _norm(person)
        found = [c for c in people
                 if p in (_norm(c.get("github")), _norm(c.get("name")), _norm(c.get("orcid")))]
        found = found or [c for c in people
                          if p and (p in _norm(c.get("name")) or p in _norm(c.get("github")))]
        if not found:
            return _error(f"No NeuroSchema contributor matches {person!r}. Call "
                          "brainkb_neuroschema_contributors() to list everyone.")
        return _with_source({"contributors": compact(found)}, doc)

    people.sort(key=lambda c: (-(len(c.get("added") or []) + len(c.get("updated") or [])),
                               _norm(c.get("name") or c.get("github"))))
    rows, page = _page(people, limit, offset)
    items = [compact({**{k: c.get(k) for k in ("github", "name", "orcid", "profile", "categories",
                                               "averageScoreOfAdded", "firstContribution",
                                               "latestContribution")},
                      "added": len(c.get("added") or []), "updated": len(c.get("updated") or [])})
             for c in rows]
    return _with_source({"contributors": items, "page": page,
                         "next": "Pass person= for the resources someone added and updated."}, doc)
