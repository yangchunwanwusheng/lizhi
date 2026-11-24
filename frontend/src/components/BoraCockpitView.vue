<script setup lang="ts">
import { ref, onMounted } from 'vue'
import {
  Brain,
  Trash2,
  Plus,
  Clock,
  Cpu,
  PlayCircle,
  Loader2,
  RefreshCw,
  ArrowRight,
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

const statusMeta: Record<string, { label: string; dot: string; text: string }> = {
  certified: { label: '独立认证通过', dot: 'bg-[#34D399]', text: 'text-[#6EE7B7]' },
  needs_remediation: { label: '需先修补强', dot: 'bg-[#F43F5E]', text: 'text-[#FDA4AF]' },
  in_progress: { label: '观测收敛中', dot: 'bg-[#EAB308]', text: 'text-[#FDE047]' },
  unobserved: { label: '尚未观测', dot: 'bg-[#52525B]', text: 'text-[#71717A]' },
}
</script>

<template>
  <div class="space-y-6">
    <!-- Linear Page Header + Budget Strip -->
    <div class="flex flex-wrap items-end justify-between gap-4 pb-4 border-b border-white/[0.07]">
      <div class="space-y-1">
        <h1 class="text-[19px] font-semibold tracking-tight text-[#ECECEF]">BORA 3.0 抗污染双轨驾驶舱</h1>
        <p class="text-[13px] text-[#8E8E98]">
          8 域先修依赖图 (DAG) · 成长轨与 Wald SPRT 独立认证轨分离 (FCR ≤ 0.10) · VoI / Cost 最优决策
        </p>
      </div>
      <div v-if="cockpit" class="flex flex-wrap items-center gap-2 text-xs font-mono tabular-nums">
        <span class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.08] bg-[#161618] px-2.5 py-1 text-[#D4D4D8]">
          <Clock class="h-3 w-3 text-[#71717A]" />
          {{ cockpit.budget_remaining.minutes }} min
        </span>
        <span class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.08] bg-[#161618] px-2.5 py-1 text-[#D4D4D8]">
          <Cpu class="h-3 w-3 text-[#71717A]" />
          {{ cockpit.budget_remaining.tokens.toLocaleString() }} tok
        </span>
        <span class="inline-flex items-center gap-1.5 rounded-md border border-white/[0.08] bg-[#161618] px-2.5 py-1 text-[#D4D4D8]">
          <PlayCircle class="h-3 w-3 text-[#71717A]" />
          {{ cockpit.budget_remaining.executions }} runs
        </span>
        <button @click="refresh" class="rounded-md border border-white/[0.08] bg-[#161618] p-1.5 text-[#9A9AA3] hover:text-[#ECECEF] cursor-pointer">
          <RefreshCw class="h-3.5 w-3.5" :class="{ 'animate-spin': loading }" />
        </button>
      </div>
    </div>

    <div v-if="loading && !cockpit" class="flex items-center justify-center py-16 text-xs text-[#71717A]">
      <Loader2 class="h-4 w-4 animate-spin mr-2" /> 正在计算 DAG-VoI 决策...
    </div>

    <template v-else-if="cockpit">
      <!-- Optimal Action Card (Flat Matte with Subtle Obsidian Violet Left Strip) -->
      <div
        v-if="cockpit.selected"
        class="rounded-lg border border-white/[0.09] border-l-2 border-l-[#9D8DF8] bg-[#161618] p-5 space-y-3"
      >
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="space-y-1.5 max-w-2xl">
            <div class="flex items-center gap-2 text-[11px] font-mono">
              <span class="text-[#9D8DF8] font-medium">VOI / COST OPTIMAL</span>
              <span class="text-[#52525B]">·</span>
              <span class="text-[#8E8E98] tabular-nums">Score {{ cockpit.selected.score }} · VoI {{ cockpit.selected.voi }}</span>
            </div>
            <h3 class="text-[15px] font-semibold text-[#ECECEF]">{{ cockpit.selected.title }}</h3>
            <p class="text-xs leading-relaxed text-[#9A9AA3]">{{ cockpit.selected.reason }}</p>
          </div>
          <button
            @click="emit('navigate', cockpit.selected.action_type === 'reference_compare' ? 'reference' : 'labs')"
            class="shrink-0 inline-flex items-center gap-1.5 rounded-md bg-[#ECECEF] px-3.5 py-2 text-xs font-semibold text-[#0E0E10] hover:bg-white transition cursor-pointer"
          >
            <span>执行推荐行动 ({{ cockpit.selected.minutes }}m)</span>
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
        </div>

        <div v-if="cockpit.alternatives.length" class="pt-3 border-t border-white/[0.06] flex flex-wrap items-center gap-1.5">
          <span class="text-[11px] text-[#63636C]">备选路径：</span>
          <span
            v-for="alt in cockpit.alternatives"
            :key="alt.action_id"
            class="rounded border border-white/[0.07] bg-[#121214] px-2 py-0.5 text-[11px] text-[#9A9AA3]"
          >
            {{ alt.title }} <span class="font-mono text-[#63636C] tabular-nums">({{ alt.score }})</span>
          </span>
        </div>
      </div>

      <!-- 8-Domain Dual-Track Grid -->
      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div
          v-for="track in Object.values(cockpit.skill_tracks)"
          :key="track.skill_id"
          class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 space-y-3"
        >
          <div class="flex items-start justify-between gap-2">
            <div>
              <h4 class="text-[13px] font-medium text-[#ECECEF]">{{ track.label }}</h4>
              <span class="text-[10px] font-mono text-[#63636C]">DAG ×{{ track.dag_leverage }}</span>
            </div>
            <span
              class="inline-flex shrink-0 items-center gap-1 rounded border border-white/[0.07] bg-[#1C1C20] px-1.5 py-0.5 text-[10px]"
              :class="statusMeta[track.status]?.text"
            >
              <span class="h-1.5 w-1.5 rounded-full" :class="statusMeta[track.status]?.dot"></span>
              {{ statusMeta[track.status]?.label }}
            </span>
          </div>

          <!-- Coaching Track -->
          <div class="space-y-1">
            <div class="flex justify-between text-[11px]">
              <span class="text-[#71717A]">成长轨</span>
              <span class="font-mono tabular-nums text-[#D4D4D8]">{{ Math.round(track.coaching_score * 100) }}%</span>
            </div>
            <div class="h-1 w-full rounded-full bg-white/[0.07] overflow-hidden">
              <div
                class="h-full rounded-full bg-[#9D8DF8] transition-all"
                :style="{ width: `${Math.round(track.coaching_score * 100)}%` }"
              ></div>
            </div>
          </div>

          <!-- Certification Track (90% CI) -->
          <div class="space-y-1">
            <div class="flex justify-between text-[11px]">
              <span class="text-[#71717A]">认证 90% CI</span>
              <span class="font-mono tabular-nums text-[#34D399]">
                [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
              </span>
            </div>
            <div class="relative h-1.5 w-full rounded-full bg-white/[0.07] overflow-hidden">
              <div
                class="absolute top-0 bottom-0 rounded-full bg-[#34D399]/75"
                :style="{
                  left: `${Math.round(track.cert_ci[0] * 100)}%`,
                  width: `${Math.max(4, Math.round((track.cert_ci[1] - track.cert_ci[0]) * 100))}%`,
                }"
              ></div>
            </div>
            <div class="flex justify-between text-[10px] font-mono tabular-nums text-[#63636C] pt-0.5">
              <span>独立 {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}</span>
              <span>LLR {{ track.sprt_llr >= 0 ? '+' : '' }}{{ track.sprt_llr }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- openJiuwen Agent Memory Governance -->
      <div class="rounded-lg border border-white/[0.08] bg-[#161618] p-5 space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <Brain class="h-4 w-4 text-[#9D8DF8]" />
            <h3 class="text-[13.5px] font-medium text-[#ECECEF]">openJiuwen Agent Memory · 任务内纠偏与遗忘治理</h3>
          </div>
          <span class="font-mono text-[10px] text-[#63636C]">与认证账本隔离 · 支持随时遗忘</span>
        </div>

        <div class="flex flex-col gap-2 sm:flex-row">
          <select
            v-model="newMemCategory"
            class="rounded-md border border-white/[0.08] bg-[#0B0B0D] px-3 py-2 text-xs text-[#D4D4D8] focus:border-[#7C6AF6]/70 focus:outline-none"
          >
            <option value="correction">背景纠偏</option>
            <option value="weakness">薄弱点备注</option>
            <option value="preference">面试偏好</option>
          </select>
          <input
            v-model="newMemContent"
            placeholder="例如：缓存模块由队友编写，我主要负责幂等队列与工具权限路由..."
            class="flex-1 rounded-md border border-white/[0.08] bg-[#0B0B0D] px-3 py-2 text-xs text-[#ECECEF] placeholder-[#52525B] focus:border-[#7C6AF6]/70 focus:outline-none"
          />
          <button
            @click="submitMemory"
            :disabled="savingMem || !newMemContent.trim()"
            class="inline-flex items-center justify-center gap-1.5 rounded-md bg-[#ECECEF] px-3.5 py-2 text-xs font-semibold text-[#0E0E10] hover:bg-white disabled:opacity-50 cursor-pointer"
          >
            <Plus class="h-3.5 w-3.5" />
            <span>写入记忆</span>
          </button>
        </div>

        <div v-if="memories.length" class="divide-y divide-white/[0.06] rounded-md border border-white/[0.07] bg-[#111113]">
          <div v-for="m in memories" :key="m.id" class="flex items-center justify-between gap-3 px-3.5 py-2.5">
            <div class="space-y-0.5 min-w-0">
              <div class="flex items-center gap-2 text-[10px] font-mono">
                <span class="rounded border border-white/[0.08] bg-[#1C1C20] px-1.5 py-0.2 text-[#C4B5FD]">{{ m.category }}</span>
                <span class="text-[#63636C]">{{ m.backend }}</span>
              </div>
              <p class="text-xs text-[#D4D4D8]">{{ m.content }}</p>
            </div>
            <button
              @click="handleForget(m.id)"
              class="inline-flex shrink-0 items-center gap-1 rounded-md border border-white/[0.08] bg-[#1C1C20] px-2 py-1 text-[11px] text-[#9A9AA3] hover:border-[#F43F5E]/40 hover:text-[#FDA4AF] cursor-pointer"
            >
              <Trash2 class="h-3 w-3" />
              <span>遗忘</span>
            </button>
          </div>
        </div>
        <p v-else class="text-xs text-[#63636C]">暂无任务内记忆条目。随时写入背景纠偏，AI 会在下轮反事实面试中自动采纳。</p>
      </div>
    </template>
  </div>
</template>
