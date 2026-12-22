<script setup lang="ts">
/** 猜的过程。不提示对错，代码默认盖住，因为面试时面前也没有代码。 */
import { computed, nextTick, ref, watch } from 'vue';
import { Eye, EyeOff, LoaderCircle } from 'lucide-vue-next';
import OutcomeView from './OutcomeView.vue';
import RichText from './RichText.vue';
import { mind, readSeconds, sharedSteps, type Say, type Session } from './mind';
import { errText } from './model';

const props = defineProps<{ session: Session }>();
const emit = defineEmits<{ (e: 'update', value: Session): void; (e: 'leave'): void }>();
const choice = ref<number | 'none'>();
const shown = ref(props.session.mode === 'open');
const peeked = ref(false);
const sending = ref(false);
const issue = ref('');
const heading = ref<HTMLElement>();
/** 示例是没见过的代码，先读一遍。读懂的感觉和真的懂，差别就在后面几题。 */
const reading = ref(props.session.mode === 'closed' && props.session.origin.kind === 'sample' && !props.session.answered && !readSeconds(props.session.id));
/** 口语版题面：undefined是还在写，null是用执行记录原文。定下来之后不再变。 */
const say = ref<Say | null>();
const exact = ref(false);
const opened = Date.now();
let began = opened;
const question = computed(() => props.session.question!);
const shared = computed(() => sharedSteps(question.value.options));
const signature = computed(() => {
  const lines = props.session.code.text.split('\n');
  const end = lines.findIndex((line) => /:\s*(#.*)?$/.test(line));
  return lines.slice(0, end + 1).join('\n');
});
function settle(value: Say | null) {
  say.value = value;
  began = Date.now();
}
async function word(number: number) {
  say.value = undefined;
  if (!props.session.words) return settle(null);
  const found = await mind.words(props.session.id, number).catch(() => null);
  if (question.value?.number === number && say.value === undefined) settle(found?.options.length === question.value.options.length ? found : null);
}
watch(() => question.value?.number, (number, before) => {
  if (!number) return;
  choice.value = undefined;
  peeked.value = shown.value && props.session.mode === 'closed';
  issue.value = '';
  began = Date.now();
  void word(number);
  if (before) void nextTick(() => heading.value?.focus({ preventScroll: false }));
}, { immediate: true });
function ready() {
  readSeconds(props.session.id, Math.max(1, Math.round((Date.now() - opened) / 1000)));
  reading.value = false;
  began = Date.now();
  window.scrollTo({ top: 0, behavior: 'instant' });
  void nextTick(() => heading.value?.focus());
}
function toggle() {
  shown.value = !shown.value;
  if (shown.value && props.session.mode === 'closed') peeked.value = true;
}
async function send(value: number | 'none' | 'unsure' | undefined, sure: boolean) {
  if (value === undefined || sending.value) return;
  sending.value = true;
  issue.value = '';
  try {
    emit('update', await mind.answer(props.session.id, {
      number: question.value.number, scenario: question.value.scenario, choice: value, sure, peeked: peeked.value, plain: !!say.value, ms: Date.now() - began,
    }));
  } catch (e) {
    issue.value = errText(e);
  } finally {
    sending.value = false;
  }
}
async function stop() {
  if (!props.session.answered) return emit('leave');
  sending.value = true;
  try {
    emit('update', await mind.finish(props.session.id));
  } catch (e) {
    issue.value = errText(e);
  } finally {
    sending.value = false;
  }
}
</script>

<template>
  <main v-if="reading" class="lz-board mind-play mind-read">
    <header>
      <p class="lz-note">示例 · {{ session.title }}</p>
      <h1>先读一遍，觉得看懂了再开始</h1>
      <p>开始之后代码会盖住，和面试时一样。</p>
    </header>
    <pre class="lz-card" tabindex="0"><code>{{ session.code.text }}</code></pre>
    <div class="lz-row">
      <button class="lz-primary" @click="ready">看懂了，盖住开始猜</button>
      <button class="lz-link" @click="emit('leave')">换一个函数</button>
    </div>
  </main>
  <main v-else class="lz-board mind-play">
    <header class="mind-top">
      <div>
        <p class="lz-note">{{ session.retest_of ? '换个函数再验同一类' : session.origin.path }}</p>
        <h1 ref="heading" tabindex="-1">{{ session.title }}</h1>
      </div>
      <p class="mind-count" role="status">第{{ question.number }}题<small>最多7题，够了会自动停</small></p>
    </header>
    <div class="mind-cols">
      <section class="lz-card mind-ask" :aria-busy="sending || say === undefined">
        <p v-if="say === undefined" class="mind-wording" role="status">
          <LoaderCircle class="spin" />正在把这道题说成人话…<button class="lz-link" @click="settle(null)">直接看执行记录</button>
        </p>
        <template v-else>
          <div class="lz-split">
            <h2>假设这时候</h2>
            <button v-if="say" class="lz-link" :aria-pressed="exact" @click="exact = !exact">{{ exact ? '收起执行记录' : '看执行记录' }}</button>
          </div>
          <p v-if="say" class="mind-scene"><RichText :text="say.scene" /></p>
          <ul v-if="!say || exact" class="mind-when" :class="{ fine: say }">
            <li v-for="text in question.conditions" :key="text"><RichText :text="text" /></li>
          </ul>
          <fieldset :disabled="sending">
            <legend>这个函数会怎么做？</legend>
            <label v-for="(option, i) in question.options" :key="option.id" class="mind-option">
              <input v-model="choice" type="radio" name="mind-choice" :value="option.id" />
              <span v-if="say" class="mind-say"><RichText :text="say.options[i]" /><OutcomeView v-if="exact" :value="option" :dim="shared" /></span>
              <OutcomeView v-else :value="option" :dim="shared" />
            </label>
            <label class="mind-option plain">
              <input v-model="choice" type="radio" name="mind-choice" value="none" /><span>都不对，会发生别的事</span>
            </label>
          </fieldset>
          <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
          <div class="mind-send">
            <button class="lz-primary" :disabled="choice === undefined || sending" @click="send(choice, true)">就是它</button>
            <button class="lz-secondary" :disabled="choice === undefined || sending" @click="send(choice, false)">选它，但没把握</button>
            <button class="lz-link" :disabled="sending" @click="send('unsure', false)">不知道，下一题</button>
          </div>
          <p class="lz-note">先不告诉你对错，猜完一起看。{{ say ? '情形和结果来自真实执行，模型只负责把它们说成人话。' : '' }}</p>
        </template>
      </section>
      <aside class="lz-card mind-code" :class="{ covered: !shown }">
        <div class="lz-split">
          <h2>{{ session.mode === 'open' ? '代码' : shown ? '代码（已打开）' : '代码先盖住' }}</h2>
          <button v-if="session.mode === 'closed'" class="lz-link" :aria-pressed="shown" @click="toggle">
            <component :is="shown ? EyeOff : Eye" />{{ shown ? '盖住' : '看一眼' }}
          </button>
        </div>
        <pre v-if="shown" tabindex="0"><code>{{ session.code.text }}</code></pre>
        <template v-else>
          <pre><code>{{ signature }}</code></pre>
          <p class="lz-note">面试时你面前也没有代码。凭记忆猜，结果更能说明问题。看过的题会标出来。</p>
        </template>
        <button class="lz-link mind-stop" :disabled="sending" @click="stop">{{ session.answered ? '不猜了，直接看结果' : '换一个函数' }}</button>
      </aside>
    </div>
  </main>
</template>
