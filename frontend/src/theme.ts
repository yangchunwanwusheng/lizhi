/** 跟随系统，也可以手动指定。结果写在<html data-theme>上，样式只认它。 */
import { ref } from 'vue';

export type ThemeChoice = 'auto' | 'light' | 'dark';
const KEY = 'lz.theme';
const system = window.matchMedia('(prefers-color-scheme: dark)');

function stored(): ThemeChoice {
  try {
    const value = localStorage.getItem(KEY);
    return value === 'light' || value === 'dark' ? value : 'auto';
  } catch {
    return 'auto';
  }
}
export const themeChoice = ref<ThemeChoice>(stored());
export const dark = ref(false);

// 旧版工作区只作源码核对用，颜色大多写死，页面固定浅色。它的代码实战和面试页有自己的深色样式。
const classic = new URLSearchParams(location.search).has('classic');
function apply() {
  dark.value = themeChoice.value === 'dark' || (themeChoice.value === 'auto' && system.matches);
  document.documentElement.dataset.theme = dark.value && !classic ? 'dark' : 'light';
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark.value ? '#16141a' : '#faf8fa');
}
export function setTheme(choice: ThemeChoice) {
  themeChoice.value = choice;
  try {
    if (choice === 'auto') localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, choice);
  } catch {
    /* 记不住也先按本次选择显示 */
  }
  apply();
}
system.addEventListener('change', apply);
window.addEventListener('storage', (event) => {
  if (event.key !== KEY) return;
  themeChoice.value = stored();
  apply();
});
apply();
