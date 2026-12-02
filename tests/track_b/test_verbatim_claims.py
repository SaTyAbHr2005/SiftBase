"""A statement that repeats its cited source sentence almost word for word is not removed for its wording."""
from kb.query.answer import verify_answer
from kb.query.types import AnswerDraft, Claim, Evidence
from .helpers import MemoryStore, FakeLLM, settings

SOURCE = ("The implementation of the pricing routine used is based on the one mentioned in [2]. It is a Monte Carlo "
          "based pricing routine; 60,000 paths were used to generate the prices in our tests.")


def check(tmp_path, text, verdict='partial', relevance='direct'):
    store = MemoryStore({'d': [SOURCE]})
    ev = {'E1': Evidence(store.elements[0], ['a1'])}
    claim = Claim('c1', text, ['E1'], ['a1'], [{'evidence_id': 'E1', 'quote': SOURCE}])
    def respond(name, p):
        return {'verdicts': [{'claim_id': 'c1', 'verdict': verdict, 'relevance': relevance,
                              'reason_code': 'wrong_scope'}]}
    checked, _ = verify_answer(FakeLLM(respond), AnswerDraft([claim], 'answered'), ev, settings(tmp_path))
    return [c.text for c in checked.claims]


def test_a_near_verbatim_statement_survives_a_wording_rejection(tmp_path):
    # C31 (run_gemma_b): both correct "60,000 paths" statements were removed as partial / wrong_scope.
    text = ('The pricing routine used is a Monte Carlo based pricing routine; 60,000 paths were used to generate '
            'the prices in the tests.')
    assert check(tmp_path, text) == [text]


def test_a_changed_figure_or_an_added_claim_is_still_checked(tmp_path):
    assert check(tmp_path, 'It is a Monte Carlo based pricing routine; 80,000 paths were used to generate '
                           'the prices in our tests.') == []
    assert check(tmp_path, 'It is a Monte Carlo based pricing routine that is accurate enough for daily '
                           'production calibration of every desk.') == []


def test_a_dropped_or_added_negation_or_a_swapped_word_is_still_checked(tmp_path):
    # Review of the first version: 90% of the statement's own words matched even with "not" removed or one word swapped.
    import kb.query.answer as answer
    source = 'The scheme does not apply to deposits above 250,000 dollars per bank in the region.'
    store = MemoryStore({'d': [source]})
    ev = {'E1': Evidence(store.elements[0], ['a1'])}
    def repeats(text):
        return answer._repeats_source(Claim('c1', text, ['E1'], ['a1'], [{'evidence_id': 'E1', 'quote': source}]), ev)
    assert repeats('The scheme does not apply to deposits above 250,000 dollars per bank in the region.')
    assert not repeats('The scheme does apply to deposits above 250,000 dollars per bank in the region.')
    assert not repeats('The scheme does not not apply to deposits above 250,000 dollars per bank in the region.')
    assert not repeats('The scheme does not apply to loans above 250,000 dollars per bank in the region.')


def test_a_kept_verbatim_statement_is_not_also_repaired(tmp_path):
    from kb.query.worksheet import bind_results
    from kb.query.answer import source_spans
    from .test_task_worksheet import task_plan
    store = MemoryStore({'d': [SOURCE]})
    ev = {'E1': Evidence(store.elements[0], ['a1'])}
    worksheet = bind_results(task_plan('How many paths were used?').tasks, [], ev, source_spans(ev))
    text = 'It is a Monte Carlo based pricing routine; 60,000 paths were used to generate the prices in the tests.'
    claim = Claim('c1', text, ['E1'], ['a1'], [{'evidence_id': 'E1', 'quote': SOURCE}])
    calls = []
    def respond(name, p):
        calls.append(name)
        return {'verdicts': [{'claim_id': c['claim_id'], 'verdict': 'partial', 'relevance': 'direct',
                              'reason_code': 'unsupported_phrase', 'repair_quote_indexes': [0]} for c in p['claims']]}
    checked, _ = verify_answer(FakeLLM(respond), AnswerDraft([claim], 'answered', worksheet=worksheet), ev,
                               settings(tmp_path))
    assert [c.text for c in checked.claims] == [text] and len(calls) == 1


def test_a_verbatim_statement_judged_off_topic_is_still_removed(tmp_path):
    text = 'It is a Monte Carlo based pricing routine; 60,000 paths were used to generate the prices in our tests.'
    assert check(tmp_path, text, relevance='background') == []
