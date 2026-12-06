import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig, type Plugin } from 'vite'

const root = fileURLToPath(new URL('../', import.meta.url))
const sha = (value: Buffer) => createHash('sha256').update(value).digest()

function buildSource() {
  try {
    const git = (...args: string[]) => execFileSync('git', ['-C', root, ...args], { timeout: 5000, windowsHide: true })
    const commit = git('rev-parse', 'HEAD').toString().trim()
    const dirty = git('status', '--porcelain', '--untracked-files=normal').length > 0
    const files = git('ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', 'frontend')
    const names = [...new Set(files.toString('utf8').split('\0').filter(Boolean))]
    names.sort((a, b) => Buffer.compare(Buffer.from(a), Buffer.from(b)))
    const hash = createHash('sha256')
    for (const name of names) {
      const file = join(root, name)
      const content = statSync(file, { throwIfNoEntry: false })?.isFile() ? sha(readFileSync(file)) : 'missing'
      hash.update(name + '\0').update(content).update('\0')
    }
    return { commit, dirty, frontend: hash.digest('hex') }
  } catch {
    return { commit: null, dirty: null, frontend: null }
  }
}

function buildVersion(): Plugin {
  let start: ReturnType<typeof buildSource>
  let outDir: string
  return {
    name: 'envmonitor-build-version',
    apply: 'build',
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir)
    },
    buildStart() { start = buildSource() },
    writeBundle() {
      const end = buildSource()
      if (start.commit !== end.commit || start.frontend !== end.frontend) {
        throw new Error('构建期间源码发生变化，请重新构建。')
      }
      const files: Record<string, string> = {}
      for (const item of readdirSync(outDir, { recursive: true, withFileTypes: true })) {
        if (!item.isFile() || item.name === 'envmonitor-build.json') continue
        const file = join(item.parentPath, item.name)
        files[relative(outDir, file).split(sep).join('/')] = sha(readFileSync(file)).toString('hex')
      }
      writeFileSync(join(outDir, 'envmonitor-build.json'), JSON.stringify({
        ...start, built_at: new Date().toISOString(), files,
      }) + '\n')
    },
  }
}

export default defineConfig({
  plugins: [vue(), buildVersion()],
  server: {
    host: '127.0.0.1',
    port: 5176,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        // Keep Host aligned with Origin for the backend's same-origin check.
        changeOrigin: false,
      },
    },
  },
})
