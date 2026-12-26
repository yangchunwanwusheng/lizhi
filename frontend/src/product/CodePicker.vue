<script setup lang="ts">
/** 选一个函数：来自自己的项目、贴进来的代码，或者现成的示例。脑内代码和当场对质共用。 */
import { computed, onMounted, ref, watch } from 'vue';
import { ArrowRight, FileCode2, Shuffle } from 'lucide-vue-next';
import { mind, type Fn, type Pick, type ProjectFn, type Sample } from './mind';
import { errText } from './model';
import { readDraft, writeDraft } from './draft';

const props = defineProps<{ mission?: string; identify: () => Promise<void>; signed: boolean; busy: boolean; ask: string; go: string; still?: boolean }>();
const emit = defineEmits<{ (e: 'pick', value: Pick, from: 'project' | 'paste' | 'sample'): void }>();
const more = ref(false);
const source = ref(readDraft('lz.code'));
const fileName = ref('');
const functions = ref<Fn[]>([]);
const chosen = ref('');
const project = ref<ProjectFn[]>([]);
const samples = ref<Sample[]>([]);
const from = ref(0);
const issue = ref('');
const drag = ref(false);
const chooser = ref<HTMLInputElement>();
const topics: Record<string, string> = { rag: '检索与问答', agent: '智能体', web: '后端服务', infra: '任务与可靠性', data: '数据处理' };
const shelf = computed(() => Array.from({ length: Math.min(6, samples.value.length) }, (_, i) => samples.value[(from.value + i) % samples.value.length]));
let asked = 0;
let timer = 0;
watch(source, (text) => {
  writeDraft('lz.code', text);
  functions.value = [];
  chosen.value = '';
  issue.value = '';
  clearTimeout(timer);
  if (!text.trim()) return;
  const turn = ++asked;
  timer = window.setTimeout(async () => {
    try {
      await props.identify();
      const found = await mind.functions(text);
      if (turn !== asked) return;
      functions.value = found;
      chosen.value = found[0]?.name || '';
      if (!found.length) issue.value = '这段代码里没有合适的函数。需要一个带分支、循环、重试或外部调用的函数，140行以内。';
    } catch (e) {
      if (turn === asked) issue.value = errText(e);
    }
  }, 350);
}, { immediate: true });
async function take(files?: FileList | null) {
  const file = files?.[0];
  if (!file) return;
  if (!/\.py$/i.test(file.name) || file.size > 200_000) {
    issue.value = '请选择200KB以内的Python文件。';
    return;
  }
  fileName.value = file.name;
  source.value = await file.text();
}
const paste = () => emit('pick', { entry: chosen.value, source: source.value, path: fileName.value || 'snippet.py', mission_id: props.mission || undefined }, 'paste');
const pickProject = (item: ProjectFn) => emit('pick', { entry: item.entry, path: item.path, scan_id: item.scan_id, mission_id: props.mission }, 'project');
const pickSample = (item: Sample) => emit('pick', { entry: item.entry, sample: item.name }, 'sample');
onMounted(() => {
  void mind.samples().then((rows) => (samples.value = rows)).catch(() => undefined);
  if (props.signed && props.mission) void mind.project(props.mission).then((rows) => (project.value = rows)).catch(() => undefined);
});
</script>

<template>
  <section v-if="project.length" class="lz-card mind-pick">
    <div>
      <h2>{{ project.every((item) => item.example) ? '示例项目' : '你项目' }}里值得先看的函数</h2>
      <p class="lz-note">分支、重试和外部调用越多，越容易被追问，也越容易记错。</p>
    </div>
    <ul class="mind-shelf wide">
      <li v-for="item in project.slice(0, more ? 14 : 6)" :key="item.scan_id + item.path + item.entry">
        <button :disabled="busy" @click="pickProject(item)">
          <code>{{ item.entry }}</code><span>{{ item.path }} 第{{ item.at ?? item.line }}行 · {{ item.lines }}行</span>
          <small v-if="item.cited">你在档案里提到过它</small>
        </button>
      </li>
    </ul>
    <button v-if="project.length > 6 && !more" class="lz-link" @click="more = true">看全部{{ project.length }}个</button>
  </section>

  <section v-if="!still" class="lz-card mind-pick">
    <div class="lz-split">
      <h2>{{ project.length ? '或者贴一段代码' : '贴一段你写过的代码' }}</h2>
      <button class="lz-link" @click="chooser?.click()"><FileCode2 />{{ fileName || '选择.py文件' }}</button>
    </div>
    <div class="mind-source" :class="{ drag }" @dragover.prevent="drag = true" @dragleave="drag = false"
      @drop.prevent="drag = false; take($event.dataTransfer?.files)">
      <textarea v-model="source" rows="7" spellcheck="false" aria-label="Python代码" placeholder="把一个Python函数或整个文件贴在这里，也可以拖入.py文件" />
      <input ref="chooser" type="file" accept=".py" hidden @change="take(($event.target as HTMLInputElement).files)" />
    </div>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
    <fieldset v-if="functions.length" class="mind-functions">
      <legend>{{ ask }}</legend>
      <label v-for="fn in functions.slice(0, 12)" :key="fn.name">
        <input v-model="chosen" type="radio" name="code-fn" :value="fn.name" />
        <span><code>{{ fn.name }}</code><small>{{ fn.lines }}行<template v-if="fn.summary"> · {{ fn.summary }}</template></small></span>
      </label>
    </fieldset>
    <div class="mind-begin">
      <button class="lz-primary" :disabled="!chosen || busy" @click="paste">{{ go }}<ArrowRight /></button>
      <slot />
    </div>
    <p class="lz-note"><slot name="privacy" /></p>
  </section>

  <section v-if="shelf.length" class="lz-card mind-pick">
    <div class="lz-split">
      <h2>{{ still ? '先挑一段' : '手边没有代码？拿这些试试' }}</h2>
      <button v-if="samples.length > 6" class="lz-link" @click="from = (from + 6) % samples.length"><Shuffle />换一批</button>
    </div>
    <ul class="mind-shelf" :class="{ wide: still }">
      <li v-for="item in shelf" :key="item.name">
        <button :disabled="busy" @click="pickSample(item)"><b>{{ item.title }}</b><span>{{ topics[item.topic] }} · {{ item.lines }}行</span></button>
      </li>
    </ul>
    <slot v-if="still" />
    <p class="lz-note">{{ still ? '这几段都提前跑好了，题目和对错都来自真实执行。' : '示例是现成的代码，不计入你的个人项目。' }}</p>
  </section>
</template>
