<script setup lang="ts">
/** 不用安装就能看的试看页：一场录好的面试，几段提前跑好的代码。没有后端，也不发任何请求。 */
import { defineAsyncComponent, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { ArrowRight, ArrowUpRight, Brain, Moon, PlayCircle, Sun } from 'lucide-vue-next';
import InterviewBrand from '../components/InterviewBrand.vue';
import { format, parse } from '../product/route';
import { dark, setTheme } from '../theme';
import live from '../../../docs/images/live-check.webp';
import liveStill from './live-check-still.webp';

const Sample = defineAsyncComponent(() => import('../product/Sample.vue'));
const Mind = defineAsyncComponent(() => import('../product/Mind.vue'));
const REPO = 'https://github.com/yangchunwanwusheng/lizhi';
const INSTALL = REPO + '#三分钟跑起来';
const TITLES = { home: '砺知 · 会答疑、会带路的AI面试官', sample: '看一场完整的面试 · 砺知', mind: '猜一段代码 · 砺知' };
type Page = keyof typeof TITLES;

const here = (): Page => {
  const { page } = parse(location.hash);
  return page === 'sample' || page === 'mind' ? page : 'home';
};
const page = ref(here());
const brain = ref<{ home: () => void }>();
const visit = () => (page.value = here());
const guest = async () => undefined;
/** 已经在猜代码里时，再点一次回到选题。 */
function open(to: 'sample' | 'mind') {
  if (page.value === to) brain.value?.home();
  else location.hash = format(to);
}
watch(page, (now) => {
  document.title = TITLES[now];
  window.scrollTo({ top: 0, behavior: 'instant' });
  // 换页后键盘和读屏从新页面开头接着走。
  void nextTick(() => document.getElementById('page')?.focus({ preventScroll: true }));
});
document.title = TITLES[page.value];
window.addEventListener('hashchange', visit);
onBeforeUnmount(() => window.removeEventListener('hashchange', visit));
</script>

<template>
  <div class="lz site" :data-page="page">
    <header class="lz-nav">
      <a class="lz-logo" href="#/" aria-label="砺知首页"><InterviewBrand section="试看" /></a>
      <nav v-if="page !== 'home'" aria-label="主导航" style="--tabs: 2">
        <button :aria-current="page === 'sample' ? 'page' : undefined" @click="open('sample')"><PlayCircle />看面试</button>
        <button :aria-current="page === 'mind' ? 'page' : undefined" @click="open('mind')"><Brain />猜代码</button>
      </nav>
      <span v-else />
      <div class="tools">
        <a v-if="page !== 'home'" class="lz-link" :href="INSTALL">装到自己电脑上</a>
        <button class="lz-secondary" :aria-label="dark ? '换成浅色' : '换成深色'" :title="dark ? '换成浅色' : '换成深色'" @click="setTheme(dark ? 'light' : 'dark')">
          <component :is="dark ? Sun : Moon" />
        </button>
      </div>
    </header>

    <div id="page" tabindex="-1">
      <KeepAlive>
      <main v-if="page === 'home'" class="home">
        <p class="who">开源面试练习工具，给找AI岗位的人用</p>
        <h1>会答疑、会带路的<br />AI面试官</h1>
        <p class="tagline"><span>每面完一场，它会照你的反馈换一种问法，</span><span>下一场先试用，留不留你说了算。</span></p>
        <div class="ways">
          <a class="lz-primary" href="#/sample"><PlayCircle aria-hidden="true" /><span>看一场完整的面试<small>从开场看到复盘和下一场</small></span><ArrowRight aria-hidden="true" /></a>
          <a class="lz-primary" href="#/mind"><Brain aria-hidden="true" /><span>猜一段代码<small>看你以为的和真实的差在哪一行</small></span><ArrowRight aria-hidden="true" /></a>
        </div>
        <p class="plain">
          <span>不用登录，点开就看。</span><span>面试是录下来的，候选人由AI照要点代答，不是真人；</span><span>猜代码的题是提前跑好的。</span><span>想拿自己的项目来面，要在自己电脑上启动。</span>
        </p>
        <p class="more">
          <a class="lz-link" :href="INSTALL">装到自己电脑上<ArrowUpRight aria-hidden="true" /></a>
          <a class="lz-link" :href="REPO">GitHub仓库<ArrowUpRight aria-hidden="true" /></a>
        </p>
        <figure>
          <picture>
            <source :srcset="liveStill" media="(prefers-reduced-motion: reduce)" />
            <img :src="live" width="1200" height="675" loading="lazy" alt="候选人说只要请求出错都会重试三次。面试官把这段代码真跑了一遍，回来告诉他：连接断开时只发了一次就抛出来了，没有重试，问他是哪一步造成的" />
          </picture>
          <figcaption><span>你说的话跑一遍就知道对不对的，</span><span>它真去跑，再拿结果问你。</span></figcaption>
        </figure>
      </main>
      <Sample v-else-if="page === 'sample'" still><a class="lz-primary" :href="INSTALL">装到自己电脑上<ArrowUpRight aria-hidden="true" /></a></Sample>
      <Mind v-else ref="brain" still :signed="false" :online="false" :identify="guest">
        <template #after>
          <section class="lz-card own">
            <div>
              <h2>换成你自己写的函数</h2>
              <p>这里只有几段现成的代码。装到自己电脑上，可以放自己的代码来猜，猜错的地方会记下来，隔天换个函数再考你。</p>
            </div>
            <a class="lz-secondary" :href="INSTALL">装到自己电脑上<ArrowUpRight aria-hidden="true" /></a>
          </section>
        </template>
      </Mind>
      </KeepAlive>
    </div>

    <footer>
      <a :href="REPO">砺知 ProofPilot</a><span>Apache-2.0开源</span><a href="./licenses/frontend-dependencies.txt">第三方许可</a>
    </footer>
  </div>
</template>

<style scoped>
.site { display: flex; flex-direction: column; }
.site[data-page='home'] { background: var(--lz-home-page); }
.lz-nav { flex: none; margin: 0 auto; }
#page { flex: 1; outline: none; }
.tools { justify-self: end; display: flex; align-items: center; gap: 14px; }
.tools .lz-secondary { width: 42px; padding: 0; border-radius: 50px; background: var(--lz-glass); border: var(--lz-glass-edge); box-shadow: var(--lz-glass-shadow); }

.home { width: min(980px, 91%); margin: auto; padding: clamp(36px, 9vh, 96px) 0 40px; text-align: center; }
.lz .home h1 { margin: 0; font-size: clamp(34px, 5.4vw, 60px); line-height: 1.2; letter-spacing: -.05em; }
.who { margin: 0 0 14px; color: var(--lz-accent); font-size: 15px; font-weight: 550; }
.tagline { max-width: 34em; margin: 20px auto 0; color: var(--lz-ink-2); font-size: clamp(16px, 1.5vw, 19px); line-height: 1.7; text-wrap: balance; }
/* 折行只折在一句话说完的地方。 */
.home :is(.tagline, .plain, figcaption) span { display: inline-block; }
.ways { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; max-width: 740px; margin: 34px auto 0; }
.lz .ways .lz-primary { justify-content: flex-start; gap: 14px; min-height: 76px; padding: 14px 20px; border-radius: 18px; font-size: 18px; text-align: left; white-space: normal; }
.ways span { flex: 1; display: grid; gap: 2px; line-height: 1.4; }
.ways small { font-size: 13px; font-weight: 400; opacity: .82; }
.lz .ways svg { flex: none; }
.lz .ways svg:first-child { width: 26px; height: 26px; }
.plain { max-width: 46em; margin: 22px auto 0; color: var(--lz-sub); font-size: 14px; line-height: 1.75; text-wrap: balance; }
.more { display: flex; flex-wrap: wrap; justify-content: center; gap: 6px 26px; margin: 14px 0 0; }
.more .lz-link { gap: 4px; min-height: 40px; font-size: 15px; }
.home figure { margin: clamp(48px, 9vh, 88px) 0 0; }
.home img { display: block; width: 100%; height: auto; border-radius: var(--lz-panel); box-shadow: var(--lz-elevation); }
.home figcaption { margin-top: 14px; color: var(--lz-ink-2); font-size: 15px; text-wrap: balance; }

.own { display: flex !important; align-items: center; justify-content: space-between; gap: 18px 28px; }
.own p { margin: 6px 0 0; max-width: 40em; color: var(--lz-sub); line-height: 1.7; }
.own .lz-secondary { flex: none; }
.site > footer { display: flex; flex-wrap: wrap; justify-content: center; gap: 4px 22px; padding: 20px 4% 28px; color: var(--lz-sub); font-size: 13px; }
.site > footer a:hover { color: var(--lz-accent); text-decoration: underline; }
@media (max-width: 800px) {
  .home { padding-top: 34px; }
}
@media (max-width: 600px) {
  .ways { grid-template-columns: minmax(0, 1fr); gap: 11px; margin-top: 26px; }
  .lz .ways .lz-primary { min-height: 68px; }
  .own { flex-direction: column; align-items: flex-start; }
}
</style>
