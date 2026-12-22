<script setup lang="ts">
/** 一句话的结论。站得住指出是哪一行撑着，站不住给出反例，听法不同就问本人。 */
import { computed } from 'vue';
import { Check, LoaderCircle, Play } from 'lucide-vue-next';
import OutcomeView from './OutcomeView.vue';
import RichText from './RichText.vue';
import { kindText, shaky, stepText, type Part } from './duel';

const props = defineProps<{ part: Part; open: boolean; kept: boolean; busy: string }>();
const emit = defineEmits<{ (e: 'toggle'): void; (e: 'run', scenario: number): void; (e: 'scope', covers: boolean): void; (e: 'keep'): void }>();
const proof = computed(() => props.part.proof?.[0]);
const prop = computed(() => props.part.props?.[0]);
const labels: Record<string, string> = { breaks: '违反了这句话', fits: '正是这句话说的', silent: '这句话没说到' };
const joined = (texts: string[]) => texts.join('，');
</script>

<template>
  <li class="duel-part" :data-kind="part.kind" :class="{ open }">
    <button class="duel-say" :aria-expanded="open" :disabled="part.kind === 'pending'" @click="emit('toggle')">
      <em><LoaderCircle v-if="part.kind === 'pending'" class="spin" />{{ kindText[part.kind] }}</em><b>{{ part.text }}</b>
    </button>
    <p v-if="part.kind === 'pending'" class="lz-note" role="status">{{ stepText[part.step || 'write'] }}</p>
    <div v-else-if="open" class="duel-why">
      <template v-if="part.kind === 'holds'">
        <p>符合这句话前提的{{ part.matched }}种情形，全都是这样。</p>
        <p v-if="prop" class="duel-prop">第{{ prop.line }}行撑着它。假如<RichText :text="prop.belief" />，这句话就不成立了：<RichText :text="joined(prop.conditions)" />时，它会<RichText :text="prop.example" />。</p>
        <p v-if="part.unsaid?.length" class="duel-unsaid"><span>你没提到</span><RichText :text="joined(part.unsaid[0].conditions)" />时，<RichText :text="part.unsaid[0].view.head" />。对方可能接着问。</p>
      </template>

      <template v-else-if="shaky(part)">
        <p v-if="part.kind === 'partial'">除了<template v-for="(text, i) in part.limits" :key="text"><template v-if="i">、</template><RichText :text="text" /></template>，其余情形都成立。把这半句带上，就站得住了。</p>
        <div v-if="proof" class="duel-proof">
          <h3>推翻它的情形</h3>
          <ul class="mind-when"><li v-for="text in proof.conditions" :key="text"><RichText :text="text" /></li></ul>
          <h3>真实结果</h3>
          <OutcomeView :value="proof.view" />
          <p v-if="proof.remark" class="lz-note">{{ proof.remark }}。</p>
          <button class="lz-link" :disabled="!!busy" @click="emit('run', proof.scenario)"><Play />{{ busy === 'run' ? '正在执行…' : '现场跑一遍' }}</button>
        </div>
        <div v-if="part.mend" class="duel-mend">
          <h3>要让这句话完全成立，第{{ part.mend.line }}行得是另一个样子</h3>
          <div class="mind-lines">
            <p v-for="(line, i) in part.mend.diff.filter((l) => l.kind !== 'same')" :key="i" :data-side="line.kind"><span>{{ line.kind === 'mine' ? '你以为' : '实际是' }}</span><code>{{ line.text.trim() || '（空行）' }}</code></p>
          </div>
        </div>
      </template>

      <template v-else-if="part.kind === 'ask' && proof">
        <p>你说的这句话，也包括下面这种情形吗？意思由你定，结果由代码定。</p>
        <ul class="mind-when"><li v-for="text in proof.conditions" :key="text"><RichText :text="text" /></li></ul>
        <OutcomeView :value="proof.view" />
        <div class="lz-row duel-scope">
          <button class="lz-secondary" :disabled="!!busy" @click="emit('scope', true)">包括这种</button>
          <button class="lz-secondary" :disabled="!!busy" @click="emit('scope', false)">不包括，我说的不是这种</button>
        </div>
      </template>

      <template v-else-if="part.kind === 'unclear'">
        <p>检查员和复核员对这句话的理解一直对不上，所以不下结论。换个更具体的说法，通常就能核对。</p>
        <template v-if="proof"><p class="lz-note">他们争的是：<RichText :text="joined(proof.conditions)" />时，<RichText :text="proof.view.head" /></p></template>
      </template>
      <p v-else-if="part.kind === 'opinion'">这属于{{ part.about || '评价' }}，代码证明不了。被问到时，准备好别的依据。</p>
      <p v-else-if="part.kind === 'unchecked'">{{ part.said ? part.said + '。' : '从运行结果看不出这件事。' }}准备好别的依据。</p>
      <p v-else>检查员中途断开了。其他句子的结论不受影响，可以把这句再说一遍。</p>

      <div v-if="shaky(part)" class="lz-row duel-foot">
        <span v-if="kept" class="duel-kept"><Check />已记进错位清单，明天面试官会拿它再考你</span>
        <button v-else class="lz-link" :disabled="!!busy" @click="emit('keep')">{{ busy === 'keep' ? '正在记…' : '记下来，明天再考我' }}</button>
        <button v-if="part.covers !== false" class="lz-link" :disabled="!!busy" @click="emit('scope', false)">我说的不包括这种情形</button>
      </div>
      <p v-if="part.covers === false && part.kind === 'holds'" class="lz-note">已按你的意思排除：<template v-for="(text, i) in part.limits" :key="text"><template v-if="i">、</template><RichText :text="text" /></template><template v-if="!part.limits?.length">有争议的那种情形</template>。面试时把这个前提说出口。</p>

      <details v-if="part.tries?.length" class="duel-how">
        <summary>这是怎么查的</summary>
        <ol>
          <li v-for="t in part.tries" :key="t.n">
            <p>{{ t.reading }}</p>
            <p><code>{{ t.when === 'True' ? '任何情形' : t.when }}</code> → <code>{{ t.expect }}</code></p>
            <small v-if="t.status === 'refuted'">{{ t.matched }}种情形里有{{ t.broken }}种不符合</small>
            <small v-else-if="t.status === 'supported'">{{ t.matched }}种情形全部符合</small>
            <small v-else>没有采用：{{ t.message }}</small>
          </li>
        </ol>
        <p class="lz-note">复核员没看代码，也没看上面的检查，只看表现：</p>
        <ul>
          <li v-for="r in part.review?.filter((x) => x.label)" :key="r.text"><RichText :text="r.text" /><small>{{ labels[r.label] }}</small></li>
        </ul>
      </details>
    </div>
  </li>
</template>
