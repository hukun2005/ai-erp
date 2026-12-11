// 按“运行环境”生成 electron-builder 配置并构建。
//
// 两个运行环境共用同一份业务代码，只在打包层分开：
//   modern —— Windows 10 / 11，使用受支持的 Electron 主版本
//   win7   —— Windows 7 SP1，使用最后支持 Win7 的 Electron 22.3.27
//
// 用法（在 desktop 目录）：
//   node scripts/build-flavor.mjs modern [--dir] [--publish never]
//   node scripts/build-flavor.mjs win7   [--dir] [--publish never]
//
// 不直接使用 configs/*.json 的原因是 electron-builder 只接受一个配置文件，
// 这里把 base.json 与对应运行环境覆盖项做深合并，再交给 electron-builder。
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const desktopDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const FLAVORS = ['modern', 'win7']

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8'))
}

function deepMerge(base, overlay) {
  if (Array.isArray(overlay)) return overlay
  if (overlay === null || typeof overlay !== 'object') return overlay
  const result = { ...(base && typeof base === 'object' && !Array.isArray(base) ? base : {}) }
  for (const [key, value] of Object.entries(overlay)) {
    result[key] = deepMerge(result[key], value)
  }
  return result
}

function fail(message) {
  console.error(`[build-flavor] ${message}`)
  process.exit(1)
}

const args = process.argv.slice(2)
const flavor = args[0]
if (!FLAVORS.includes(flavor)) {
  fail(`运行环境必须是 ${FLAVORS.join(' / ')} 之一，当前为：${flavor || '（空）'}`)
}

const base = readJson(path.join(desktopDir, 'configs', 'base.json'))
const overlay = readJson(path.join(desktopDir, 'configs', `electron.${flavor}.json`))
const config = deepMerge(base, overlay)

// 运行环境标识写进安装包内的 package.json，主进程据此选择更新通道与兼容分支。
config.extraMetadata = {
  ...(config.extraMetadata || {}),
  aiErpFlavor: flavor
}

const configFile = path.join(desktopDir, `.electron-builder.${flavor}.json`)
fs.writeFileSync(configFile, `${JSON.stringify(config, null, 2)}\n`, 'utf8')

// 构建前自查：后端产物必须存在，避免打出没有后端的安装包。
const backendExe = path.join(desktopDir, '..', 'backend', 'dist', 'erp-server', 'erp-server.exe')
if (!fs.existsSync(backendExe)) {
  fail(`未找到后端产物：${backendExe}\n请先打包后端（Win7 需用 Python 3.8 + requirements-win7.txt）。`)
}

const extra = args.slice(1)
const unpackedOnly = extra.includes('--dir')
const cliArgs = [
  '--no-install',
  'electron-builder',
  // --dir 与 --win nsis 同时传时 electron-builder 仍会走 NSIS 目标，
  // 导致 `npm run pack:*` 意外生成安装包。这里显式二选一。
  ...(unpackedOnly ? ['--dir'] : ['--win', 'nsis']),
  '--config',
  configFile,
  ...extra.filter((arg) => arg !== '--dir')
]
console.log(`[build-flavor] flavor=${flavor} electron=${config.electronVersion}`)
const result = spawnSync('npx', cliArgs, {
  cwd: desktopDir,
  stdio: 'inherit',
  shell: process.platform === 'win32'
})
process.exit(typeof result.status === 'number' ? result.status : 1)
