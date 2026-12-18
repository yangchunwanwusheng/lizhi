<script setup lang="ts">
import DeliveryReview from './DeliveryReview.vue'
import { computed } from 'vue'
import { CheckCircle2, ChevronDown, CircleDashed, MessageSquareText, PencilLine } from 'lucide-vue-next'
import type { InterviewAgenda, InterviewTurn } from '../api'
import { returnedEvidence } from '../interviewEvidence'

const props = defineProps<{ agenda: InterviewAgenda; turns: InterviewTurn[]; closed: boolean; allowCorrection?: boolean }>()
defineEmits<{ revise: [turn: InterviewTurn] }>()
const canReview = computed(() => props.closed || props.agenda.plan.profile.style === 'coaching')
const sections = computed(() => props.agenda.plan.stages.map((stage, i) => ({
  stage, i, record: props.agenda.history[i], turns: props.turns.filter(t => t.stage_id === stage.id),
})))
function label(seconds: number) {
  if (seconds<1) return '不足1秒'
  return Math.floor(seconds/60) + '分' + Math.floor(seconds%60) + '秒'
}
function original(id: string) { return props.turns.find(t => t.turn_id === id)?.answer }
const answeredBy = computed(() => {
  const links = new Map<string,string>()
  for (const turn of props.turns) {
    const decision=turn.decision
    if (decision?.link==='addressed' && decision.reference && turn.turn_id) links.set(decision.reference,turn.turn_id)
  }
  return links
})
const reviewed = computed(() => {
  const index = new Map<string, NonNullable<ReturnType<typeof returnedEvidence>>>()
  for (const turn of props.turns) {
    if (!turn.turn_id || !turn.previous_assessment_review) continue
    const evidence = returnedEvidence(turn, props.turns)
    if (evidence?.decision) index.set(turn.turn_id, evidence)
  }
  return index
})
function locate(id: string, receipt = false) {
  const article = document.getElementById('turn-' + id)
  if (!article) return
  const stage = article.closest('details')
  if (stage) stage.open = true
  const details = article.querySelector('details.evidence')
  if (receipt && details instanceof HTMLDetailsElement) details.open = true
  article.focus({preventScroll:true})
  article.scrollIntoView({block:'start'})
}
</script>

<template>
  <section class="sheet history">
    <header><h2>阶段记录</h2>
      <p v-if="!canReview">正式面试期间可查看原话和实战记录。结束后再显示反馈，避免影响独立作答。</p>
      <p v-else>展开环节查看原话、追问理由和实际回执。未验证的内容不计为独立能力成绩。</p>
      <p v-if="agenda.plan.material.scan_id">本场材料 · {{agenda.plan.material.repository}} <code>{{agenda.plan.material.commit.slice(0,12)}}</code></p>
    </header>
    <DeliveryReview :items="turns" :session-id="agenda.plan.session_id" :open="closed" :can-rehearse="closed"/>
    <details v-for="{stage,i,record,turns:rows} in sections" :key="stage.id"
      :open="closed ? !!rows.length : i===agenda.index">
      <summary>
        <CheckCircle2 v-if="record?.status==='completed'"/><CircleDashed v-else/>
        <strong>{{stage.title}}</strong><small>{{stage.host}}</small>
        <span>{{record ? (record.status==='skipped'?'已跳过':label(record.seconds)) : !closed && i===agenda.index?'进行中':'未进行'}} · {{rows.length}}轮</span>
        <ChevronDown/>
      </summary>
      <div class="body">
        <div class="focus">{{stage.reason}}</div>
        <button v-if="stage.origin_turn_id" class="jump" @click="locate(stage.origin_turn_id)">查看本次换题依据</button>
        <article v-for="(turn,index) in rows" :key="turn.turn_id" :id="'turn-'+turn.turn_id" tabindex="-1">
          <div class="line"><MessageSquareText/><b>第{{index+1}}轮</b>
            <small v-if="turn.interaction_mode">{{turn.interaction_mode==='video'?'视频':turn.interaction_mode==='voice'?'语音':'文字'}}</small>
            <button v-if="allowCorrection && turn.turn_id" @click="$emit('revise',turn)"><PencilLine/>更正或申诉</button>
          </div>
          <p>{{turn.question}}</p>
          <p v-if="turn.correction_of && original(turn.correction_of)" class="note">更正的原话 · {{original(turn.correction_of)}}
            <button class="jump" @click="locate(turn.correction_of)">回到更正前的回答</button>
          </p>
          <p v-if="turn.evidence_decision?.origin==='candidate'" class="note">已按本人更正重新提问，本轮未评分。</p>
          <blockquote>{{turn.answer}}</blockquote>
          <p v-if="turn.allow_prediction_invitation" class="note">本轮单独允许面试官建议实战。</p>
          <pre v-if="turn.board">{{turn.board}}</pre>
          <p v-if="!turn.challenge_receipt && turn.challenge_left" class="note">已离开实战，未提交。</p>
          <p v-else-if="!turn.challenge_receipt && (turn.challenge_declined || turn.oral_only)" class="note">这轮选择口头讨论，没有打开工作台。</p>
          <p v-if="turn.challenge_receipt" class="proof">
            {{turn.challenge_receipt.mode==='vibe'?'Vibe Coding':'代码实战'}} · {{turn.challenge_receipt.hinted?'有辅助':'未记录提示'}}
            <span v-if="turn.challenge_receipt.practice_seconds!=null"> · 实战用时{{label(turn.challenge_receipt.practice_seconds)}}</span><br/>
            {{turn.challenge_receipt.question}}
          </p>
          <details v-if="turn.challenge_receipt" class="evidence">
            <summary>运行回执与提交摘录</summary>
            <p>回执 {{turn.challenge_receipt.attempt_id}}</p>
            <p v-for="(check,n) in turn.challenge_receipt.observations" :key="n">
              {{check.name}} · {{check.passed?'通过':'未通过'}}
              <template v-if="check.expected_preview!=null"> · 预期 <code>{{check.expected_preview}}</code></template>
              <template v-if="check.actual_preview!=null"> · 实际返回 <code>{{check.actual_preview}}</code></template>
            </p>
            <pre v-if="turn.challenge_receipt.source_excerpt">{{turn.challenge_receipt.source_excerpt}}</pre>
          </details>
          <div v-if="turn.previous_assessment_review && turn.turn_id && reviewed.has(turn.turn_id)" class="proof">
            <strong>{{reviewed.get(turn.turn_id)?.title}}</strong>
            <p>{{reviewed.get(turn.turn_id)?.reason}}</p>
            <button class="jump" @click="locate(turn.previous_assessment_review.turn_id,true)">回到原话与运行回执</button>
          </div>
          <p v-else-if="turn.previous_assessment_review" class="note">本轮复核信息不完整，请核对原题与实战记录。</p>
          <p v-if="turn.retracted" class="proof">面试官已撤回这轮判断。</p>
          <button v-if="!turn.retracted && turn.decision?.comparison" class="jump" @click="locate(turn.decision.comparison.turn_id)">
            对照{{turn.decision.comparison.stage_title}}时的原话 · {{turn.decision.comparison.quote}}
          </button>
          <template v-if="canReview && !turn.retracted">
            <p v-if="turn.decision?.coverage" class="note">
              {{turn.decision.coverage.trigger}} → {{turn.decision.coverage.effect}} · 核对办法为「{{turn.decision.coverage.check}}」
            </p>
            <p v-if="turn.summary" class="note">{{turn.summary}}</p>
            <button v-if="turn.turn_id && answeredBy.has(turn.turn_id)" class="jump" @click="locate(answeredBy.get(turn.turn_id)!)">
              后续已回应 · 查看补充
            </button>
            <p v-else-if="turn.gaps?.length" class="gap">待核实 · {{turn.gaps.join('；')}}</p>
            <button v-if="turn.decision?.reference" class="jump" @click="locate(turn.decision.reference)">
              {{turn.decision.link==='addressed'?'已回应':'继续核对'}} · {{turn.decision.previous_gap}}
            </button>
          </template>
          <p v-if="turn.reason || turn.evidence_decision?.reason" class="note">追问依据 · {{turn.reason || turn.evidence_decision?.reason}}</p>
          <p v-if="turn.suggestion" class="note">建议练习 · {{turn.suggestion.title}} · {{agenda.plan.stages.some(item=>item.origin_turn_id===turn.turn_id)?'已采用':'未采用'}}</p>
        </article>
      </div>
    </details>
  </section>
</template>
<style scoped>
.history{max-width:1040px;margin:0 auto;overflow:hidden;font-size:14px}
header{padding:24px 28px}
h2{font-size:19px;font-weight:630}
header p,.note,.focus,small{color:var(--color-subtle);font-size:13px}
summary,.line,button{display:flex;align-items:center;gap:10px}
summary{padding:18px 28px;list-style:none;border-top:1px solid var(--color-line)}
summary::-webkit-details-marker{display:none}summary span{margin-left:auto;font-size:13px;white-space:nowrap}
summary:hover,details[open]>summary{background:#f4f9f7}
details[open]>summary>svg:last-child{transform:rotate(180deg)}
svg{color:var(--color-brand);width:17px;height:17px}
.body{padding:12px 30px 16px;overflow-wrap:anywhere}
article{padding:18px 0}
article+article{border-top:1px solid var(--color-line)}
article:focus{outline:2px solid var(--color-brand);outline-offset:4px;border-radius:7px}
article{scroll-margin-top:10px}
.jump{margin:6px 0 0;text-decoration:underline;text-underline-offset:3px}
div.proof{margin-top:10px}
button{margin-left:auto;color:var(--color-brand);font-size:13px}
p,blockquote,pre{line-height:1.8;margin-top:9px;white-space:pre-wrap;overflow-wrap:anywhere}
blockquote,pre,.proof{border-radius:9px;padding:12px 15px;background:var(--color-well)}
.proof{color:var(--color-brand);background:#eff7f3}
.gap{font-size:13px;color:var(--color-amberink)}
.evidence summary{padding:9px 0;color:var(--color-brand);font-size:13px;border:none}
.evidence{font-size:12px}
@media(max-width:620px){header,summary,.body{padding:14px}summary small{display:none}summary{gap:6px}summary span{font-size:12px}summary strong{font-size:14px}}
</style>
