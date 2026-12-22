import { createApp } from 'vue';
import './style.css';
import './product/tokens.css';
import './theme';
import './product/dark.css';
const entry = new URLSearchParams(location.search).has('classic')
  ? import('./WorkspaceEntry.vue')
  : import('./product/Product.vue');
void entry.then(({ default: App }) => createApp(App).mount('#app'));
