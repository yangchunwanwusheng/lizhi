<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import {
  Search,
  GitCompare,
  Network,
  Compass,
  FlaskConical,
  Layers,
  FileText,
  Activity,
  X,
  CheckCircle2,
  Clock,
  PanelLeft,
  ChevronRight,
  GitCommit,
  Command,
} from 'lucide-vue-next'
import { api, type QuickScanResult, type WorkflowTraceStep, type EvidenceSpan, type InterviewTurn, type FailedInterviewAnswer, type InterviewSession } from './api'
import { executionModeLabel, traceEngineLabel, traceNodeLabel } from './i18n'
import CommandPalette, { type PaletteCommand } from './components/CommandPalette.vue'
import QuickScanView from './components/QuickScanView.vue'
import CounterfactualView from './components/CounterfactualView.vue'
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
  { id: 'counterfactual', label: '反事实追问', keyHint: '3', group: 'evidence', icon: GitCompare },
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
const missionId = ref('')
const passedLabIds = ref<string[]>([])
const attemptedLabIds = ref<string[]>([])
const catalogItem = ref<string>()
const interviewTurns = ref<InterviewTurn[]>([])
const pendingInterview = ref(false)
const interviewSession = ref<InterviewSession | null>(null)
const sessionSampleAt = ref(performance.now())
const failedAnswers = ref<FailedInterviewAnswer[]>([])
const initializing = ref(true)
const loadFailed = ref(false)
function reloadWorkspace() { window.location.reload() }
let stateRead = 0
const latestTrace = ref<WorkflowTraceStep[]>([])
const traceDrawerOpen = ref(false)
const paletteOpen = ref(false)
const sidebarCollapsed = ref(false)
const mobileSidebarOpen = ref(false)
const systemStatus = ref<Awaited<ReturnType<typeof api.ready>> | null>(null)

watch([activeTab, activeProbeIdx, () => scanResult.value?.scan_id], () => {
  if (initializing.value || !missionId.value) return
  sessionStorage.setItem('pp_interview_position', JSON.stringify({
    mission: missionId.value, scan: scanResult.value?.scan_id, index: activeProbeIdx.value,
    open: activeTab.value === 'counterfactual',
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
        Number.isInteger(position.index) && position.index >= -1 && position.index < (scanResult.value?.counterfactual_probes.length ?? 0)) {
        activeProbeIdx.value = position.index
        if (position.open === true) activeTab.value = 'counterfactual'
      }
    }
    if (interviewSession.value?.challenge) selectTab('labs', interviewSession.value.challenge.lab_id)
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

async function updateInterviewSession(operation: 'start' | 'pause' | 'resume' | 'resize' | 'finish', duration?: number) {
  const requestedAt = performance.now()
  try {
    const session = await api.interviewSession(missionId.value, {
      operation, expected_revision: interviewSession.value?.revision ?? 0,
      ...(duration !== undefined ? { duration_minutes: duration } : {}),
    })
    stateRead++
    interviewSession.value = session
    sessionSampleAt.value = (requestedAt + performance.now()) / 2
    if (operation === 'start') activeProbeIdx.value = 0
  } catch (error) {
    await refreshStudioState()
    throw error
  }
}

async function submitInterview(payload: Parameters<typeof api.evalCounterfactual>[0], index?: number) {
  if (pendingInterview.value) return false
  pendingInterview.value = true
  const origin = scanResult.value
  failedAnswers.value = failedAnswers.value.filter(f =>
    f.sessionId !== payload.session_id || f.scanId !== payload.scan_id || f.probeIndex !== index || f.probeId !== payload.probe_id,
  )
  try {
    const result = await api.evalCounterfactual(payload)
    if (payload.mission_id || origin === scanResult.value) {
      interviewTurns.value.push({
        ...result, scan_id: payload.scan_id, probe_index: index,
        probe_id: payload.probe_id, session_id: payload.session_id, question: payload.question, answer: payload.answer,
      })
    }
    await refreshStudioState(result.workflow_trace)
    return true
  } catch (error) {
    if (index === undefined || origin === scanResult.value || (payload.scan_id && payload.scan_id === scanResult.value?.scan_id)) {
      failedAnswers.value.push({
        sessionId: payload.session_id, scanId: payload.scan_id, probeIndex: index, probeId: payload.probe_id, answer: payload.answer,
        message: error instanceof Error ? error.message : '评估失败',
      })
    }
    if (payload.mission_id) await refreshStudioState()
    return false
  } finally {
    pendingInterview.value = false
  }
}

function handleOpenProbe(idx: number) {
  activeProbeIdx.value = idx
  activeTab.value = 'counterfactual'
}

function handleOpenProbeById(probeId: string) {
  const idx = (scanResult.value?.counterfactual_probes || []).findIndex((p) => p.probe_id === probeId)
  activeProbeIdx.value = idx >= 0 ? idx : 0
  activeTab.value = 'counterfactual'
}

function handleNavigate(tab: string) {
  selectTab(tab as TabId)
}

function selectTab(id: TabId, item?: string) {
  catalogItem.value = item
  activeTab.value = id
  mobileSidebarOpen.value = false
}

async function enterChallenge(turnId: string) {
  if (!interviewSession.value) return
  interviewSession.value = await api.openChallenge(missionId.value, turnId, interviewSession.value.revision)
  selectTab('labs', interviewSession.value.challenge!.lab_id)
}

async function submitLab(id: string, source: string, hinted: boolean, complete: boolean) {
  const challenge = interviewSession.value?.challenge
  const linked = challenge?.lab_id === id ? challenge : undefined
  const result = await api.runLab(id, source, missionId.value, hinted, linked?.id, complete)
  if (linked && !complete) { await refreshStudioState(); return result }
  if (!attemptedLabIds.value.includes(id)) attemptedLabIds.value.push(id)
  if (linked) {
    await refreshStudioState(undefined, true)
    activeProbeIdx.value = linked.probe_index
    selectTab('counterfactual')
  } else void refreshStudioState()
  return result
}
</script>

<template>
  <div class="h-screen w-screen overflow-hidden bg-[#111113] text-[#EAEAEF] flex flex-col">
    <!-- Top-to-Bottom Main Area -->
    <div class="flex-1 min-h-0 flex overflow-hidden">
      <!-- Mobile Drawer Backdrop -->
      <div
        v-if="mobileSidebarOpen"
        class="fixed inset-0 z-40 bg-black/55 lg:hidden"
        @click="mobileSidebarOpen = false"
      />

      <!-- Obsidian × Linear Left Workspace Rail -->
      <aside
        class="fixed inset-y-0 left-0 z-50 w-[216px] shrink-0 border-r border-white/[0.075] bg-[#141417] flex flex-col transition-all duration-150 lg:static lg:translate-x-0"
        :class="[
          mobileSidebarOpen ? 'translate-x-0' : '-translate-x-full',
          sidebarCollapsed ? 'lg:hidden' : '',
        ]"
      >
        <!-- Brand Row (40px) -->
        <div class="h-10 px-3 border-b border-white/[0.06] flex items-center justify-between shrink-0">
          <div class="flex items-center gap-2 min-w-0">
            <div class="flex h-5 w-5 shrink-0 items-center justify-center rounded border border-white/[0.12] bg-[#1D1D22]">
              <Command class="h-3 w-3 text-[#8B7CF6]" />
            </div>
            <span class="text-[13px] font-semibold tracking-tight text-[#EAEAEF] truncate">砺知</span>
            <span class="text-[11px] font-mono text-[#62626D]">ProofPilot</span>
          </div>
          <button
            @click="mobileSidebarOpen = false; sidebarCollapsed = true"
            title="收起导航栏 ([)"
            class="rounded p-1 text-[#62626D] hover:bg-white/[0.05] hover:text-[#EAEAEF] cursor-pointer"
          >
            <PanelLeft class="h-3.5 w-3.5" />
          </button>
        </div>

        <!-- Grouped Pure-Chinese Navigation -->
        <nav class="flex-1 overflow-y-auto px-2 py-3 space-y-4">
          <div v-for="group in navGroups" :key="group.id" class="space-y-0.5">
            <div class="px-2 pb-1 text-[11px] font-medium text-[#62626D]">
              {{ group.label }}
            </div>
            <button
              v-for="item in navItems.filter((n) => n.group === group.id)"
              :key="item.id"
              @click="selectTab(item.id)"
              class="group relative w-full flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-[12.5px] transition-colors cursor-pointer"
              :class="
                activeTab === item.id
                  ? 'bg-white/[0.075] text-[#EAEAEF] font-medium shadow-[inset_0_1px_0_rgba(255,255,255,0.05)]'
                  : 'text-[#9898A3] hover:bg-white/[0.035] hover:text-[#EAEAEF]'
              "
            >
              <span
                v-if="activeTab === item.id"
                class="absolute left-0 top-1.5 bottom-1.5 w-[2px] rounded-r bg-[#8B7CF6]"
              />
              <span class="flex items-center gap-2 min-w-0">
                <component
                  :is="item.icon"
                  class="h-3.5 w-3.5 shrink-0 transition-colors"
                  :class="activeTab === item.id ? 'text-[#EAEAEF]' : 'text-[#62626D] group-hover:text-[#9898A3]'"
                />
                <span class="truncate">{{ item.label }}</span>
              </span>
              <span class="flex items-center gap-1.5 shrink-0">
                <span
                  v-if="item.id === 'labs' && passedLabIds.length > 0"
                  class="font-mono text-[10px] tabular-nums text-[#4FBC8D]"
                >
                  {{ passedLabIds.length }}/16
                </span>
                <span
                  v-else-if="item.id === 'counterfactual' && scanResult?.counterfactual_probes?.length"
                  class="font-mono text-[10px] tabular-nums text-[#62626D]"
                >
                  {{ scanResult.counterfactual_probes.length }}
                </span>
                <kbd class="kbd-cap hidden sm:inline-block">{{ item.keyHint }}</kbd>
              </span>
            </button>
          </div>
        </nav>

        <!-- Minimal Command Hint -->
        <div class="border-t border-white/[0.06] p-2 shrink-0">
          <div class="flex items-center justify-between gap-2 px-2 py-2 text-xs text-[#9898A3]">
            <span class="truncate">{{ displayName }}</span>
            <button class="btn-secondary rounded px-2 py-1" @click="$emit('logout')">退出</button>
          </div>
          <button
            @click="paletteOpen = true"
            class="w-full flex items-center justify-between rounded-md border border-white/[0.07] bg-[#19191D] px-2.5 py-1.5 text-[11.5px] text-[#70707C] hover:border-white/[0.13] hover:text-[#EAEAEF] transition cursor-pointer"
          >
            <span class="flex items-center gap-1.5">
              <Search class="h-3 w-3" />
              <span>命令面板</span>
            </span>
            <kbd class="kbd-cap">Ctrl K</kbd>
          </button>
        </div>
      </aside>

      <!-- Center Main Column -->
      <div class="flex-1 min-w-0 flex flex-col overflow-hidden">
        <!-- Slim 40px Native Header Bar -->
        <header class="h-10 shrink-0 border-b border-white/[0.075] bg-[#141417] px-3.5 lg:px-5 flex items-center justify-between gap-3">
          <div class="flex items-center gap-2 min-w-0 text-[12.5px]">
            <button
              v-if="sidebarCollapsed"
              @click="sidebarCollapsed = false"
              title="展开导航栏 ([)"
              class="hidden lg:inline-flex rounded p-1 text-[#70707C] hover:bg-white/[0.06] hover:text-[#EAEAEF] cursor-pointer"
            >
              <PanelLeft class="h-3.5 w-3.5" />
            </button>
            <button
              @click="mobileSidebarOpen = true"
              aria-label="打开导航菜单"
              class="lg:hidden rounded p-1 text-[#70707C] hover:bg-white/[0.06] hover:text-[#EAEAEF] cursor-pointer"
            >
              <PanelLeft class="h-3.5 w-3.5" />
            </button>
            <span class="text-[#62626D] hidden sm:inline">砺知工作台</span>
            <ChevronRight class="h-3 w-3 text-[#4A4A55] hidden sm:inline" />
            <span class="font-medium text-[#EAEAEF] truncate">{{ currentNav.label }}</span>

            <span
              v-if="scanResult"
              class="hidden md:inline-flex items-center gap-1.5 ml-2 rounded border border-white/[0.07] bg-[#19191D] px-2 py-0.5 font-mono text-[11px] text-[#9898A3]"
            >
              <GitCommit v-if="scanResult.commit" class="h-3 w-3 text-[#62626D] shrink-0" />
              <span class="truncate max-w-[260px]">{{ scanResult.repository }}</span>
              <span class="text-[#52525C] shrink-0">{{ (scanResult.source_file_sha256 || scanResult.commit).slice(0, 7) }}</span>
            </span>
          </div>

          <div class="flex items-center gap-2 text-[11.5px]">
            <button
              @click="paletteOpen = true"
              class="hidden sm:inline-flex items-center gap-1.5 rounded-md btn-secondary px-2 py-1 text-[11px] text-[#9898A3] cursor-pointer"
            >
              <Search class="h-3 w-3 text-[#62626D]" />
              <span>快速跳转</span>
              <kbd class="kbd-cap">Ctrl K</kbd>
            </button>
            <button
              @click="traceDrawerOpen = !traceDrawerOpen"
              class="inline-flex items-center gap-1.5 rounded-md btn-secondary px-2.5 py-1 text-[11px] cursor-pointer"
            >
              <Activity class="h-3 w-3 text-[#8B7CF6]" />
              <span>执行轨迹</span>
              <span v-if="latestTrace.length > 0" class="font-mono tabular-nums text-[#9898A3]">
                {{ latestTrace.length }} 步
              </span>
            </button>
          </div>
        </header>

        <!-- Main Workspace Content Viewport -->
        <main
          class="flex-1 min-h-0"
          :class="isFullBleedTab ? 'overflow-hidden flex flex-col' : 'overflow-y-auto'"
        >
          <p v-if="initializing" role="status" class="px-5 py-4 text-sm text-[#9898A3]">正在读取任务记录…</p>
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
          <CounterfactualView
            v-else-if="activeTab === 'counterfactual'"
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

    <!-- Native 24px Obsidian / VS Code Status Bar -->
    <footer class="h-6 shrink-0 border-t border-white/[0.075] bg-[#0E0E10] px-3 flex items-center justify-between gap-4 text-[11px] text-[#62626D] select-none">
      <div class="flex items-center gap-3 min-w-0">
        <span v-if="systemStatus" class="inline-flex items-center gap-1.5 shrink-0">
          <span class="h-1.5 w-1.5 rounded-full bg-[#4FBC8D]"></span>
          <span>{{ systemStatus.database === 'postgresql' ? 'PostgreSQL' : 'SQLite' }} · {{ executionModeLabel(systemStatus.sandbox_mode) }}</span>
        </span>
        <span v-if="systemStatus?.llm_configured" class="hidden sm:inline truncate font-mono text-[10.5px] text-[#70707C]">
          模型 {{ systemStatus.llm_model }}
        </span>
      </div>

      <div class="flex items-center gap-3 shrink-0">
        <button
          @click="traceDrawerOpen = !traceDrawerOpen"
          class="inline-flex items-center gap-1 hover:text-[#EAEAEF] transition cursor-pointer"
        >
          <Activity class="h-3 w-3 text-[#8B7CF6]" />
          <span class="tabular-nums">
            {{ latestTrace.length > 0 ? `执行轨迹 ${latestTrace.length} 步 · ${totalTraceMs} 毫秒` : '执行轨迹就绪' }}
          </span>
        </button>
        <span class="hidden md:inline text-[#4A4A55]">|</span>
        <span class="hidden md:inline">基于 openJiuwen · Apache-2.0</span>
      </div>
    </footer>

    <!-- Command Palette (Ctrl+K) -->
    <CommandPalette :open="paletteOpen" :commands="paletteCommands" @close="paletteOpen = false" />

    <!-- Right Slide-Over Inspector: openJiuwen Workflow Trace -->
    <div
      v-if="traceDrawerOpen"
      class="fixed inset-0 z-50 flex justify-end bg-black/45"
      @click.self="traceDrawerOpen = false"
    >
      <aside class="w-full max-w-[400px] border-l border-white/[0.08] bg-[#141417] flex flex-col h-full shadow-2xl">
        <div class="h-10 px-4 border-b border-white/[0.07] flex items-center justify-between shrink-0">
          <div class="flex items-center gap-2">
            <Activity class="h-3.5 w-3.5 text-[#8B7CF6]" />
            <span class="text-[12.5px] font-medium text-[#EAEAEF]">openJiuwen 工作流执行轨迹</span>
          </div>
          <button
            @click="traceDrawerOpen = false"
            class="rounded p-1 text-[#70707C] hover:bg-white/[0.06] hover:text-[#EAEAEF] cursor-pointer"
          >
            <X class="h-3.5 w-3.5" />
          </button>
        </div>

        <div class="flex-1 overflow-y-auto p-4 space-y-3">
          <div v-if="!latestTrace.length" class="rounded-md border border-white/[0.07] bg-[#19191D] p-4 text-xs text-[#70707C] leading-relaxed">
            暂无执行记录。运行体检、反事实追问或标杆源码对照后，此处将实时记录每个编排节点的引擎与耗时。
          </div>

          <template v-else>
            <div class="flex items-center justify-between text-xs text-[#9898A3] pb-2 border-b border-white/[0.06]">
              <span>最近一次工作流</span>
              <span class="font-mono tabular-nums text-[#EAEAEF]">{{ latestTrace.length }} 步 · 共 {{ totalTraceMs }} 毫秒</span>
            </div>

            <div class="divide-y divide-white/[0.06]">
              <div v-for="(step, idx) in latestTrace" :key="`${step.node}-${idx}`" class="py-3 space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-2 min-w-0">
                    <CheckCircle2 class="h-3.5 w-3.5 text-[#4FBC8D] shrink-0" />
                    <span class="text-xs font-medium text-[#EAEAEF] truncate">{{ idx + 1 }}. {{ traceNodeLabel(step.node) }}</span>
                  </div>
                  <span class="inline-flex items-center gap-1 font-mono text-[11px] tabular-nums text-[#70707C] shrink-0">
                    <Clock class="h-3 w-3" />
                    {{ step.duration_ms }} 毫秒
                  </span>
                </div>
                <div class="text-[11px] text-[#70707C]">
                  {{ traceEngineLabel(step.engine) }}
                </div>
                <p class="text-[11.5px] leading-relaxed text-[#9898A3]">{{ step.detail }}</p>
              </div>
            </div>
          </template>
        </div>
      </aside>
    </div>
  </div>
</template>
