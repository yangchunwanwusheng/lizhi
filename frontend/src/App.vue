<script setup lang="ts">
import { ref, onMounted } from 'vue'
import {
  Sparkles,
  GitCompare,
  Network,
  Compass,
  FlaskConical,
  Layers,
  ShieldCheck,
  TerminalSquare,
} from 'lucide-vue-next'
import { api, type QuickScanResult } from './api'
import QuickScanView from './components/QuickScanView.vue'
import CounterfactualView from './components/CounterfactualView.vue'
import EvidenceGraphView from './components/EvidenceGraphView.vue'
import BoraCockpitView from './components/BoraCockpitView.vue'
import MiniAgentLabView from './components/MiniAgentLabView.vue'
import ReferenceCompareView from './components/ReferenceCompareView.vue'

type TabId = 'quickscan' | 'counterfactual' | 'graph' | 'bora' | 'labs' | 'reference'

const activeTab = ref<TabId>('quickscan')
const scanResult = ref<QuickScanResult | null>(null)
const activeProbeIdx = ref(0)
const missionId = ref('')
const systemStatus = ref<{ database: string; llm_configured: boolean; llm_model: string | null; sandbox_mode: string } | null>(null)

const navItems: { id: TabId; label: string; sub: string; icon: any }[] = [
  { id: 'quickscan', label: '60 秒极速体检', sub: 'AST 双语取证', icon: Sparkles },
  { id: 'counterfactual', label: '反事实 Diff 面试', sub: 'Critic-Verifier', icon: GitCompare },
  { id: 'graph', label: '证据链图谱', sub: 'Claim-Code 图', icon: Network },
  { id: 'bora', label: 'BORA 3.0 驾驶舱', sub: 'SPRT · Memory', icon: Compass },
  { id: 'labs', label: 'Mini-Agent 实验台', sub: 'Python 真沙盒', icon: FlaskConical },
  { id: 'reference', label: 'openJiuwen 标杆对照', sub: 'JiuwenSwarm', icon: Layers },
]

onMounted(async () => {
  try {
    systemStatus.value = await api.ready()
    // 自动初始化体验身份与默认 Agent 准备任务，保证 BORA 3.0 & Memory 开箱即用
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
  } catch {
    // 访客 60 秒体检即使在后端冷启动中也可重试
  }
})

function handleScanned(res: QuickScanResult) {
  scanResult.value = res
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

        <div class="hidden md:flex items-center gap-2.5 text-[11px] font-mono">
          <span v-if="systemStatus" class="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-300">
            <span class="h-1.5 w-1.5 rounded-full bg-emerald-400"></span>
            {{ systemStatus.database.toUpperCase() }} · {{ systemStatus.sandbox_mode }} 沙盒
          </span>
          <span
            v-if="systemStatus?.llm_configured"
            class="inline-flex items-center gap-1.5 rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-1 text-cyan-300"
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
            class="group flex shrink-0 items-center gap-2 rounded-xl px-3.5 py-2 text-xs font-medium transition cursor-pointer"
            :class="
              activeTab === item.id
                ? 'bg-indigo-500/15 text-white border border-indigo-500/40 shadow-sm'
                : 'text-slate-400 border border-transparent hover:bg-slate-800/60 hover:text-slate-200'
            "
          >
            <component
              :is="item.icon"
              class="h-4 w-4 transition"
              :class="activeTab === item.id ? 'text-cyan-400' : 'text-slate-500 group-hover:text-slate-300'"
            />
            <span>{{ item.label }}</span>
            <span class="hidden xl:inline text-[10px] font-mono text-slate-500">{{ item.sub }}</span>
          </button>
        </nav>
      </div>
    </header>

    <!-- Main Workspace Canvas -->
    <main class="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 lg:px-6">
      <QuickScanView
        v-if="activeTab === 'quickscan'"
        :scan-result="scanResult"
        @scanned="handleScanned"
        @open-probe="handleOpenProbe"
        @navigate="handleNavigate"
      />
      <CounterfactualView
        v-else-if="activeTab === 'counterfactual'"
        :probes="scanResult?.counterfactual_probes || []"
        :initial-index="activeProbeIdx"
        @navigate="handleNavigate"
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
      <MiniAgentLabView v-else-if="activeTab === 'labs'" />
      <ReferenceCompareView v-else-if="activeTab === 'reference'" />
    </main>
  </div>
</template>
