<script setup lang="ts">
import { provide } from 'vue'
import InterviewSupport from './InterviewSupport.vue'
import { supportKey } from '../delivery/support'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, Check, CheckCircle2, ChevronRight, Clock3, FileText, ListChecks, LogOut,
  Pause, Play, TimerReset, X } from 'lucide-vue-next'
import type { ConfirmedPlan, InterviewMode, InterviewSession, InterviewTurn, PracticeMode, QuickScanResult,
  SessionOperation, StageAnswer, StudioState, WorkflowTraceStep } from '../api'
import InterviewPlanner from './InterviewPlanner.vue'
import InterviewLobby from './InterviewLobby.vue'
import InterviewRecords from './InterviewRecords.vue'
import StageConversation from './StageConversation.vue'
import { planDraftKey } from '../interviewSchedule'

const props = defineProps<{
  mission: StudioState['mission']
  scan: QuickScanResult | null
  session: InterviewSession | null
  sessionSampleAt: number
  sourceOnly: boolean
  turns: InterviewTurn[]
  evaluating: boolean
  releasingMedia: boolean
  online: boolean
  update: (operation: SessionOperation, duration?: number, plan?: ConfirmedPlan, adaptFrom?: string) => Promise<void>
  submit: (body: StageAnswer,local?:import('../delivery/meter').DeliveryReport) => Promise<void>
  enter: (turnId: string, decision: 'enter' | 'decline', mode?: PracticeMode) => Promise<void>
  refresh: () => Promise<void>
}>()
const emit = defineEmits<{ drill: [enabled: boolean]; navigate: [to: string]; trace: [items: WorkflowTraceStep[]] }>()
const confirmed = ref<ConfirmedPlan>()
const stageNames = ref<string[]>([])
const mode = ref<InterviewMode>('text')
const modeKey = computed(() => props.session && 'pp_interview_mode:' + JSON.stringify([props.mission.id,props.session.session_id]))
function changeMode(value: InterviewMode) {
  mode.value = value
  if (!modeKey.value || !timed.value) return
  try { sessionStorage.setItem(modeKey.value,value) }
  catch { /* Device permissions are never stored. */ }
}
const inLobby = ref(false)
const planningAgain = ref(false)
const busy = ref(false)
const error = ref('')
const adjusting = ref(false)
const duration = ref(45)
const recordsOpen = ref(false)
const showAgenda = ref(false)
const pacing=ref<InstanceType<typeof InterviewSupport>>()
const concise=ref(false), guided=ref(false), allowSuggestions=ref(true)
provide(supportKey,{concise,guided,allowSuggestions,pause:()=>pacing.value?.pauseHere()})
const editing = ref<InterviewTurn>()
const confirmation = ref<'next'|'finish'>()
const unsent = ref(false)
const currentTime = ref(performance.now())
const closed = computed(() => props.session?.status === 'finished')
const paused = computed(() => props.session?.status === 'paused')
const timed = computed(() => props.session && !closed.value)
const drill = computed(() => timed.value ? !props.session?.agenda : props.sourceOnly)
const agenda = computed(() => props.session?.agenda)
const stage = computed(() => agenda.value?.plan.stages[agenda.value.index])
const turns = computed(() => props.turns.filter(t => t.session_id === props.session?.session_id))
const stageTurns = computed(() => turns.value.filter(t => t.stage_id === stage.value?.id))
const last = computed(() => agenda.value && agenda.value.index + 1 >= agenda.value.plan.stages.length)
const locked = computed(() => busy.value || props.evaluating || props.releasingMedia)
const isPlanning = computed(() => !drill.value && (!timed.value && (!agenda.value || planningAgain.value)))
const elapsedSinceSync = computed(() => props.session?.status === 'running' ?
  Math.max(0, Math.floor((currentTime.value - props.sessionSampleAt)/1000)) : 0)
const elapsed = computed(() => (props.session?.elapsed_seconds ?? 0) + elapsedSinceSync.value)
const remaining = computed(() => (props.session?.duration_minutes ?? 0) * 60 - elapsed.value)
const stageSpent = computed(() => (agenda.value?.spent_seconds || 0) + elapsedSinceSync.value)
const advice = computed(() => {
  if (paused.value) return props.session?.challenge ? '实战进行中，面试已暂停。' : '已暂停计时和收音，恢复后可接着作答。'
  if (remaining.value <= 0) return '计划时间已到，仍可作答或调整时长。'
  if (stageSpent.value >= (agenda.value?.budget_seconds ?? Infinity)) return '当前环节已到预计时间，可以转场或继续补充。'
  const latest=stageTurns.value.at(-1)
  if(latest?.suggestion && latest.next_action==='advance') return ''
  return agenda.value?.advice
})
const timerText = (value: number) => {
  const seconds = Math.floor(Math.abs(value))
  const units = [Math.floor(seconds / 60) % 60, seconds % 60]
  if (seconds >= 3600) units.unshift(Math.floor(seconds/3600))
  return units.map(n => String(n).padStart(2,'0')).join(':')
}
let timer: ReturnType<typeof setInterval>
onMounted(() => { timer = setInterval(() => { currentTime.value = performance.now() }, 1000) })
onBeforeUnmount(() => clearInterval(timer))
watch(() => props.session?.duration_minutes, minutes => { if (minutes) duration.value = minutes }, {immediate:true})
watch(() => props.session?.session_id, () => {
  concise.value=false
  guided.value=false
  allowSuggestions.value=true
  if (timed.value) planningAgain.value = false
  recordsOpen.value = false
  editing.value = undefined
  confirmation.value = undefined
})
watch(modeKey, key => {
  if (!key || !timed.value) return
  try {
    const saved = sessionStorage.getItem(key)
    if (saved === 'voice' || saved === 'video' || saved === 'text') mode.value = saved
  } catch { /* Keep the current choice when storage is unavailable. */ }
}, {immediate:true})
function toLobby(plan: ConfirmedPlan, titles: string[]) {
  confirmed.value = plan
  stageNames.value = titles
  inLobby.value = true
  error.value = ''
}
async function run(operation: SessionOperation, preference?: InterviewMode, adaptFrom?:string) {
  if (locked.value) return
  if (operation==='resize' && (!Number.isInteger(duration.value) || duration.value < 1 || duration.value > 300)) {
    error.value='请输入1至300之间的整数分钟。'
    return
  }
  busy.value = true
  error.value = ''
  confirmation.value = undefined
  try {
    const start = operation === 'start' ? confirmed.value : undefined
    if (preference) mode.value = preference
    await props.update(operation, start?.minutes ?? (operation === 'resize' ? duration.value : undefined), start,adaptFrom)
    if (operation === 'start') {
      changeMode(preference ?? mode.value)
      inLobby.value = false
      confirmed.value = undefined
      emit('drill',false)
      try { sessionStorage.removeItem(planDraftKey(props.mission.id, props.scan?.scan_id)) }
      catch { /* 禁用页面存储时，仍应正常开始已确认的面试。 */ }
    }
    if (operation === 'next' || operation === 'finish') {
      unsent.value = false
      recordsOpen.value = false
      editing.value = undefined
    }
    adjusting.value = false
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '未能更新面试状态，请重试。'
  } finally { busy.value = false }
}
function revise(turn: InterviewTurn) {
  editing.value = turn
  recordsOpen.value = false
}
function newSession() {
  planningAgain.value = true
  emit('drill',false)
  confirmed.value = undefined
  inLobby.value = false
  error.value = ''
}
function askToLeave() {
  if (last.value || !stageTurns.value.length || unsent.value) confirmation.value = last.value ? 'finish' : 'next'
  else void run('next')
}
function trackDraft(present:boolean) { unsent.value = present }
</script>

<template>
  <template v-if="drill">
    <div v-if="!timed" class="back-to-plan"><button @click="newSession"><ArrowLeft :size="15"/>定制分阶段面试</button></div>
    <slot :embedded="false" :mode="mode" :change-mode="changeMode" :notify="trackDraft"/>
  </template>
  <template v-else-if="isPlanning">
    <InterviewPlanner v-show="!inLobby" :mission="mission" :scan="scan" @confirm="toLobby"
      @drill="emit('drill',true)" @trace="emit('trace',$event)"/>
    <InterviewLobby v-if="confirmed && inLobby" :plan="confirmed" :stage-names="stageNames" :busy="busy" :error="error" :online="online"
      :mode="mode" @mode="mode=$event" @edit="inLobby=false" @start="run('start',$event)"/>
  </template>
  <div v-else-if="session && agenda && stage && closed" class="record-scroll">
    <div class="finished">
      <div class="finish-head">
        <div><h1><CheckCircle2/>面试已结束</h1>
          <p>{{agenda.plan.profile.role}} · 有效面试{{timerText(elapsed)}} · {{turns.length}}次作答</p>
        </div>
        <div class="actions">
          <button class="btn-secondary" @click="newSession">重新规划</button>
          <button class="btn-primary" @click="emit('navigate','report')">查看面试报告<ArrowRight/></button>
        </div>
      </div>
      <InterviewRecords :agenda="agenda" :turns="turns" :closed="true"/>
    </div>
  </div>
  <template v-else-if="session && agenda && stage">
    <div class="meeting-head">
      <div class="title">
        <span class="counter">{{agenda.index+1}} / {{agenda.plan.stages.length}}</span>
        <h1>{{stage.title}}</h1>
        <span v-if="stage.round" class="round">{{stage.round}}</span>
        <button v-if="stage.id!=='project' && !recordsOpen" class="records show-agenda" :aria-expanded="showAgenda" @click="showAgenda=!showAgenda">
          <ListChecks/>{{showAgenda?'收起安排':'面试安排'}}
        </button>
        <InterviewSupport ref="pacing" :session-id="session.session_id" :stage-id="stage.id" :paused="paused"
          :disabled="!!session.challenge" :locked="locked" :error="error" @pause="run('pause')" @resume="run('resume')"/>
        <button class="records" @click="recordsOpen = !recordsOpen" :aria-expanded="recordsOpen" :disabled="locked">
          <FileText/>{{ recordsOpen ? '回到面试' : '阶段记录' }}
        </button>
      </div>
      <div class="actions">
        <button class="clock" :class="{late:remaining<=0}" @click="adjusting=!adjusting" aria-label="调整时长"
          :aria-expanded="adjusting" :disabled="locked" title="调整面试时长">
          <Clock3/>{{remaining<0 ? '超时':'剩余'}}<b>{{timerText(remaining)}}</b><TimerReset/>
        </button>
        <button v-if="session.challenge" class="btn-secondary" @click="emit('navigate','labs')">返回实战</button>
        <button v-else class="btn-secondary" :disabled="locked" @click="run(paused?'resume':'pause')">
          <component :is="paused?Play:Pause"/>{{paused?'恢复':'暂停'}}
        </button>
        <button v-if="!last" class="finish" :disabled="locked" @click="confirmation='finish'"><LogOut/>结束面试</button>
        <button class="btn-primary" :disabled="locked || (paused && !last)" @click="askToLeave"
          :title="last ? '结束面试' : '下一环节 · '+agenda.plan.stages[agenda.index+1]?.title">
          {{last?'结束面试':'下一环节'}}<ChevronRight/>
        </button>
      </div>
      <div v-if="adjusting" class="adjust">
        <label>本场总时长 <input type="number" min="1" max="300" v-model.number="duration"/> 分钟</label>
        <button class="btn-secondary" @click="run('resize')" :disabled="locked">确定调整</button>
        <button @click="adjusting=false;duration=session.duration_minutes">取消</button>
      </div>
    </div>
    <div class="progress" aria-label="面试进度">
      <span v-for="(item,i) in agenda.plan.stages" :key="item.id" :title="item.title" :style="{flexGrow:item.minutes}"
        :class="{past:i<agenda.index, current:i===agenda.index}">
        <i v-if="i===agenda.index" :style="{width: Math.min(100,100*stageSpent/Math.max(1,agenda.budget_seconds))+'%'}"/>
      </span>
    </div>
    <div v-if="error || advice" class="alert-strip" :class="{issue:error}" role="status">{{error || advice}}
      <button v-if="error" aria-label="关闭错误" @click="error=''"><X/></button>
    </div>
    <div v-if="confirmation" class="confirm-strip" role="alert">
      <p v-if="confirmation==='next'">{{unsent?'草稿尚未提交，转场后不会计入记录。':'本环节还没有作答，将标记为跳过。'}}接下来是「{{agenda.plan.stages[agenda.index+1]?.title}}」。</p>
      <p v-else>结束后可回看记录，未提交的草稿不会计入本场。</p>
      <button class="btn-secondary" @click="confirmation=undefined">继续面试</button>
      <button class="btn-primary" @click="run(confirmation)">{{confirmation==='next'?(stageTurns.length?'确认转场':'确认跳过'):'确认结束'}}</button>
    </div>
    <div v-if="recordsOpen" class="record-scroll">
      <InterviewRecords :agenda="agenda" :turns="turns" :closed="false" :allow-correction="stage.id!=='project' && !paused"
        @revise="revise"/>
    </div>
    <template v-else-if="stage.id==='project'">
      <slot :embedded="true" :mode="mode" :change-mode="changeMode" :notify="trackDraft"/>
    </template>
    <div v-else class="meeting-grid" :class="{focused:!showAgenda}">
      <aside v-if="showAgenda" class="agenda-side sheet">
        <h2><ListChecks/>面试安排</h2>
        <ol>
          <li v-for="(item,i) in agenda.plan.stages" :key="item.id" :class="{done:i<agenda.index}" :aria-current="i===agenda.index?'step':undefined">
            <i><Check v-if="agenda.history[i]?.status==='completed'"/><template v-else>{{i+1}}</template></i>
            <div>{{item.title}}<small v-if="agenda.history[i]?.status==='skipped'">已跳过</small></div>
            <span>{{i===agenda.index ? timerText(stageSpent) : i<agenda.index ? timerText(agenda.history[i]?.seconds ?? 0) : item.minutes+'分'}}</span>
          </li>
        </ol>
        <div class="info-box">
          <b>为什么安排这一环节</b>
          <p>{{stage.reason}}</p>
          <small>建议用时{{Math.max(1, Math.round(agenda.budget_seconds/60))}}分钟</small>
        </div>
        <button class="record-link" @click="recordsOpen=true"><FileText/>回看原话与回执<ChevronRight/></button>
      </aside>
      <StageConversation :mission-id="mission.id" :session="session" :stage="stage" :turns="stageTurns"
        @adopt="run('next',undefined,$event)"
        :mode="mode" :busy="locked" :paused="paused || releasingMedia" :submit="submit" :enter="enter" :online="online"
        :editing="editing" @clear-edit="editing=undefined" @mode="changeMode" @refresh="refresh" @draft="unsent=$event"/>
    </div>
  </template>
</template>
<style src="./interviewDesk.css" scoped></style>
