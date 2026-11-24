<script setup lang="ts">
import { ref, onMounted } from 'vue'
import {
  Compass,
  Brain,
  Trash2,
  Plus,
  Clock,
  Cpu,
  PlayCircle,
  CheckCircle2,
  AlertCircle,
  ShieldCheck,
  Loader2,
  RefreshCw,
} from 'lucide-vue-next'
import { api, type BoraCockpitData, type MemoryItem } from '../api'

const props = defineProps<{
  missionId: string
}>()

const emit = defineEmits<{
  (e: 'navigate', tab: string): void
}>()

const cockpit = ref<BoraCockpitData | null>(null)
const memories = ref<MemoryItem[]>([])
const loading = ref(false)
const newMemCategory = ref('correction')
const newMemContent = ref('')
const savingMem = ref(false)

async function refresh() {
  if (!props.missionId) return
  loading.value = true
  try {
    const [b, m] = await Promise.all([api.getBoraCockpit(props.missionId), api.listMemories(props.missionId)])
    cockpit.value = b
    memories.value = m.memories
  } finally {
    loading.value = false
  }
}

onMounted(refresh)

async function submitMemory() {
  if (!props.missionId || !newMemContent.value.trim()) return
  savingMem.value = true
  try {
    await api.addMemory(props.missionId, newMemCategory.value, newMemContent.value.trim())
    newMemContent.value = ''
    await refresh()
  } finally {
    savingMem.value = false
  }
}

async function handleForget(id: string) {
  if (!props.missionId) return
  await api.forgetMemory(props.missionId, id)
  await refresh()
}

const statusMeta: Record<string, { label: string; cls: string }> = {
  certified: { label: '独立认证通过', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
  needs_remediation: { label: '需先修补强', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/40' },
  in_progress: { label: '观测收敛中', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40' },
  unobserved: { label: '尚未观测', cls: 'bg-slate-700/40 text-slate-400 border-slate-700' },
}
</script>

<template>
  <div class="space-y-6">
    <!-- Top Header + Budget Pills -->
    <div class="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-800 bg-[#101521] p-5">
      <div class="space-y-1">
        <div class="flex items-center gap-2">
          <Compass class="h-5 w-5 text-cyan-400" />
          <h2 class="text-lg font-bold text-white">BORA 3.0 · 抗污染双轨认证与多预算最优决策驾驶舱</h2>
        </div>
        <p class="text-xs text-slate-400">
          8 域先修依赖图 (DAG) + 成长轨 / SPRT 抗污染独立认证轨分离 (FCR ≤ 0.10) + 预期信息价值 / 多维成本比 (VoI / Cost)
        </p>
      </div>
      <div v-if="cockpit" class="flex flex-wrap items-center gap-2.5 text-xs font-mono">
        <span class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200">
          <Clock class="h-3.5 w-3.5 text-cyan-400" />
          剩余 {{ cockpit.budget_remaining.minutes }} min
        </span>
        <span class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200">
          <Cpu class="h-3.5 w-3.5 text-indigo-400" />
          {{ cockpit.budget_remaining.tokens.toLocaleString() }} tokens
        </span>
        <span class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200">
          <PlayCircle class="h-3.5 w-3.5 text-emerald-400" />
          沙盒 {{ cockpit.budget_remaining.executions }} 次
        </span>
        <button @click="refresh" class="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:bg-slate-800 cursor-pointer">
          <RefreshCw class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" />
        </button>
      </div>
    </div>

    <div v-if="loading && !cockpit" class="flex items-center justify-center py-16 text-slate-400">
      <Loader2 class="h-6 w-6 animate-spin mr-2" /> 正在计算 DAG-VoI 决策...
    </div>

    <template v-else-if="cockpit">
      <!-- Optimal Next Action Hero -->
      <div
        v-if="cockpit.selected"
        class="rounded-2xl border border-indigo-500/35 bg-gradient-to-r from-indigo-500/15 via-[#101521] to-cyan-500/10 p-5"
      >
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="space-y-2 max-w-2xl">
            <div class="flex items-center gap-2 text-xs font-semibold text-cyan-300">
              <span class="rounded bg-cyan-500/20 px-2 py-0.5 font-mono">VoI/Cost 最优推荐</span>
              <span class="font-mono text-slate-400">Score {{ cockpit.selected.score }} · VoI {{ cockpit.selected.voi }}</span>
            </div>
            <h3 class="text-base font-bold text-white">{{ cockpit.selected.title }}</h3>
            <p class="text-xs leading-relaxed text-slate-300">{{ cockpit.selected.reason }}</p>
          </div>
          <button
            @click="emit('navigate', cockpit.selected.action_type === 'reference_compare' ? 'reference' : 'labs')"
            class="shrink-0 rounded-xl bg-indigo-500 px-4 py-2.5 text-xs font-semibold text-white shadow-lg shadow-indigo-500/20 hover:bg-indigo-400 cursor-pointer"
          >
            立即执行该行动 ({{ cockpit.selected.minutes }} min)
          </button>
        </div>

        <div v-if="cockpit.alternatives.length" class="mt-4 pt-3 border-t border-slate-800/80 flex flex-wrap items-center gap-2">
          <span class="text-[11px] text-slate-500">备选路径：</span>
          <span
            v-for="alt in cockpit.alternatives"
            :key="alt.action_id"
            class="rounded-lg border border-slate-700/80 bg-slate-900/70 px-2.5 py-1 text-[11px] text-slate-300"
          >
            {{ alt.title }} <span class="font-mono text-slate-500">({{ alt.score }})</span>
          </span>
        </div>
      </div>

      <!-- 8-Domain Dual-Track Mastery Matrix -->
      <div class="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
        <div
          v-for="track in Object.values(cockpit.skill_tracks)"
          :key="track.skill_id"
          class="rounded-2xl border border-slate-800/90 bg-[#101521] p-4 space-y-3"
        >
          <div class="flex items-start justify-between gap-2">
            <div>
              <h4 class="text-sm font-semibold text-white">{{ track.label }}</h4>
              <span class="text-[11px] font-mono text-slate-500">DAG 杠杆 ×{{ track.dag_leverage }}</span>
            </div>
            <span
              class="shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold"
              :class="statusMeta[track.status]?.cls"
            >
              {{ statusMeta[track.status]?.label }}
            </span>
          </div>

          <!-- Coaching Track Bar -->
          <div class="space-y-1">
            <div class="flex justify-between text-[11px]">
              <span class="text-slate-400">成长轨 (训练与追问)</span>
              <span class="font-mono text-cyan-300">{{ Math.round(track.coaching_score * 100) }}%</span>
            </div>
            <div class="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
              <div
                class="h-full rounded-full bg-gradient-to-r from-indigo-500 to-cyan-400 transition-all"
                :style="{ width: `${Math.round(track.coaching_score * 100)}%` }"
              ></div>
            </div>
          </div>

          <!-- Certification Track (SPRT Credible Interval) -->
          <div class="space-y-1">
            <div class="flex justify-between text-[11px]">
              <span class="text-slate-400">认证轨 (零污染 90% CI)</span>
              <span class="font-mono text-emerald-300">
                [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
              </span>
            </div>
            <div class="relative h-2 w-full rounded-full bg-slate-800/90 overflow-hidden">
              <div
                class="absolute top-0 bottom-0 rounded-full bg-emerald-500/60 border border-emerald-400"
                :style="{
                  left: `${Math.round(track.cert_ci[0] * 100)}%`,
                  width: `${Math.max(4, Math.round((track.cert_ci[1] - track.cert_ci[0]) * 100))}%`,
                }"
              ></div>
            </div>
            <div class="flex justify-between text-[10px] font-mono text-slate-500 pt-0.5">
              <span>独立 {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}</span>
              <span>SPRT {{ track.sprt_llr >= 0 ? '+' : '' }}{{ track.sprt_llr }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- openJiuwen Agent Memory Governance Panel -->
      <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <Brain class="h-4 w-4 text-purple-400" />
            <h3 class="text-sm font-semibold text-white">openJiuwen Agent Memory · 任务内纠偏与遗忘治理</h3>
          </div>
          <span class="text-[11px] font-mono text-slate-500">与客观认证账本严格隔离 · 随时可一键遗忘</span>
        </div>

        <div class="flex flex-col gap-2 sm:flex-row">
          <select
            v-model="newMemCategory"
            class="rounded-xl border border-slate-700 bg-[#090C12] px-3 py-2 text-xs text-slate-200 focus:border-purple-500 focus:outline-none"
          >
            <option value="correction">背景纠偏</option>
            <option value="weakness">薄弱点备注</option>
            <option value="preference">面试偏好</option>
          </select>
          <input
            v-model="newMemContent"
            placeholder="例如：缓存模块由队友编写，我主要负责幂等队列与工具权限路由..."
            class="flex-1 rounded-xl border border-slate-700 bg-[#090C12] px-3.5 py-2 text-xs text-slate-100 placeholder-slate-500 focus:border-purple-500 focus:outline-none"
          />
          <button
            @click="submitMemory"
            :disabled="savingMem || !newMemContent.trim()"
            class="inline-flex items-center justify-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500 disabled:opacity-50 cursor-pointer"
          >
            <Plus class="h-3.5 w-3.5" />
            <span>写入记忆</span>
          </button>
        </div>

        <div v-if="memories.length" class="space-y-2">
          <div
            v-for="m in memories"
            :key="m.id"
            class="flex items-center justify-between gap-3 rounded-xl border border-slate-800 bg-[#090C12] px-3.5 py-2.5"
          >
            <div class="space-y-0.5 min-w-0">
              <div class="flex items-center gap-2 text-[11px]">
                <span class="rounded bg-purple-500/15 px-1.5 py-0.5 font-mono text-purple-300">{{ m.category }}</span>
                <span class="font-mono text-slate-500">{{ m.backend }}</span>
              </div>
              <p class="text-xs text-slate-200">{{ m.content }}</p>
            </div>
            <button
              @click="handleForget(m.id)"
              class="inline-flex shrink-0 items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-300 hover:bg-rose-500/20 cursor-pointer"
            >
              <Trash2 class="h-3 w-3" />
              <span>遗忘</span>
            </button>
          </div>
        </div>
        <p v-else class="text-xs text-slate-500">当前暂无任务内记忆条目。你可以在面试中随时写入纠偏说明，AI 会在下轮追问自动采纳。</p>
      </div>
    </template>
  </div>
</template>
