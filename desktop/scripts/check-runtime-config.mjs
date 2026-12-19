// 校验现代 Windows 10/11 桌面端打包配置（不依赖 Electron 二进制，可在任意 CI 直接跑）。
// Windows 7 / Chromium 108 已停止支持，不再要求或检查旧版专项配置。
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const desktopDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
function readJson(relative) { return JSON.parse(fs.readFileSync(path.join(desktopDir, relative), 'utf8')) }
const base = readJson('configs/base.json')
const modern = readJson('configs/electron.modern.json')
function major(version) { return Number(String(version).split('.')[0]) }

assert.ok(major(modern.electronVersion) >= 30, `主版本 Electron 过低：${modern.electronVersion}`)
assert.equal(modern.nsis.artifactName, 'AI-ERP-Setup-Win10-11-x64.${ext}')
assert.equal(modern.publish[0].channel, 'latest')
const include = modern.nsis.include
const nsh = path.join(desktopDir, include)
assert.ok(fs.existsSync(nsh), `modern 安装包缺少 NSIS 检测脚本：${include}`)
const source = fs.readFileSync(nsh, 'utf8')
assert.match(source, /customInit/, `${include} 缺少 customInit 宏`)
assert.match(source, /RunningX64/, `${include} 缺少 32/64 位检测`)
assert.match(source, /CurrentMajorVersionNumber/, `${include} 必须识别 Windows 10/11`)
assert.equal(base.productName, 'AI-ERP')
assert.equal(base.nsis.deleteAppDataOnUninstall, false, '卸载不得删除用户业务数据')
assert.equal(base.appId, 'com.aierp.desktop')
const manual = base.extraResources.find((item) => item.to === 'docs/ai-erp-user-manual.pdf')
assert.ok(manual && fs.existsSync(path.resolve(desktopDir, manual.from)), '安装包引用的使用手册不存在')
const platformFile = path.join(desktopDir, 'electron', 'platform.js')
assert.ok(fs.existsSync(platformFile), '缺少 electron/platform.js 适配层')
const platformSource = fs.readFileSync(platformFile, 'utf8')
assert.match(platformSource, /updaterChannel/, '适配层必须提供更新通道')
assert.match(platformSource, /unsupportedReason/, '适配层必须提供系统匹配性检查')
console.log(`桌面端现代配置检查通过：Electron ${modern.electronVersion}（${modern.nsis.artifactName}，通道 ${modern.publish[0].channel}）`)
