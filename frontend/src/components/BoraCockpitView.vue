<script setup lang="ts">
import { computed, ref, watch } from 'vue'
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
import { api, type BoraCockpitData } from '../api'
import { memoryBackendLabel, memoryCategoryLabel, trackStatusLabel } from '../i18n'
import { readMemories, retryCleanup, syncLabel, type MissionMemory, type Cleanup } from './memoryMirror'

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
const memories = ref<MissionMemory[]>([])
const cleanup = ref<Cleanup[]>([])
const canRetry = computed(() => cleanup.value.some(row => row.status !== 'accepted'))
const loading = ref(false)
const failure = ref('')
const notice = ref('')
const newMemCategory = ref('correction')
const newMemContent = ref('')
const pending = ref('')
const busy = computed(() => loading.value || !!pending.value)
let version = 0

async function refresh() {
  const mission = props.missionId
  if (!mission) return
  const current = ++version
  failure.value = ''
  loading.value = true
  try {
    const [b, m] = await Promise.all([api.getBoraCockpit(mission), readMemories(mission)])
    if (current !== version) return
    cockpit.value = b
    memories.value = m.memories
    cleanup.value = m.cleanup
    if (m.partial) failure.value = '其他投递的清理回执暂时无法读取。'
  } catch {
    if (current === version) failure.value = '暂时无法刷新，请重新读取当前投递。'
  } finally {
    if (current === version) loading.value = false
  }
}

watch(() => props.missionId, () => {
  version++
  cockpit.value = null
  memories.value = []
  cleanup.value = []
  pending.value = notice.value = newMemContent.value = ''
  void refresh()
}, { immediate: true })

async function updateMemory(action: 'add' | 'forget' | 'retry', id = '') {
  const mission = props.missionId
  if (!mission || busy.value) return
  const current = version
  pending.value = id || action
  notice.value = failure.value = ''
  try {
    if (action === 'add') {
      await api.addMemory(mission, newMemCategory.value, newMemContent.value.trim())
      if (current !== version) return
      newMemContent.value = ''
      notice.value = '已保存本条记忆。'
    } else if (action === 'forget') {
      await api.forgetMemory(mission, id)
      if (current !== version) return
      memories.value = memories.value.filter(item => item.id !== id)
      notice.value = '本地已遗忘这条记忆。'
    } else {
      const result = await retryCleanup(id)
      if (current !== version) return
      notice.value = syncLabel(result.remote_sync, true)
    }
    await refresh()
  } catch {
    if (current === version) failure.value = '未能核对这次操作的结果，请先刷新。'
  } finally {
    if (mission === props.missionId) pending.value = ''
  }
}
</script>

<template>
  <div class="px-5 py-6 lg:px-8">
    <div class="max-w-[1140px] mx-auto space-y-7">
      <!-- Page Header + Budget Strip -->
      <div class="flex flex-wrap items-end justify-between gap-4 pb-4 border-b border-line">
        <div class="space-y-1">
          <h1 class="text-[16px] font-semibold tracking-tight text-ink">BORA 3.0 自适应决策与双轨账本</h1>
          <p class="text-sm text-muted">
            八项技能分别记录训练与独立复测结果，结合预期信息增益和成本推荐下一步。
          </p>
        </div>

        <div v-if="cockpit" class="flex flex-wrap items-center gap-3 text-sm text-subtle tabular-nums">
          <span class="inline-flex items-center gap-1.5">
            <Clock class="h-3.5 w-3.5 text-muted" />
            今日训练计划剩余 {{ cockpit.budget_remaining.minutes }} 分钟
          </span>
          <span class="text-line">·</span>
          <span class="inline-flex items-center gap-1.5">
            <Cpu class="h-3.5 w-3.5 text-muted" />
            {{ cockpit.budget_remaining.tokens == null ? '词元余量待核' : cockpit.budget_remaining.tokens.toLocaleString() + ' 词元可用' }}
          </span>
          <span class="text-line">·</span>
          <span class="inline-flex items-center gap-1.5">
            <PlayCircle class="h-3.5 w-3.5 text-muted" />
            沙盒剩余 {{ cockpit.budget_remaining.executions }} 次
          </span>
          <button
            @click="refresh"
            :disabled="busy"
            title="刷新决策状态"
            class="rounded-md btn-secondary p-1.5 cursor-pointer"
          >
            <RefreshCw class="h-3 w-3" :class="{ 'animate-spin': loading }" />
          </button>
        </div>
      </div>

      <div v-if="failure" role="alert" class="flex flex-wrap items-center gap-2 text-sm text-warning">
        {{ failure }}
        <button class="btn-secondary rounded-md px-3 py-1.5" :disabled="busy" @click="refresh">刷新</button>
      </div>
      <div v-if="loading && !cockpit" class="flex items-center justify-center py-16 text-xs text-muted">
        <Loader2 class="h-4 w-4 animate-spin mr-2" /> 正在计算下一步建议…
      </div>

      <template v-else-if="cockpit">
        <p class="text-xs text-subtle">{{ cockpit.budget_day }}（上海时间）· 分钟按活动预计用时扣减。词元按账本和已保存的用量回执计算。</p>
        <!-- Optimal Action Callout (Obsidian Left-Border Specular Panel) -->
        <div
          v-if="cockpit.selected"
          class="rounded-md surface-elevated border-l-2 border-l-brand p-4 space-y-3"
        >
          <div class="flex flex-wrap items-start justify-between gap-4">
            <div class="space-y-1 max-w-2xl">
              <div class="flex flex-wrap items-center gap-2 text-xs">
                <span class="font-medium text-brand">本轮建议</span>
                <span class="text-muted">·</span>
                <span class="text-muted tabular-nums">
                  综合优先级 {{ cockpit.selected.score }} · 信息增益 {{ cockpit.selected.voi }}
                </span>
              </div>
              <h2 class="text-base font-semibold text-ink">{{ cockpit.selected.title }}</h2>
              <p class="text-sm leading-relaxed text-subtle">{{ cockpit.selected.reason }}</p>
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

          <div v-if="cockpit.alternatives.length" class="pt-2.5 border-t border-line flex flex-wrap items-center gap-2 text-xs text-muted">
            <span>备选路径：</span>
            <span
              v-for="alt in cockpit.alternatives"
              :key="alt.action_id"
              class="rounded border border-line bg-canvas px-2 py-0.5 text-subtle"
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
            <h3 class="font-medium text-ink">八维工程能力双轨进度</h3>
            <span class="text-xs text-muted">虚线刻度为 80% 独立认证参考线 · 训练辅助仅更新成长轨</span>
          </div>

          <div class="rounded-md border border-line bg-paper/70 overflow-x-auto">
            <table class="w-full min-w-[780px] text-left text-sm">
              <thead>
                <tr class="border-b border-line bg-paper text-xs text-muted whitespace-nowrap">
                  <th class="py-2.5 px-4 font-medium">工程能力域</th>
                  <th class="py-2.5 px-3 font-medium">依赖权重</th>
                  <th class="py-2.5 px-3 font-medium w-36">成长轨</th>
                  <th class="py-2.5 px-3 font-medium w-52">独立认证 90% 置信区间</th>
                  <th class="py-2.5 px-3 font-medium">洁净通过</th>
                  <th class="py-2.5 px-3 font-medium">序贯检验值</th>
                  <th class="py-2.5 px-4 font-medium">当前状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-line">
                <tr
                  v-for="track in Object.values(cockpit.skill_tracks)"
                  :key="track.skill_id"
                  class="hover:bg-soft transition-colors whitespace-nowrap"
                >
                  <td class="py-3 px-4 font-medium text-ink">{{ track.label }}</td>
                  <td class="py-3 px-3 font-mono text-xs tabular-nums text-muted">×{{ track.dag_leverage }}</td>
                  <td class="py-3 px-3">
                    <span v-if="track.status === 'unobserved'" class="text-muted text-xs">暂无观察</span>
                    <div v-else class="flex items-center gap-2">
                      <div class="h-1 flex-1 rounded-full bg-soft overflow-hidden">
                        <div
                          class="h-full rounded-full bg-brand"
                          :style="{ width: `${Math.round(track.coaching_score * 100)}%` }"
                        />
                      </div>
                      <span class="font-mono text-xs tabular-nums text-subtle w-8 text-right">
                        {{ Math.round(track.coaching_score * 100) }}%
                      </span>
                    </div>
                  </td>
                  <td class="py-3 px-3">
                    <span v-if="!track.clean_correct && !track.clean_incorrect" class="text-muted text-xs">暂无独立复测</span>
                    <div v-else class="space-y-1">
                      <div class="relative h-2 w-full rounded-sm bg-well border border-line overflow-hidden">
                        <!-- 80% Certification Threshold Reference Tick -->
                        <div class="absolute top-0 bottom-0 left-[80%] w-px border-l border-dashed border-edge" />
                        <div
                          class="absolute top-0.5 bottom-0.5 rounded-[2px] bg-success/70"
                          :style="{
                            left: `${Math.round(track.cert_ci[0] * 100)}%`,
                            width: `${Math.max(3, Math.round((track.cert_ci[1] - track.cert_ci[0]) * 100))}%`,
                          }"
                        />
                      </div>
                      <div class="font-mono text-xs tabular-nums text-muted">
                        [{{ Math.round(track.cert_ci[0] * 100) }}%, {{ Math.round(track.cert_ci[1] * 100) }}%]
                      </div>
                    </div>
                  </td>
                  <td class="py-3 px-3 font-mono text-sm tabular-nums text-body">
                    {{ track.clean_correct }}/{{ track.clean_correct + track.clean_incorrect }}
                    <span v-if="track.contaminated_count > 0" class="text-xs font-sans text-amberink ml-1">
                      拦截 {{ track.contaminated_count }}
                    </span>
                  </td>
                  <td class="py-3 px-3 font-mono text-sm tabular-nums text-subtle">
                    {{ track.sprt_llr >= 0 ? '+' : '' }}{{ track.sprt_llr }}
                  </td>
                  <td class="py-3 px-4">
                    <span class="inline-flex items-center gap-1.5 text-sm" :style="{ color: trackStatusLabel(track.status).text }">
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
        <section aria-label="任务记忆" class="space-y-3 pt-2 border-t border-line">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <Brain class="h-4 w-4 text-brand" />
              <h3 class="text-base font-medium text-ink">任务记忆</h3>
            </div>
            <span class="text-xs text-muted">本次投递的补充说明不影响验证成绩，可随时遗忘。</span>
          </div>

          <form class="flex flex-col gap-2 sm:flex-row" @submit.prevent="updateMemory('add')">
            <select
              v-model="newMemCategory"
              aria-label="记忆类别"
              :disabled="!!pending"
              class="rounded-md border border-line bg-well px-3 py-1.5 text-xs text-body focus:border-brand/65 focus:outline-none"
            >
              <option value="correction">背景纠偏</option>
              <option value="weakness">薄弱备注</option>
              <option value="preference">面试偏好</option>
            </select>
            <input
              v-model="newMemContent"
              aria-label="补充说明" required minlength="2" maxlength="1000" :disabled="!!pending"
              placeholder="例如，缓存模块由队友编写，我负责幂等提交。"
              class="min-w-0 flex-1 rounded-md border border-line bg-well px-3 py-1.5 text-xs text-ink placeholder-muted focus:border-brand/65 focus:outline-none"
            />
            <button
              type="submit"
              :disabled="busy || newMemContent.trim().length < 2"
              class="inline-flex items-center justify-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
            >
              <Plus class="h-3.5 w-3.5" />
              <span>{{ pending === 'add' ? '正在保存' : '写入记忆' }}</span>
            </button>
          </form>
          <p v-if="notice" role="status" class="text-xs text-subtle">{{ notice }}</p>

          <div v-if="memories.length" class="divide-y divide-line border-t border-line">
            <div v-for="m in memories" :key="m.id" class="flex items-center justify-between gap-3 py-2.5">
              <div class="space-y-0.5 min-w-0">
                <div class="flex flex-wrap items-center gap-2 text-xs text-muted">
                  <span class="text-brand">{{ memoryCategoryLabel(m.category) }}</span>
                  <span>·</span>
                  <span>{{ memoryBackendLabel(m.backend) }}</span>
                  <span v-if="syncLabel(m.remote_sync)" :class="{ 'text-warning': m.remote_sync?.status === 'unconfirmed' }">
                    {{ syncLabel(m.remote_sync) }}
                  </span>
                </div>
                <p class="text-sm text-body [overflow-wrap:anywhere]">{{ m.content }}</p>
              </div>
              <button
                :disabled="busy" @click="updateMemory('forget', m.id)"
                class="inline-flex shrink-0 items-center gap-1 rounded px-2 py-1 text-xs text-subtle hover:bg-warning/10 hover:text-warning transition cursor-pointer"
              >
                <Trash2 class="h-3 w-3" />
                <span>{{ pending === m.id ? '处理中' : '遗忘' }}</span>
              </button>
            </div>
          </div>
          <p v-else-if="!notice && !cleanup.length" class="text-xs text-muted">本次投递还没有保存的记忆。</p>

          <div v-if="cleanup.length" class="space-y-2 rounded-md border border-line bg-well p-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h4 class="text-sm font-medium text-ink">远端清理回执</h4>
              <button type="button" class="inline-flex items-center gap-1 text-xs text-brand py-1" :disabled="busy" @click="refresh">
                <RefreshCw class="h-3 w-3" /> 刷新回执
              </button>
            </div>
            <p class="text-xs leading-relaxed text-subtle">
              <span v-if="canRetry">重试只向原记忆服务发送账号、投递和条目编号。</span>远端受理后，实际清除结果仍需向该服务核对。
            </p>
            <ul class="divide-y divide-line">
              <li v-for="row in cleanup" :key="row.id" class="flex flex-wrap items-center justify-between gap-2 py-2">
                <div class="space-y-1 text-xs">
                  <p class="text-muted">
                    {{ row.mission_id === missionId ? '本次投递' : '其他投递' }} · 条目尾号{{ row.id.slice(-6) }}
                    <time v-if="row.updated_at" :datetime="row.updated_at" class="ml-2">{{ new Date(row.updated_at).toLocaleString() }}</time>
                  </p>
                  <p :class="row.status === 'unconfirmed' ? 'text-warning' : 'text-subtle'">{{ syncLabel(row, true) }}</p>
                </div>
                <button v-if="row.status !== 'accepted'" type="button" :disabled="busy"
                  class="btn-secondary rounded-md px-3 py-2 text-xs disabled:opacity-50" @click="updateMemory('retry', row.id)">
                  {{ pending === row.id ? '正在核对' : '重试清理' }}
                </button>
              </li>
            </ul>
          </div>
        </section>
      </template>
    </div>
  </div>
</template>
