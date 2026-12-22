<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { request, type DemoResult } from '../api'
import { uid } from './model'
const props = defineProps<{ mid?: string; sid?: string; history?: DemoResult[] }>()
type Example = DemoResult['example']
const cases = {
  shipping: { title: '订单包邮', unit: '元', yes: '包邮', no: '收运费', rule: '超过100元才包邮', actual: '满100元就包邮' },
  stock: { title: '库存提醒', unit: '件', yes: '提醒', no: '不提醒', rule: '剩12件或更少就提醒', actual: '少于12件才提醒' },
}
const panel = ref<HTMLElement>()
const history = ref<DemoResult[]>([...(props.history || [])])
const observation = ref<DemoResult | undefined>(history.value.at(-1))
const copy = computed(() => cases[observation.value?.example || 'shipping'])
const error = ref(false)
const loading = ref(false)
let pending: AbortController | undefined
function outcome(value: boolean | null) {
  return value === null ? '未决' : value ? copy.value.yes : copy.value.no
}
async function show(example: Example, changes?: Partial<Pick<DemoResult,'implementation'|'condition'>> & { boundary?: boolean }) {
  if (loading.value) return
  const prev = changes && observation.value
  const options = { boundary: prev ? prev.candidates.includes(prev.boundary) : true,
    implementation: prev?.implementation || 'original', condition: prev?.condition || 'matched', ...changes }
  error.value = false
  loading.value = true
  pending = new AbortController()
  try {
    const url = '/observation-demo/' + example
    const data = props.mid && props.sid
      ? await request<DemoResult>('/api/studio/interview-session/' + props.mid + url, {
          method: 'PUT', signal: pending.signal, body: JSON.stringify({ ...options, session_id: props.sid, request_id: uid() }),
        })
      : await request<DemoResult>('/api/studio' + url + '?' + new URLSearchParams({ ...options, boundary: String(options.boundary) }),
          { signal: pending.signal })
    if (data.example !== example || !Array.isArray(data.candidates)) throw new Error('Mismatched example')
    observation.value = data
    history.value.push(data)
  } catch {
    error.value = !pending.signal.aborted
  } finally {
    loading.value = false
    await nextTick()
    if (panel.value && !pending.signal.aborted) panel.value.scrollIntoView({ block: 'start' })
  }
}
onBeforeUnmount(() => pending?.abort())
</script>

<template>
  <section ref="panel" class="observation">
    <strong>{{ props.history ? '回看验证过程' : '怎样验证一个判断？' }}</strong>
    <span class="example-label">内置示例</span>
    <div class="examples">
      <button v-for="(item, key) in cases" :key="key" type="button" class="lz-link"
        :disabled="loading" :aria-pressed="observation?.example === key" @click="show(key)">看验证 · {{ item.title }}</button>
    </div>
    <div aria-live="polite">
      <p v-if="loading">正在核对输入和执行版本…</p>
      <p v-else-if="error">本次未获取结果。可以重新验证，或回到原题。</p>
      <template v-else-if="observation">
        <p>预判 · {{ copy.rule }}。候选输入 {{ observation.candidates.join('、') }}{{ copy.unit }}。</p>
        <p v-if="!observation.executed" class="contrast"><strong>未决 · 没有执行</strong>剩余输入在两种写法下都得到相同结果，需要加入{{ observation.boundary }}{{ copy.unit }}才能区分。</p>
        <template v-else>
          <div class="contrast">
            <strong>选中边界 {{ observation.value }}{{ copy.unit }}</strong>
            <span>按假设 · {{ outcome(observation.predicted) }}</span>
            <span>实际运行 · {{ observation.observed == null ? '缺少回执' : outcome(observation.observed) }}</span>
          </div>
          <p v-if="observation.review === 'retract'">撤回原判断。实测发现{{ copy.actual }}。</p>
          <p v-else-if="observation.review === 'confirm'">本例支持预判。</p>
          <p v-else-if="observation.reason === 'scope_mismatch'">未决 · 预判与运行的版本不同。</p>
          <p v-else-if="observation.reason === 'missing_receipt'">未决 · 已执行，缺少回执。</p>
          <p v-else>暂不能复核，只展示这次的预判和运行结果。</p>
        </template>
        <p v-if="['retract','confirm'].includes(observation.review)" class="lz-note">openJiuwen已核对回执</p>
        <div class="examples" aria-label="改变验证条件">
          <button class="lz-secondary" @click="show(observation.example, {boundary: !observation.candidates.includes(observation.boundary)})">{{ observation.candidates.includes(observation.boundary) ? '移除' : '恢复' }}{{ observation.boundary }}</button>
          <button class="lz-secondary" @click="show(observation.example, {implementation: observation.implementation === 'original' ? 'alternative' : 'original'})">切换实现</button>
          <button class="lz-secondary" :disabled="!observation.executed" @click="show(observation.example, {condition: observation.condition === 'different_version' ? 'matched' : 'different_version'})">{{ observation.condition === 'different_version' ? '恢复同版' : '换版本运行' }}</button>
          <button class="lz-secondary" :disabled="!observation.executed" @click="show(observation.example, {condition: observation.condition === 'missing_receipt' ? 'matched' : 'missing_receipt'})">{{ observation.condition === 'missing_receipt' ? '恢复回执' : '移除回执' }}</button>
        </div>
        <details><summary>为什么选这个输入 · 历次核对</summary>
          <p>在<span v-for="[x, y] in observation.samples" :key="x"> {{ x }}{{ copy.unit }}（{{ outcome(y) }}）</span>，两种实现的结果相同。只有等于门槛时，一个包含等号，另一个不包含。</p>
          <p>预判 {{ observation.version }}<template v-if="observation.run_version"> · 运行 {{ observation.run_version }}</template></p>
          <p class="lz-note" v-if="observation.receipt_id">运行号 {{ observation.receipt_id }}</p>
          <button class="lz-link" v-for="(item,i) in history.slice(-8).reverse()" :key="i" @click="observation = item">
            {{ cases[item.example].title }} · {{ item.run_version || '未运行' }} · {{ ({confirm:'支持',retract:'撤回',unresolved:'未决',unavailable:'未复核'})[item.review] }}
          </button>
        </details>
      </template>
    </div>
  </section>
</template>
<style scoped>
.observation { scroll-margin-top: 12px; margin: 14px 0; padding: 14px; border-radius: 12px; background: var(--lz-tint); overflow-wrap:anywhere; }
.example-label { margin-inline-start:10px; font-size:.82rem; color:var(--sub); }
.observation p { margin: 8px 0; }
.examples, .contrast { display: flex; flex-wrap: wrap; gap: 6px 12px; }
.examples button { min-height: 36px; font-size: .88rem; }
.examples [aria-pressed="true"] { color: var(--lz-accent); text-decoration: underline; }
.contrast { background: var(--lz-sky); border-radius: 10px; padding: 12px; }
.contrast strong { width: 100%; color: var(--lz-accent); }
summary { cursor:pointer; margin-top: 8px; }
</style>
