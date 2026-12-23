<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, BookOpen, ChevronRight, CornerDownLeft, Repeat2 } from 'lucide-vue-next'
import type { SessionReading } from '../api'
const props = defineProps<{ reading: SessionReading; preferPractice?: boolean; sample?: boolean }>()
const status: Record<string,string> = { unasked:'未涉及', asked:'已问待答', answered:'已回答', explained:'已解释', verified:'同版已核实', conflict:'需要核对', corrected:'已更正', declined:'已停止追问' }
const emit = defineEmits<{ jump: [id: string] }>()
const active = ref(0)
const show = ref(!props.preferPractice)
const full = ref(false)
const variant = ref(false)
const more = ref(false)
const current = computed(() => props.reading.cards[active.value] || props.reading.cards[0])
const surface = ref<HTMLElement>()
watch(() => props.preferPractice, value => { show.value = !value })
function choose(i: number) {
  active.value = i
  full.value = variant.value = more.value = false
  show.value = !props.preferPractice
  surface.value?.scrollIntoView({ block: 'nearest' })
}
</script>
<template>
  <section v-if="current" class="lz-card reading-view" aria-label="本场精读" ref="surface" tabindex="-1">
    <div class="reading-body">
      <header>
        <span class="eyebrow"><BookOpen />{{ reading.unfinished ? '阶段回看' : current.turn_id ? '本场精读' : '题意示范' }}</span>
        <span>{{ reading.role }}<template v-if="current.position"> · 第{{ current.position }}问</template></span>
        <button v-if="reading.cards.length > 1" class="lz-link next" @click="choose((active + 1) % reading.cards.length)">下一段<ArrowRight /></button>
      </header>
      <article aria-live="polite">
        <h2>{{ current.title }}</h2>
        <p v-if="current.corrected && current.duty" class="scope">已按本场更正 · {{ current.duty }}</p>
        <template v-if="current.turn_id">
          <button class="quotation" @click="sample ? more = !more : emit('jump', current.turn_id)">
            <span>{{ sample ? '示例回答' : '你的原话' }} <CornerDownLeft /></span>
            <q>{{ (current.quote || '').length > 142 ? current.quote?.slice(0, 140) + '…' : current.quote }}</q>
          </button>
          <button v-if="current.amendment" class="quotation amended" @click="emit('jump', current.amendment.turn_id)">
            <span>后来已更正 <CornerDownLeft /></span><q>{{ current.amendment.quote.length > 160 ? current.amendment.quote.slice(0,158) + '…' : current.amendment.quote }}</q>
          </button>
        </template>
        <p v-else class="scope">{{ current.basis }}<template v-if="current.question"> 本题问的是“{{ current.question }}”</template></p>
        <p class="why">{{ (show && current.note) || current.reason }}</p>
        <p v-if="current.next_step" class="example"><b>下一步</b> {{ current.next_step }}</p>
        <div v-else-if="show" class="example">
          <div class="lz-split">
            <b>{{ current.tip ? '可以这样补充' : '示范表达' }}</b>
            <button class="lz-link" :aria-pressed="full" @click="full = !full">{{ full ? '一句话' : '完整示范' }} <ChevronRight /></button>
          </div>
          <p v-if="current.tip">{{ current.tip }}</p>
          <p>{{ full ? current.detail : current.short }}</p>
        </div>
        <button v-else class="lz-secondary" @click="show = true">直接看示范，不必重答</button>
        <div class="read-tools">
          <button v-if="!current.next_step" class="lz-link" :aria-expanded="more" @click="more = !more">为什么这样答</button>
          <button v-if="current.variant" class="lz-link" :aria-expanded="variant" @click="variant = !variant"><Repeat2 />换个场景看</button>
          <button v-if="current.turn_id && !sample" class="lz-link" @click="emit('jump', current.turn_id)">回看原问答 <ArrowRight /></button>
        </div>
        <div v-if="more" class="explain">
          <p v-if="current.note">{{ current.reason }}</p>
          <p>{{ current.basis }}<template v-if="current.example"> · 内置项目只作示例</template></p>
          <p v-if="current.project">项目 · {{ current.project }} {{ current.duty }}</p>
          <p v-if="current.question">原题 · {{ current.question }}</p>
          <p v-if="reading.priority">岗位重点 · {{ reading.priority }}</p>
        </div>
        <div v-if="variant" class="explain">
          <b>{{ current.variant }}</b><p>{{ current.solution }}</p>
        </div>
      </article>
    </div>
    <aside>
      <span class="eyebrow">{{ reading.cards.length > 1 ? '切换片段' : '下次可能怎么问' }}</span>
      <button v-for="(row,i) in reading.cards.length > 1 ? reading.cards : []" class="chapter" :key="row.turn_id" @click="choose(i)" :aria-pressed="active === i">
        <small>第{{ row.position }}问 · {{ row.stage }}</small>{{ row.title }}
      </button>
      <div class="next-situation" v-if="!variant && current.variant">
        <p>{{ current.variant }}</p>
        <button class="lz-link" @click="variant = true">直接看思路 <ArrowRight /></button>
      </div>
      <small v-if="reading.sessions_answered && !sample">{{ reading.sessions_answered }}次有效作答 · {{ reading.feedback_count }}条逐问讲评</small>
      <details v-if="!sample && reading.goals?.length" class="goal-record">
        <summary>岗位要求与本场覆盖</summary>
        <p v-if="reading.priority">{{ reading.priority }}</p>
        <div v-for="entry in reading.goals" :key="[entry.project_id, entry.stage, entry.target].join('/')">
          <strong>{{ entry.label }} · {{ status[entry.state] }}</strong>
          <p>{{ entry.basis || entry.source }}</p>
          <button v-if="entry.turn_id && entry.attempts" class="lz-link" @click="emit('jump', entry.turn_id)">回看依据</button>
        </div>
      </details>
    </aside>
  </section>
</template>
<style scoped>
.reading-view { display:grid; grid-template-columns:minmax(0, 2.15fr) minmax(225px, 1fr); gap:clamp(1rem,3.4vw,3rem); padding:clamp(18px,2.6vw,38px); margin:14px 0 24px; scroll-margin-top:90px; }
.reading-body, aside { min-width:0; }
header, .eyebrow, .quotation span, .read-tools { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
header { color:var(--sub); font-size: .87rem; }
.eyebrow { color:var(--blue); font-size:.84rem; font-weight:650; }
.next { margin-left:auto; }
.lz .reading-view h2 { margin:.65em 0; line-height:1.38; font-size:clamp(20px,2.15vw,30px); letter-spacing:-.025em; }
.quotation { width:100%; background:none; border:0; text-align:left; display:block; padding:0 0 0 14px; color:var(--ink); border-left:3px solid #d77b8b; margin:14px 0; font:inherit; }
.quotation span, .scope, small { color:var(--sub); font-size:.85rem; }
.quotation span svg { width:14px; }
.quotation q { quotes:'“' '”'; line-height:1.75; }
.amended { border-color:#52a38a; }
.why, .example p, .explain p, .next-situation p { line-height:1.72; margin:7px 0; }
.example { margin-top:14px; background:var(--sky); border-radius:14px; padding:12px 18px; }
.example b { color:var(--blue); }
.read-tools { gap:8px 22px; margin-top:10px; }
.read-tools button, .example button { min-height:36px; }
.explain { padding:14px 0; border-top:1px solid var(--line); }
aside { border-left:1px solid var(--line); padding-left:clamp(16px,2.4vw,32px); display:flex; flex-direction:column; gap:12px; }
.chapter { padding:12px; display:grid; gap:4px; text-align:left; border-radius:10px; color:var(--ink); font:inherit; background:none; border:1px solid transparent; }
.chapter[aria-pressed=true] { background:var(--base); border-color:var(--line); }
.next-situation { border-top:1px solid var(--line); padding-top:8px; }
@media(max-width:760px) {
  .reading-view { display:block; margin:10px 0; }
  .reading-view aside { border:0; border-top:1px solid var(--line); margin-top:10px; padding:12px 0 0; }
  .reading-view aside .chapter, .reading-view aside:has(.chapter) .eyebrow { display:none; }
  .next-situation { border:0; padding-top:0; }
  .reading-view .example { padding:10px 12px; }
  .reading-view .read-tools { gap:3px 12px; }
  .reading-view header { font-size:.78rem; }
}
@media(max-width:480px) and (max-height:710px) {
  .lz .reading-view { padding:14px; }
  .reading-view article { display:flex; flex-direction:column; }
  .reading-view h2 { margin:.4em 0; font-size:1.08rem; }
  .quotation { margin:6px 0; padding-left:9px; }
  .scope { margin:2px 0; }
  .example { order:1; margin-top:6px; }
  .amended { order:2; margin-top:12px; }
  .why { order:3; }
  .read-tools, .explain { order:4; }
}
</style>
