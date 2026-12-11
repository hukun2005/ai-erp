// 校验两条前端构建链路的目标没有被误改。
//
// Win7 兼容版运行在 Electron 22（Chromium 108）里，构建目标一旦被改成更高的
// 内核版本，就会产出 108 无法解析的语法，且只有真机才会暴露。这里把目标写进测试，
// 任何改动都会在 CI 直接失败。
import assert from 'node:assert/strict'
import config from '../vite.config.js'

const resolved = typeof config === 'function' ? await config({ mode: 'production', command: 'build' }) : config
const win7 = typeof config === 'function' ? await config({ mode: 'win7', command: 'build' }) : config

assert.equal(
  win7.build.target,
  'chrome108',
  `Win7 构建目标必须是 chrome108（Electron 22 = Chromium 108），当前为 ${win7.build.target}`
)
assert.equal(
  resolved.build.target,
  'modules',
  `主版本应沿用 Vite 默认目标 modules，当前为 ${resolved.build.target}`
)
assert.notEqual(win7.build.target, resolved.build.target, '两个运行环境不能共用同一个构建目标')
assert.equal(win7.define.__AI_ERP_BUILD_FLAVOR__, JSON.stringify('win7'))
assert.equal(resolved.define.__AI_ERP_BUILD_FLAVOR__, JSON.stringify('modern'))

console.log('前端构建目标检查通过：modern=modules（Electron 45），win7=chrome108（Electron 22）')
