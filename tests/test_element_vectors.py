"""Passage meaning search: vectors added to an existing index, and used by retrieval whenever they exist."""
import zipfile
from dataclasses import replace

import pytest

from kb.ingest.enrich import add_element_vectors
from kb.ingest.pipeline import index_collection
from kb.llm import FakeLLM
from kb.registry import Registry
from kb.store import Store
from kb.testing import HashEmbedder, make_pdf
from tests.test_ingest_pipeline import card_responder


@pytest.fixture
def s1(settings):
    return replace(settings, parse_workers=1, page_cards_mode="llm")


def test_passage_vectors_are_added_to_an_existing_index_in_a_new_generation(tmp_path, s1):
    pdf = make_pdf(tmp_path / "src" / "a.pdf", ["Alpha bank capital ratio was 14.2 percent in FY2025.",
                                                  "Liquidity coverage stayed above the regulatory minimum."]).read_bytes()
    archive = tmp_path / "in.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("a.pdf", pdf)
    first = index_collection(archive, "c1", settings=s1, llm=FakeLLM(card_responder), embedder=HashEmbedder(),
                             use_ocr=False)
    old_id, old_dir = Registry(s1).active_dir("c1")

    report = add_element_vectors("c1", s1, HashEmbedder())

    new_id, new_dir = Registry(s1).active_dir("c1")
    assert new_id != old_id and report["elements"] >= 2 and report["llm_calls"] == 0
    store = Store.open(new_dir)
    try:
        top = store.dense_elements(HashEmbedder().embed(["liquidity coverage minimum"]), None, 1)
        assert "Liquidity" in store.elements_by_ids([top[0][0]])[0].text
        assert store.search_pages(["liquidity"], None, 1)  # everything else carried over
    finally:
        store.close()
    assert not (old_dir / "el_vecs.npy").exists() or first["generation_id"] != old_id


def test_retrieval_uses_passage_vectors_whenever_the_index_has_them(tmp_path):
    from kb.query.candidates import element_retrieval
    from kb.query.types import Aspect, QueryPlan, SurveyPick
    from tests.track_b.helpers import MemoryStore, settings

    class VectorStore(MemoryStore):
        def dense_elements(self, vecs, doc_ids, limit):
            return [("d:p2:e0", 0.9)]  # worded differently from the query: keywords miss it

    store = VectorStore({"d": ["Capital rose this year.", "The firm raised money through borrowings."]})
    plan = QueryPlan("analytical", [Aspect("a1", "How is growth financed?", ["financed", "growth"])], ["d"])
    candidates, _ = element_retrieval(store, plan, "How is growth financed?", [SurveyPick("d", 1, ["a1"], "high")],
                                      [], HashEmbedder(), settings(tmp_path))
    assert "d:p2:e0" in {c.element.element_id for c in candidates}
