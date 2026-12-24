<script setup lang="ts">
/** 这一场试的新问法：两种问法各问了哪几问、答得怎么样，留不留由本人定。 */
import { computed, nextTick, ref, watch } from 'vue';
import { Check } from 'lucide-vue-next';
import { settledText, sidesOf, type Tryout } from './approach';

const props = defineProps<{ tryout: Tryout; busy?: boolean; wrong?: string }>();
const emit = defineEmits<{ decide: [action: 'keep' | 'drop'] }>();
const sides = computed(() => sidesOf(props.tryout));
const can = computed(() => props.tryout.can || []);
const settled = computed(() => settledText(props.tryout.state));
const NAMES = { keep: '留着', drop: '不要' }, AGAIN = { keep: '还是留着', drop: '还是不要' };
/** 定完按钮会换，光标跟到那句回话上。 */
const answer = ref<HTMLElement>();
let asked = false;
function decide(action: 'keep' | 'drop') {
  if (props.busy) return;
  asked = true;
  emit('decide', action);
}
watch(settled, () => { if (asked) void nextTick(() => answer.value?.focus({ preventScroll: true })); asked = false; });
</script>

<template>
  <section class="lz-card tryout" aria-labelledby="tryout-title">
    <h2 id="tryout-title">这场试了一种新问法</h2>
    <p class="line">{{ tryout.line }}</p>
    <p v-if="tryout.quotes?.length" class="why">因为你说过<q v-for="(quote, i) in tryout.quotes.slice(0, 2)" :key="i">{{ quote }}</q></p>
    <p v-else-if="tryout.why" class="why">{{ tryout.why }}</p>
    <div v-if="tryout.rows?.length" class="sides">
      <section v-for="side in sides" :key="side.id" :class="side.id" :aria-labelledby="'tryout-' + side.id">
        <h3 :id="'tryout-' + side.id">{{ side.title }}</h3>
        <ul v-if="side.rows.length">
          <li v-for="(row, i) in side.rows" :key="i"><span>{{ row.question }}</span><small>{{ row.went }}</small></li>
        </ul>
        <p v-else class="lz-note">这场没有这样问的。</p>
      </section>
    </div>
    <p v-if="tryout.note">{{ tryout.note }}</p>
    <p v-if="tryout.verdict">{{ tryout.verdict }}</p>
    <p ref="answer" class="settled" role="status" tabindex="-1"><template v-if="settled"><Check aria-hidden="true" />{{ settled }}</template></p>
    <div v-if="can.length" class="choose">
      <button v-for="action in can" :key="action" :class="settled ? 'lz-link' : 'lz-secondary'" :aria-disabled="busy || undefined"
        :aria-label="NAMES[action] + '：' + tryout.line" @click="decide(action)">{{ (settled ? AGAIN : NAMES)[action] }}</button>
      <small v-if="!settled">只有一场，只当参考。</small>
    </div>
    <p v-if="wrong" class="lz-error" role="alert">没记上。{{ wrong }}</p>
  </section>
</template>

<style scoped>
.tryout { display: grid; gap: 10px; overflow-wrap: anywhere; }
.lz .tryout h2 { margin: 0; }
.tryout > p { margin: 0; line-height: 1.7; }
.tryout .line { font-size: 17px; font-weight: 600; }
.tryout .why { color: var(--sub); font-size: 14px; }
.tryout q { margin-left: 6px; color: var(--lz-ink-2); quotes: '“' '”'; }
.sides { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-block: 4px; }
.sides section { min-width: 0; padding: 12px 16px 14px; border: 1px solid var(--lz-line); border-radius: var(--lz-control); }
.sides .new { border-color: var(--lz-choice-border); }
.lz .sides h3 { margin: 0 0 6px; color: var(--sub); font-size: 14px; font-weight: 550; }
.lz .sides .new h3 { color: var(--lz-accent); }
.sides ul { display: grid; gap: 10px; margin: 0; padding: 0; list-style: none; }
.sides li { font-size: 14px; line-height: 1.65; }
.sides li span { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3; overflow: hidden; }
.sides small { color: var(--sub); font-size: 13px; }
.sides p { margin: 0; }
.tryout .settled { display: flex; align-items: center; gap: 8px; font-weight: 600; outline: none; }
.settled svg { flex: none; width: 18px; height: 18px; color: var(--lz-success); }
.tryout .settled:not(:has(svg)) { height: 0; margin-top: -10px; }
.choose { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; }
.choose button { min-width: 88px; min-height: 40px; justify-content: center; }
.lz .choose .lz-link { min-width: 0; }
.choose small { color: var(--sub); font-size: 13px; }
@media (max-width: 640px) { .sides { grid-template-columns: minmax(0, 1fr); } }
</style>
