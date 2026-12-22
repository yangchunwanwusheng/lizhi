<script setup lang="ts">
/** 猜的过程。不提示对错，代码默认盖住，因为面试时面前也没有代码。 */
import { computed, nextTick, ref, watch } from 'vue';
import { Eye, EyeOff } from 'lucide-vue-next';
import OutcomeView from './OutcomeView.vue';
import RichText from './RichText.vue';
import { mind, sharedSteps, type Session } from './mind';
import { errText } from './model';

const props = defineProps<{ session: Session }>();
const emit = defineEmits<{ (e: 'update', value: Session): void; (e: 'leave'): void }>();
const choice = ref<number | 'none'>();
const shown = ref(props.session.mode === 'open');
const peeked = ref(false);
const sending = ref(false);
const issue = ref('');
const heading = ref<HTMLElement>();
let began = Date.now();
const question = computed(() => props.session.question!);
const shared = computed(() => sharedSteps(question.value.options));
const signature = computed(() => {
  const lines = props.session.code.text.split('\n');
  const end = lines.findIndex((line) => /:\s*(#.*)?$/.test(line));
  return lines.slice(0, end + 1).join('\n');
});
watch(() => question.value?.number, () => {
  choice.value = undefined;
  peeked.value = shown.value && props.session.mode === 'closed';
  issue.value = '';
  began = Date.now();
  void nextTick(() => heading.value?.focus({ preventScroll: false }));
});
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
      number: question.value.number, scenario: question.value.scenario, choice: value, sure, peeked: peeked.value, ms: Date.now() - began,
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
  <main class="lz-board mind-play">
    <header class="mind-top">
      <div>
        <p class="lz-note">{{ session.retest_of ? '换个函数再验同一类' : session.origin.path }}</p>
        <h1 ref="heading" tabindex="-1">{{ session.title }}</h1>
      </div>
      <p class="mind-count" role="status">第{{ question.number }}题<small>最多7题，够了会自动停</small></p>
    </header>
    <div class="mind-cols">
      <section class="lz-card mind-ask" :aria-busy="sending">
        <h2>假设这时候</h2>
        <ul class="mind-when">
          <li v-for="text in question.conditions" :key="text"><RichText :text="text" /></li>
        </ul>
        <fieldset :disabled="sending">
          <legend>这个函数会怎么做？</legend>
          <label v-for="option in question.options" :key="option.id" class="mind-option">
            <input v-model="choice" type="radio" name="mind-choice" :value="option.id" />
            <OutcomeView :value="option" :dim="shared" />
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
        <p class="lz-note">先不告诉你对错，猜完一起看。</p>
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
