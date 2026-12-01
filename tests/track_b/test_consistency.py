from kb.query.consistency import asks_for_consistency, check_document, consistency_answer
from kb.query.types import QueryPlan, Aspect
from .helpers import MemoryStore

# A small synthetic report: the letter, the directors' report and the statements state the same figures, with
# three planted problems (a conflicting prior-year value, a wrong difference column and a subtotal that is off).
PAGES = [
    "Chairman's letter: the company achieved revenue of 12,345.67 lakhs this year.",
    "Directors' report: turnover for the year amounted to INR 12,345.67 Lakhs.",
    "Profit and loss\nRevenue from operations | 12,345.67 | 9,876.54\nProfit after tax | 1,234.56 | 987.65",
    "Property, plant and equipment | 4,321.09 | 3,210.98",
    "Fixed asset schedule\nNet block | 4,321.09 | 3,456.78",
    "Bank returns\nQuarter | As per books | As per bank | Difference\nJune | 1,000.00 | 1,250.00 | 250.00\n"
    "March | 2,000.00 | 2,300.00 | 302.00",
    "Financing activities\nProceeds from borrowings | 500.00\nRepayment of loans | (200.00)\nDividend paid | (50.00)\n"
    "Net cash from financing activities | 260.00",
    "Profit after tax for the year | 1,234.56 | 987.65",
]


def store():
    return MemoryStore({"rep": PAGES})


def plan(docs=("rep",)):
    return QueryPlan("analytical", [Aspect("a1", "consistency of the figures", ["figures"])], list(docs))


def kinds(findings, kind):
    return [f for f in findings if f["kind"] == kind]


def test_only_consistency_questions_about_one_document_use_the_check():
    q = "How reliable is the report? Look for internal inconsistencies across the notes."
    assert asks_for_consistency(q, plan())
    assert not asks_for_consistency("What was revenue in 2025?", plan())
    assert not asks_for_consistency(q, plan(("rep", "other")))  # comparing two documents is a different task
    # "consistent with" asks how a document relates to something else, not whether it agrees with itself.
    assert not asks_for_consistency("Is the capital policy consistent with the Basel framework?", plan())
    assert asks_for_consistency("Are the figures consistent across the report?", plan())


def test_a_document_whose_figures_only_agree_is_left_to_the_normal_answer():
    agreeing = MemoryStore({"rep": PAGES[:3]})  # revenue repeated on three pages, no problem anywhere
    assert check_document(agreeing, "rep") == []


def test_a_range_is_not_a_negative_figure_and_brackets_are():
    from kb.query.consistency import _rows
    rows = _rows(MemoryStore({"r": ["Rate | 2.50-3.50 | (1,250.75) | -40.25"]}).elements)
    assert rows[0]["values"] == [2.5, 3.5, -1250.75, -40.25]


def test_a_figure_repeated_across_sections_is_reported_as_consistent_with_its_pages():
    agree = kinds(check_document(store(), "rep"), "agrees")
    revenue = next(f for f in agree if f["figure"] == "12,345.67")
    assert sorted(revenue["pages"]) == [1, 2, 3]


def test_the_same_current_figure_with_a_different_prior_value_is_a_conflict():
    conflicts = kinds(check_document(store(), "rep"), "conflict")
    assert any(f["figure"] == "4,321.09" and {"3,210.98", "3,456.78"} <= set(f["values"]) for f in conflicts)


def test_a_difference_column_that_does_not_subtract_is_reported_and_a_correct_one_is_not():
    wrong = kinds(check_document(store(), "rep"), "difference")
    assert [f["stated"] for f in wrong] == ["302.00"] and wrong[0]["computed"] == "300.00"


def test_a_subtotal_that_does_not_equal_its_items_is_reported():
    sums = kinds(check_document(store(), "rep"), "subtotal")
    assert [(f["stated"], f["computed"]) for f in sums] == [("260.00", "250.00")]


def test_the_pipeline_answers_a_consistency_question_from_the_checks_without_verify_or_writer_calls(tmp_path):
    from kb.query.pipeline import answer_query
    from kb.query.observability import LocalSink
    from .helpers import FakeLLM, settings
    calls = []
    llm = FakeLLM(calls=calls)
    result = answer_query("demo", "Are the figures in the report consistent across its sections?", store=store(),
                          generation_id="g1", settings=settings(tmp_path), llm=llm, sink=LocalSink())
    assert [name for name, _ in calls] == ["plan"]  # no verify, writer or claim-check calls
    assert "12,345.67 is stated the same on pages 1, 2 and 3" in result["answer"]
    assert "302.00" in result["answer"] and result["chunks"] and result["status"] in ("answered", "partial")


def test_the_answer_cites_every_finding_and_needs_no_model():
    s = store()
    numbered, draft = consistency_answer(s, plan(), check_document(s, "rep"))
    assert draft.claims and all(c.verification == "computed" and c.evidence_ids for c in draft.claims)
    assert all(eid in numbered for c in draft.claims for eid in c.evidence_ids)
    text = " ".join(c.text for c in draft.claims)
    assert "12,345.67" in text and "302.00" in text and "260.00" in text
