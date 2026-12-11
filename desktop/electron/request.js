'use strict'

// 主进程 HTTP 请求封装：Electron 22 既没有全局 fetch，也没有 net.fetch，
// 这里用 Node 内置 http/https 实现一个 fetch 的极小子集（ok/status/json/text）。
const http = require('node:http')
const https = require('node:https')

function request(url, opts = {}) {
  const { method = 'GET', headers = {}, body = null, timeoutMs = 10000 } = opts
  return new Promise((resolve, reject) => {
    let parsed
    try {
      parsed = new URL(url)
    } catch (error) {
      reject(error)
      return
    }
    const lib = parsed.protocol === 'https:' ? https : http
    const req = lib.request(parsed, { method, headers }, (res) => {
      const chunks = []
      res.on('data', (chunk) => chunks.push(chunk))
      res.on('end', () => {
        const buffer = Buffer.concat(chunks)
        const text = buffer.toString('utf8')
        let data = null
        let jsonError = null
        try {
          data = JSON.parse(text)
        } catch (error) {
          jsonError = error
        }
        resolve({
          ok: res.statusCode >= 200 && res.statusCode < 300,
          status: res.statusCode,
          text: () => text,
          json: () => (jsonError ? Promise.reject(jsonError) : Promise.resolve(data))
        })
      })
    })
    req.on('error', reject)
    req.setTimeout(timeoutMs, () => req.destroy(new Error(`请求超时（${timeoutMs}ms）`)))
    if (body != null) req.write(body)
    req.end()
  })
}

module.exports = { request }
