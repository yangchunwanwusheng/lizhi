<script setup lang="ts">
import { computed, ref } from 'vue'
import { request } from '../api'
import { errText } from './model'
type Snapshot = { orders: number; pending: number; messages: number; unique: number }
type Experiment = {
  method: 'order_first' | 'message_first' | 'outbox';
  steps: string[]; before: Snapshot; after: Snapshot; replay: string[]
}
const failures = { between: '在两步之间中断', after: '写完两步后中断', lost: '消息送达但回执丢失', none: '正常完成' }
type Fault = keyof typeof failures
const method = { order_first: '先存订单，再发消息', message_first: '先发消息，再存订单', outbox: '订单和待发事件一起提交' }
const chosen = ref<Fault>('between')
const result = ref<{ order: number; fault: Fault; runs: Experiment[] }>()
const resumed = ref(false)
const running = ref(false)
const error = ref('')
const runs = computed(() => result.value?.runs.map(item => ({
  ...item, state: resumed.value ? item.after : item.before,
  events: resumed.value ? [...item.steps, ...item.replay] : item.steps,
})) || [])
function explain(s: Snapshot) {
  if (s.pending) return s.messages ? '已经发送，仍会重投。' : '事件还在，重启后可以补发。'
  if (!s.orders) return s.messages ? '收到消息却查不到订单。' : '两项均未留下，可以核对后重试。'
  if (!s.messages) return '订单存在，缺少可供补发的事件。'
  if (s.messages > s.unique) return '同一事件到达两次，消费端还需要去重。'
  return '本次观察到一笔订单和一条消息。'
}
async function run(fault: Fault) {
  if (running.value) return
  running.value = true
  chosen.value = fault
  error.value = ''
  resumed.value = false
  result.value = undefined
  try {
    result.value = await request('/api/studio/reference-demo/delivery?fault=' + fault)
  } catch (e) { error.value = errText(e) }
  finally { running.value = false }
}
</script>
<template>
  <section class="delivery-check" aria-label="投递顺序实验">
    <h3>同一笔订单，改变中断时机</h3>
    <details class="setup"><summary>实验设置</summary>
      <p>三种方案都写入订单42。订单和待发事件存入临时SQLite库，内存收件箱记录每条消息。选定中断时机后，程序在对应步骤抛出异常。</p>
    </details>
    <div class="lz-row">
      <button v-for="(label, fault) in failures" :key="fault" class="lz-secondary" :aria-pressed="result?.fault === fault"
        :disabled="running" @click="run(fault)">{{ label }}</button>
    </div>
    <p v-if="error" role="alert">{{ error }} <button class="lz-link" @click="run(chosen)">重试</button></p>
    <p v-if="running" role="status">正在核对提交点…</p>
    <template v-if="result">
      <div class="lz-split">
        <strong>订单 {{ result.order }} · {{ resumed ? '恢复投递后' : '第一轮执行后' }}</strong>
        <button class="lz-link" :aria-pressed="resumed" @click="resumed = !resumed">{{ resumed ? '看恢复前' : '看恢复投递结果' }}</button>
      </div>
      <div class="runs" aria-live="polite">
        <section v-for="item of runs" :key="item.method">
          <b>{{ method[item.method] }}</b>
          <p class="lz-note">{{ item.events.join(' → ') }}</p>
          <dl class="facts">
            <div><dt>订单</dt><dd>{{ item.state.orders }}</dd></div>
            <div><dt>消息</dt><dd>{{ item.state.messages }}</dd></div>
            <div><dt>待发</dt><dd>{{ item.state.pending }}</dd></div>
          </dl>
          <p>{{ explain(item.state) }}</p>
        </section>
      </div>
      <details>
        <summary>怎么改，代价是什么？</summary>
        <p>把订单和待发事件写进同一事务。只有提交成功，后台才按事件编号投递。回执丢失仍可能产生重复消息，消费端需要记录处理过的编号。还要监控积压和清理旧事件。</p>
      </details>
    </template>
  </section>
</template>
<style scoped>
.delivery-check { margin:14px 0; padding:16px; background:var(--veil); border:1px solid var(--line); border-radius:18px; }
h3, p { margin:5px 0; }
.lz-row { flex-wrap:wrap; margin:14px 0; }
button[aria-pressed=true] { background:var(--sky); color:var(--lz-accent); }
.runs { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr)); gap:14px; margin:14px 0; }
.runs section { border-top:2px solid var(--line); padding-top:9px; }
.runs section:last-child { border-color:var(--lz-accent); }
.facts { display:flex; flex-wrap:wrap; gap:clamp(12px,2vw,24px); padding:10px 0; margin:0; }
.facts > div { display:flex; align-items:baseline; gap:7px; }
.facts dt { font-size:.88rem; color:var(--sub); }
.facts dd { margin:0; font-size:1.25rem; color:var(--ink); font-weight:650; font-variant-numeric:tabular-nums; }
.setup { margin:6px 0; }
</style>
