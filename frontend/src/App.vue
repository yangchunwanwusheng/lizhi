<script setup lang="ts">
import { brandMark } from './brand'
import { keepReport } from './delivery/journal'
import type { DeliveryReport } from './delivery/meter'
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
import {
  Search,
  MessagesSquare,
  Network,
  Compass,
  FlaskConical,
  Layers,
  FileText,
  Activity,
  X,
  CheckCircle2,
  Clock,
  PanelLeft, Sun, Moon,
  ChevronRight,
  GitCommit,
} from 'lucide-vue-next'
import { api, type QuickScanResult, type WorkflowTraceStep, type EvidenceSpan, type InterviewTurn, type FailedInterviewAnswer, type InterviewSession } from './api'
import { executionModeLabel, traceEngineLabel, traceNodeLabel } from './i18n'
import { hasSubmission, submissionId } from './interviewSubmission'
import CommandPalette, { type PaletteCommand } from './components/CommandPalette.vue'
import { createBackdropDismiss } from './backdropDismiss'
import QuickScanView from './components/QuickScanView.vue'
import CounterfactualView from './components/CounterfactualView.vue'
import InterviewDesk from './components/InterviewDesk.vue'
import InterviewLight from './components/InterviewLight.vue'
import InterviewBrand from './components/InterviewBrand.vue'
import './components/interviewGlass.css'
import SessionRecording from './components/SessionRecording.vue'
import type { StudioState, SessionOperation, ConfirmedPlan, PracticeMode, StageAnswer } from './api'
import EvidenceGraphView from './components/EvidenceGraphView.vue'
import BoraCockpitView from './components/BoraCockpitView.vue'
import MiniAgentLabView from './components/MiniAgentLabView.vue'
import ReferenceCompareView from './components/ReferenceCompareView.vue'
import ReportView from './components/ReportView.vue'

defineProps<{ displayName: string }>()
defineEmits<{ logout: [] }>()

type TabId = 'quickscan' | 'graph' | 'counterfactual' | 'bora' | 'labs' | 'reference' | 'report'

interface NavItem {
  id: TabId
  label: string
  keyHint: string
  group: 'evidence' | 'calibration' | 'deliverable'
  icon: any
}

const navItems: NavItem[] = [
  { id: 'quickscan', label: '简历与源码体检', keyHint: '1', group: 'evidence', icon: Search },
  { id: 'graph', label: '证据链图谱', keyHint: '2', group: 'evidence', icon: Network },
  { id: 'counterfactual', label: '模拟面试', keyHint: '3', group: 'evidence', icon: MessagesSquare },
  { id: 'bora', label: '自适应决策面板', keyHint: '4', group: 'calibration', icon: Compass },
  { id: 'labs', label: '沙盒故障实验', keyHint: '5', group: 'calibration', icon: FlaskConical },
  { id: 'reference', label: '标杆源码对照', keyHint: '6', group: 'calibration', icon: Layers },
  { id: 'report', label: '诊断与改写报告', keyHint: '7', group: 'deliverable', icon: FileText },
]

const navGroups: { id: NavItem['group']; label: string }[] = [
  { id: 'evidence', label: '取证分析' },
  { id: 'calibration', label: '能力校准' },
  { id: 'deliverable', label: '成果交付' },
]

const activeTab = ref<TabId>('quickscan')
const scanResult = ref<QuickScanResult | null>(null)
const activeProbeIdx = ref(0)
const missionInfo = ref<StudioState['mission']>()
const sourceOnly = ref(false)
const missionId = ref('')
const passedLabIds = ref<string[]>([])
const attemptedLabIds = ref<string[]>([])
const catalogItem = ref<string>()
const interviewTurns = ref<InterviewTurn[]>([])
const pendingInterview = ref(false)
const interviewSession = ref<InterviewSession | null>(null)
const releasingMedia = ref(false)
const sessionSampleAt = ref(performance.now())
const failedAnswers = ref<FailedInterviewAnswer[]>([])
const initializing = ref(true)
const loadFailed = ref(false)
function reloadWorkspace() { window.location.reload() }
let stateRead = 0
const latestTrace = ref<WorkflowTraceStep[]>([])
const traceDrawerOpen = ref(false)
let traceTrigger: HTMLElement | null = null
const traceBackdrop = createBackdropDismiss(() => {
  traceDrawerOpen.value = false
})
watch(traceDrawerOpen, async (open) => {
  if (open) {
    traceTrigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
  } else {
    traceBackdrop.reset()
    await nextTick()
    if (traceTrigger?.isConnected) traceTrigger.focus()
    traceTrigger = null
  }
})
const paletteOpen = ref(false)
const inInterview = computed(() => activeTab.value === 'counterfactual')
const workspaceRail = ref(false)
const interviewRail = ref(true)
const sidebarCollapsed = computed({
  get: () => inInterview.value ? interviewRail.value : workspaceRail.value,
  set: value => { if (inInterview.value) interviewRail.value = value; else workspaceRail.value = value },
})
function initialNight() {
  try {
    const preference = localStorage.getItem('pp_interview_theme')
    if (preference) return preference === 'night'
  } catch { /* Private windows may disallow storage. */ }
  return window.matchMedia('(prefers-color-scheme: dark)').matches
}
const interviewNight = ref(initialNight())
function toggleInterviewTheme() {
  interviewNight.value = !interviewNight.value
  try { localStorage.setItem('pp_interview_theme',interviewNight.value ? 'night' : 'day') }
  catch { /* Keep the selection for this page. */ }
}
const mobileSidebarOpen = ref(false)
const systemStatus = ref<Awaited<ReturnType<typeof api.ready>> | null>(null)

watch([activeTab, activeProbeIdx, sourceOnly, () => scanResult.value?.scan_id], () => {
  if (initializing.value || !missionId.value) return
  sessionStorage.setItem('pp_interview_position', JSON.stringify({
    mission: missionId.value, scan: scanResult.value?.scan_id, index: activeProbeIdx.value,
    open: activeTab.value === 'counterfactual', sourceOnly: sourceOnly.value,
    reportSession: activeTab.value === 'report' && interviewSession.value?.status === 'finished'
      ? interviewSession.value.session_id : undefined,
  }))
})

const currentNav = computed(() => navItems.find((n) => n.id === activeTab.value) || navItems[0])

const isFullBleedTab = computed(() =>
  activeTab.value === 'graph' || activeTab.value === 'counterfactual' || activeTab.value === 'labs' || activeTab.value === 'reference',
)

const totalTraceMs = computed(() =>
  latestTrace.value.reduce((acc, step) => acc + (step.duration_ms || 0), 0),
)

const userEvidenceList = computed<EvidenceSpan[]>(() => {
  if (!scanResult.value) return []
  const seen = new Set<string>()
  const out: EvidenceSpan[] = []
  for (const audit of scanResult.value.audits) {
    for (const ev of audit.evidence) {
      const key = `${ev.path}:${ev.symbol}:${ev.line_start}`
      if (!seen.has(key)) {
        seen.add(key)
        out.push(ev)
      }
    }
  }
  return out
})

const paletteCommands = computed<PaletteCommand[]>(() => [
  ...navItems.map((n) => ({
    id: `nav-${n.id}`,
    group: '视图切换',
    label: n.label,
    hint: n.keyHint,
    action: () => selectTab(n.id),
  })),
  {
    id: 'toggle-trace',
    group: '工作流',
    label: traceDrawerOpen.value ? '关闭 openJiuwen 执行轨迹' : '查看 openJiuwen 执行轨迹',
    hint: 'T',
    action: () => {
      traceDrawerOpen.value = !traceDrawerOpen.value
    },
  },
  {
    id: 'toggle-sidebar',
    group: '界面',
    label: sidebarCollapsed.value ? '展开左侧导航栏' : '收起左侧导航栏',
    hint: '[',
    action: () => {
      sidebarCollapsed.value = !sidebarCollapsed.value
    },
  },
])

function handleKeydown(e: KeyboardEvent) {
  if (e.isComposing || document.querySelector('dialog[open]')) return
  if (e.key === 'Escape' && mobileSidebarOpen.value) {
    mobileSidebarOpen.value = false
    return
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    paletteOpen.value = !paletteOpen.value
    return
  }
  if (paletteOpen.value) return
  const tag = (e.target as HTMLElement | null)?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.metaKey || e.ctrlKey || e.altKey) return

  const matched = navItems.find((n) => n.keyHint === e.key)
  if (matched) {
    selectTab(matched.id)
  } else if (e.key === 't' || e.key === 'T') {
    traceDrawerOpen.value = !traceDrawerOpen.value
  } else if (e.key === '[') {
    sidebarCollapsed.value = !sidebarCollapsed.value
  } else if (e.key === 'Escape' && traceDrawerOpen.value) {
    traceDrawerOpen.value = false
  }
}

async function refreshStudioState(overrideTrace?: WorkflowTraceStep[], required = false) {
  if (overrideTrace && overrideTrace.length > 0) {
    latestTrace.value = overrideTrace
  }
  if (!missionId.value) return
  const read = ++stateRead
  const requestedAt = performance.now()
  try {
    const st = await api.getStudioState(missionId.value)
    if (read !== stateRead) return
    missionInfo.value = st.mission
    scanResult.value = st.scan_result
    interviewTurns.value = st.counterfactual_turns
    interviewSession.value = st.interview_session ?? null
    sessionSampleAt.value = (requestedAt + performance.now()) / 2
    passedLabIds.value = st.passed_lab_ids || []
    attemptedLabIds.value = st.lab_attempts.map(a => a.task_id).filter((id): id is string => typeof id === 'string')
    if ((!overrideTrace || overrideTrace.length === 0) && st.latest_trace?.length) {
      latestTrace.value = st.latest_trace
    }
  } catch (error) {
    if (required) throw error
  }
}

onMounted(async () => {
  window.addEventListener('keydown', handleKeydown)
  try {
    systemStatus.value = await api.ready()
    const missions = await api.listMissions()
    if (missions.length > 0) {
      missionId.value = missions[0].id
    } else {
      const created = await api.createMission({
        title: 'Agent 应用开发 · 穿透实训',
        role_id: 'agent-app-dev',
        jd: '负责工具路由、RAG 检索过滤、幂等作业恢复与评测防污染',
        daily_minutes: 45,
        mode: 'training',
      })
      missionId.value = created.id
    }
    await refreshStudioState(undefined, true)
    const saved = sessionStorage.getItem('pp_interview_position')
    if (saved) {
      const position = JSON.parse(saved)
      if (position.mission === missionId.value && position.scan === scanResult.value?.scan_id &&
        Number.isInteger(position.index) && position.index >= -1 && position.index < Math.max(1, scanResult.value?.counterfactual_probes.length ?? 0)) {
        sourceOnly.value = position.sourceOnly === true
        activeProbeIdx.value = position.index
        if (position.open === true) activeTab.value = 'counterfactual'
        else if (interviewSession.value?.status === 'finished' &&
          position.reportSession === interviewSession.value.session_id) activeTab.value = 'report'
      }
    }
    if (interviewSession.value?.challenge) selectTab('labs', interviewSession.value.challenge.lab_id)
    else if (interviewSession.value && interviewSession.value.status !== 'finished') {
      if (activeTab.value !== 'counterfactual') {
        const last = interviewTurns.value.filter(t => t.session_id === interviewSession.value?.session_id).at(-1)
        activeProbeIdx.value = last?.probe_index ?? 0
      }
      activeTab.value = 'counterfactual'
    }
  } catch {
    loadFailed.value = true
  } finally {
    initializing.value = false
  }
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeydown)
})

async function handleScanned(res: QuickScanResult) {
  activeProbeIdx.value = 0
  failedAnswers.value = failedAnswers.value.filter(f => f.probeIndex === undefined)
  if (!res.scan_id) interviewTurns.value = []
  scanResult.value = res
  if (res.workflow_trace?.length) {
    latestTrace.value = res.workflow_trace
  }
  await refreshStudioState(res.workflow_trace)
}

async function updateInterviewSession(operation: SessionOperation, duration?: number, plan?: ConfirmedPlan, adaptFrom?: string) {
  const requestedAt = performance.now()
  const previous = interviewSession.value
  const release = operation === 'pause' || operation === 'finish'
  if (release) releasingMedia.value = true
  try {
    const session = await api.interviewSession(missionId.value, {
      operation, plan, adapt_from:adaptFrom, expected_revision: interviewSession.value?.revision ?? 0,
      ...(duration !== undefined ? { duration_minutes: duration } : {}),
    })
    stateRead++
    interviewSession.value = session
    sessionSampleAt.value = (requestedAt + performance.now()) / 2
    if (operation === 'start' || operation === 'next') activeProbeIdx.value = 0
    if (operation === 'finish' || operation === 'resume') await refreshStudioState()
  } catch (error) {
    await refreshStudioState()
    const current = interviewSession.value
    if (release && previous && current?.session_id === previous.session_id && current.revision === previous.revision + 1 &&
      (operation === 'finish' ? current.status === 'finished' : current.status === 'paused' && !current.challenge)) return
    throw error
  } finally {
    if (release) releasingMedia.value = false
  }
}

async function submitStage(payload: StageAnswer, local?: DeliveryReport) {
  if (pendingInterview.value) throw new Error('正在处理上一轮回答。')
  const id = submissionId()
  pendingInterview.value = true
  try {
    const turn = await api.answerStage(missionId.value, { ...payload, client_submission_id: id })
    keepReport(payload.session_id,turn.turn_id,local)
    await refreshStudioState(turn.workflow_trace, true)
  } catch (error) {
    await refreshStudioState()
    if (!hasSubmission(interviewTurns.value, id, payload.session_id, payload.expected_revision)) throw error
    keepReport(payload.session_id,interviewTurns.value.find(t=>t.client_submission_id===id)?.turn_id,local)
  } finally {
    pendingInterview.value = false
  }
}

async function submitInterview(payload: Parameters<typeof api.evalCounterfactual>[0], index?: number, local?: DeliveryReport) {
  if (pendingInterview.value) return false
  const id = submissionId()
  const parent = interviewTurns.value.filter(t => (t.session_id ?? undefined) === payload.session_id &&
    (t.scan_id ?? undefined) === payload.scan_id && (t.probe_index ?? undefined) === index && t.probe_id === payload.probe_id).at(-1)
  pendingInterview.value = true
  const origin = scanResult.value
  failedAnswers.value = failedAnswers.value.filter(f =>
    f.sessionId !== payload.session_id || f.scanId !== payload.scan_id || f.probeIndex !== index || f.probeId !== payload.probe_id,
  )
  try {
    const result = await api.evalCounterfactual({ ...payload, client_submission_id: id })
    keepReport(payload.session_id,result.turn_id,local)
    if (payload.mission_id || origin === scanResult.value) {
      interviewTurns.value.push({
        ...result, scan_id: payload.scan_id, probe_index: index,
        probe_id: payload.probe_id, session_id: payload.session_id, question: payload.question, answer: payload.answer,
      })
    }
    await refreshStudioState(result.workflow_trace)
    return true
  } catch (error) {
    if (payload.mission_id) await refreshStudioState()
    if (hasSubmission(interviewTurns.value, id, payload.session_id, payload.expected_revision)) {
      keepReport(payload.session_id,interviewTurns.value.find(t=>t.client_submission_id===id)?.turn_id,local)
      return true
    }
    if (index === undefined || origin === scanResult.value || (payload.scan_id && payload.scan_id === scanResult.value?.scan_id)) {
      failedAnswers.value.push({
        question: payload.question, parentTurnId: parent?.turn_id,
        sessionId: payload.session_id, scanId: payload.scan_id, probeIndex: index, probeId: payload.probe_id, answer: payload.answer,
        message: error instanceof TypeError ? '连接中断，请先核对本轮记录。' : error instanceof Error ? error.message : '提交失败，请重试。',
      })
    }
    return false
  } finally {
    pendingInterview.value = false
  }
}

function handleOpenProbe(idx: number) {
  activeProbeIdx.value = idx
  sourceOnly.value = true
  activeTab.value = 'counterfactual'
}

function handleOpenProbeById(probeId: string) {
  const idx = (scanResult.value?.counterfactual_probes || []).findIndex((p) => p.probe_id === probeId)
  activeProbeIdx.value = idx >= 0 ? idx : 0
  sourceOnly.value = true
  activeTab.value = 'counterfactual'
}

function handleNavigate(tab: string) {
  selectTab(tab as TabId)
}

function selectTab(id: TabId, item?: string) {
  if (id === 'counterfactual') sourceOnly.value = false
  catalogItem.value = item
  activeTab.value = id
  mobileSidebarOpen.value = false
}

async function enterChallenge(turnId: string, decision: 'enter' | 'decline', mode?: PracticeMode) {
  if (!interviewSession.value) return
  if (decision === 'enter') releasingMedia.value = true
  try {
    interviewSession.value = await api.openChallenge(missionId.value, turnId, interviewSession.value.revision, decision, mode)
  } catch (error) {
    await refreshStudioState()
    if (decision === 'decline' && interviewTurns.value.some(t => t.turn_id === turnId && t.challenge_declined)) return
    if (!interviewSession.value?.challenge || interviewSession.value.challenge.turn_id !== turnId) throw error
  } finally {
    if (decision === 'enter') releasingMedia.value = false
  }
  if (decision === 'decline') return refreshStudioState(undefined, true)
  selectTab('labs', interviewSession.value.challenge!.lab_id)
}

async function leaveInterviewLab() {
  const index = interviewSession.value?.challenge?.probe_index
  await updateInterviewSession('resume')
  activeProbeIdx.value = index ?? 0
  selectTab('counterfactual')
}

async function submitLab(id: string, source: string, hinted: boolean, complete: boolean) {
  const challenge = interviewSession.value?.challenge
  const linked = challenge?.lab_id === id ? challenge : undefined
  const result = await api.runLab(id, source, missionId.value, hinted, linked?.id, complete)
  if (linked && !complete) { await refreshStudioState(); return result }
  if (!attemptedLabIds.value.includes(id)) attemptedLabIds.value.push(id)
  if (linked) {
    await refreshStudioState(undefined, true)
    activeProbeIdx.value = linked.probe_index ?? 0
    selectTab('counterfactual')
  } else void refreshStudioState()
  return result
}
</script>

<template>
  <div class="studio h-dvh w-full overflow-hidden bg-canvas text-ink flex flex-col"
    :class="{ 'interview-shell': inInterview, 'interview-night': inInterview && interviewNight }">
    <InterviewLight v-if="inInterview"/>

    <div class="flex-1 min-h-0 flex overflow-hidden">
      <!-- Mobile Drawer Backdrop -->
      <div
        v-if="mobileSidebarOpen"
        class="fixed inset-0 z-40 bg-black/55 lg:hidden"
        @click="mobileSidebarOpen = false"
      />


      <aside
        aria-label="工作台导航" class="fixed inset-y-0 left-0 z-50 rail w-[222px] shrink-0 border-r border-line bg-paper flex flex-col lg:static lg:translate-x-0"
        :class="[
          mobileSidebarOpen ? 'translate-x-0' : 'max-lg:invisible -translate-x-full',
          sidebarCollapsed ? 'lg:hidden' : '',
        ]"
      >
        <div class="rail-brand">
          <a href="/" aria-label="返回砺知首页" title="返回砺知首页" style="display:inline-flex;align-items:center;gap:6px;white-space:nowrap"><img :src="brandMark" width="30" height="34" alt="" /><span style="font-size:13px">返回砺知2.0</span></a>
          <span>砺知</span><span class="mr-auto text-sm text-subtle">ProofPilot</span>
          <button
            @click="mobileSidebarOpen = false; sidebarCollapsed = true"
            title="收起导航栏 ([)"
            class="rounded p-1 text-muted hover:bg-soft hover:text-ink cursor-pointer"
          >
            <PanelLeft class="h-3.5 w-3.5" />
          </button>
        </div>

        <!-- Grouped Pure-Chinese Navigation -->
        <nav class="flex-1 overflow-y-auto px-3 pt-7 space-y-7">
          <div v-for="group in navGroups" :key="group.id" class="space-y-0.5">
            <div class="px-3 pb-2 text-xs tracking-wider font-medium text-muted">
              {{ group.label }}
            </div>
            <button
              v-for="item in navItems.filter((n) => n.group === group.id)"
              :key="item.id"
              @click="selectTab(item.id)"
              class="nav-link group"
              :aria-current="activeTab === item.id ? 'page' : undefined"
            >
              <span class="flex items-center gap-2 min-w-0">
                <component
                  :is="item.icon"
                  class="size-[17px] shrink-0 transition-colors"
                  :class="activeTab === item.id ? 'text-brand' : 'text-muted group-hover:text-subtle'"
                />
                <span class="truncate">{{ item.label }}</span>
              </span>
              <span class="flex items-center gap-1.5 shrink-0">
                <span
                  v-if="item.id === 'labs' && passedLabIds.length > 0"
                  class="font-mono text-xs tabular-nums text-success"
                >
                  {{ passedLabIds.length }}/16
                </span>
                <span
                  v-else-if="item.id === 'counterfactual' && scanResult?.counterfactual_probes?.length"
                  class="font-mono text-xs tabular-nums text-muted"
                >
                  {{ interviewSession?.agenda && interviewSession.status!=='finished'
                    ? (interviewSession.agenda.index+1)+'/'+interviewSession.agenda.plan.stages.length
                    : scanResult.counterfactual_probes.length }}
                </span>
                <kbd class="kbd-cap nav-hint">{{ item.keyHint }}</kbd>
              </span>
            </button>
          </div>
        </nav>

        <div class="account-row">
          <span class="account-avatar" aria-hidden="true">{{ displayName.slice(0,1) }}</span>
          <span class="truncate mr-auto">{{ displayName }}</span>
          <button class="text-xs text-muted hover:text-brand" @click="$emit('logout')">退出</button>
        </div>
      </aside>

      <!-- Center Main Column -->
      <div class="flex-1 min-w-0 flex flex-col overflow-hidden">

        <header class="shell-header h-[64px] shrink-0 border-b border-line bg-paper px-4 lg:px-7 flex items-center justify-between gap-3">
          <div class="flex items-center gap-2 min-w-0 text-sm">
            <button
              v-if="sidebarCollapsed"
              @click="sidebarCollapsed = false"
              title="展开导航栏 ([)"
              class="hidden lg:inline-flex rounded p-1 text-muted hover:bg-soft hover:text-ink cursor-pointer"
            >
              <PanelLeft class="h-3.5 w-3.5" />
            </button>
            <button
              @click="mobileSidebarOpen = true"
              aria-label="打开导航菜单"
              class="lg:hidden rounded p-1 text-muted hover:bg-soft hover:text-ink cursor-pointer"
            >
              <PanelLeft class="h-3.5 w-3.5" />
            </button>
            <InterviewBrand v-if="inInterview"/>
            <template v-else>
            <span class="text-muted hidden sm:inline">面试工作台</span>
            <ChevronRight class="h-3 w-3 text-muted hidden sm:inline" />
            <span class="font-semibold text-ink truncate">{{ currentNav.label }}</span>

            </template>
            <span
              v-if="scanResult"
              class="hidden md:inline-flex min-w-0 items-center gap-2 ml-2 border-l border-line pl-4 font-mono text-xs text-subtle"
            >
              <GitCommit v-if="scanResult.commit" class="h-3 w-3 text-muted shrink-0" />
              <span class="truncate max-w-[260px]">{{ scanResult.repository }}</span>
              <span class="text-muted shrink-0">{{ (scanResult.source_file_sha256 || scanResult.commit).slice(0, 7) }}</span>
            </span>
          </div>

          <div class="flex items-center gap-2 text-sm">
            <button v-if="inInterview" class="interview-theme" @click="toggleInterviewTheme"
              :aria-label="interviewNight?'切换到浅色':'切换到深色'" :title="interviewNight?'切换到浅色':'切换到深色'">
              <component :is="interviewNight?Sun:Moon" :size="18"/>
            </button>
            <SessionRecording v-if="interviewSession" :key="interviewSession.session_id" :session="interviewSession"
              :active="activeTab==='counterfactual' && !releasingMedia" :turns="interviewTurns"/>
            <button
              @click="paletteOpen = true"
              class="hidden sm:inline-flex items-center gap-1.5 rounded-md btn-secondary px-2 py-1 text-xs text-subtle cursor-pointer"
            >
              <Search class="h-3 w-3 text-muted" />
              <span>快速跳转</span>
              <kbd class="kbd-cap">Ctrl K</kbd>
            </button>
            <button
              @click="traceDrawerOpen = !traceDrawerOpen" :aria-label="activeTab==='counterfactual' ? '执行轨迹' : undefined"
              :class="{ 'interview-trace': activeTab==='counterfactual' }"
              class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1 text-xs cursor-pointer"
            >
              <Activity class="h-3 w-3 text-brand" />
              <span>执行轨迹</span>
              <span v-if="latestTrace.length > 0" class="font-mono tabular-nums text-subtle">
                {{ latestTrace.length }} 步
              </span>
            </button>
          </div>
        </header>

        <!-- Main Workspace Content Viewport -->
        <main
          class="flex-1 min-h-0 min-w-0"
          :class="isFullBleedTab ? 'overflow-hidden flex flex-col' : 'overflow-y-auto'"
        >
          <p v-if="initializing" role="status" class="px-5 py-4 text-sm text-subtle">正在读取任务记录…</p>
          <p v-else-if="loadFailed" role="alert" class="px-5 py-4 text-sm">暂时无法读取工作台。<button class="btn-secondary rounded px-2 py-1" @click="reloadWorkspace">重试</button></p>
          <QuickScanView
            v-else-if="activeTab === 'quickscan'"
            :scan-result="scanResult"
            :mission-id="missionId"
            @scanned="handleScanned"
            @open-probe="handleOpenProbe"
            @navigate="handleNavigate"
          />
          <EvidenceGraphView
            v-else-if="activeTab === 'graph'"
            :nodes="scanResult?.evidence_graph.nodes || []"
            :edges="scanResult?.evidence_graph.edges || []"
            @open-probe-by-id="handleOpenProbeById"
            @navigate="handleNavigate"
          />
          <InterviewDesk
            v-else-if="activeTab === 'counterfactual' && missionInfo"
            :mission="missionInfo" :scan="scanResult" :session="interviewSession" :turns="interviewTurns"
            :session-sample-at="sessionSampleAt" :evaluating="pendingInterview" :source-only="sourceOnly"
            :releasing-media="releasingMedia"
            :online="!!systemStatus?.jiuwen_configured" :update="updateInterviewSession" :submit="submitStage"
            :enter="enterChallenge" :refresh="refreshStudioState"
            @drill="sourceOnly = $event" @navigate="handleNavigate" @trace="latestTrace = $event"
          >
          <template #default="{ mode, embedded, notify, changeMode }">
          <CounterfactualView
            :embedded="embedded" :preferred-mode="mode" :releasing-media="releasingMedia"
            @draft="notify" @mode="changeMode"
            :mission-id="missionId"
            :probes="scanResult?.counterfactual_probes || []"
            :legacy-location="scanResult?.evidence_origin === 'legacy'"
            :file-source="scanResult?.evidence_origin === 'file' && Boolean(systemStatus?.llm_configured || systemStatus?.jiuwen_configured)"
            :selected-index="activeProbeIdx"
            :scan-id="scanResult?.scan_id"
            :turns="interviewTurns"
            :session="interviewSession"
            :session-sample-at="sessionSampleAt"
            :refresh-session="refreshStudioState"
            :update-session="updateInterviewSession"
            :enter-challenge="enterChallenge"
            :failed-answers="failedAnswers"
            :evaluating="pendingInterview"
            :submit-answer="submitInterview"
            @select="activeProbeIdx = $event"
            @navigate="handleNavigate"
          />
          </template>
          </InterviewDesk>
          <BoraCockpitView
            v-else-if="activeTab === 'bora'"
            :mission-id="missionId"
            @open-item="selectTab"
          />
          <MiniAgentLabView
            v-else-if="activeTab === 'labs'"
            :passed-lab-ids="passedLabIds"
            :attempted-lab-ids="attemptedLabIds"
            :initial-lab-id="catalogItem"
            :challenge-lab-id="interviewSession?.challenge?.lab_id"
            :challenge-source="interviewSession?.challenge?.source"
            :challenge-goal="interviewSession?.challenge?.goal"
            :interview="interviewSession" :mission-id="missionId" :refresh="refreshStudioState"
            :leave-interview-lab="leaveInterviewLab"
            :project-lab="interviewSession?.challenge?.project_lab"
            :submit-lab="submitLab"
            @navigate="handleNavigate"
          />
          <ReferenceCompareView
            v-else-if="activeTab === 'reference'"
            :mission-id="missionId"
            :user-evidence="userEvidenceList"
            :initial-card-id="catalogItem"
            :origin="scanResult?.evidence_origin"
            @state-updated="refreshStudioState"
          />
          <ReportView
            v-else-if="activeTab === 'report'"
            :mission-id="missionId"
            @navigate="handleNavigate"
            @open-lab="selectTab('labs', $event)"
          />
        </main>
      </div>
    </div>


    <footer class="status-bar h-7 shrink-0 border-t border-line bg-paper px-3 flex items-center justify-between gap-4 text-xs text-muted select-none">
      <div class="flex items-center gap-3 min-w-0">
        <span v-if="systemStatus" class="inline-flex items-center gap-1.5 shrink-0">
          <span class="h-1.5 w-1.5 rounded-full bg-success"></span>
          <span>{{ systemStatus.database === 'postgresql' ? 'PostgreSQL' : 'SQLite' }} · {{ executionModeLabel(systemStatus.sandbox_mode) }}</span>
        </span>
        <span v-if="systemStatus?.llm_configured" class="hidden sm:inline truncate font-mono text-xs text-muted">
          模型 {{ systemStatus.llm_model }}
        </span>
      </div>

      <div class="flex items-center gap-3 shrink-0">
        <button
          @click="traceDrawerOpen = !traceDrawerOpen"
          class="inline-flex items-center gap-1 hover:text-ink transition cursor-pointer"
        >
          <Activity class="h-3 w-3 text-brand" />
          <span class="tabular-nums">
            {{ latestTrace.length > 0 ? `执行轨迹 ${latestTrace.length} 步 · ${totalTraceMs} 毫秒` : '执行轨迹就绪' }}
          </span>
        </button>
        <span class="hidden md:inline">基于 openJiuwen · Apache-2.0</span>
      </div>
    </footer>

    <!-- Command Palette (Ctrl+K) -->
    <CommandPalette :open="paletteOpen" :commands="paletteCommands" @close="paletteOpen = false" />

    <!-- Right Slide-Over Inspector: openJiuwen Workflow Trace -->
    <div
      v-if="traceDrawerOpen"
      class="fixed inset-0 z-50 flex justify-end bg-black/45"
      v-on="traceBackdrop.listeners"
    >
      <aside class="w-full max-w-[400px] border-l border-line bg-paper flex flex-col h-full shadow-2xl">
        <div class="h-10 px-4 border-b border-line flex items-center justify-between shrink-0">
          <div class="flex items-center gap-2">
            <Activity class="h-3.5 w-3.5 text-brand" />
            <span class="text-sm font-medium text-ink">openJiuwen 工作流执行轨迹</span>
          </div>
          <button
            aria-label="关闭执行轨迹" @click="traceDrawerOpen = false"
            class="rounded p-1 text-muted hover:bg-soft hover:text-ink cursor-pointer"
          >
            <X class="h-3.5 w-3.5" />
          </button>
        </div>

        <div class="flex-1 overflow-y-auto p-4 space-y-3">
          <div v-if="!latestTrace.length" class="rounded-md border border-line bg-paper p-4 text-xs text-muted leading-relaxed">
            暂无执行记录。运行体检、反事实追问或标杆源码对照后，此处将实时记录每个编排节点的引擎与耗时。
          </div>

          <template v-else>
            <div class="flex items-center justify-between text-xs text-subtle pb-2 border-b border-line">
              <span>最近一次工作流</span>
              <span class="font-mono tabular-nums text-ink">{{ latestTrace.length }} 步 · 共 {{ totalTraceMs }} 毫秒</span>
            </div>

            <div class="divide-y divide-line">
              <div v-for="(step, idx) in latestTrace" :key="`${step.node}-${idx}`" class="py-3 space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-2 min-w-0">
                    <CheckCircle2 class="h-3.5 w-3.5 text-success shrink-0" />
                    <span class="text-xs font-medium text-ink truncate">{{ idx + 1 }}. {{ traceNodeLabel(step.node) }}</span>
                  </div>
                  <span class="inline-flex items-center gap-1 font-mono text-xs tabular-nums text-muted shrink-0">
                    <Clock class="h-3 w-3" />
                    {{ step.duration_ms }} 毫秒
                  </span>
                </div>
                <div class="text-xs text-muted">
                  {{ traceEngineLabel(step.engine) }}
                </div>
                <p class="text-sm leading-relaxed text-subtle">{{ step.detail }}</p>
              </div>
            </div>
          </template>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.rail{background:#fafbf9}
.rail-brand{display:flex;align-items:center;gap:9px;border-bottom:1px solid var(--color-line);padding:0 16px 0 20px;height:64px;flex-shrink:0}
.rail-brand>span:first-of-type{font-size:19px;font-weight:700;letter-spacing:.04em}
.rail-brand>span+span{font-size:12px;letter-spacing:.02em}
.nav-link{display:flex;width:100%;align-items:center;justify-content:space-between;gap:4px;border-radius:9px;min-height:43px;padding:0 12px;color:var(--color-subtle);font-size:14px}
.nav-link>span:first-child{gap:11px}
.nav-link:hover{background:var(--color-soft)}
.nav-link[aria-current]{color:var(--color-brand);background:var(--lz-sky);font-weight:600}
.nav-hint{display:none}
.nav-link:hover .nav-hint,.nav-link:focus-visible .nav-hint{display:inline-block}
.account-row{display:flex;align-items:center;gap:10px;border-top:1px solid var(--color-line);margin:0 14px;padding:18px 4px;font-size:14px}
.account-avatar{display:grid;place-items:center;min-width:32px;height:32px;background:var(--lz-sky);color:var(--lz-blue);font-size:14px;border-radius:50%}
.shell-header .btn-secondary{border-color:var(--color-line);box-shadow:none;font-size:13px;min-height:34px}
.shell-header button[aria-label]{min-height:36px;min-width:34px;align-items:center;justify-content:center}
.shell-header>div:first-child>span{flex-shrink:0}
.shell-header>div:first-child>span:last-child{flex-shrink:1}
.status-bar{font-size:12px;padding-inline:18px}
.status-bar>div:last-child button{display:none}
@media(max-width:370px){.shell-header .interview-trace span{display:none}.shell-header .interview-trace{padding:7px}}
@media(max-width:760px){
 .shell-header{height:52px;padding-inline:10px}
 .status-bar{display:none}
 .shell-header .btn-secondary{padding-inline:9px}
}
</style>
