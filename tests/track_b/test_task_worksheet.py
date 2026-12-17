from dataclasses import replace
from kb.query.worksheet import compile_tasks, bind_results
from kb.query.types import Aspect, QueryPlan, Evidence, Candidate, AnswerDraft, Claim
from kb.query.answer import generate_answer, verify_answer, source_spans
from kb.query.screen import verify_elements
from kb.query.pipeline import answer_query
from kb.query.candidates import source_acronyms
from .helpers import MemoryStore, FakeLLM, settings


def task_plan(query, operation='assess'):
    aspects=[Aspect('a1',query,[query])]
    tasks=compile_tasks(query,aspects,[{'operation':operation,'description':query,'query_anchor':query,
                                     'obligation_ids':['a1'],'source_roles':[query]}])
    return QueryPlan('analytical',aspects,['d'],tasks=tasks)


def test_task_compiler_rejects_nonquery_anchor_and_unknown_obligation():
    q='Assess the data split'
    tasks=compile_tasks(q,[Aspect('a1',q,[])],[{'query_anchor':'external control checklist','operation':'assess',
                 'obligation_ids':['invented'],'source_roles':['external data']}])
    assert len(tasks)==1 and tasks[0]['query_anchor']==q and tasks[0]['obligation_ids']==['a1']


def test_budget_recovery_verifies_uncovered_task_without_another_planner_call(tmp_path):
    from kb.query.errors import BudgetExceeded
    query='Inspect target and data split'
    aspects=[Aspect('a1',query,['target','data','split'])]
    tasks=compile_tasks(query,aspects,[
        {'query_anchor':query,'operation':'inspect','description':'target','obligation_ids':['a1'],'source_roles':['target']},
        {'query_anchor':query,'operation':'inspect','description':'split','obligation_ids':['a1'],'source_roles':['split']}])
    plan=QueryPlan('analytical',aspects,['d'],tasks=tasks)
    store=MemoryStore({'d':[f'Task evidence {i}.' for i in range(9)]})
    candidates=[Candidate(e,['a1'],['task_role:T1' if i<8 else 'task_role:T2'])
                for i,e in enumerate(store.elements)]

    class Context:
        def __init__(self): self.calls=0
        def save(self,name,data): return name
        def call_many(self,name,system,payloads,max_tokens):
            self.calls+=1
            assert name=='verify'
            assert {t['id'] for t in payloads[0]['requested_topics']}=={'T1','T2'}
            row={'id':'E1','aspects':['a1'],'support_span_ids':['S1'],'requirement_ids':['T1' if self.calls==1 else 'T2']}
            result={'keep':[row]}
            return [result,BudgetExceeded('budget')] if self.calls==1 else [result]

    ctx=Context()
    evidence,report=verify_elements(FakeLLM(),store,plan,query,candidates,settings(tmp_path),ctx=ctx)
    assert ctx.calls==2
    assert {task_id for ev in evidence for task_id in ev.requirement_ids}=={'T1','T2'}
    assert report['task_recovery']=={'attempted':True,'unresolved_task_ids':['T2'],'selected_elements':1,'verified_fragments':1}
    assert [row['status'] for row in report['verification_task_coverage']]==['minimum_met','minimum_met']


def test_advisory_inventory_allows_qualitative_finding_and_no_mandatory_restoration(tmp_path):
    store=MemoryStore({'d':['Zero changes fall in the otherwise branch.','Training took 12 seconds.']})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    plan=task_plan('Assess target definition')
    def respond(n,p):
        if n=='answer':
            assert len(p['evidence'])==2 and p['role']=='task_worksheet'
            return {'sections':[{'heading':'Target','statements':[{'kind':'finding','text':store.elements[0].text,
                'obligation_ids':['a1'],'cites':[{'evidence_id':'E1','span_ids':['S1']}]}]}],
                'task_results':[{'task_id':'T1','status':'supported','inputs':[{'evidence_id':'E1','span_id':'S1'}]}]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']],
                'coverage':[{'requirement_id':'T1','status':'supported','claim_ids':['c1']}]}
    draft=generate_answer(FakeLLM(respond),plan.aspects[0].text,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    assert [c.text for c in draft.claims]==[store.elements[0].text]
    checked,_=verify_answer(FakeLLM(respond),draft,ev,settings(tmp_path),query=plan.aspects[0].text)
    assert len(checked.claims)==1 and checked.worksheet[0]['completion']=='supported'


def test_a_cut_off_worksheet_splits_into_smaller_halves_that_keep_all_evidence_and_merge_task_inputs(tmp_path):
    store=MemoryStore({'d':[f'Run {i} took {i+2} seconds.' for i in range(6)]})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    plan=task_plan('Assess run times')
    seen=[]
    def respond(n,p):
        if n=='answer':
            seen.append((p['max_statements'],len(p['evidence'])))
            if len(seen)==1:
                raise ValueError('JSON cut off at the output limit')
            f=p['facts'][0]
            return {'sections':[{'heading':'Runs','statements':[{'kind':'finding','text':f['text'],'obligation_ids':['a1'],
                    'cites':[{'evidence_id':f['evidence_id'],'span_ids':[f['span_id']]}]}]}],
                    'task_results':[{'task_id':'T1','status':'supported','inputs':[{'evidence_id':f['evidence_id'],'span_id':f['span_id']}]}]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']]}
    draft=generate_answer(FakeLLM(respond),plan.aspects[0].text,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    (first,evidence),*halves=seen
    assert len(halves)==2 and all(m<first and e==evidence for m,e in halves)  # smaller, and every span still offered
    task=draft.worksheet[0]
    assert task['status']!='unresolved' and len(task['inputs'])==2  # one task's inputs from both halves, merged


def test_a_half_cut_off_again_splits_again_so_its_facts_are_not_lost(tmp_path):
    store=MemoryStore({'d':[f'Run {i} took {i+2} seconds.' for i in range(6)]})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    plan=task_plan('Assess run times')
    seen=[]
    def respond(n,p):
        if n=='answer':
            seen.append(len(p['facts']))
            if len(seen)<=2:  # the whole worksheet, then its first half, are cut off
                raise ValueError('JSON cut off at the output limit')
            return {'sections':[{'heading':'Runs','statements':[{'kind':'finding','text':f['text'],'obligation_ids':['a1'],
                    'cites':[{'evidence_id':f['evidence_id'],'span_ids':[f['span_id']]}]} for f in p['facts']]}],
                    'task_results':[{'task_id':'T1','status':'supported','inputs':[{'evidence_id':f['evidence_id'],'span_id':f['span_id']} for f in p['facts']]}]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']]}
    draft=generate_answer(FakeLLM(respond),plan.aspects[0].text,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    assert seen[0]==6 and sorted(seen[1:])==[1,2,3,3]  # whole, both halves, then the cut half's two quarters
    assert {c.text for c in draft.claims}=={e.text for e in store.elements}  # every run kept


def test_split_retries_stop_at_the_depth_limit():
    from kb.query.answer import _call_split
    calls=[]
    def respond(n,p):
        calls.append(len(p['items']))
        raise ValueError('cut off')
    split=lambda p:[{'items':p['items'][:len(p['items'])//2]},{'items':p['items'][len(p['items'])//2:]}] if len(p['items'])>1 else None
    pairs=_call_split(FakeLLM(respond),None,'answer','s',[{'items':list(range(16))}],lambda p:100,split)
    assert calls==[16,8,8,4,4,4,4] and len(pairs)==4 and all(isinstance(r,ValueError) for _,r in pairs)


def test_a_long_heading_that_copies_the_task_sentence_is_not_printed(tmp_path):
    # B30: the writer used the planner's task sentence as its heading, premise and all ("... as defined in the December
    # 2017 document"); the judge attached that premise to every statement under it. Short topic headings stay.
    query='Retrieve the specific calibration value for the output floor from 1 January 2025 as defined in the December 2017 document'
    store=MemoryStore({'d':['The output floor is calibrated at 65% on 1 January 2025.','The output floor reaches 72.5% on 1 January 2030.']})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    plan=task_plan(query,'lookup')
    def respond(n,p):
        if n=='answer':
            return {'sections':[{'heading':plan.tasks[0]['text'],'statements':[{'kind':'finding','text':store.elements[0].text,
                'obligation_ids':['a1'],'cites':[{'evidence_id':'E1','span_ids':['S1']}]}]},
                {'heading':'Output floor','statements':[{'kind':'finding','text':store.elements[1].text,
                'obligation_ids':['a1'],'cites':[{'evidence_id':'E2','span_ids':['S1']}]}]}],
                'task_results':[{'task_id':'T1','status':'supported','inputs':[{'evidence_id':'E1','span_id':'S1'}]}]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']]}
    draft=generate_answer(FakeLLM(respond),query,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    assert [c.section for c in draft.claims]==['','Output floor']
    # Shown after a heading, the unheaded statement gets a neutral heading instead of reading as part of it.
    from kb.query.answer import render_verified
    text,_=render_verified(replace(draft,claims=draft.claims[::-1]),ev,{'d':store.doc('d')})
    assert text.index('## Output floor')<text.index('## Further findings') and 'December 2017' not in text


def test_a_ten_word_heading_that_copies_the_task_is_not_printed(tmp_path):
    # run_premise_a B30: the writer used the task text "Basel Committee December 2017 timetable output floor
    # calibration 1 January 2025" (11 words) as its heading; it restated the query's premise and the judge marked it
    # extra. The writer's own topic headings sharing a task's words stay (8 words or fewer in five runs).
    query='Under the original December 2017 timetable, what calibration did the output floor have from 1 January 2025?'
    store=MemoryStore({'d':['The output floor is calibrated at 65% on 1 January 2025.','The output floor reaches 72.5% on 1 January 2027.',
                            'National supervisors may apply a transitional cap.']})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    plan=task_plan(query,'lookup')
    def section(heading,i):
        return {'heading':heading,'statements':[{'kind':'finding','text':store.elements[i].text,'obligation_ids':['a1'],
                                                 'cites':[{'evidence_id':f'E{i+1}','span_ids':['S1']}]}]}
    def respond(n,p):
        if n=='answer':
            return {'sections':[section('original December 2017 timetable output floor calibration from 1 January 2025',0),
                                section('Output floor calibration from 1 January 2025',1),
                                section('Transitional arrangements',2)],
                    'task_results':[{'task_id':'T1','status':'supported','inputs':[{'evidence_id':'E1','span_id':'S1'}]}]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']]}
    draft=generate_answer(FakeLLM(respond),query,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    assert [c.section for c in draft.claims]==['','Output floor calibration from 1 January 2025','Transitional arrangements']


def test_a_heading_that_copies_the_question_is_not_printed_without_tasks(tmp_path):
    # run_verify60_b C32: the plan had no tasks, so the task-copy rule never ran and the heading repeated the whole
    # question ("According to the FDIC, by what percentage did US community banks' loan-loss allowances ...").
    from kb.query.types import QueryPlan,Aspect
    query="According to the FDIC, by what percentage did US community banks' loan-loss allowances increase on adoption?"
    store=MemoryStore({'d':['Allowances increased at adoption.','Adoption timing varied by bank.']})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    plan=QueryPlan('analytical',[Aspect('a1',query,['allowances'])],['d'])
    def section(heading,i):
        return {'heading':heading,'statements':[{'kind':'finding','text':store.elements[i].text,'obligation_ids':['a1'],
                                                 'cites':[{'evidence_id':f'E{i+1}','span_ids':['S1']}]}]}
    def respond(n,p):
        if n=='answer':
            return {'sections':[section(query,0),section('Adoption timing',1)]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']]}
    draft=generate_answer(FakeLLM(respond),query,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    assert [c.section for c in draft.claims]==['','Adoption timing']


def test_internal_evidence_ids_are_removed_from_statement_text(tmp_path):
    # run_gemma_b A20/C18: the writer put its working IDs into the prose ("(E10:S1, E2:S7)", "(citing F66, F7)"), which
    # the reader cannot use. Only parentheses holding nothing but IDs of this answer's evidence are removed.
    query='What is the output floor calibration?'
    store=MemoryStore({'d':['The output floor is calibrated at 65% on 1 January 2025.','The output floor reaches 72.5% on 1 January 2030.']})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    plan=task_plan(query,'lookup')
    texts=['The output floor is calibrated at 65% on 1 January 2025 (E1:S1, E2:S1).',
           'The output floor reaches 72.5% on 1 January 2030 (citing E2) under table (E9).','(E1:S1)']
    def respond(n,p):
        if n=='answer':
            return {'sections':[{'heading':'Output floor','statements':[{'kind':'gap' if t.startswith('(') else 'finding','text':t,
                'obligation_ids':['a1'],'cites':[{'evidence_id':f'E{i%2+1}','span_ids':['S1']}]} for i,t in enumerate(texts)]}],
                'task_results':[{'task_id':'T1','status':'supported','inputs':[{'evidence_id':'E1','span_id':'S1'}]}]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']]}
    draft=generate_answer(FakeLLM(respond),query,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    assert [c.text for c in draft.claims]==['The output floor is calibrated at 65% on 1 January 2025.',
                                            'The output floor reaches 72.5% on 1 January 2030 under table (E9).']


def _two_task_case(tmp_path, tags, **kw):
    """Two tasks; evidence i is tagged with tags[i] (a task id or None). The fake writer states every evidence it is
    given and, to test filtering, reports task results for BOTH tasks."""
    q='Assess speed and accuracy'
    aspects=[Aspect('a1',q,['speed','accuracy'])]
    tasks=compile_tasks(q,aspects,[
        {'query_anchor':'speed','operation':'assess','description':'speed','obligation_ids':['a1'],'source_roles':['speed']},
        {'query_anchor':'accuracy','operation':'assess','description':'accuracy','obligation_ids':['a1'],'source_roles':['accuracy']}])
    plan=QueryPlan('analytical',aspects,['d'],tasks=tasks)
    store=MemoryStore({'d':[f'Run {i} took {i+2} seconds.' for i in range(len(tags))]})
    ev={f'E{i+1}':Evidence(e,['a1'],requirement_ids=[t] if t else []) for i,(e,t) in enumerate(zip(store.elements,tags))}
    calls=[]
    def respond(n,p):
        if n=='answer':
            calls.append(p)
            rows=[{'kind':'finding','text':next(e.text for e in store.elements if e.text in ''.join(x['source_spans'].values())),
                   'obligation_ids':['a1'],'cites':[{'evidence_id':x['id'],'span_ids':['S1']}]} for x in p['evidence']]
            return {'sections':[{'heading':'Runs','statements':rows}],
                    'task_results':[{'task_id':t,'status':'supported','inputs':[{'evidence_id':p['evidence'][0]['id'],'span_id':'S1'}]}
                                    for t in ('T1','T2')]}
        return {'verdicts':[{'claim_id':c['claim_id'],'verdict':'supported'} for c in p['claims']]}
    draft=generate_answer(FakeLLM(respond),q,plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis',**kw))
    return draft,calls


def test_per_task_writers_each_get_their_own_evidence_and_credit(tmp_path):
    draft,calls=_two_task_case(tmp_path,['T1','T2',None],per_task_writers=True)
    assert len(calls)==2 and [[t['id'] for t in c['tasks']] for c in calls]==[['T1'],['T2']]
    assert [sorted(x['id'] for x in c['evidence']) for c in calls]==[['E1','E3'],['E2','E3']]  # untagged E3 shared
    # No short answer: a writer holding one task's evidence cannot summarise the whole query.
    assert [c['short_answer'] for c in calls]==[False,False] and all('_task' not in c for c in calls)
    by_text={c.text:c.requirement_ids for c in draft.claims}
    assert by_text['Run 0 took 2 seconds.']==['T1'] and by_text['Run 1 took 3 seconds.']==['T2']  # credited to its writer
    assert len(draft.claims)==3 and by_text['Run 2 took 4 seconds.']==['T1','T2']  # shared E3 kept once, credited to both
    rows={r['id']:r for r in draft.worksheet}
    assert len(draft.worksheet)==2 and [i['evidence_id'] for i in rows['T1']['inputs']]==['E1']  # T2's row from T1's writer ignored


def test_a_task_with_no_evidence_gets_no_writer_and_one_task_keeps_one_call(tmp_path):
    draft,calls=_two_task_case(tmp_path,['T1','T1'],per_task_writers=True)
    assert len(calls)==1 and [t['id'] for t in calls[0]['tasks']]==['T1']  # T2 is not handed T1's evidence
    assert {r['id']:r['status'] for r in draft.worksheet}['T2']=='unresolved'
    _,calls=_two_task_case(tmp_path,['T1',None],per_task_writers=True)  # T2 has only untagged evidence: it still writes
    assert [[t['id'] for t in c['tasks']] for c in calls]==[['T1'],['T2']] and [x['id'] for x in calls[1]['evidence']]==['E2']
    _,calls=_two_task_case(tmp_path,['T1','T2'],per_task_writers=False)  # switched off: one worksheet call
    assert len(calls)==1 and len(calls[0]['tasks'])==2


def test_task_rows_merge_across_split_replies_but_a_repeat_inside_one_reply_stays():
    from kb.query.worksheet import merge_task_results
    a,b={'task_id':'T1','inputs':[{'evidence_id':'E1'}]},{'task_id':'T1','inputs':[{'evidence_id':'E2'}]}
    row,=merge_task_results([[a],[b]])
    assert row['inputs']==[{'evidence_id':'E1'},{'evidence_id':'E2'}]
    assert merge_task_results([[a,b]])==[a,b]
    empty={'task_id':'T1','status':'unresolved','varying_field':None,'inputs':[]}
    found={'task_id':'T1','status':'supported','varying_field':'period','inputs':[{'evidence_id':'E1','span_id':'S1'}]}
    again={'task_id':'T1','status':'supported','varying_field':None,'inputs':[{'evidence_id':'E1','span_id':'S1'}]}
    row,=merge_task_results([[empty],[found],[again]])
    assert row['status']=='supported' and row['varying_field']=='period'  # the half that found it decides
    assert row['inputs']==[{'evidence_id':'E1','span_id':'S1'}]  # one span cited twice is still one source


def test_unsupported_claim_outside_inventory_is_not_resurrected_after_check(tmp_path):
    store=MemoryStore({'d':['The study uses one exchange.']});ev={'E1':Evidence(store.elements[0],['a1'])}
    plan=task_plan('Assess generalisation')
    def respond(n,p):
        if n=='answer':return {'sections':[{'heading':'Scope','statements':[{'kind':'finding','text':'It works on all exchanges.',
            'obligation_ids':['a1'],'cites':[{'evidence_id':'E1','span_ids':['S1']}]}]}]}
        return {'verdicts':[{'claim_id':'c1','verdict':'unsupported'}]}
    draft=generate_answer(FakeLLM(respond),'Assess generalisation',plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    checked,_=verify_answer(FakeLLM(respond),draft,ev,settings(tmp_path))
    assert not checked.claims


def test_explanation_does_not_stop_recovery_but_direct_numeric_answer_does(tmp_path):
    store=MemoryStore({'d':['\n\n'.join(['Impact depends on circumstances.']*8+['The total is 42 percent.']*32)]})
    plan=QueryPlan('factoid',[Aspect('a1','What percentage?',[])],['d'])
    calls=[]
    def respond(n,p):
        calls.append(p)
        e=p['elements'][0]
        return {'keep':[{'id':e['id'],'aspects':['a1'],'support_span_ids':['S1'],
                        'relevance':'explanation' if len(calls)==1 else 'direct',
                        'fact_value':None if len(calls)==1 else '42 percent'}]}
    evidence,report=verify_elements(FakeLLM(respond),store,plan,'What percentage?',
                         [Candidate(e,['a1'],[]) for e in store.elements],settings(tmp_path))
    assert len(calls)==2 and len(evidence)==2
    assert report['elements_seen']==16 and report['remaining_candidates']==24
    assert report['direct_answer_found'] and report['recovery_batches']==0


def test_zero_hit_recovery_is_bounded_and_keeps_only_verified_explanation(tmp_path):
    text='\n\n'.join(['No answer here.']*16+['Impact cannot be forecast.']+['Other material.']*30)
    store=MemoryStore({'d':[text]});plan=QueryPlan('factoid',[Aspect('a1','What percentage?',[])],['d'])
    calls=[]
    def respond(n,p):
        calls.append(p)
        return {'keep':[{'id':e['id'],'aspects':['a1'],'support_span_ids':['S1'],'relevance':'counterevidence'}
                        for e in p['elements'] if 'cannot' in e['source_spans']['S1']]}
    ev,report=verify_elements(FakeLLM(respond),store,plan,'What percentage?',
                   [Candidate(e,['a1'],[]) for e in store.elements],settings(tmp_path))
    assert len(calls)==4 and report['recovery_batches']==2 and len(ev)==1
    assert report['elements_seen']==32 and report['remaining_candidates']==15
    assert ev[0].relevance=='counterevidence' and not ev[0].fact_value


def test_factual_explanation_uses_checked_analyst_writer_instead_of_numeric_clipping(tmp_path):
    store=MemoryStore({'d':['The impact varies and cannot be forecast.']})
    plan=task_plan('What percentage?',operation='lookup');plan.intent='factoid'
    ev={'E1':Evidence(store.elements[0],['a1'],relevance='explanation')}
    draft=generate_answer(FakeLLM(),'What percentage?',plan,ev,{},settings(tmp_path,analytical_writer_mode='synthesis'))
    assert draft.worksheet and draft.claims[0].text==store.elements[0].text


def test_comparison_scope_must_be_known_and_compatible():
    store=MemoryStore({'d':['Acme revenue 2024 USD standalone: 10.','Acme revenue 2025 USD standalone: 10.']})
    ev={'E1':Evidence(store.elements[0],['a1']),'E2':Evidence(store.elements[1],['a1'])}
    tasks=task_plan('Check consistency across sections','compare').tasks
    inputs=[{'evidence_id':eid,'span_id':'S1','scope':{'entity':'Acme','metric':'revenue','period':year,'unit':'USD','basis':'standalone'}}
            for eid,year in [('E1','2024'),('E2','2025')]]
    row={'task_id':'T1','status':'contradicted','inputs':inputs}
    bound=bind_results(tasks,[row],ev,source_spans(ev))[0]
    assert bound['status']=='incomparable' and bound['scope_status']=='incomparable'
    inputs[1]['scope']['period']='2024'  # this invented scope string is absent from its source
    bound=bind_results(tasks,[row],ev,source_spans(ev))[0]
    assert bound['status']=='unresolved' and 'period' in bound['missing_inputs']
    store.elements[1].text='Acme revenue 2024 USD standalone: 11.'
    bound=bind_results(tasks,[row],ev,source_spans(ev))[0]
    assert bound['scope_status']=='comparable' and bound['status']=='contradicted'
    assert bound['inputs'][0]['char_start']==0 and bound['inputs'][0]['quote']==store.elements[0].text


def test_faithful_assurance_does_not_complete_a_reconciliation(tmp_path):
    store=MemoryStore({'d':['The auditor issued an assurance.']});ev={'E1':Evidence(store.elements[0],['a1'])}
    tasks=task_plan('Reconcile the statements','reconcile').tasks
    worksheet=bind_results(tasks,[],ev,source_spans(ev))
    draft=AnswerDraft([Claim('c1',store.elements[0].text,['E1'],['a1'])],'answered',
                      requested_topics=[{'id':'T1','text':'Reconcile the statements'}],worksheet=worksheet)
    def respond(n,p):
        assert p['task_worksheet']
        return {'verdicts':[{'claim_id':'c1','verdict':'supported'}],
                'coverage':[{'requirement_id':'T1','status':'partial','claim_ids':['c1']}]}
    checked,_=verify_answer(FakeLLM(respond),draft,ev,settings(tmp_path))
    assert checked.claims and checked.worksheet[0]['completion']=='unresolved' and checked.status=='partial'


def test_source_acronym_alternatives_are_sourced_and_bounded():
    store=MemoryStore({'d':['The expected credit loss (ECL) method differs from estimated credit loss (ECL).']})
    hints=source_acronyms('Explain expected credit loss',store.elements)
    assert 'ECL' in hints and len(hints)<=12
    assert not source_acronyms('What is the weather?',store.elements)


def test_unresolved_scope_blocks_calculation_before_semantic_checker(tmp_path):
    store=MemoryStore({'d':['Revenue was 10 USD in 2024.','Revenue was 20 USD in 2025.']})
    ev={f'E{i+1}':Evidence(e,['a1']) for i,e in enumerate(store.elements)}
    calc={'operation':'subtract','operands':[{'evidence_id':'E2','quote':store.elements[1].text,'value':'20','unit':'USD'},
          {'evidence_id':'E1','quote':store.elements[0].text,'value':'10','unit':'USD'}],'result':'10','unit':'USD'}
    claim=Claim('c1','Calculated: 20 - 10 = 10 USD',['E1','E2'],['a1'],calculation=calc,requirement_ids=['T1'])
    worksheet=bind_results(task_plan('Check consistency across sections','compare').tasks,[],ev,source_spans(ev))
    checked,report=verify_answer(FakeLLM(lambda n,p: (_ for _ in ()).throw(AssertionError('must fail before call'))),
        AnswerDraft([claim],'answered',worksheet=worksheet),ev,settings(tmp_path))
    assert not checked.claims and report['rejected']==1


def test_one_source_core_repair_is_rechecked_and_never_loops(tmp_path):
    store=MemoryStore({'d':['Testing used one exchange.']});ev={'E1':Evidence(store.elements[0],['a1'])}
    task=task_plan('Assess testing scope').tasks
    worksheet=bind_results(task,[{'task_id':'T1','status':'supported','inputs':[{'evidence_id':'E1','span_id':'S1'}]}],ev,source_spans(ev))
    claim=Claim('c1','The experiment proves universal accuracy.',['E1'],['a1'],
                [{'evidence_id':'E1','quote':store.elements[0].text}],requirement_ids=['T1'])
    calls=[]
    def respond(n,p):
        calls.append(p)
        if len(calls)==1:return {'verdicts':[{'claim_id':'c1','verdict':'unsupported','relevance':'direct',
                                              'reason_code':'unsupported_phrase','repair_quote_indexes':[0]}]}
        assert p['source_core_repair'] and p['claims'][0]['text']==store.elements[0].text
        return {'verdicts':[{'claim_id':'c2','verdict':'supported','relevance':'direct'}]}
    checked,report=verify_answer(FakeLLM(respond),AnswerDraft([claim],'answered',worksheet=worksheet),ev,settings(tmp_path))
    assert len(calls)==2 and [c.text for c in checked.claims]==[store.elements[0].text]
    assert report['source_core_repair']=={'attempted':1,'accepted':1,'calls':1}


def test_source_core_repair_budget_denial_preserves_original_valid_claims(tmp_path):
    from kb.query.errors import BudgetExceeded
    store=MemoryStore({'d':['Testing used one exchange.']});ev={'E1':Evidence(store.elements[0],['a1'])}
    worksheet=bind_results(task_plan('Assess testing scope').tasks,[],ev,source_spans(ev))
    claim=Claim('c1','An unsupported embellishment.',['E1'],['a1'],[{'evidence_id':'E1','quote':store.elements[0].text}])
    calls=[]
    def respond(n,p):
        calls.append(p)
        if len(calls)>1:raise BudgetExceeded('spend cap')
        return {'verdicts':[{'claim_id':'c1','verdict':'unsupported','relevance':'direct',
                            'reason_code':'unsupported_phrase','repair_quote_indexes':[0]}]}
    checked,report=verify_answer(FakeLLM(respond),AnswerDraft([claim],'answered',worksheet=worksheet),ev,settings(tmp_path))
    assert len(calls)==2 and not checked.claims and report['source_core_repair']['failed']


def test_slow_planning_does_not_starve_verification_but_actual_deadline_still_applies(tmp_path):
    import time
    import pytest
    from kb.query.runtime import QueryRuntime
    from kb.query.errors import BudgetExceeded
    ctx=QueryRuntime(settings(tmp_path,query_deadline_s=30),FakeLLM())
    ctx.started=time.monotonic()-18
    ctx.deadline=ctx.started+30
    assert ctx.call('verify','Check exact source.',{'elements':[]},100)=={'keep':[]}
    ctx.started=time.monotonic()-31
    ctx.deadline=ctx.started+30
    with pytest.raises(BudgetExceeded):ctx.call('verify','Check exact source.',{'elements':[]},100)


def test_one_writer_for_all_tasks_by_default(monkeypatch):
    # Per-task writers as default (acc a+b runs) matched more points but repeated each other's sections: extras on the
    # three multi-task questions rose from 18-22 to 59-60 per run, answer precision 67.6 -> 59.4 (2-run means).
    from kb.query.settings import QuerySettings, from_environment
    monkeypatch.delenv("KB_PER_TASK_WRITERS", raising=False)
    assert not QuerySettings().per_task_writers and not from_environment().per_task_writers
    monkeypatch.setenv("KB_PER_TASK_WRITERS", "1")
    assert from_environment().per_task_writers
