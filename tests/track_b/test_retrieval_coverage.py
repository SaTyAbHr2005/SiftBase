from kb.query.candidates import candidate_pages, element_retrieval
from kb.query.screen import local_survey_pages
from kb.query.triage import element_triage
from kb.query.types import Aspect, Candidate, QueryPlan
from kb.store import fts_query
from .helpers import MemoryStore, settings

PAGES=[f"Speed result {i}: calibration took {i} seconds." for i in range(1,24)]+["In conclusion, the surrogate cannot extrapolate."]


def plan():
    return QueryPlan("analytical",[Aspect("a1","calibration speed",["speed","calibration"])],["a"])


def test_decisive_limitation_on_the_last_page_reaches_verification(tmp_path):
    store=MemoryStore({"a":PAGES});s=settings(tmp_path)
    pool,lexical,report=candidate_pages(store,plan(),"calibration speed and limitations",None,s)
    picks,_=local_survey_pages(plan(),pool,lexical,report,s)
    assert {p.page_no for p in picks}==set(range(1,25))  # short document: every page eligible
    candidates,_=element_retrieval(store,plan(),"calibration speed and limitations",[],[],None,s)
    last=[c for c in candidates if c.element.page_no==24]
    assert last and "structure" in last[0].sources  # found by the conclusion search even with no page survey
    _,middle,_=element_triage(candidates,plan(),None,settings(tmp_path,verify_chars_total=200))
    assert middle[0].element.page_no==24  # verified first, before the budget runs out


def test_keyword_hit_pages_are_surveyed_in_rank_order_not_page_order(tmp_path):
    # C32 (qwen3 run): the gold FDIC pages were keyword hits but came after early-numbered pages, and the 12-page budget
    # shared over 7 documents ran out first. A document's keyword hits must follow its search rank.
    p=QueryPlan("factoid",[Aspect("a1","loan-loss allowances",["allowances"])],["a"])
    report={"documents":{"a":{"ranked_pages":[38,20,3,7]}}}
    picks,_=local_survey_pages(p,{"a":list(range(1,41))},{"a":{3,38}},report,settings(tmp_path))
    assert [x.page_no for x in picks][:2]==[38,3]


def test_each_part_of_the_users_question_is_searched_even_when_the_plan_misses_it(tmp_path):
    # run_gemma_b A21: the planner's only topic was the report title, so retrieval never searched "auditor annexures"
    # or "notes" and 65 of 78 gold passages were never found. Each clause of the user's own question is searched too.
    query="How reliable is the financial information? Look for inconsistencies across the auditor annexures and the notes."
    store=MemoryStore({'a':['Annual report title page.','Auditor annexures: the company maintains proper records.',
                            'Notes to accounts: trade receivables rose to 2,177.']})
    p=QueryPlan('analytical',[Aspect('a1','Annual report title',['annual','title'])],['a'])
    candidates,report=element_retrieval(store,p,query,[],[],None,settings(tmp_path,element_hits_per_aspect=1))
    found={c.element.text.split(':')[0] for c in candidates}
    assert report['by_source']['query_clause']>=2  # the run report counts clause finds (it showed 0 in run_fix_all_a)
    assert {'Auditor annexures','Notes to accounts'}<=found
    # Each candidate carries the clause that found it, so triage ranks it against the user's words, not the plan's.
    clause=next(s for c in candidates if c.element.text.startswith('Auditor') for s in c.sources if s.startswith('query_clause:'))
    assert clause=='query_clause:Look for inconsistencies across the auditor annexures'


def test_a_clause_candidate_is_reranked_against_its_clause_not_the_plan(tmp_path):
    from .helpers import FakeReranker
    store=MemoryStore({'a':['auditor annexures report','annual title page']})
    p=QueryPlan('analytical',[Aspect('a1','annual title',['annual'])],['a'])
    found=Candidate(store.elements[0],['a1'],['query_clause:auditor annexures'])
    planned=Candidate(store.elements[1],['a1'],['hybrid'])
    reranker=FakeReranker()
    element_triage([found,planned],p,reranker,settings(tmp_path))
    assert {q for q,t in reranker.seen if 'auditor' in t}=={'auditor annexures'}
    assert {q for q,t in reranker.seen if 'title' in t}=={'annual title'}


def test_a_number_with_a_comma_stays_one_clause():
    from kb.query.candidates import query_clauses
    assert query_clauses("How many of the 60,000 paths were used in the U.S. study, and why?")==[
        "How many of the 60,000 paths were used in the U.S. study"]


def test_each_task_role_gets_a_candidate_before_repeated_aspect_hits(tmp_path):
    tasks=[{'id':f'T{i}','operation':'inspect','obligation_ids':['a1'],'source_roles':[f'role {i}']}
           for i in range(1,4)]
    p=QueryPlan('analytical',[Aspect('a1','all requested topics',['topics'])],['a'],tasks=tasks)
    store=MemoryStore({'a':[f'candidate {i}' for i in range(1,4)]})
    candidates=[Candidate(e,['a1'],[f'task_role:T{i}'],ce_score=1-i/10)
                 for i,e in enumerate(store.elements,1)]
    _,middle,report=element_triage(candidates,p,None,settings(tmp_path))
    assert [c.sources[0] for c in middle[:3]]==['task_role:T1','task_role:T2','task_role:T3']
    assert report['task_queue_counts']=={'T1':1,'T2':1,'T3':1}


def test_explicit_numerical_example_retrieves_matching_next_page_context(tmp_path):
    store=MemoryStore({'a':[
        'The amounts used in this example are for illustrative purposes and do not represent community bank allowance percentages.',
        'The institution allowance increased from 100 to 125 in the example.',
        'A separate topic discusses unrelated loan classifications.'
    ]})
    p=QueryPlan('factoid',[Aspect('a1','community bank allowance percentage',['community','bank','allowance','percentage'])],['a'])
    s=settings(tmp_path,element_hits_per_aspect=1)
    candidates,_=element_retrieval(store,p,'community bank allowance percentage',[],[],None,s)
    continuation=[c for c in candidates if c.element.page_no==2]
    assert continuation and 'source_continuation' in continuation[0].sources
    assert not any(c.element.page_no==3 for c in candidates)


def test_letter_digit_terms_also_match_their_split_markdown_form():
    assert fts_query(["i7","speed"])=='"i7" OR "speed" OR "i 7"'
