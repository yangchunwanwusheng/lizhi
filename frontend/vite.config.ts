import { defineConfig, type Plugin } from 'vite'
import fs from 'node:fs'
import path from 'node:path'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

// 只收录实际参与构建的第三方前端模块，按版本保留原始版权文件。
export function dependencyNotices(): Plugin {
  return {
    name: 'proofpilot-bundle-notices',
    apply: 'build',
    generateBundle(_, bundle) {
      const entries = new Map<string, string>()
      for (const chunk of Object.values(bundle)) {
        if (chunk.type !== 'chunk') continue
        for (const id of Object.keys(chunk.modules)) {
          const file = id.replaceAll('\\', '/').replace(/^\0/, '')
          const off = file.lastIndexOf('/node_modules/')
          if (off < 0) continue
          const root = file.slice(0, off + 14)
          const rest = file.slice(off + 14).split('/')
          const dir = root + rest.slice(0, rest[0].startsWith('@') ? 2 : 1).join('/')
          const pkg = path.join(dir, 'package.json')
          if (!fs.existsSync(pkg)) continue
          const meta = JSON.parse(fs.readFileSync(pkg, 'utf8'))
          const label = meta.name + '@' + meta.version
          if (entries.has(label)) continue
          const names = fs.readdirSync(dir).filter(f => /^(license|notice|copying)([.-].*)?$/i.test(f))
          const files = names.map(name => path.join(dir, name)).filter(name => fs.statSync(name).isFile())
          if (!files.length && ['onnxruntime-common','onnxruntime-web'].includes(meta.name))
            files.push(path.resolve('public/licenses/onnxruntime-MIT.txt'))
          if (!files.length && meta.name === 'vosk-browser')
            files.push(path.resolve('public/licenses/Apache-2.0.txt'))
          const licenses = files.map(name => fs.readFileSync(name, 'utf8')).join('\n')
          if (!licenses) this.warn('未找到完整许可文件 ' + label)
          entries.set(label, [label, meta.license || '', licenses].join('\n'))
        }
      }
      const text = [...entries.keys()].sort().map(k => entries.get(k)).join('\n\n----------------------\n\n')
      this.emitFile({type: 'asset', fileName: 'licenses/frontend-dependencies.txt', source: text})
    },
  }
}

export default defineConfig({
  plugins: [vue(), tailwindcss(), dependencyNotices()],
  server: {
    host: '127.0.0.1',
    port: 5175,
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: false,
        ws: true,
      },
    },
  },
})
