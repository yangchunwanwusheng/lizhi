/** 试看页单独构建，产物在dist-site，放到哪个子路径下都能开。它没有后端，对src/api.ts的引用换成页面里自带的那份。 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import vue from '@vitejs/plugin-vue'
import { defineConfig, type Plugin } from 'vite'
import { dependencyNotices } from './vite.config'

const at = (file: string) => path.resolve(import.meta.dirname, file)

function standalone(): Plugin {
  return {
    name: 'lizhi-site',
    enforce: 'pre',
    resolveId: (source, importer) => (source === '../api' && importer?.replaceAll('\\', '/').includes('/src/product/') ? at('src/site/api.ts') : null),
    // 图标和产品用同一份。public里还有语音和人像，不能整个带上。
    transformIndexHtml: () => [{ tag: 'link', attrs: { rel: 'icon', href: './lizhi.svg?v=2' }, injectTo: 'head' }],
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'lizhi.svg', source: readFileSync(at('public/lizhi.svg')) })
    },
  }
}

export default defineConfig({
  root: at('src/site'),
  base: './',
  publicDir: false,
  plugins: [standalone(), vue(), tailwindcss(), dependencyNotices()],
  build: { outDir: at('dist-site'), emptyOutDir: true },
})
