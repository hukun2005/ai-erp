// 校验双运行环境打包配置的完整性（不依赖 Electron 二进制，可在任意 CI 直接跑）。
//
// 防的是「后续功能开发只改主版本」：例如有人删掉 win7 配置、把两个环境改成同一个
// Electron 版本、或让两套安装包同名互相覆盖。任何一项不满足都会让 CI 失败。
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const desktopDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

function readJson(relative) {
  return JSON.parse(fs.readFileSync(path.join(desktopDir, relative), 'utf8'))
}

const base = readJson('configs/base.json')
const modern = readJson('configs/electron.modern.json')
const win7 = readJson('configs/electron.win7.json')

function major(version) {
  return Number(String(version).split('.')[0])
}

// 1. Electron 版本：Win7 必须固定在 22.3.27（最后支持 Win7 的版本），主版本必须更高
assert.equal(win7.electronVersion, '22.3.27', 'Win7 兼容版必须使用 Electron 22.3.27')
assert.ok(major(modern.electronVersion) >= 30, `主版本 Electron 过低：${modern.electronVersion}`)
assert.ok(
  major(modern.electronVersion) > major(win7.electronVersion),
  '主版本 Electron 必须高于 Win7 兼容版'
)
assert.notEqual(modern.electronVersion, win7.electronVersion, '两个运行环境不能共用同一份 Electron 二进制')

// 2. 安装包命名：必须能一眼区分，且不允许互相覆盖
const expected = {
  modern: 'AI-ERP-Setup-Win10-11-x64.${ext}',
  win7: 'AI-ERP-Setup-Win7-x64.${ext}'
}
assert.equal(modern.nsis.artifactName, expected.modern)
assert.equal(win7.nsis.artifactName, expected.win7)
assert.notEqual(modern.nsis.artifactName, win7.nsis.artifactName)

// 3. 更新通道：分离，避免 Win7 收到主版本更新
assert.equal(modern.publish[0].channel, 'latest')
assert.equal(win7.publish[0].channel, 'win7')
assert.notEqual(modern.publish[0].url, win7.publish[0].url, '两个运行环境的更新目录必须分开')

// 4. 安装包系统检测脚本必须存在（相对 desktop 目录）
for (const [flavor, include] of [
  ['modern', modern.nsis.include],
  ['win7', win7.nsis.include]
]) {
  const file = path.join(desktopDir, include)
  assert.ok(fs.existsSync(file), `${flavor} 安装包缺少 NSIS 检测脚本：${include}`)
  const source = fs.readFileSync(file, 'utf8')
  assert.match(source, /customInit/, `${include} 缺少 customInit 宏`)
  assert.match(source, /RunningX64/, `${include} 缺少 32/64 位检测`)
}

// 5. 共享配置：产品名一致、用户数据在卸载时保留、安装包引用的手册真实存在
assert.equal(base.productName, 'AI-ERP')
assert.equal(base.nsis.deleteAppDataOnUninstall, false, '卸载不得删除用户业务数据')
assert.equal(base.appId, 'com.aierp.desktop')
const manual = base.extraResources.find((item) => item.to === 'docs/ai-erp-user-manual.pdf')
assert.ok(manual, '安装包必须包含使用手册')
assert.ok(
  fs.existsSync(path.resolve(desktopDir, manual.from)),
  `安装包引用的使用手册不存在：${manual.from}`
)

// 6. 安装包系统检测：Windows 10/11 的 CurrentVersion 仍是 6.3，必须使用
//    CurrentMajorVersionNumber 判断，防止主版本在 Win10/11 上误判为 Win8.1。
for (const name of ['installer/modern.nsh', 'installer/win7.nsh']) {
  const source = fs.readFileSync(path.join(desktopDir, name), 'utf8')
  assert.match(source, /CurrentMajorVersionNumber/, `${name} 必须识别 Windows 10/11`)
}

// 7. 主进程适配层存在且不做散落的版本判断
const platformFile = path.join(desktopDir, 'electron', 'platform.js')
assert.ok(fs.existsSync(platformFile), '缺少 electron/platform.js 适配层')
const platformSource = fs.readFileSync(platformFile, 'utf8')
assert.match(platformSource, /updaterChannel/, '适配层必须提供更新通道')
assert.match(platformSource, /unsupportedReason/, '适配层必须提供系统匹配性检查')

console.log(
  '桌面端双运行环境配置检查通过：' +
    `modern Electron ${modern.electronVersion}（${modern.nsis.artifactName}，通道 ${modern.publish[0].channel}），` +
    `win7 Electron ${win7.electronVersion}（${win7.nsis.artifactName}，通道 ${win7.publish[0].channel}）`
)
