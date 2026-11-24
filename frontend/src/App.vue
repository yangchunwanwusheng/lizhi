<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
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
import { api, type QuickScanResult, type WorkflowTraceStep, type EvidenceSpan } from './api'
import QuickScanView from './components/QuickScanView.vue'
import CounterfactualView from './components/CounterfactualView.vue'
import EvidenceGraphView from './components/EvidenceGraphView.vue'
import BoraCockpitView from './components/BoraCockpitView.vue'
import MiniAgentLabView from './components/MiniAgentLabView.vue'
import ReferenceCompareView from './components/ReferenceCompareView.vue'
import ReportView from './components/ReportView.vue'

type TabId = 'quickscan' | 'graph' | 'counterfactual' | 'bora' | 'labs' | 'reference' | 'report'

interface NavItem {
  id: TabId
  label: string
  keyHint: string
  group: 'workspace' | 'calibration' | 'output'
  icon: any
}

const navItems: NavItem[] = [
  { id: 'quickscan', label: '60 秒极速体检', keyHint: '1', group: 'workspace', icon: Search },
  { id: 'graph', label: '证据链图谱', keyHint: '2', group: 'workspace', icon: Network },
  { id: 'counterfactual', label: '反事实 Diff 面试', keyHint: '3', group: 'workspace', icon: GitCompare },
  { id: 'bora', label: 'BORA 3.0 驾驶舱', keyHint: '4', group: 'calibration', icon: Compass },
  { id: 'labs', label: 'Mini-Agent 实验台', keyHint: '5', group: 'calibration', icon: FlaskConical },
  { id: 'reference', label: 'openJiuwen 对照', keyHint: '6', group: 'calibration', icon: Layers },
  { id: 'report', label: '能力与改写报告', keyHint: '7', group: 'output', icon: FileText },
]

const navGroups: { id: NavItem['group']; label: string }[] = [
  { id: 'workspace', label: 'EVIDENCE' },
  { id: 'calibration', label: 'CALIBRATION' },
  { id: 'output', label: 'DELIVERABLE' },
]

const activeTab = ref<TabId>('quickscan')
const scanResult = ref<QuickScanResult | null>(null)
const activeProbeIdx = ref(0)
const missionId = ref('')
const passedLabIds = ref<string[]>([])
const passedProbes = ref<string[]>([])
const latestTrace = ref<WorkflowTraceStep[]>([])
const traceDrawerOpen = ref(false)
const mobileSidebarOpen = ref(false)
const systemStatus = ref<{ database: string; llm_configured: boolean; llm_model: string | null; sandbox_mode: string } | null>(null)

const currentNav = computed(() => navItems.find((n) => n.id === activeTab.value) || navItems[0])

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

function handleKeydown(e: KeyboardEvent) {
  const tag = (e.target as HTMLElement | null)?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.metaKey || e.ctrlKey || e.altKey) return
  const matched = navItems.find((n) => n.keyHint === e.key)
  if (matched) {
    activeTab.value = matched.id
  } else if (e.key === 't' || e.key === 'T') {
    traceDrawerOpen.value = !traceDrawerOpen.value
  } else if (e.key === 'Escape' && traceDrawerOpen.value) {
    traceDrawerOpen.value = false
  }
}

async function refreshStudioState(overrideTrace?: WorkflowTraceStep[]) {
  if (overrideTrace && overrideTrace.length > 0) {
    latestTrace.value = overrideTrace
  }
  if (!missionId.value) return
  try {
    const st = await api.getStudioState(missionId.value)
    if (st.scan_result) {
      if (scanResult.value && scanResult.value.repository === st.scan_result.repository) {
        scanResult.value.evidence_graph = st.scan_result.evidence_graph
      } else {
        scanResult.value = st.scan_result
      }
    }
    passedLabIds.value = st.passed_lab_ids || []
    passedProbes.value = st.passed_probes || []
    if ((!overrideTrace || overrideTrace.length === 0) && st.latest_trace?.length) {
      latestTrace.value = st.latest_trace
    }
  } catch {
    // non-fatal hydration fallback
  }
}

onMounted(async () => {
  window.addEventListener('keydown', handleKeydown)
  try {
    systemStatus.value = await api.ready()
    await api.demoLogin()
    const missions = await api.listMissions()
    if (missions.length > 0) {
      missionId.value = missions[0].id
    } else {
      const created = await api.createMission({
        title: 'Agent 应用开发 · 穿透实训',
        role_id: 'agent-app-dev',
        jd: '负责 Tool Calling、RAG 检索过滤、幂等作业恢复与 AI 评测防污染',
        daily_minutes: 45,
        mode: 'training',
      })
      missionId.value = created.id
    }
    await refreshStudioState()
  } catch {
    // allow offline retry
  }
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeydown)
})

async function handleScanned(res: QuickScanResult) {
  scanResult.value = res
  if (res.workflow_trace?.length) {
    latestTrace.value = res.workflow_trace
  }
  await refreshStudioState(res.workflow_trace)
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
  activeTab.value = tab as TabId
  mobileSidebarOpen.value = false
}

function selectTab(id: TabId) {
  activeTab.value = id
  mobileSidebarOpen.value = false
}
</script>

<template>
  <div class="min-h-screen bg-[#0E0E10] text-[#ECECEF] flex">
    <!-- Mobile Sidebar Overlay -->
    <div
      v-if="mobileSidebarOpen"
      class="fixed inset-0 z-40 bg-black/60 lg:hidden"
      @click="mobileSidebarOpen = false"
    />

    <!-- Obsidian × Linear Left Workspace Rail -->
    <aside
      class="fixed inset-y-0 left-0 z-50 w-[232px] shrink-0 border-r border-white/[0.07] bg-[#141416] flex flex-col transition-transform duration-150 lg:sticky lg:top-0 lg:h-screen lg:translate-x-0"
      :class="mobileSidebarOpen ? 'translate-x-0' : '-translate-x-full'"
    >
      <!-- Workspace Header -->
      <div class="h-12 px-3.5 border-b border-white/[0.06] flex items-center justify-between">
        <div class="flex items-center gap-2 min-w-0">
          <div class="flex h-6 w-6 shrink-0 items-center justify-center rounded-md border border-white/[0.12] bg-[#1C1C20] text-[#ECECEF]">
            <Command class="h-3.5 w-3.5 text-[#9D8DF8]" />
          </div>
          <span class="text-[13px] font-semibold tracking-tight text-[#ECECEF] truncate">ProofPilot 砺知</span>
          <span class="font-mono text-[10px] text-[#71717A] border border-white/[0.08] rounded px-1 py-0.2">2.0</span>
        </div>
        <button
          @click="mobileSidebarOpen = false"
          class="lg:hidden rounded p-1 text-[#71717A] hover:text-[#ECECEF] cursor-pointer"
        >
          <X class="h-4 w-4" />
        </button>
      </div>

      <!-- Grouped Navigation -->
      <nav class="flex-1 overflow-y-auto px-2 py-3 space-y-5">
        <div v-for="group in navGroups" :key="group.id" class="space-y-0.5">
          <div class="px-2.5 pb-1 text-[10px] font-medium tracking-wider text-[#63636C]">
            {{ group.label }}
          </div>
          <button
            v-for="item in navItems.filter((n) => n.group === group.id)"
            :key="item.id"
            @click="selectTab(item.id)"
            class="group w-full flex items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-[13px] transition-colors cursor-pointer"
            :class="
              activeTab === item.id
                ? 'bg-white/[0.07] text-[#ECECEF] font-medium'
                : 'text-[#9A9AA3] hover:bg-white/[0.035] hover:text-[#ECECEF]'
            "
          >
            <span class="flex items-center gap-2.5 min-w-0">
              <component
                :is="item.icon"
                class="h-3.5 w-3.5 shrink-0 transition-colors"
                :class="activeTab === item.id ? 'text-[#9D8DF8]' : 'text-[#63636C] group-hover:text-[#9A9AA3]'"
              />
              <span class="truncate">{{ item.label }}</span>
            </span>
            <span class="flex items-center gap-1.5 shrink-0">
              <span
                v-if="item.id === 'labs' && passedLabIds.length > 0"
                class="font-mono text-[10px] tabular-nums text-[#34D399]"
              >
                {{ passedLabIds.length }}/16
              </span>
              <span
                v-else-if="item.id === 'counterfactual' && scanResult?.counterfactual_probes?.length"
                class="font-mono text-[10px] tabular-nums text-[#71717A]"
              >
                {{ scanResult.counterfactual_probes.length }}
              </span>
              <kbd class="kbd-cap hidden sm:inline-block">{{ item.keyHint }}</kbd>
            </span>
          </button>
        </div>
      </nav>

      <!-- Bottom Runtime Telemetry -->
      <div class="border-t border-white/[0.06] p-3 space-y-2 text-[11px]">
        <button
          @click="traceDrawerOpen = true"
          class="w-full flex items-center justify-between rounded-md border border-white/[0.07] bg-[#19191C] px-2.5 py-1.5 text-[#9A9AA3] hover:border-white/[0.14] hover:text-[#ECECEF] transition cursor-pointer"
        >
          <span class="flex items-center gap-1.5">
            <Activity class="h-3.5 w-3.5 text-[#9D8DF8]" />
            <span>openJiuwen Trace</span>
          </span>
          <span class="font-mono text-[10px] tabular-nums text-[#71717A]">
            {{ latestTrace.length > 0 ? `${latestTrace.length} 步 · ${totalTraceMs}ms` : '就绪' }}
          </span>
        </button>

        <div class="px-1 space-y-1 text-[11px] text-[#71717A]">
          <div v-if="systemStatus" class="flex items-center justify-between font-mono">
            <span class="flex items-center gap-1.5">
              <span class="h-1.5 w-1.5 rounded-full bg-[#34D399]"></span>
              <span>{{ systemStatus.database.toUpperCase() }}</span>
            </span>
            <span>{{ systemStatus.sandbox_mode }} sandbox</span>
          </div>
          <div v-if="systemStatus?.llm_configured" class="truncate font-mono text-[10px] text-[#63636C]" :title="systemStatus.llm_model || ''">
            LLM · {{ systemStatus.llm_model }}
          </div>
          <div class="text-[10px] text-[#52525B]">Apache-2.0 · Powered by openJiuwen</div>
        </div>
      </div>
    </aside>

    <!-- Main Workbench Column -->
    <div class="flex-1 min-w-0 flex flex-col">
      <!-- Slim Linear Top Breadcrumb Bar (48px) -->
      <header class="sticky top-0 z-30 h-12 border-b border-white/[0.07] bg-[#0E0E10]/90 backdrop-blur-md px-4 lg:px-6 flex items-center justify-between gap-3">
        <div class="flex items-center gap-2 min-w-0 text-[13px]">
          <button
            @click="mobileSidebarOpen = true"
            class="lg:hidden rounded-md border border-white/[0.08] p-1 text-[#9A9AA3] hover:text-[#ECECEF] cursor-pointer"
          >
            <PanelLeft class="h-4 w-4" />
          </button>
          <span class="text-[#71717A] hidden sm:inline">ProofPilot</span>
          <ChevronRight class="h-3.5 w-3.5 text-[#52525B] hidden sm:inline" />
          <span class="font-medium text-[#ECECEF] truncate">{{ currentNav.label }}</span>

          <span
            v-if="scanResult"
            class="hidden md:inline-flex items-center gap-1.5 ml-2 rounded-md border border-white/[0.07] bg-[#161618] px-2 py-0.5 font-mono text-[11px] text-[#9A9AA3]"
          >
            <GitCommit class="h-3 w-3 text-[#71717A]" />
            <span class="truncate max-w-[180px]">{{ scanResult.repository }}</span>
            <span class="text-[#52525B]">{{ scanResult.commit.slice(0, 7) }}</span>
          </span>
        </div>

        <div class="flex items-center gap-2 text-[11px]">
          <span class="hidden xl:inline-flex items-center gap-1 text-[#63636C] mr-1">
            快捷键 <kbd class="kbd-cap">1</kbd>–<kbd class="kbd-cap">7</kbd> 切换 · <kbd class="kbd-cap">T</kbd> 轨迹
          </span>
          <button
            @click="traceDrawerOpen = !traceDrawerOpen"
            class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.08] bg-[#161618] px-2.5 py-1 font-mono text-[11px] text-[#A1A1AA] hover:border-white/[0.16] hover:text-[#ECECEF] transition cursor-pointer"
          >
            <Activity class="h-3 w-3 text-[#9D8DF8]" />
            <span>Trace</span>
            <span v-if="latestTrace.length > 0" class="tabular-nums text-[#ECECEF]">
              {{ latestTrace.length }} · {{ totalTraceMs }}ms
            </span>
          </button>
        </div>
      </header>

      <!-- Workspace Canvas -->
      <main class="flex-1 w-full max-w-[1280px] mx-auto px-4 py-6 lg:px-8">
        <QuickScanView
          v-if="activeTab === 'quickscan'"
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
          :initial-index="activeProbeIdx"
          :passed-probes="passedProbes"
          @navigate="handleNavigate"
          @state-updated="refreshStudioState"
        />
        <BoraCockpitView
          v-else-if="activeTab === 'bora'"
          :mission-id="missionId"
          @navigate="handleNavigate"
        />
        <MiniAgentLabView
          v-else-if="activeTab === 'labs'"
          :mission-id="missionId"
          :passed-lab-ids="passedLabIds"
          @state-updated="refreshStudioState()"
          @navigate="handleNavigate"
        />
        <ReferenceCompareView
          v-else-if="activeTab === 'reference'"
          :mission-id="missionId"
          :user-evidence="userEvidenceList"
          @state-updated="refreshStudioState"
        />
        <ReportView
          v-else-if="activeTab === 'report'"
          :mission-id="missionId"
          @navigate="handleNavigate"
        />
      </main>
    </div>

    <!-- Linear-style Right Inspector Drawer: openJiuwen Live Workflow Trace -->
    <div
      v-if="traceDrawerOpen"
      class="fixed inset-0 z-50 flex justify-end bg-black/50"
      @click.self="traceDrawerOpen = false"
    >
      <aside class="w-full max-w-[420px] border-l border-white/[0.08] bg-[#141416] flex flex-col h-full">
        <div class="h-12 px-4 border-b border-white/[0.07] flex items-center justify-between">
          <div class="flex items-center gap-2">
            <Activity class="h-3.5 w-3.5 text-[#9D8DF8]" />
            <span class="text-[13px] font-medium text-[#ECECEF]">openJiuwen Workflow Trace</span>
          </div>
          <button
            @click="traceDrawerOpen = false"
            class="rounded-md p-1 text-[#71717A] hover:bg-white/[0.06] hover:text-[#ECECEF] cursor-pointer"
          >
            <X class="h-4 w-4" />
          </button>
        </div>

        <div class="flex-1 overflow-y-auto p-4 space-y-3">
          <div v-if="!latestTrace.length" class="rounded-lg border border-white/[0.07] bg-[#18181B] p-4 text-xs text-[#71717A] leading-relaxed">
            暂无执行轨迹。触发「60 秒极速体检」、「反事实 Diff 面试」或「openJiuwen 对照」后，此处将实时记录每个编排节点的引擎与毫秒耗时。
          </div>

          <template v-else>
            <div class="flex items-center justify-between rounded-md border border-white/[0.07] bg-[#18181B] px-3 py-2 text-xs">
              <span class="text-[#9A9AA3]">最近一次工作流执行</span>
              <span class="font-mono tabular-nums text-[#ECECEF]">{{ latestTrace.length }} 节点 · {{ totalTraceMs }}ms</span>
            </div>

            <div class="divide-y divide-white/[0.06] rounded-lg border border-white/[0.08] bg-[#161618]">
              <div v-for="(step, idx) in latestTrace" :key="`${step.node}-${idx}`" class="p-3.5 space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <div class="flex items-center gap-2 min-w-0">
                    <CheckCircle2 class="h-3.5 w-3.5 text-[#34D399] shrink-0" />
                    <span class="font-mono text-xs font-medium text-[#ECECEF] truncate">{{ idx + 1 }}. {{ step.node }}</span>
                  </div>
                  <span class="inline-flex items-center gap-1 font-mono text-[11px] tabular-nums text-[#71717A] shrink-0">
                    <Clock class="h-3 w-3" />
                    {{ step.duration_ms }}ms
                  </span>
                </div>
                <div class="flex items-center gap-1.5 text-[10px] font-mono">
                  <span class="rounded border border-white/[0.08] bg-white/[0.03] px-1.5 py-0.5 text-[#9A9AA3]">
                    {{ step.engine }}
                  </span>
                  <span class="rounded border border-white/[0.08] bg-white/[0.03] px-1.5 py-0.5 text-[#34D399]">
                    {{ step.status }}
                  </span>
                </div>
                <p class="text-[11px] leading-relaxed text-[#9A9AA3]">{{ step.detail }}</p>
              </div>
            </div>
          </template>
        </div>
      </aside>
    </div>
  </div>
</template>
