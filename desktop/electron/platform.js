'use strict'

// 运行环境适配层：Windows 7（Electron 22.3.27）与 Windows 10/11（Electron 45）
// 的差异集中在这一个文件里。业务代码、页面、IPC 只读取这里暴露的能力，
// 不允许在别处散落 process.versions / 系统版本判断。
const os = require('node:os')

const pkg = require('../package.json')

const FLAVORS = { MODERN: 'modern', WIN7: 'win7' }

// 打包时由 scripts/build-flavor.mjs 通过 extraMetadata 写入；
// 开发模式下没有该字段，按主运行环境（modern）处理。
const flavor = pkg.aiErpFlavor === FLAVORS.WIN7 ? FLAVORS.WIN7 : FLAVORS.MODERN

const runtime = {
  flavor,
  electron: process.versions.electron,
  chrome: process.versions.chrome,
  node: process.versions.node
}

function windowsInfo() {
  const release = String(os.release() || '')
  const [major = 0, minor = 0, build = 0] = release.split('.').map((part) => Number(part) || 0)
  let name = '非 Windows 系统'
  if (process.platform === 'win32') {
    if (major === 6 && minor === 1) name = 'Windows 7'
    else if (major === 6 && minor === 2) name = 'Windows 8'
    else if (major === 6 && minor === 3) name = 'Windows 8.1'
    else if (major === 10 && build >= 22000) name = 'Windows 11'
    else if (major === 10) name = 'Windows 10'
    else if (major >= 11) name = 'Windows 11 或更高'
    else name = `Windows ${release}`
  }
  return { release, major, minor, build, name, isWindows7: major === 6 && minor === 1 }
}

/**
 * 安装包与运行系统不匹配时返回提示文案，匹配返回空字符串。
 * 只做提示与拦截，不修改任何系统检测结果。
 */
function unsupportedReason() {
  const info = windowsInfo()
  if (process.platform !== 'win32') return ''
  if (flavor === FLAVORS.MODERN && info.major < 10) {
    return (
      `当前安装包面向 Windows 10 / Windows 11（Electron ${runtime.electron}），` +
      `检测到系统为 ${info.name} ${info.release}。\n\n` +
      'Windows 7 请安装 AI-ERP-Setup-Win7-x64.exe；Windows 8 / 8.1 已不在支持范围内，' +
      '请升级到 Windows 10 或更高版本。'
    )
  }
  if (flavor === FLAVORS.WIN7 && (info.major < 6 || (info.major === 6 && info.minor < 1))) {
    return (
      `当前安装包面向 Windows 7 SP1 及以上系统，检测到系统为 ${info.name} ${info.release}。\n\n` +
      '请升级到 Windows 7 SP1 后再安装。'
    )
  }
  return ''
}

/** 兼容安装包误装到更高版本系统时的提示（不阻断，仅告知）。 */
function flavorMismatchHint() {
  const info = windowsInfo()
  if (flavor === FLAVORS.WIN7 && process.platform === 'win32' && info.major >= 10) {
    return (
      `当前使用的是 Windows 7 兼容版（Electron ${runtime.electron}），` +
      `运行系统为 ${info.name} ${info.release}。\n` +
      '功能一致，但性能与安全性不如 Windows 10/11 主版本，建议改用 AI-ERP-Setup-Win10-11-x64.exe。'
    )
  }
  return ''
}

/** 自动更新通道：两个运行环境各走一条，互相不会收到对方的更新包。 */
function updaterChannel() {
  return flavor === FLAVORS.WIN7 ? 'win7' : 'latest'
}

function describe() {
  const info = windowsInfo()
  return {
    ...runtime,
    os: `${info.name} ${info.release}`,
    arch: process.arch,
    channel: updaterChannel()
  }
}

module.exports = {
  FLAVORS,
  flavor,
  runtime,
  windowsInfo,
  unsupportedReason,
  flavorMismatchHint,
  updaterChannel,
  describe
}
