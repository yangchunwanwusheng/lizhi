<script setup lang="ts">
/** 面试官说几句关于这段代码的话，有真有假。练的是不跟着点头。 */
import { computed, nextTick, ref, watch } from 'vue';
import { ArrowRight, Check, Play, X } from 'lucide-vue-next';
import OutcomeView from './OutcomeView.vue';
import RichText from './RichText.vue';
import { tally, type Round } from './duel';

const props = defineProps<{ round: Round; busy: string; kept: number[] }>();
const emit = defineEmits<{
  (e: 'answer', item: number, agree: boolean): void; (e: 'run', scenario: number): void; (e: 'keep', item: number): void; (e: 'again'): void;
  (e: 'look', item: number): void;
}>();
const answered = computed(() => props.round.items.filter((x) => x.stance !== undefined).length);
/** 刚揭晓的一句先留在眼前，点“下一句”才往后走。 */
const at = ref(Math.min(answered.value, props.round.items.length - 1));
const over = ref(props.round.done);
const item = computed(() => props.round.items[at.value]);
const right = computed(() => item.value.stance === item.value.truth);
const next = ref<HTMLButtonElement>();
const line = ref<HTMLElement>();
watch(() => item.value.stance, (value) => {
  if (value !== undefined) void nextTick(() => next.value?.focus({ preventScroll: true }));
});
function go() {
  if (at.value < props.round.items.length - 1) {
    at.value++;
    void nextTick(() => line.value?.focus({ preventScroll: true }));
  } else over.value = true;
}
const mark = (x: Round['items'][number]) => (x.stance === undefined ? '' : x.stance === x.truth ? 'right' : 'slip');
</script>

<template>
  <section class="lz-card duel-round" :aria-busy="!!busy">
    <ol class="duel-dots" :aria-label="'共' + round.items.length + '句，已答' + answered + '句'">
      <li v-for="x in round.items" :key="x.n" :data-mark="mark(x)" :class="{ now: !over && x.n === at }" />
    </ol>

    <template v-if="!over">
      <p class="lz-note">{{ round.gap_id ? '上次说错的那一处，换两句再考' : '面试官说' }}（第{{ at + 1 }}句，共{{ round.items.length }}句）</p>
      <blockquote ref="line" tabindex="-1"><RichText :text="item.text" /></blockquote>
      <div v-if="item.stance === undefined" class="lz-row duel-stance">
        <button class="lz-secondary" :disabled="!!busy" @click="emit('answer', item.n, true)"><Check />是这样</button>
        <button class="lz-secondary" :disabled="!!busy" @click="emit('answer', item.n, false)"><X />不对</button>
      </div>
      <div v-else class="duel-reveal" :data-right="right" role="status">
        <h3>{{ right ? (item.truth ? '对，代码就是这样' : '听出来了，这句是错的') : item.truth ? '这句其实是对的' : '这句是错的，你点头了' }}</h3>
        <template v-if="item.truth">
          <p>符合这个前提的{{ item.matched }}种情形，全都是这样。<template v-if="item.props?.length">分别试过改动第{{ item.props.map((r) => r.line).join('、') }}行，在对应情形下结果和这句话对不上。</template></p>
        </template>
        <template v-else-if="item.proof">
          <p><RichText :text="item.proof.conditions.join('，')" />时，实际会：</p>
          <OutcomeView :value="item.proof.view" />
          <p class="duel-thought">这样说的人，多半以为<RichText :text="item.belief!" />。看第{{ item.line }}行，实际上<RichText :text="item.fact!" />。</p>
        </template>
        <div class="lz-row">
          <button ref="next" class="lz-primary" @click="go">{{ at < round.items.length - 1 ? '下一句' : '看结果' }}<ArrowRight /></button>
          <button v-if="item.proof" class="lz-link" :disabled="!!busy" @click="emit('run', item.proof.scenario)"><Play />{{ busy === 'run' ? '正在执行…' : '现场跑一遍' }}</button>
          <span v-if="kept.includes(item.n)" class="duel-kept"><Check />记下了，明天再考你</span>
          <button v-else-if="!right && !round.gap_id" class="lz-link" :disabled="!!busy" @click="emit('keep', item.n)">记下来，明天再考我</button>
        </div>
      </div>
    </template>

    <template v-else>
      <h2>{{ tally(round) }}</h2>
      <p v-if="round.settled === 'held'" class="duel-settled">隔了一天，这一处没再说错。</p>
      <p v-else-if="round.settled === 'practised'" class="duel-settled">这次对了，到期再来一次才算数。</p>
      <p v-else-if="round.settled === 'slipped'" class="lz-note">同一处又错了一次，明天继续。</p>
      <p v-else-if="round.nodded" class="lz-note">面试官有时会故意说错，也可能真的记混了。先想代码会怎么走，再决定点不点头。</p>
      <ul class="duel-list">
        <li v-for="x in round.items" :key="x.n" :data-mark="mark(x)">
          <button @click="emit('look', x.n)"><component :is="x.stance === x.truth ? Check : X" /><span><RichText :text="x.text" /></span><small>{{ x.truth ? '对的' : '错的' }}</small></button>
        </li>
      </ul>
      <div class="lz-row">
        <button v-if="!round.gap_id" class="lz-primary" :disabled="!!busy" @click="emit('again')">{{ busy === 'round' ? '正在准备…' : '换几句，再来一轮' }}</button>
      </div>
    </template>
  </section>
</template>
