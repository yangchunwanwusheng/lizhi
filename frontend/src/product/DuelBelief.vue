<script setup lang="ts">
/** 说错的那句话背后，心里的那份代码。先摆出来，再问是不是。点头才记进错位清单，才拿它出题。 */
import { computed } from 'vue';
import { Check, LoaderCircle } from 'lucide-vue-next';
import OutcomeView from './OutcomeView.vue';
import RichText from './RichText.vue';
import { mendText, type Belief } from './duel';
import { sides } from './mind';

const props = defineProps<{ belief: Belief; proof?: number; busy: string }>();
const emit = defineEmits<{ (e: 'own', mine: boolean): void; (e: 'retry'): void; (e: 'quiz', gap: string): void }>();
const mend = computed(() => props.belief.mend);
const pair = computed(() => sides(mend.value?.diff || []));
/** 和上面推翻它的是同一种情形，就不把条件再说一遍。 */
const when = computed(() => (mend.value && mend.value.scenario !== props.proof ? mend.value.conditions.join('，') + '时，会变成' : '同样的情形，会变成'));
</script>

<template>
  <section class="duel-belief" aria-live="polite">
    <template v-if="mend">
      <h3>你心里的代码，大概是这样</h3>
      <div class="mind-lines">
        <figure v-for="side in (['mine', 'real'] as const)" :key="side" :data-side="side">
          <figcaption>{{ side === 'mine' ? '你心里的代码' : '真实的代码' }}</figcaption>
          <pre><code v-for="(line, i) in pair[side]" :key="i" :class="{ hot: line.hot }" :data-hint="line.hint">{{ line.hint === 'absent' ? '（没有这一行）' : line.text || ' ' }}</code></pre>
        </figure>
      </div>
      <dl>
        <div><dt>你以为</dt><dd><RichText :text="mend.belief" /></dd></div>
        <div><dt>实际上</dt><dd><RichText :text="mend.fact" /></dd></div>
        <div><dt>要是真这么写</dt><dd><RichText :text="when" /><OutcomeView :value="mend.mine" /></dd></div>
      </dl>
      <div v-if="!belief.stance" class="duel-asked">
        <p>你当时是这么以为的吗？</p>
        <div class="lz-row">
          <button class="lz-secondary" :disabled="!!busy" @click="emit('own', true)">{{ busy === 'own' ? '正在记…' : '就是这么以为的' }}</button>
          <button class="lz-link" :disabled="!!busy" @click="emit('own', false)">不是</button>
        </div>
      </div>
      <p v-else-if="belief.stance === 'other'" class="lz-note">好，不算。换个说法再说一遍，会重新猜。</p>
      <template v-else>
        <p class="duel-kept"><Check />记进错位清单了</p>
        <p v-if="belief.places">这样想，放到另外{{ belief.places }}段代码里也会猜错。明天起会换一段代码再考你。<button class="lz-link" :disabled="!!busy" @click="emit('quiz', belief.gap_id!)">{{ busy === 'quiz' ? '正在出题…' : '现在就换一段考我' }}</button></p>
        <p v-else-if="belief.state === 'running'" class="lz-note" role="status"><LoaderCircle class="spin" />正在拿这种想法去试别的代码，看会不会也猜错</p>
        <p v-else class="lz-note">明天面试官会拿这句话再考你。</p>
      </template>
    </template>
    <p v-else-if="belief.state === 'running'" class="lz-note" role="status"><LoaderCircle class="spin" />{{ mendText(belief) }}</p>
    <p v-else class="lz-note">{{ belief.why || '没能猜出你心里的代码是哪种写法。' }}<button v-if="belief.state === 'failed'" class="lz-link" :disabled="!!busy" @click="emit('retry')">再试一次</button></p>
  </section>
</template>
