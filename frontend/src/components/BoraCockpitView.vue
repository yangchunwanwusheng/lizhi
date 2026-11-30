<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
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
import { memoryBackendLabel, memoryCategoryLabel, trackStatusLabel } from '../i18n'

const props = defineProps<{
  missionId: string
}>()

const emit = defineEmits<{
  (e: 'open-item', tab: 'labs' | 'reference', id: string): void
}>()

const cockpit = ref<BoraCockpitData | null>(null)
const destination = computed(() => {
  const action = cockpit.value?.selected
  if (action?.action_type === 'reference_compare' && action.metadata?.card_id) {
    return { tab: 'reference', id: action.metadata.card_id } as const
  }
  if (action?.task_id && ['micro_lab', 'independent_retest'].includes(action.action_type)) {
    return { tab: 'labs', id: action.task_id } as const
  }
  return null
})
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
</script>

<template>
  <div class="px-5 py-6 lg:px-8">
    <div class="max-w-[1140px] mx-auto space-y-7">
      <!-- Page Header + Budget Strip -->
      <div class="flex flex-wrap items-end justify-between gap-4 pb-4 border-b border-white/[0.075]">
        <div class="space-y-1">
          <h1 class="text-[16px] font-semibold tracking-tight text-[#EAEAEF]">BORA 3.0 自适应决策与双轨账本</h1>
          <p class="text-[12.5px] text-[#70707C]">
            八项技能分别记录训练与独立复测结果，结合预期信息增益和成本推荐下一步。
          </p>
        </div>

        <div v-if="cockpit" class="flex flex-wrap items-center gap-3 text-[11.5px] text-[#9898A3] tabular-nums">
          <span class="inline-flex items-center gap-1.5">
            <Clock class="h-3.5 w-3.5 text-[#62626D]" />
            今日训练计划剩余 {{ cockpit.budget_remaining.minutes }} 分钟
          </span>
          <span class="text-[#32323A]">·</span>
          <span class="inline-flex items-center gap-1.5">
            <Cpu class="h-3.5 w-3.5 text-[#62626D]" />
            {{ cockpit.budget_remaining.tokens == null ? '词元余量待核' : cockpit.budget_remaining.tokens.toLocaleString() + ' 词元可用' }}
          </span>
          <span class="text-[#32323A]">·</span>
          <span class="inline-flex items-center gap-1.5">
            <PlayCircle class="h-3.5 w-3.5 text-[#62626D]" />
            沙盒剩余 {{ cockpit.budget_remaining.executions }} 次
          </span>
          <button
            @click="refresh"
            title="刷新决策状态"
            class="rounded-md btn-secondary p-1.5 cursor-pointer"
          >
            <RefreshCw class="h-3 w-3" :class="{ 'animate-spin': loading }" />
          </button>
        </div>
      </div>

      <div v-if="loading && !cockpit" class="flex items-center justify-center py-16 text-xs text-[#70707C]">
        <Loader2 class="h-4 w-4 animate-spin mr-2" /> 正在计算下一步建议…
      </div>

      <template v-else-if="cockpit">
        <p class="text-xs text-[#9898A3]">{{ cockpit.budget_day }}（上海时间）· 分钟按活动预计用时扣减。词元按账本和已保存的用量回执计算。</p>
        <!-- Optimal Action Callout (Obsidian Left-Border Specular Panel) -->
        <div
          v-if="cockpit.selected"
          class="rounded-md surface-elevated border-l-2 border-l-[#8B7CF6] p-4 space-y-3"
        >
          <div class="flex flex-wrap items-start justify-between gap-4">
            <div class="space-y-1 max-w-2xl">
              <div class="flex flex-wrap items-center gap-2 text-[11px]">
                <span class="font-medium text-[#8B7CF6]">本轮建议</span>
                <span class="text-[#4A4A55]">·</span>
                <span class="text-[#70707C] tabular-nums">
                  综合优先级 {{ cockpit.selected.score }} · 信息增益 {{ cockpit.selected.voi }}
                </span>
              </div>
              <h2 class="text-[14.5px] font-semibold text-[#EAEAEF]">{{ cockpit.selected.title }}</h2>
              <p class="text-[12.5px] leading-relaxed text-[#9898A3]">{{ cockpit.selected.reason }}</p>
            </div>
            <button
              v-if="destination"
              @click="emit('open-item', destination.tab, destination.id)"
              class="shrink-0 inline-flex items-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium cursor-pointer"
            >
              <span>立即执行（约 {{ cockpit.selected.minutes }} 分钟）</span>
              <ArrowRight class="h-3.5 w-3.5" />
            </button>
          </div>

          <div v-if="cockpit.alternatives.length" class="pt-2.5 border-t border-white/[0.06] flex flex-wrap items-center gap-2 text-[11px] text-[#70707C]">
            <span>备选路径：</span>
            <span
              v-for="alt in cockpit.alternatives"
              :key="alt.action_id"
              class="rounded border border-white/[0.06] bg-[#111113] px-2 py-0.5 text-[#9898A3]"
            >
              {{ alt.title }}（{{ alt.score }}）
            </span>
          </div>
        </div>

        <!-- Linear Precision 8-Domain Table with Micro Credible-Interval Rulers -->
        <p v-if="!cockpit.selected && cockpit.stop_reason" class="rounded-md surface-elevated p-4 text-sm">
          {{ cockpit.stop_reason }}
        </p>
        <section class="space-y-2.5">
          <div class="flex items-center justify-between text-xs">
            <h3 class="font-medium text-[#EAEAEF]">八维工程能力双轨进度</h3>
            <span class="text-[11px] text-[#62626D]">虚线刻度为 80% 独立认证参考线 · 训练辅助仅更新成长轨</span>
          </div>

          <div class="rounded-md border border-white/[0.075] bg-[#141417]/70 overflow-x-auto">
            <table class="w-full min-w-[780px] text-left text-[12px]">
              <thead>
                <tr class="border-b border-white/[0.07] bg-[#141417] text-[11px] text-[#70707C] whitespace-nowrap">
                  <th class="py-2.5 px-4 font-medium">工程能力域</th>
                  <th class="py-2.5 px-3 font-medium">依赖权重</th>
                  <th class="py-2.5 px-3 font-medium w-36">成长轨</th>
                  <th class="py-2.5 px-3 font-medium w-52">独立认证 90% 置信区间</th>
                  <th class="py-2.5 px-3 font-medium">洁净通过</th>
                  <th class="py-2.5 px-3 font-medium">序贯检验值</th>
                  <th class="py-2.5 px-4 font-medium">当前状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-white/[0.055]">
                <tr
                  v-for="track in Object.values(cockpit.skill_tracks)"
                  :key="track.skill_id"
                  class="hover:bg-white/[0.02] transition-colors whitespace-nowrap"
                >
                  <td class="py-3 px-4 font-medium text-[#EAEAEF]">{{ track.label }}</td>
                  <td class="py-3 px-3 font-mono text-[11px] tabular-nums text-[#70707C]">×{{ track.dag_leverage }}</td>
                  <td class="py-3 px-3">
                    <div class="flex items-center gap-2">
                      <div class="h-1 flex-1 rounded-full bg-white/[0.07] overflow-hidden">
                        <div
                          class="h-full rounded-full bg-[#8B7CF6]"
                          :style="{ width: `${Math.round(track.coaching_score * 100)}%` }"
                        />
                      </div>
                      <span class="font-mono text-[11px] tabular-nums text-[#9898A3] w-8 text-right">
                        {{ Math.round(track.coaching_score * 100) }}%
                      </span>
                    </div>
                  </td>
                  <td class="py-3 px-3">
                    <div class="space-y-1">
                      <div class="relative h-2 w-full rounded-sm bg-[#0C0C0E] border border-white/[0.06] overflow-hidden">
                        <!-- 80% Certification Threshold Reference Tick -->
                        <div class="absolute top-0 bottom-0 left-[80%] w-px border-l border-dashed border-white/[0.22]" />
                        <div
                          class="absolute top-0.5 bottom-0.5 rounded-[2px] bg-[#4FBC8D]/70"
                          :style="{
                            left: `${Math.round(track.cert_ci[0] * 100)}%`,
                            width: `${Math.max(3, Math.round((track.cert_ci[1] - track.cert_ci[0]) * 100))}%`,
                          }"
                        />
                      </div>
                      <div class="font-mono text-[10px] tabular-nums text-[#70707C]">
                        [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
                      </div>
                    </div>
                  </td>
                  <td class="py-3 px-3 font-mono text-[11.5px] tabular-nums text-[#D4D4DC]">
                    {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}
                    <span v-if="track.contaminated_count > 0" class="text-[10.5px] font-sans text-[#E7C178] ml-1">
                      拦截 {{ track.contaminated_count }}
                    </span>
                  </td>
                  <td class="py-3 px-3 font-mono text-[11.5px] tabular-nums text-[#9898A3]">
                    {{ track.sprt_llr >= 0 ? '+' : '' }}{{ track.sprt_llr }}
                  </td>
                  <td class="py-3 px-4">
                    <span class="inline-flex items-center gap-1.5 text-[11.5px]" :style="{ color: trackStatusLabel(track.status).text }">
                      <span class="h-1.5 w-1.5 rounded-full" :style="{ backgroundColor: trackStatusLabel(track.status).dot }" />
                      {{ trackStatusLabel(track.status).label }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- openJiuwen Agent Memory Governance -->
        <section class="space-y-3 pt-2 border-t border-white/[0.07]">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <Brain class="h-4 w-4 text-[#8B7CF6]" />
              <h3 class="text-[13.5px] font-medium text-[#EAEAEF]">openJiuwen 任务内记忆治理</h3>
            </div>
            <span class="text-[11px] text-[#62626D]">仅用于追问纠偏，与客观认证账本严格隔离，支持随时遗忘</span>
          </div>

          <div class="flex flex-col gap-2 sm:flex-row">
            <select
              v-model="newMemCategory"
              class="rounded-md border border-white/[0.08] bg-[#0C0C0E] px-3 py-1.5 text-xs text-[#D4D4DC] focus:border-[#8B7CF6]/65 focus:outline-none"
            >
              <option value="correction">背景纠偏</option>
              <option value="weakness">薄弱备注</option>
              <option value="preference">面试偏好</option>
            </select>
            <input
              v-model="newMemContent"
              placeholder="例如：缓存模块由队友编写，我主要负责幂等队列与工具权限路由..."
              class="flex-1 rounded-md border border-white/[0.08] bg-[#0C0C0E] px-3 py-1.5 text-xs text-[#EAEAEF] placeholder-[#52525C] focus:border-[#8B7CF6]/65 focus:outline-none"
            />
            <button
              @click="submitMemory"
              :disabled="savingMem || !newMemContent.trim()"
              class="inline-flex items-center justify-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
            >
              <Plus class="h-3.5 w-3.5" />
              <span>写入记忆</span>
            </button>
          </div>

          <div v-if="memories.length" class="divide-y divide-white/[0.06] border-t border-white/[0.06]">
            <div v-for="m in memories" :key="m.id" class="flex items-center justify-between gap-3 py-2.5">
              <div class="space-y-0.5 min-w-0">
                <div class="flex items-center gap-2 text-[11px] text-[#70707C]">
                  <span class="text-[#C4B5FD]">{{ memoryCategoryLabel(m.category) }}</span>
                  <span>·</span>
                  <span>{{ memoryBackendLabel(m.backend) }}</span>
                </div>
                <p class="text-[12.5px] text-[#D4D4DC]">{{ m.content }}</p>
              </div>
              <button
                @click="handleForget(m.id)"
                class="inline-flex shrink-0 items-center gap-1 rounded px-2 py-1 text-[11px] text-[#84848F] hover:bg-[#E56B6F]/10 hover:text-[#F29CA0] transition cursor-pointer"
              >
                <Trash2 class="h-3 w-3" />
                <span>遗忘</span>
              </button>
            </div>
          </div>
          <p v-else class="text-xs text-[#62626D]">当前暂无任务记忆条目。随时写入背景说明，系统会在后续追问中自动采纳。</p>
        </section>
      </template>
    </div>
  </div>
</template>
