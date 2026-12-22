<script setup lang="ts">
/** 一句话的结论。站得住指出是哪一行撑着，站不住给出反例，听法不同就问本人。真实表现和假设的写法始终分开标。 */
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
const seen = computed(() => (props.part.review || []).filter((x) => x.label));
const views = computed(() => [
  { title: '真实代码的表现', rows: seen.value.filter((x) => x.real) },
  { title: '把代码改掉一处之后的表现，用来试这条检查灵不灵', rows: seen.value.filter((x) => !x.real) },
].filter((group) => group.rows.length));
const joined = (texts: string[]) => texts.join('，');
/** 一句话最多排除三种情形，再多就该换个说法了。 */
const narrowable = computed(() => proof.value && (props.part.spared?.length || 0) < 3);
</script>

<template>
  <li class="duel-part" :data-kind="part.kind" :class="{ open }">
    <button class="duel-say" :aria-expanded="open" :disabled="part.kind === 'pending'" @click="emit('toggle')">
      <em><LoaderCircle v-if="part.kind === 'pending'" class="spin" />{{ kindText[part.kind] }}</em><b>{{ part.text }}</b>
    </button>
    <p v-if="part.kind === 'pending'" class="lz-note" role="status">{{ stepText[part.step || 'write'] }}</p>
    <div v-else-if="open" class="duel-why">
      <p v-if="part.spared?.length" class="duel-spared">按你的意思，不算<template v-for="(text, i) in part.spared" :key="text"><template v-if="i">，也不算</template><RichText :text="text" /></template>。{{ part.kind === 'holds' ? '面试时把这个前提说出口。' : '' }}</p>
      <template v-if="part.kind === 'holds'">
        <p>你说的这种情形试了{{ part.matched }}种，全都是这样。<template v-if="part.designed">其中{{ part.designed }}种是检查员专门设计来挑错的。</template></p>
        <div v-if="prop" class="duel-prop">
          <p><b>靠第{{ prop.line }}行撑着。</b>被追问“你怎么保证的”，就指这一行。</p>
          <p><span class="duel-if">假设的写法</span>如果<RichText :text="prop.belief" />，那么<RichText :text="joined(prop.conditions)" />时，会变成<RichText :text="prop.example" />。</p>
        </div>
        <details v-for="ask in part.unsaid" :key="ask.text" class="duel-unsaid">
          <summary><span>对方可能接着问</span>要是<RichText :text="joined(ask.conditions)" />呢？</summary>
          <OutcomeView :value="ask.view" />
          <button class="lz-link" :disabled="!!busy" @click="emit('run', ask.scenario)"><Play />{{ busy === 'run' ? '正在执行…' : '现场跑一遍' }}</button>
        </details>
      </template>

      <template v-else-if="shaky(part)">
        <p v-if="part.kind === 'partial' && part.limits?.length">除了<template v-for="(text, i) in part.limits" :key="text"><template v-if="i">、</template><RichText :text="text" /></template>，其余情形都成立。把这个前提一起说出来，就站得住了。</p>
        <p v-else-if="part.kind === 'partial'">多数时候是这样，下面这种情形例外。把前提说清楚，就站得住了。</p>
        <div v-if="proof" class="duel-proof">
          <h3>{{ part.kind === 'partial' ? '例外的情形' : '推翻它的情形' }}</h3>
          <ul class="mind-when"><li v-for="text in proof.conditions" :key="text"><RichText :text="text" /></li></ul>
          <h3>真实结果</h3>
          <OutcomeView :value="proof.view" />
          <p v-if="proof.remark" class="lz-note">{{ proof.remark }}。</p>
          <button class="lz-link" :disabled="!!busy" @click="emit('run', proof.scenario)"><Play />{{ busy === 'run' ? '正在执行…' : '现场跑一遍' }}</button>
        </div>
        <div v-if="part.mend" class="duel-mend">
          <h3>要让这句话成立，第{{ part.mend.line }}行得换一种写法</h3>
          <div class="mind-lines">
            <p v-for="(line, i) in part.mend.diff.filter((l) => l.kind !== 'same')" :key="i" :data-side="line.kind"><span>{{ line.kind === 'mine' ? '假设的' : '现在的' }}</span><code>{{ line.text.trim() || '（空行）' }}</code></p>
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
        <p v-if="part.why === 'bare'">按你的意思去掉这种情形之后，剩下的执行结果既不能证明它，也推翻不了它。换个更具体的说法，再核一遍。</p>
        <p v-else>检查员和复核员对这句话的理解一直对不上，所以不下结论。换个更具体的说法，通常就能核对。</p>
        <template v-if="proof && part.why !== 'bare'"><p class="lz-note">他们争的是：<RichText :text="joined(proof.conditions)" />时，<RichText :text="proof.view.head" /></p></template>
      </template>
      <p v-else-if="part.kind === 'opinion'">这属于{{ part.about || '评价' }}，跑一遍代码看不出对错。被问到时，准备好别的依据。</p>
      <p v-else-if="part.kind === 'unchecked'">{{ part.said ? part.said + '。' : '这次没找到能核对它的办法，不代表它是错的。' }}被问到时，准备好别的依据。</p>
      <p v-else>检查员中途断开了。其他句子的结论不受影响，可以把这句再说一遍。</p>

      <div v-if="shaky(part)" class="lz-row duel-foot">
        <span v-if="kept" class="duel-kept"><Check />已记进错位清单，明天面试官会拿它再考你</span>
        <button v-else class="lz-link" :disabled="!!busy" @click="emit('keep')">{{ busy === 'keep' ? '正在记…' : '记下来，明天再考我' }}</button>
        <button v-if="narrowable" class="lz-link" :disabled="!!busy" @click="emit('scope', false)">我说的不包括这种情形</button>
      </div>

      <details v-if="part.expect" class="duel-how">
        <summary>这是怎么查的</summary>
        <p>{{ part.reading }}</p>
        <p><code>{{ part.when === 'True' ? '任何情形' : part.when }}</code> → <code>{{ part.expect }}</code></p>
        <p>{{ part.matched }}种情形{{ part.broken ? '里有' + part.broken + '种不符合' : '全部符合' }}<template v-if="part.drafts">，检查写到第{{ part.drafts + 1 }}稿才定下来</template>。</p>
        <template v-if="views.length">
          <p>复核员没看代码，也没看这条检查，只看表现：</p>
          <template v-for="group in views" :key="group.title">
            <h4>{{ group.title }}</h4>
            <ul><li v-for="r in group.rows" :key="r.text"><RichText :text="r.text" /><small>{{ labels[r.label] }}{{ r.again ? '，想了两遍' : '' }}</small></li></ul>
          </template>
        </template>
      </details>
    </div>
  </li>
</template>
