<script setup lang="ts">
import { inject } from 'vue'
import { supportKey } from '../delivery/support'
import AnswerSteps from './AnswerSteps.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import InterviewModes from './InterviewModes.vue'
import InterviewOrb from './InterviewOrb.vue'
import { ChevronDown, Code2, Loader2, MessageSquare, PencilLine, RotateCcw, Send,
  Share2, Sparkles, UserRound, X } from 'lucide-vue-next'
import { HttpError, type InterviewMode, type InterviewSession, type InterviewStage, type InterviewTurn,
  type PracticeMode, type StageAnswer } from '../api'
import type { PlaybackTrace } from '../voiceFloor'
import { awaitingCorrection, reviseSpokenDraft } from '../voiceRevision'
import { suggestVoiceTerms, type VoiceTermSuggestion } from '../voiceTerms'
import VoiceInterview from './VoiceInterview.vue'
import DesignBoard from './DesignBoard.vue'
import DictationCheck from './DictationCheck.vue'
import InterviewReturn from './InterviewReturn.vue'
import { returnedEvidence } from '../interviewEvidence'
import { remainingUncertain } from '../interviewSubmission'

const props = defineProps<{
  missionId: string; session: InterviewSession; stage: InterviewStage; turns: InterviewTurn[]
  mode: InterviewMode; busy: boolean; paused: boolean; online: boolean; editing?: InterviewTurn
  submit: (payload: StageAnswer,local?:import('../delivery/meter').DeliveryReport) => Promise<void>
  enter: (turnId: string, decision: 'enter'|'decline', mode?: PracticeMode) => Promise<void>
}>()
const emit = defineEmits<{ mode: [mode: InterviewMode]; clearEdit: []; refresh: []; draft: [active:boolean]; adopt:[turnId?:string] }>()
const support=inject(supportKey,undefined)
const previous = computed(() => props.turns.at(-1))
const evidence = computed(() => returnedEvidence(previous.value, props.turns))
const question = computed(() => previous.value?.followup_question || props.stage.opening)
const coaching = computed(() => props.session.agenda?.plan.profile.style === 'coaching')
const invite = computed(() => previous.value?.next_action === 'challenge' && !previous.value.challenge_declined &&
  !previous.value.challenge_left && !previous.value.challenge_receipt)
const scope = computed(() => JSON.stringify([props.missionId, props.session.session_id, props.stage.id]))
const draftKey = computed(() => 'pp_interview_draft:' + JSON.stringify([scope.value,previous.value?.turn_id ?? 'opening',
  previous.value?.challenge_receipt?.attempt_id ?? (previous.value?.challenge_left ? 'left' : previous.value?.challenge_declined ? 'declined' : 'prompt')]))
const previousDraftKey = computed(() => 'pp_interview_draft:' + JSON.stringify([scope.value,previous.value?.turn_id ?? 'opening']))
const draft = ref('')
const composer = ref<HTMLTextAreaElement>()
const panel = ref<HTMLElement>()
const videoHost = ref<HTMLElement>()
const voice = ref<InstanceType<typeof VoiceInterview>>()
const issue = ref('')
const previousDraft = ref<{question:string; answer:string; board?:string}>()
const saved = ref(false)
const localBusy = ref(false)
const offline = ref(!navigator.onLine)
const playbacks = ref<PlaybackTrace[]>([])
const words = ref<string[]>([])
const undo = ref<{ before: string; after: string }>()
const board = ref('')
const boardOpen = ref(false)
const pendingEdit = ref('')
const oralOnly = ref(false)
const alreadyOral = computed(() => props.turns.some(t=>t.oral_only || t.challenge_declined || t.challenge_left))
const contextHints = ref<{ key:string; heard:string; items:VoiceTermSuggestion[] }>()
const suggestions = computed(() => {
  const local = contextHints.value
  const terms = local?.key===draftKey.value && local.heard===draft.value ? local.items : []
  const prompt = words.value.length && draft.value.length<=1200 ? suggestVoiceTerms(draft.value,question.value) : []
  return [...terms, ...prompt.filter(item=>!terms.some(t=>t.start<item.start+item.heard.length && item.start<t.start+t.heard.length))].slice(0,3)
})
const canChooseOral = computed(()=>props.stage.lab_id && !alreadyOral.value && !previous.value?.challenge_receipt && !invite.value)
const sending = ref(false)
const wait = ref(0)
const unavailable = computed(() => props.busy || props.paused || localBusy.value || sending.value)
const canSend = computed(() => !unavailable.value && !offline.value && draft.value.trim().length > 0 && draft.value.length<=8000)
watch(() => props.mode, () => {
  if (panel.value) panel.value.scrollTop = 0
})
let timer: ReturnType<typeof setInterval> | undefined
let original = ''
let reviewBefore = ''
function updateNetwork() {
  offline.value = !navigator.onLine
  if (!offline.value) emit('refresh')
}
onMounted(() => {
  window.addEventListener('online',updateNetwork)
  window.addEventListener('offline',updateNetwork)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  window.removeEventListener('online',updateNetwork)
  window.removeEventListener('offline',updateNetwork)
})
function restoreDraft() {
  issue.value = ''
  contextHints.value=undefined
  oralOnly.value = false
  words.value = []
  undo.value = undefined
  playbacks.value = []
  pendingEdit.value = ''
  original = ''
  try {
    const legacy = sessionStorage.getItem(previousDraftKey.value)
    const current = sessionStorage.getItem(draftKey.value)
    const stored = JSON.parse(current ?? legacy ?? '{}')
    draft.value = typeof stored.answer === 'string' ? stored.answer : ''
    board.value = typeof stored.board === 'string' ? stored.board : ''
    pendingEdit.value = typeof stored.correction === 'string' ? stored.correction : ''
    oralOnly.value = stored.oralOnly === true
    words.value = remainingUncertain(stored.uncertain, draft.value)
    saved.value = Boolean(draft.value || board.value)
    if (!current && legacy) {
      sessionStorage.setItem(draftKey.value, legacy)
      sessionStorage.removeItem(previousDraftKey.value)
    }
  } catch { draft.value = ''; board.value = ''; saved.value = false }
  boardOpen.value = !!board.value
  nextTick(() => { if (panel.value) panel.value.scrollTop = 0 })
}
watch(draftKey, restoreDraft, { immediate: true })
watch([draft,board], () => emit('draft',!!(draft.value.trim() || board.value)), {immediate:true})
watch([draft,board,pendingEdit,oralOnly,words], () => {
  try {
    if (draft.value || board.value || pendingEdit.value || oralOnly.value) {
      sessionStorage.setItem(draftKey.value,JSON.stringify({
        answer:draft.value, board:board.value, correction:pendingEdit.value, oralOnly:oralOnly.value,
        uncertain:remainingUncertain(words.value,draft.value),
      }))
      saved.value = true
    } else {
      sessionStorage.removeItem(draftKey.value)
      saved.value = false
    }
  } catch { saved.value = false }
})
watch(() => props.editing, turn => {
  if (turn?.turn_id) { pendingEdit.value = turn.turn_id; nextTick(() => composer.value?.focus()) }
}, { immediate:true })
function clearCorrection() { pendingEdit.value = ''; emit('clearEdit') }
function appendSpeech(text:string, uncertain:string[] = []) {
  const changed = reviseSpokenDraft(draft.value, text)
  undo.value = changed.revised ? {before:draft.value, after:changed.text} : undefined
  draft.value = changed.text
  words.value = [...new Set([...words.value,...uncertain])].filter(w=>draft.value.includes(w)).slice(-6)
  contextHints.value=undefined
  const plan=props.session.agenda?.plan
  const profile=plan?.profile
  if (!plan || !profile || changed.revised || text.length<4 || text.length>1200) return
  const offset=changed.text.lastIndexOf(text)
  if (offset<0) return
  const materials=[profile.contribution,profile.goal,profile.jd,profile.role]
  if (plan.material.origin!=='example') materials.push(plan.material.claim)
  const key=draftKey.value
  void import('../spokenVocabulary').then(({vocabularyHints})=>{
    if (draftKey.value!==key || draft.value!==changed.text) return
    const items=vocabularyHints(text,materials).map(item=>({...item,start:offset+item.start}))
    contextHints.value={key,heard:changed.text,items}
  }).catch(()=>{
    if (key===draftKey.value && draft.value===changed.text) issue.value='项目词汇提示暂不可用，请手动核对听写。'
  })
}
function acceptTerm(item:VoiceTermSuggestion) {
  const before=draft.value
  if (unavailable.value || before.slice(item.start,item.start+item.heard.length)!==item.heard) return
  draft.value=before.slice(0,item.start)+item.term+before.slice(item.start+item.heard.length)
  undo.value={before,after:draft.value}
}
function reviewStart(segments: string[]) {
  original = segments.join('\n')
  reviewBefore = draft.value
}
function replaceHeard(heard: string, text: string) {
  if (heard !== original || !reviewBefore.endsWith(heard) || draft.value !== reviewBefore) {
    issue.value='草稿已经修改，请手动核对复听文稿。'
    return
  }
  const revised = reviewBefore.slice(0, -heard.length) + text
  undo.value = {before:draft.value,after:revised}
  draft.value = revised
}
function recordPlayback(owner:string, prompt:string, data:PlaybackTrace) {
  if (scope.value===owner && prompt===question.value) playbacks.value = [...playbacks.value.slice(-5), data]
}
async function send() {
  if (awaitingCorrection(draft.value)) { issue.value = '请先补充更正后的内容，再提交。';return }
  if (!voice.value && sessionStorage.getItem('pp_interview_draft:voice-pending:' + JSON.stringify([scope.value,question.value]))) {
    emit('mode','voice')
    issue.value='请先确认上一段听写，或丢弃后再提交。'
    return
  }
  if (!canSend.value || (voice.value && !voice.value.prepareSubmit())) return
  const key = draftKey.value
  const submittedQuestion = question.value
  const body: StageAnswer = {
    session_id:props.session.session_id, expected_revision:props.session.revision, answer:draft.value.trim(),
    ...(support?.concise.value?{concise_questions:true}:{}),
    interaction_mode:voice.value?.connected||voice.value?.videoAnalysis?'video':voice.value?.active || playbacks.value.length?'voice':'text',
    correction_of:pendingEdit.value || undefined, board:board.value || undefined,
    oral_only:oralOnly.value || alreadyOral.value,
    voice_playbacks:playbacks.value, speech_uncertain_words:words.value.filter(w=>draft.value.includes(w)),
  }
  sending.value = true
  issue.value = ''
  const start = performance.now()
  wait.value = 0
  timer = setInterval(() => { wait.value = Math.floor((performance.now()-start)/1000) },1000)
  try {
    await props.submit(body,voice.value?.deliverySnapshot(body.answer))
    try { sessionStorage.removeItem(key) } catch { saved.value = false }
    previousDraft.value = undefined
    if (key===draftKey.value) { draft.value=''; board.value=''; pendingEdit.value='' }
    emit('clearEdit')
  } catch (cause) {
    const different = key !== draftKey.value
    if (different) previousDraft.value = {question:submittedQuestion, answer:body.answer, board:body.board}
    const help = different ? '场次已更新，请先核对最新记录。' : '原题和回答仍在本页。'
    issue.value = (cause instanceof HttpError ? cause.message : '连接中断，请在网络恢复后重试。') + help
  } finally {
    sending.value = false
    clearInterval(timer)
  }
}
function keydown(event:KeyboardEvent) {
  if (!event.isComposing && event.key==='Enter' && (event.ctrlKey||event.metaKey)) {
    event.preventDefault()
    void send()
  }
}
async function choose(action:'enter'|'decline') {
  if (!previous.value?.turn_id || unavailable.value || offline.value) return
  issue.value=''
  localBusy.value = true
  try { await props.enter(previous.value.turn_id, action, props.stage.id as PracticeMode) }
  catch (cause) { issue.value = cause instanceof Error ? cause.message : '实战状态暂时无法读取。' }
  finally { localBusy.value = false }
}
</script>

<template>
  <section class="sheet conversation" :class="{'voice-stage':mode==='voice'}" aria-label="本轮对话">
    <header>
      <div class="host">
        <div><h2>{{stage.host}}</h2>
          <small>{{session.agenda?.plan.profile.role}} · 第{{turns.length+1}}轮</small>
        </div>
      </div>
      <InterviewModes :mode="mode" :disabled="busy" @select="emit('mode',$event)"/>
    </header>
    <div class="talk" ref="panel">
      <div v-if="mode==='video'" ref="videoHost" class="video-host"/>
      <details v-if="previous" class="previous" :key="previous.turn_id">
        <summary><UserRound/><span>上一轮 · {{previous.answer}}</span><ChevronDown/></summary>
        <p>{{previous.question}}</p><blockquote>{{previous.answer}}</blockquote>
        <p v-if="coaching">{{previous.summary}}</p>
      </details>
      <details v-if="previousDraft" class="previous">
        <summary><PencilLine/><span>查看未确认的上次作答</span><ChevronDown/></summary>
        <p>{{previousDraft.question}}</p><blockquote>{{previousDraft.answer}}</blockquote>
        <blockquote v-if="previousDraft.board">{{previousDraft.board}}</blockquote>
      </details>
      <InterviewReturn v-if="evidence" :key="evidence.receipt.attempt_id" :evidence="evidence"/>
      <section class="now" aria-live="polite" :class="{intro:!previous && !boardOpen && !voice?.connected && mode!=='video'}">
        <InterviewOrb v-if="!voice?.connected && mode!=='video' && !invite && !evidence && !previous?.suggestion" :live="voice?.listening" :paused="paused" :thinking="busy"/>
        <p class="speaker" v-if="!previous?.suggestion"><MessageSquare/>{{paused ? '已暂停' : stage.id==='questions' ? '双向交流' : previous?.next_action==='wait' ? '留给你思考' : previous ? '接着聊聊' : '面试官提问'}}</p>
        <small v-if="!previous && stage.origin_turn_id">{{stage.reason}}</small>
        <h3>{{question}}</h3>
        <AnswerSteps v-if="!invite && !previous?.suggestion && !paused && previous?.next_action!=='wait'" :stage="stage.id" :question="question"/>
        <p v-if="stage.id==='questions' && previous?.next_action==='answer'" class="reason">
          {{previous.reply_source==='posting'?'依据你提供的岗位说明':previous.reply_source==='company'?'依据你提供的公司背景':previous.reply_source==='unknown'?'岗位材料未说明':'模拟答复，实际岗位安排请向招聘方确认。'}}
        </p>
        <p class="reason" v-if="previous && !invite && !previous.suggestion && !previous.challenge_receipt && !previous.challenge_declined && !previous.challenge_left && previous.reason">
          <Sparkles/>{{previous.reason}}
        </p>
        <small v-if="previous?.challenge_declined || previous?.challenge_left">本轮只口答，未提交实战。</small>
        <details class="decision-note" v-if="previous?.decision?.coverage">
          <summary>查看讲清这道题的三处原话</summary>
          <p>触发条件 · {{previous.decision.coverage.trigger}}</p>
          <p>可能后果 · {{previous.decision.coverage.effect}}</p>
          <p>核对办法 · {{previous.decision.coverage.check}}</p>
        </details>
        <details class="decision-note" v-else-if="previous?.retained_quote && previous.decision?.comparison" open>
          <summary>对照两次回答</summary>
          <p>{{previous.decision.comparison.stage_title}}时，你说「{{previous.decision.comparison.quote}}」</p>
          <p>刚才，你说「{{previous.retained_quote}}」</p>
        </details>
        <details class="decision-note" v-else-if="previous?.retained_quote && previous.decision && !previous.challenge_receipt && !previous.suggestion">
          <summary>{{previous.decision.link==='addressed'?'已回应上次的疑点':previous.decision.link==='continues'?'继续核对上次的疑点':'查看本轮依据'}}</summary>
          <p>你刚才说「{{previous.retained_quote}}」</p>
          <p v-if="previous.decision.previous_gap && coaching">前序问题 · {{previous.decision.previous_gap}}</p>
          <p v-if="previous.decision.gate==='time'">本环节时间较短，先口头核对，不切换工作台。</p>
          <p v-else-if="previous.decision.gate==='oral'">按你的选择，本环节继续口答。</p>
        </details>
      </section>
      <aside v-if="previous?.suggestion && previous.turn_id && !editing" class="invitation switch-lab">
        <div class="lab-title">
          <h3><Code2/>下一环节可换题</h3>
          <p>{{previous.suggestion.title}}</p>
        </div>
        <div class="lab-choices">
          <button class="btn-primary" :disabled="unavailable || offline || !!draft.trim() || !!board"
            @click="emit('adopt',previous.turn_id)">换题并进入下一环节</button>
          <button class="btn-secondary" :disabled="unavailable || offline || !!draft.trim() || !!board"
            @click="emit('adopt')">沿用原题</button>
        </div>
        <small>原题为「{{previous.suggestion.original}}」。进入下一环节后，由你决定是否打开工作台。</small>
        <details>
          <summary>查看换题依据</summary>
          <p>你刚才说「{{previous.retained_quote}}」</p>
          <p v-if="previous.reason">{{previous.reason}}</p>
        </details>
      </aside>
      <aside v-if="invite" class="invitation">
        <h3><Code2/>{{stage.title}}邀请</h3><p>{{previous?.challenge_goal}}</p>
        <small>{{stage.id==='vibe'?'可主动请求AI协作并自行审核修改。':'独立作答，可自行决定是否查看提示。'}}不会自动执行代码。</small>
        <div><button class="btn-primary" @click="choose('enter')" :disabled="unavailable || offline">接受实战邀请</button>
          <button class="btn-secondary" @click="choose('decline')" :disabled="unavailable || offline">这次只口答</button></div>
      </aside>
      <div v-if="mode!=='text'">
        <VoiceInterview :key="mode" ref="voice" :mission-id="missionId" :session-id="session.session_id" :video-host="videoHost"
          :question="question" :scope="scope" :disabled="paused || localBusy" :busy="busy" :can-submit="canSend"
          :hold-turn="previous?.next_action==='wait'"
          :video-enabled="mode==='video'" :pin-video="true" :host-name="stage.host" @append="appendSpeech" @review-start="reviewStart" @replace-heard="replaceHeard"
          :round-key="draftKey"
          @playback="recordPlayback" @submit="send"/>
      </div>
      <p v-if="!online" class="reason local-note">本地提纲练习 · 仅记录回答，不进行模型评审</p>
      <DesignBoard v-if="boardOpen" v-model="board" :disabled="unavailable"/>
    </div>
    <div class="composer">
      <p v-if="pendingEdit" class="correction"><PencilLine/>更正或申诉 · {{editing?.answer || '已选定上一条记录'}}
        <button aria-label="取消更正" @click="clearCorrection"><X/></button>
      </p>
      <div class="composer-label"><label for="stage-answer">{{stage.id==='questions'?'你的提问':'你的回答'}}</label>
        <button @click="boardOpen=!boardOpen" :aria-expanded="boardOpen"><Share2/>{{boardOpen?'收起白板':board?'查看白板':'设计白板'}}</button>
        <span v-if="saved">草稿已暂存</span>
      </div>
      <textarea ref="composer" id="stage-answer" v-model="draft" placeholder="说说你的思路，可随时修改…" rows="4"
        :disabled="busy || sending" @keydown="keydown" maxlength="8000"/>
      <DictationCheck :editor="composer" :words="words" :text="draft" :disabled="busy || sending"/>
      <button class="mt-2 text-brand underline text-xs" v-if="undo && undo.after === draft" :disabled="busy"
        @click="draft=undo.before;undo=undefined">已更新草稿 · 撤销这次更正</button>
      <div v-if="suggestions.length" class="flex flex-wrap gap-3">
        <button v-for="s in suggestions" :key="s.start" class="text-xs text-brand underline" :disabled="unavailable"
          @click="acceptTerm(s)">把「{{s.heard}}」改成「{{s.term}}」</button>
      </div>
      <label v-if="canChooseOral" class="mt-2 flex items-center gap-2 text-sm">
        <input type="checkbox" :disabled="unavailable" v-model="oralOnly"/>本环节只口答，不邀请实战
      </label>
      <div class="submit">
        <p v-if="offline" class="warning" role="alert">连接已断开，草稿会留在本页。恢复后可继续提交。</p>
        <p v-else-if="issue" role="alert" class="warning">{{issue}}</p>
        <p v-else-if="sending" role="status">正在核对本轮回答 · {{wait}}秒</p>
        <p v-else-if="draft.length>7000">{{draft.length}} / 8000</p>
        <p v-else class="hint">按 Ctrl + Enter 提交{{board ? '，同时提交白板' : ''}}</p>
        <button class="btn-primary" :disabled="!canSend" @click="send">
          <Loader2 v-if="sending" class="animate-spin"/><RotateCcw v-else-if="issue"/><Send v-else/>
          {{sending?'正在处理':issue && !previousDraft?'重试提交':stage.id==='questions'?'提交提问':'提交回答'}}
        </button>
      </div>
    </div>
  </section>
</template>
<style src="./stageConversation.css" scoped></style>
