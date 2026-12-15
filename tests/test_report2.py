from pathlib import Path
from datetime import datetime, timedelta
from types import SimpleNamespace
import json

import pytest

from agentic_drone.detection import extract_objects, event_facts
from agentic_drone.agent import GroundedAnalyst
from agentic_drone.events import build_sightings
from agentic_drone.ingestion import DatasetLoader
from agentic_drone.models import Frame
from agentic_drone.rules import build_alerts
from agentic_drone.vector_index import VectorIndex, build_records
from agentic_drone.tools import build_tools

ROOT = Path(__file__).resolve().parents[1]


def dataset():
    return DatasetLoader().load(ROOT / "data" / "input")


def test_vector_records_are_distinct_descriptions():
    data = dataset()
    assert len(build_records(data.frames)) == 571


def test_expected_f150_sightings():
    data = dataset()
    counts = [sum(s["start"].startswith(day) for s in build_sightings(
        data.frames, "F150", data.context.get("known_list.txt", ())))
        for day in ("2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04")]
    assert counts == [2, 4, 9, 4, 3]


@pytest.mark.parametrize("text, expected", [
    ("Fire extinguisher beside the garage door.", False),
    ("Smoke rising behind the fire extinguisher.", True),
])
def test_extinguisher_is_not_fire(text, expected):
    frame = Frame(__import__("datetime").datetime(2026, 12, 1), "D1", "f1", "garage", .9, text,
                  objects=extract_objects(text))
    assert event_facts(frame)["smoke_or_fire"] is expected


def test_intruder_recognition_and_no_identity_from_negated_text():
    assert "person" in extract_objects("Intruder near the main gate.")
    assert "person" not in extract_objects("No intruder or someone suspicious seen.")


def test_current_dataset_alert_count_stays_eleven():
    data = dataset()
    assert len(build_alerts(data.frames, data.telemetry, data.drones, data.context)) == 11


def test_varied_person_descriptions_still_group_as_loitering():
    start = datetime(2026, 12, 1, 23, 0)
    phrases = ["A person stands by the gate.", "A man waits beside the gate.",
               "One worker remains near the gate.", "A person looks around by the gate.",
               "Someone is still at the gate."]
    frames = tuple(Frame(start + timedelta(seconds=5 * i), "D1", f"x{i}", "main_gate", .9, phrases[i % len(phrases)],
                         objects=extract_objects(phrases[i % len(phrases)])) for i in range(41))
    alerts = build_alerts(frames, (), (), {})
    assert [a.rule_id for a in alerts].count("LOITERING") == 1


@pytest.mark.parametrize("day, expected", [
    ("2026-12-01", ("loitering",)),
    ("2026-12-03", ("fence", "restricted storage")),
])
def test_offline_summary_includes_high_priority_events(day, expected):
    class Repo:
        def stats(self, day): return {"frames": 10}
        def object_counts(self, day): return {}
        def alerts(self, day=None):
            if day == "2026-12-01":
                return [{"level": "HIGH", "rule_id": "LOITERING", "title": "Person loitering", "timestamp": day + "T00:01:00"}]
            return [
                {"level": "HIGH", "rule_id": "FENCE_BREACH", "title": "Fence breach", "timestamp": day + "T00:01:00"},
                {"level": "HIGH", "rule_id": "RESTRICTED_ENTRY", "title": "Restricted storage entry", "timestamp": day + "T00:02:00"},
            ]
    analyst = GroundedAnalyst(Repo(), SimpleNamespace(primary_llm_api_key=None, fallback_llm_api_key=None))
    summary = analyst.video_summary(day)["summary"].lower()
    assert all(term in summary for term in expected)


def test_vector_index_rejects_wrong_schema_dimension():
    class Field:
        dimension = 128
        metric = "cosine"

    class Fields:
        fields = {"chunk_field": Field()}

    class Indexes:
        def describe(self, name):
            return type("Description", (), {"schema": type("Schema", (), {"fields": Fields.fields})()})()

    class Client:
        indexes = Indexes()
        def has_index(self, name): return True

    with pytest.raises(ValueError, match="384 dim"):
        VectorIndex("unused", "test", object(), "model", client=Client())


def test_vector_sync_is_idempotent_and_search_forwards_filters():
    class Field:
        dimension, metric = 384, "cosine"

    class Documents:
        def __init__(self): self.rows = {}; self.uploads = 0; self.filters = None
        def list(self, namespace): return list(self.rows.get(namespace, {}).values())
        def batch_upsert(self, namespace, documents, **kwargs):
            self.uploads += len(documents)
            self.rows[namespace] = {r["_id"]: r for r in documents}
            return SimpleNamespace(has_errors=False)
        def search(self, **kwargs):
            self.filters = kwargs["filter"]
            return SimpleNamespace(matches=[])

    class Index:
        def __init__(self): self.documents = Documents()
        def list_namespaces(self, **kwargs): return []

    class Client:
        def __init__(self):
            self._index = Index()
            self.indexes = SimpleNamespace(describe=lambda name: SimpleNamespace(schema=SimpleNamespace(fields={"chunk_field": Field()})))
        def has_index(self, name): return True
        def index(self, name): return self._index

    class Embeddings:
        def embed_documents(self, texts): return [[0.0] * 384 for _ in texts]
        def embed_query(self, text): return [0.0] * 384

    class DenseQuery:
        def __init__(self, **kwargs): self.kwargs = kwargs

    client = Client()
    vi = VectorIndex("unused", "test", Embeddings(), "model", client=client,
                     dense_vector_query_cls=DenseQuery)
    records = [{"_id": "one", "date": "2026-11-30", "zone": "garage", "description": "truck",
                "objects": ["truck"], "frame_count": 1, "first_time": "12:00:00", "last_time": "12:00:00"}]
    assert vi.sync(records) == 1
    assert vi.sync(records) == 1
    assert client._index.documents.uploads == 1
    vi.search("vehicle", date="2026-11-30", zone="garage", object_type="truck")
    assert client._index.documents.filters == {
        "date": {"$eq": "2026-11-30"}, "zone": {"$eq": "garage"}, "objects": {"$in": ["truck"]}}


def test_tools_return_sightings_and_rule_alerts_from_sources():
    data = dataset()
    class Repo:
        def alerts(self, day=None, level="All"):
            return [{"timestamp": day + "T10:00:00", "level": "HIGH", "rule_id": "FENCE_BREACH",
                     "title": "Fence breach", "zone": "back_fence", "reason": "Crossing observed",
                     "recommendation": "Check area", "needs_review": False}]
        def object_counts(self, date=None, zone=None): return {"truck": 2}
        def telemetry_health(self, date=None): return {"drones": [], "unmatched_telemetry": 0}
        def frames(self, **kwargs): return []
    tools = {t.name: t for t in build_tools(Repo(), lambda: data)}
    sightings = json.loads(tools["get_sightings"].invoke({"subject": "F150", "date": "2026-11-30"}))
    assert sightings["total"] == 2
    alerts = json.loads(tools["get_alerts"].invoke({"date": "2026-12-03"}))
    assert alerts["items"][0]["rule_id"] == "FENCE_BREACH"
