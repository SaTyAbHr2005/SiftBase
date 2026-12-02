"""Verification must keep results it already paid for, and a factoid must not stop at a figure for another period."""
import re
from kb.query.errors import BudgetExceeded, QueryError
from kb.query.screen import verify_elements
from kb.query.types import Aspect, QueryPlan, Candidate
from .helpers import MemoryStore, FakeLLM, settings


def test_a_budget_stop_after_a_failed_first_batch_keeps_the_waves_other_results(tmp_path):
    # C18 (run_main_b): batch 1 was cut off and split, the split call hit the budget, and the seven good batches of
    # the same wave were thrown away ("0 source fragments verified").
    store=MemoryStore({'d':[f'Trials evidence {i}.' for i in range(24)]})
    plan=QueryPlan('analytical',[Aspect('a1','trials',['trials'])],['d'])

    class Context:
        def __init__(self): self.calls=0
        def save(self,name,data): return name
        def call_many(self,name,system,payloads,max_tokens):
            self.calls+=1
            if self.calls>1:
                return [BudgetExceeded('time')]*len(payloads)
            return [QueryError('MODEL_SCHEMA','truncated',503)]+[FakeLLM.default('verify',p) for p in payloads[1:]]

    evidence,report=verify_elements(FakeLLM(),store,plan,'trials',
                                    [Candidate(e,['a1'],['fts']) for e in store.elements],settings(tmp_path),ctx=Context())
    assert len(evidence)==16 and report['elements_seen']==16
    assert 'Evidence verification budget exhausted' in report['limitations']


def test_a_factoid_keeps_looking_when_the_figure_found_is_not_for_the_period_asked(tmp_path):
    # B30 (run_main_b): the final 72.5% floor was kept first and verification stopped; the 2025 row (65%) was unread.
    texts=['The output floor is 72.5 percent.']+[f'Background note {i}.' for i in range(7)]
    texts+=['From 1 January 2025 the output floor is 65 percent.']+[f'Other note {i}.' for i in range(15)]
    store=MemoryStore({'d':texts})
    query='What was the output floor from 1 January 2025?'
    plan=QueryPlan('factoid',[Aspect('a1',query,['output','floor'])],['d'])
    calls=[]
    def respond(name,p):
        calls.append(p)
        keep=[]
        for e in p['elements']:
            text=next(iter(e['source_spans'].values()))
            figure=re.search(r'\d+(?:\.\d+)? percent',text)
            if figure:
                keep.append({'id':e['id'],'aspects':['a1'],'support_span_ids':list(e['source_spans']),
                             'relevance':'direct','fact_value':figure.group()})
        return {'keep':keep}
    evidence,report=verify_elements(FakeLLM(respond),store,plan,query,
                                    [Candidate(e,['a1'],['fts']) for e in store.elements],settings(tmp_path))
    assert len(calls)==2 and '65 percent' in {ev.fact_value for ev in evidence}
    assert report['direct_answer_found']


def test_a_factoid_without_a_period_still_stops_at_the_first_direct_figure(tmp_path):
    texts=['The output floor is 72.5 percent.']+[f'Background note {i}.' for i in range(15)]
    store=MemoryStore({'d':texts})
    query='What is the output floor?'
    plan=QueryPlan('factoid',[Aspect('a1',query,['output','floor'])],['d'])
    calls=[]
    def respond(name,p):
        calls.append(p)
        e=p['elements'][0]
        return {'keep':[{'id':e['id'],'aspects':['a1'],'support_span_ids':list(e['source_spans']),
                         'relevance':'direct','fact_value':'72.5 percent'}]}
    verify_elements(FakeLLM(respond),store,plan,query,[Candidate(e,['a1'],['fts']) for e in store.elements],
                    settings(tmp_path))
    assert len(calls)==1
