import csv
import xml.etree.ElementTree as ET

import pytest
from conftest import FAN, OWNER

from har_analyzer.filter import engine
from har_analyzer.ingest import pipeline as ingest
from har_analyzer.restructure import export
from har_analyzer.restructure import pipeline as restructure


@pytest.fixture
def built(project):
    ingest.run(project)
    engine.run(project)
    restructure.run(project)
    return project


def read_csv(path):
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_csv_export(built):
    files = export.run(built, "csv")
    names = {f.name for f in files}
    assert {"users.csv", "follows.csv", "v_profile.csv", "v_media.csv"} <= names
    follows = read_csv(built.export / "csv" / "follows.csv")
    assert any(r["follower_id"] == FAN and r["followee_id"] == OWNER for r in follows)


def test_pseudonymized_csv_has_no_ids_or_names(built):
    export.run(built, "csv", pseudonymize=True)
    out = built.export / "csv"
    text = "".join(p.read_text(encoding="utf-8") for p in out.glob("*.csv"))
    assert OWNER not in text and "owner_account" not in text and "Full " not in text
    assert not (out / "v_profile.csv").exists()
    assert (out / "v_events.csv").exists() and (out / "mentions.csv").exists()
    follows = read_csv(out / "follows.csv")
    users = {r["user_id"] for r in read_csv(out / "users.csv")}
    assert all(r["follower_id"] in users for r in follows)     # stable mapping within one export


def test_graphml_export(built):
    path = export.run(built, "graphml")[0]
    ns = {"g": "http://graphml.graphdrawing.org/xmlns"}
    graph = ET.parse(path).getroot().find("g:graph", ns)
    node_ids = {n.get("id") for n in graph.findall("g:node", ns)}
    assert f"u:{OWNER}" in node_ids
    edges = graph.findall("g:edge", ns)
    assert edges and all(e.get("source") in node_ids and e.get("target") in node_ids for e in edges)
