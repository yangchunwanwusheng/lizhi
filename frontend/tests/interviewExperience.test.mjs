import test from 'node:test'
import assert from 'node:assert/strict'
import { returnedEvidence, deliveryQuestion } from '../src/interviewEvidence.ts'
import { submissionId, hasSubmission, readProjectDraft } from '../src/interviewSubmission.ts'
import { isPractice, withoutStages, projectSchedule, readSchedule, planDraftKey } from '../src/interviewSchedule.ts'

test('project practice never restores a mode that was removed, and preserves the final questions choice', () => {
  for (const modes of [[], ['code'], ['vibe'], ['vibe','code']]) {
    for (const ending of [[], ['questions']]) {
      const input = ['intro', ...modes, 'project', ...ending].map(id => ({id, minutes:5}))
      const quick = projectSchedule(input)
      assert.deepEqual(quick.map(s=>s.id), ['project', ...modes, ...ending])
      assert.equal(quick.reduce((n,s)=>n+s.minutes,0),20)
      assert.ok(quick.every(s => s.minutes>0 && Number.isInteger(s.minutes)))
      const oral = withoutStages(quick, new Set(['code','vibe']))
      assert.equal(oral.reduce((n,s)=>n+s.minutes,0),20)
      assert.equal(oral.some(s=>isPractice(s.id)),false)
      assert.equal(quick.length,1 + modes.length + ending.length)
    }
  }
})

test('only a well-formed schedule in this mission and this scan can be used as draft data', () => {
  assert.notEqual(planDraftKey('m1','s'),planDraftKey('m2','s'))
  assert.notEqual(planDraftKey('m1','s'),planDraftKey('m1','new'))
  const initial = {role:'Agent', use_history:false}
  const stage = {id:'intro',minutes:3}
  const draft = {profile:initial, useScan:true,target:20,selected:[stage],removed:['vibe']}
  assert.deepEqual(readSchedule(JSON.stringify(draft),initial),draft)
  for(const item of [{...draft,selected:[stage,stage]}, {...draft,target:-1}, {...draft,profile:{role:'Agent'}}]) {
    assert.equal(readSchedule(JSON.stringify(item),initial),undefined)
  }
  assert.equal(readSchedule('{',initial),undefined)
})

test('a restored draft carries the forecast and uncertainty, never a fresh authorization', () => {
  const saved={answer:'如果已经提交',rule:'confirm',prediction:'1',topic:'',confirmRun:true,uncertain:['提交']}
  assert.deepEqual(readProjectDraft(JSON.stringify({...saved,allowRetryInvitation:true,uncertain:['提交','已经改掉的词']})),saved)
  assert.equal(readProjectDraft('{').answer,'')
  assert.equal(readProjectDraft('{"answer":"a","rule":"allow"}').rule,undefined)
})

test('only the exact session, revision and submission can acknowledge a lost response', () => {
  const id=submissionId(),other=submissionId()
  assert.match(id,/^[a-f0-9]{32}$/)
  const turns=[{session_id:'s',session_revision:2,client_submission_id:id,answer:'一样的文字'}]
  assert.ok(hasSubmission(turns,id,'s',1))
  assert.equal(hasSubmission(turns,other,'s',1),false)
  assert.equal(hasSubmission(turns,id,'new',1),false)
  assert.equal(hasSubmission(turns,id,'s',2),false)
})

test('delivery tables must represent the actual prompt, including a candidate correction', () => {
  const q='条件\n(1, r, a) → (2, r, a)\n问题'
  const turn={verify_prompt:{question:q},evidence_decision:{action:'retry_probe',origin:'candidate',deliveries:[[1,'r','a'],[2,'r','a']]}}
  assert.equal(deliveryQuestion(q,turn).corrected,true)
  assert.equal(deliveryQuestion('不同的题',turn),undefined)
  turn.evidence_decision.deliveries[1][1]='s'
  assert.equal(deliveryQuestion(q,turn),undefined)
})

function record() {
  const receipt={attempt_id:'r',session_id:'s',suite_passed:false,run_snapshot:'suite:v1',hinted:false,
    focused_case:{call:'f(4)',predicted:'1'},observations:[{name:'x',passed:false,actual_preview:'2'}]}
  const original={turn_id:'a',session_id:'s',answer:'预测1',assessment_snapshot:'suite:v1',challenge_receipt:receipt}
  const reply={turn_id:'b',session_id:'s',previous_assessment_review:{turn_id:'a',receipt_id:'r',change:'retract',prior_verdict:'supported',reason:'实测不符'}}
  return {receipt,original,reply}
}

test('a retraction can only attach to the exact prior turn and its comparable receipt', () => {
  const {receipt,original,reply}=record()
  const evidence=()=>returnedEvidence(reply,[original,reply])
  assert.equal(evidence().decision,'retract')
  assert.equal(evidence().observation.actual_preview,'2')
  receipt.run_snapshot='suite:other'
  assert.equal(evidence().decision,undefined)
  assert.equal(evidence().title,'原判未决')
  receipt.run_snapshot='suite:v1'
  receipt.suite_passed=null
  assert.equal(evidence().decision,undefined)
  receipt.attempt_id='different'
  assert.equal(evidence(),undefined)
  receipt.attempt_id='r'
  receipt.session_id='other'
  assert.equal(evidence(),undefined)
  assert.equal(returnedEvidence(reply,[reply]),undefined)
})

test('a focused test can show pass state without inventing an output or certifying the whole suite', () => {
  const {receipt,original}=record()
  delete receipt.suite_passed
  receipt.focus_test={name:'只换任务',passed:true}
  receipt.observations=[{name:'other',passed:false,actual_preview:'private'}]
  const evidence=returnedEvidence(original,[original])
  assert.equal(evidence.status,'通过')
  assert.equal(evidence.observation.actual_preview,undefined)
  assert.equal(evidence.decision,undefined)
})

test('a disclosed example is distinct from an explicit personal forecast', () => {
  const {receipt,original,reply}=record()
  delete receipt.focused_case
  receipt.observations=[{name:'折扣', expected_preview:'20',actual_preview:'19',passed:false}]
  const evidence=returnedEvidence(reply,[original,reply])
  assert.equal(evidence.focused,undefined)
  assert.deepEqual(evidence.comparison,{call:'折扣',predicted:'20'})
  assert.equal(evidence.observation.actual_preview,'19')
  assert.equal(evidence.decision,'retract')
})
