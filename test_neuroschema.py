#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests for neuroschema.py — no network: a fake neuroschema.org is served
through httpx.MockTransport.

    pip install pytest
    pytest test_neuroschema.py
"""
from __future__ import annotations

import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import neuroschema as ns  # noqa: E402


def _row(i, **kw):
    return {"id": f"res-{i}", "acronym": f"R{i}", "name": f"Resource {i}", "description": "A test resource.",
            "category": "Cell Types", "kind": "Ontology", "tags": [], "species": ["Mouse"], "formats": ["OWL"],
            "modules": [], "maintainer": "Lab", "score": i % 100, "grade": "C", "fair": 20,
            "version": "1", "legacy": False, **kw}


INDEX = [
    _row(1, id="uberon", acronym="UBERON", name="Uber-anatomy Ontology", category="Anatomy & Brain Regions",
         tags=["anatomy", "cross-species"], species=["Multi-species"], formats=["OWL", "OBO"], score=96, grade="A"),
    _row(2, id="bids", acronym="BIDS", name="Brain Imaging Data Structure", category="Neural & Behavioral Data",
         kind="Data standard", formats=["JSON", "TSV"], species=["Human"], score=59, grade="C"),
    _row(3, id="nifti", acronym="NIfTI", name="NIfTI format", category="Neural & Behavioral Data",
         kind="Data standard", formats=["NIfTI"], score=None, grade=None, fair=None),
    _row(4, id="cno", acronym="CNO", name="Computational Neuroscience Ontology", category="Computational Modeling",
         score=10, grade="E", legacy=True),
]
ENTRY = {
    "id": "uberon", "acronym": "UBERON", "name": "Uber-anatomy Ontology", "category": "anatomy", "kind": "ontology",
    "description": "x", "license": "CC BY 3.0", "url": "https://neuroschema.org/o/uberon/",
    "contributors": [{"github": "a", "name": "A", "role": "added", "date": "2026-10-25"}],
    "evaluation": {
        "score": 96, "grade": "A", "fair": 47, "bioportal": None,
        "breakdown": {"findable": {"score": 12, "max": 12, "steps": [{"label": "PID", "pts": 4, "max": 4}], "notes": []}},
        "evaluatedVersion": {"label": "2026-10-01", "all": [{"label": "2026-10-01"}]},
        "ols": {"importsFrom": ["BFO", "bids"], "exportsTo": ["cl"]}, "github": {"stars": 1},
        "adopters": [{"name": "HuBMAP"}],
    },
    "history": [{"runId": "r1", "at": "2026-10-25T00:00:00Z", "score": 90},
                {"runId": "r2", "at": "2026-10-27T00:00:00Z", "score": 96}],
    "changes": [{"at": "2026-10-25T00:00:00Z", "runId": "r1", "what": "old"},
                {"at": "2026-10-27T00:00:00Z", "runId": "r2", "what": "new"}],
    "provenance": {"@id": "p"},
}
ECO = {
    "nodes": [
        {"id": "bids", "label": "BIDS", "name": "Brain Imaging Data Structure", "layer": "dataset_organization",
         "communities": ["neuroimaging"], "entry": "bids", "grade": "C", "score": 59},
        {"id": "nwb", "label": "NWB", "name": "Neurodata Without Borders", "layer": "data_standard",
         "communities": ["neurophysiology"], "entry": None},
        {"id": "hed", "label": "HED", "name": "Hierarchical Event Descriptors", "layer": "ontology_terminology",
         "communities": ["neuroimaging"], "entry": None},
    ],
    "edges": [
        {"s": "bids", "t": "hed", "scope": "within", "rels": [
            {"from": "bids", "to": "hed", "origin": "neuroschema", "relation": "uses_terminology"}]},
        {"s": "bids", "t": "nwb", "scope": "bridge", "rels": [
            {"from": "bids", "to": "nwb", "origin": "bbqs", "relation": "organizes", "sources": ["curated"],
             "evidence": "BEP032", "confidence": "medium", "verified": False}]},
        {"s": "bids", "t": "gone", "scope": "within", "rels": []},  # dangling: must be ignored
    ],
    "layers": [{"id": "dataset_organization", "label": "Dataset organization standards"},
               {"id": "data_standard", "label": "File organization standards"},
               {"id": "ontology_terminology", "label": "Ontologies & terminologies"}],
    "communities": [{"id": "neuroimaging", "label": "Neuroimaging"}, {"id": "neurophysiology", "label": "Neurophysiology"}],
    "relations": {"organizes": "organizes files in", "uses_terminology": "uses terms from"},
    "rubric": [{"key": "findable", "max": 12}], "fairMax": 48,
}
FILES = {
    "/search-index.json": INDEX,
    "/o/uberon/entry.json": ENTRY,
    "/o/nifti/entry.json": {"id": "nifti", "name": "NIfTI format", "evaluation": None},
    "/ecosystem.json": ECO,
    "/contributors.json": {"contributors": [
        {"github": "a", "name": "Ann Lee", "added": ["uberon"], "updated": []},
        {"github": "bob", "name": "Bob Ray", "orcid": "0000-0001", "added": ["bids", "nifti"], "updated": ["uberon"]}]},
    "/runs/index.json": {"runs": [{"id": "r2", "finishedAt": "2026-10-27", "scope": "partial", "entryCount": 1},
                                  {"id": "r1", "finishedAt": "2026-10-25", "scope": "full", "entryCount": 3}]},
    "/runs/r2.json": {"run": {"id": "r2"}, "entries": {"uberon": {"score": 96, "grade": "A",
                                                                   "evaluatedVersion": {"label": "v1"}}}},
}


class Site:
    def __init__(self, files):
        self.files, self.calls, self.down = dict(files), [], False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.url.path, request.headers.get("if-none-match")))
        if self.down:
            raise httpx.ConnectError("down")
        body = self.files.get(request.url.path)
        if body is None:
            return httpx.Response(404, text="not found")
        etag = f'"{hash(json.dumps(body))}"'
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304)
        return httpx.Response(200, json=body, headers={"etag": etag})


@pytest.fixture
def site(monkeypatch):
    s = Site(FILES)
    monkeypatch.setattr(ns, "_http", httpx.Client(transport=httpx.MockTransport(s)))
    monkeypatch.setattr(ns, "_TTL", 600)
    ns.reset()
    yield s
    ns.reset()


def ids(result):
    return [x["id"] for x in result["items"]]


def test_search_text_and_ranking(site):
    assert ids(ns.search("uberon")) == ["uberon"]
    assert ids(ns.search("Brain Imaging")) == ["bids"]
    assert ids(ns.search("ontol")) == ["uberon", "cno"]          # prefix of a word; best score first
    assert ns.search("brain zzz")["page"]["total"] == 0          # every word must match
    assert "hint" in ns.search("zzz")


def test_search_filters_use_the_catalogs_own_values(site):
    assert ids(ns.search(category="anatomy")) == ["uberon"]
    assert set(ids(ns.search(kind="data-standard"))) == {"bids", "nifti"}
    assert ids(ns.search(grade="none")) == ["nifti"]
    assert ids(ns.search(grade="a")) == ["uberon"]
    assert ids(ns.search(format="obo")) == ["uberon"]
    assert "cno" not in ids(ns.search(include_legacy=False))
    assert ids(ns.search(sort="name"))[0] == "bids"
    assert ns.search(sort="bogus")["status_code"] == 400
    # no query: best score first, unevaluated last
    assert ids(ns.search()) == ["uberon", "bids", "cno", "nifti"]


def test_new_category_needs_no_code_change(site):
    site.files["/search-index.json"] = INDEX + [_row(9, id="newone", category="Brand New Domain", kind="Protocol")]
    ns.reset()
    assert ids(ns.search(category="brand new")) == ["newone"]
    ov = ns.overview()
    assert ov["categories"]["Brand New Domain"] == 1 and ov["kinds"]["Protocol"] == 1


def test_large_catalog_is_paged_and_never_fetches_catalog_json(site):
    site.files["/search-index.json"] = [_row(i) for i in range(5000)]
    ns.reset()
    r = ns.search(limit=1000)
    assert r["page"] == {"offset": 0, "limit": ns.MAX_PAGE, "returned": ns.MAX_PAGE, "total": 5000,
                         "has_more": True, "next_offset": ns.MAX_PAGE}
    last = ns.search(limit=50, offset=4990)
    assert last["page"]["returned"] == 10 and last["page"]["next_offset"] is None
    assert ns.overview()["resources"] == 5000
    assert all(path != "/catalog.json" for path, _ in site.calls)


def test_get_resolves_names_and_shapes_the_record(site):
    for name in ("uberon", "UBERON", "Uber-anatomy Ontology", " uber anatomy ontology "):
        assert ns.get(name)["resource"]["id"] == "uberon"
    r = ns.get("uberon")
    assert r["evaluation"]["grade"] == "A" and "all" not in r["evaluation"]["evaluatedVersion"]
    assert r["evaluation"]["breakdown"]["findable"]["steps"]
    assert r["imports"] == [{"key": "bfo"}, {"key": "bids", "id": "bids", "url": "https://neuroschema.org/o/bids/"}]
    assert r["recentChanges"][0]["what"] == "new" and r["runs"] == 2
    assert "evidence" not in r and "history" not in r["resource"]
    assert "steps" not in ns.get("uberon", include_steps=False)["evaluation"]["breakdown"]["findable"]
    full = ns.get("uberon", include_evidence=True)
    assert full["evidence"]["github"] == {"stars": 1} and full["provenance"]


def test_get_unevaluated_and_unknown(site):
    assert "Not evaluated" in ns.get("nifti")["note"]
    bad = ns.get("uberonn")
    assert bad["status_code"] == 404 and bad["did_you_mean"][0]["id"] == "uberon"
    n = len(site.calls)
    assert ns.get("../../etc/passwd")["error"] and ns.runs("../x")["error"]
    assert len(site.calls) == n  # a malformed name never becomes a request path


def test_history_newest_first(site):
    h = ns.history("uberon", limit=1)
    assert h["runs"][0]["runId"] == "r2" and h["page"]["next_offset"] == 1
    assert h["changes"][0]["what"] == "new"


def test_connections(site):
    c = ns.connections("Brain Imaging Data Structure")
    assert [x["id"] for x in c["connections"]] == ["nwb", "hed"]  # bridge first; dangling edge ignored
    assert c["connections"][0]["relations"][0]["text"] == "BIDS organizes files in NWB"
    assert "medium confidence" in c["connections"][0]["relations"][0]["source"]
    assert c["connections"][1]["relations"][0]["source"] == "NeuroSchema evaluation"
    assert c["by_scope"] == {"bridge": 1, "within": 1}
    assert [x["id"] for x in ns.connections("bids", layer="ontologies")["connections"]] == ["hed"]
    assert [x["id"] for x in ns.connections("bids", scope="bridge")["connections"]] == ["nwb"]
    assert ns.connections("bids", scope="nope")["status_code"] == 400
    assert ns.connections("nothing")["status_code"] == 404
    whole = ns.connections()
    assert whole["resources"] == 3 and whole["links"] == 2 and whole["most_connected"][0]["id"] == "bids"


def test_embed(site):
    e = ns.embed("BIDS")
    assert e["iframe"]["url"] == "https://neuroschema.org/ecosystem/embed/?only=bids"
    assert 'src="https://neuroschema.org/ecosystem/embed/?only=bids"' in e["iframe"]["html"]
    assert e["picture"]["url"] == "https://neuroschema.org/ecosystem/figure/bids.svg"
    assert e["picture"]["markdown"].endswith("](https://neuroschema.org/ecosystem/?only=bids)")
    whole = ns.embed()
    assert whole["iframe"]["url"].endswith("/ecosystem/embed/") and whole["picture"]["url"].endswith("/figure/all.svg")
    opts = ns.embed("bids", select=True, hide_communities="Neurophysiology", hide_layers="data_standard",
                    controls=True, theme="dark", label_text=1.5, height=99999)
    assert opts["iframe"]["url"].endswith(
        "?only=bids&focus=bids&hideCols=neurophysiology&hideRows=data_standard&labelText=1.5&controls=1&theme=dark")
    assert "&amp;focus=bids" in opts["iframe"]["html"] and 'height="2000"' in opts["iframe"]["html"]
    assert "controls" not in opts["page_url"] and len(opts["notes"]) == 3
    assert ns.embed("bids", hide_communities="nope")["allowed"][0]["id"] == "neuroimaging"
    assert ns.embed("bids", theme="pink")["status_code"] == 400
    assert ns.embed("bids", label_text=1.1)["status_code"] == 400
    assert ns.embed("nothing")["status_code"] == 404
    # a resource with no links has no picture of its own
    site.files["/ecosystem.json"] = {**ECO, "nodes": ECO["nodes"] + [
        {"id": "solo", "label": "Solo", "name": "Solo", "layer": "data_standard", "communities": ["neuroimaging"]}]}
    ns.reset()
    solo = ns.embed("solo")
    assert solo["picture"]["url"].endswith("/figure/all.svg") and solo["iframe"]["url"].endswith("?focus=solo")


def test_contributors(site):
    everyone = ns.contributors()
    assert [c["github"] for c in everyone["contributors"]] == ["bob", "a"] and everyone["contributors"][0]["added"] == 2
    assert ns.contributors(person="0000-0001")["contributors"][0]["added"] == ["bids", "nifti"]
    assert ns.contributors(person="ann")["contributors"][0]["github"] == "a"
    assert ns.contributors(person="nobody")["status_code"] == 404
    assert ns.contributors(resource="UBERON")["credited"][0]["role"] == "added"


def test_runs(site):
    assert [r["id"] for r in ns.runs()["runs"]] == ["r2", "r1"]
    one = ns.runs("r2")
    assert one["evaluated"] == [{"id": "uberon", "score": 96, "grade": "A", "version": "v1",
                                 "url": "https://neuroschema.org/o/uberon/"}]
    assert ns.runs("r9")["status_code"] == 404


def test_cache_revalidates_with_etag_and_picks_up_changes(site, monkeypatch):
    ns.search("uberon")
    ns.search("bids")
    assert len(site.calls) == 1                                   # served from cache
    monkeypatch.setattr(ns, "_TTL", 0)
    ns.search("bids")
    assert site.calls[-1][1] is not None                          # conditional GET -> 304
    site.files["/search-index.json"] = INDEX + [_row(7, id="added-later")]
    assert ns.get("added-later")["error"]                         # in the index, record not published yet
    assert ids(ns.search("added-later")) == ["added-later"]


def test_stale_copy_when_site_is_down(site, monkeypatch):
    assert "stale" not in ns.search("uberon")
    monkeypatch.setattr(ns, "_TTL", 0)
    site.down = True
    r = ns.search("uberon")
    assert ids(r) == ["uberon"] and "stale" in r
    site.down = False
    assert "stale" not in ns.search("uberon")


def test_no_cache_and_site_down_raises(site):
    site.down = True
    with pytest.raises(ns.NeuroSchemaError):
        ns.search("uberon")


def test_entry_cache_is_bounded(site, monkeypatch):
    monkeypatch.setattr(ns, "_ENTRY_CACHE", 2)
    site.files["/search-index.json"] = [_row(i) for i in range(6)]
    for i in range(6):
        site.files[f"/o/res-{i}/entry.json"] = {"id": f"res-{i}", "name": f"Resource {i}"}
    ns.reset()
    for i in range(6):
        ns.get(f"res-{i}")
    kept = [p for p in ns._docs if p.startswith("/o/")]
    assert len(kept) == 2 and "/search-index.json" in ns._docs
