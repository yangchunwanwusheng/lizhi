<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import {
  Sparkles,
  GitCompare,
  Network,
  Compass,
  FlaskConical,
  Layers,
  ShieldCheck,
  TerminalSquare,
  FileCheck2,
  Activity,
  X,
  CheckCircle2,
  Clock,
} from 'lucide-vue-next'
import { api, type QuickScanResult, type WorkflowTraceStep, type EvidenceSpan } from './api'
import QuickScanView from './components/QuickScanView.vue'
import CounterfactualView from './components/CounterfactualView.vue'
import EvidenceGraphView from './components/EvidenceGraphView.vue'
import BoraCockpitView from './components/BoraCockpitView.vue'
import MiniAgentLabView from './components/MiniAgentLabView.vue'
import ReferenceCompareView from './components/ReferenceCompareView.vue'
import ReportView from './components/ReportView.vue'

type TabId = 'quickscan' | 'counterfactual' | 'graph' | 'bora' | 'labs' | 'reference' | 'report'

const activeTab = ref<TabId>('quickscan')
const scanResult = ref<QuickScanResult | null>(null)
const activeProbeIdx = ref(0)
const missionId = ref('')
const passedLabIds = ref<string[]>([])
const passedProbes = ref<string[]>([])
const latestTrace = ref<WorkflowTraceStep[]>([])
const traceDrawerOpen = ref(false)
const systemStatus = ref<{ database: string; llm_configured: boolean; llm_model: string | null; sandbox_mode: string } | null>(null)

const navItems: { id: TabId; label: string; sub: string; icon: any }[] = [
  { id: 'quickscan', label: '60 秒极速体检', sub: 'AST 双语取证', icon: Sparkles },
  { id: 'counterfactual', label: '反事实 Diff 面试', sub: '2-Stage Critic', icon: GitCompare },
  { id: 'graph', label: '证据链图谱', sub: 'Claim-Code 图', icon: Network },
  { id: 'bora', label: 'BORA 3.0 驾驶舱', sub: 'SPRT · Memory', icon: Compass },
  { id: 'labs', label: 'Mini-Agent 实验台', sub: '4×4 真沙盒', icon: FlaskConical },
  { id: 'reference', label: 'openJiuwen 对照', sub: '双栏源码对比', icon: Layers },
  { id: 'report', label: '能力与改写报告', sub: '简历改写 · 导出', icon: FileCheck2 },
]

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

async function refreshStudioState(overrideTrace?: WorkflowTraceStep[]) {
  if (overrideTrace && overrideTrace.length > 0) {
    latestTrace.value = overrideTrace
  }
  if (!missionId.value) return
  try {
    const st = await api.getStudioState(missionId.value)
    if (st.scan_result) {
      if (scanResult.value && scanResult.value.repository === st.scan_result.repository) {
        // 就地更新证据图谱节点消绿状态，避免替换整个数组打断正在进行的多轮反事实面试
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
    // 访客 60 秒体检即使在后端冷启动中也可重试
  }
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
}
</script>

<template>
  <div class="min-h-screen bg-[#090C12] text-slate-100 flex flex-col">
    <!-- Top Glass Navbar -->
    <header class="sticky top-0 z-30 border-b border-slate-800/80 bg-[#090C12]/85 backdrop-blur-xl">
      <div class="mx-auto flex max-w-[1440px] items-center justify-between px-4 py-3 lg:px-6">
        <div class="flex items-center gap-3">
          <div class="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-cyan-400 shadow-lg shadow-indigo-500/25">
            <TerminalSquare class="h-5 w-5 text-slate-950" />
          </div>
          <div>
            <div class="flex items-center gap-2">
              <span class="text-sm font-bold tracking-tight text-white">ProofPilot 砺知</span>
              <span class="rounded-md border border-indigo-500/40 bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-300">
                v2.0 · Apache-2.0
              </span>
            </div>
            <p class="text-[11px] text-slate-400">Powered by openJiuwen · 证据驱动的工程能力穿透与自适应认证智能体</p>
          </div>
        </div>

        <div class="flex items-center gap-2 text-[11px] font-mono">
          <button
            @click="traceDrawerOpen = !traceDrawerOpen"
            class="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 transition cursor-pointer"
            :class="
              latestTrace.length > 0
                ? 'border-indigo-400/40 bg-indigo-500/15 text-indigo-200 hover:bg-indigo-500/25'
                : 'border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200'
            "
          >
            <Activity class="h-3.5 w-3.5 text-cyan-400" />
            <span>openJiuwen Trace</span>
            <span v-if="latestTrace.length > 0" class="rounded bg-black/40 px-1.5 py-0.2 text-[10px] text-cyan-300">
              {{ latestTrace.length }} 步 · {{ totalTraceMs }}ms
            </span>
          </button>

          <span
            v-if="systemStatus"
            class="hidden lg:inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-300"
          >
            <span class="h-1.5 w-1.5 rounded-full bg-emerald-400"></span>
            {{ systemStatus.database.toUpperCase() }} · {{ systemStatus.sandbox_mode }} 沙盒
          </span>
          <span
            v-if="systemStatus?.llm_configured"
            class="hidden md:inline-flex items-center gap-1.5 rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-1 text-cyan-300"
          >
            <ShieldCheck class="h-3 w-3" />
            {{ systemStatus.llm_model }}
          </span>
        </div>
      </div>

      <!-- Module Tabs Bar -->
      <div class="mx-auto max-w-[1440px] px-4 lg:px-6 overflow-x-auto">
        <nav class="flex items-center gap-1 pb-2">
          <button
            v-for="item in navItems"
            :key="item.id"
            @click="activeTab = item.id"
            class="group flex shrink-0 items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-xs font-medium transition cursor-pointer"
            :class="
              activeTab === item.id
                ? 'bg-indigo-500/15 text-white border border-indigo-500/40 shadow-sm'
                : 'text-slate-400 border border-transparent hover:bg-slate-800/60 hover:text-slate-200'
            "
          >
            <component
              :is="item.icon"
              class="h-3.5 w-3.5 transition"
              :class="activeTab === item.id ? 'text-cyan-400' : 'text-slate-500 group-hover:text-slate-300'"
            />
            <span>{{ item.label }}</span>
            <span class="hidden 2xl:inline text-[10px] font-mono text-slate-500">{{ item.sub }}</span>
          </button>
        </nav>
      </div>
    </header>

    <!-- Main Workspace Canvas -->
    <main class="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 lg:px-6">
      <QuickScanView
        v-if="activeTab === 'quickscan'"
        :scan-result="scanResult"
        :mission-id="missionId"
        @scanned="handleScanned"
        @open-probe="handleOpenProbe"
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
      <EvidenceGraphView
        v-else-if="activeTab === 'graph'"
        :nodes="scanResult?.evidence_graph.nodes || []"
        :edges="scanResult?.evidence_graph.edges || []"
        @open-probe-by-id="handleOpenProbeById"
        @navigate="handleNavigate"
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

    <!-- openJiuwen Live Workflow Trace Slide-Over Drawer -->
    <div
      v-if="traceDrawerOpen"
      class="fixed inset-0 z-50 flex justify-end bg-black/50 backdrop-blur-xs"
      @click.self="traceDrawerOpen = false"
    >
      <aside class="w-full max-w-md border-l border-slate-800 bg-[#0D111A] p-5 shadow-2xl flex flex-col gap-4 overflow-y-auto">
        <div class="flex items-center justify-between border-b border-slate-800 pb-3">
          <div class="flex items-center gap-2">
            <Activity class="h-4 w-4 text-cyan-400" />
            <div>
              <h3 class="text-sm font-bold text-white">openJiuwen Live Workflow Trace</h3>
              <p class="text-[11px] text-slate-400">实时展示编排节点、独立 Critic 审查与确定性闭环耗时</p>
            </div>
          </div>
          <button
            @click="traceDrawerOpen = false"
            class="rounded-lg border border-slate-700 p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
          >
            <X class="h-4 w-4" />
          </button>
        </div>

        <div v-if="!latestTrace.length" class="rounded-xl border border-slate-800 bg-[#101521] p-4 text-xs text-slate-400">
          暂无执行轨迹。运行「60 秒极速体检」、「反事实 Diff 面试」或「openJiuwen 架构对照」后，此处将实时记录每个编排节点的引擎类型、状态与毫秒耗时。
        </div>

        <div v-else class="space-y-3">
          <div class="flex items-center justify-between rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-3.5 py-2 text-xs">
            <span class="text-indigo-200 font-medium">最近一次工作流执行</span>
            <span class="font-mono text-cyan-300">{{ latestTrace.length }} 节点 · 总计 {{ totalTraceMs }}ms</span>
          </div>

          <div
            v-for="(step, idx) in latestTrace"
            :key="`${step.node}-${idx}`"
            class="rounded-xl border border-slate-800 bg-[#101521] p-3.5 space-y-1.5"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2">
                <CheckCircle2 class="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                <span class="font-mono text-xs font-semibold text-white">{{ idx + 1 }}. {{ step.node }}</span>
              </div>
              <span class="inline-flex items-center gap-1 font-mono text-[11px] text-slate-400">
                <Clock class="h-3 w-3" />
                {{ step.duration_ms }}ms
              </span>
            </div>
            <div class="flex items-center gap-2 text-[10px]">
              <span class="rounded border border-cyan-500/30 bg-cyan-500/10 px-1.5 py-0.5 font-mono text-cyan-300">
                {{ step.engine }}
              </span>
              <span class="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-emerald-300">
                {{ step.status }}
              </span>
            </div>
            <p class="text-[11px] leading-relaxed text-slate-300">{{ step.detail }}</p>
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>
