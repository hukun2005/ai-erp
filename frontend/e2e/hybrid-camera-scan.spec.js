import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const WAREHOUSE = { username: 'wh01', password: '123456' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function chooseOption(page, testId, text) {
  const select = page.locator(`[data-test="${testId}"]`)
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
  await expect(option).toBeVisible()
  await option.click()
}

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    class FakeBarcodeDetector {
      static async getSupportedFormats() {
        return ['qr_code', 'ean_13', 'code_128']
      }
      async detect() {
        return [{ rawValue: 'SKU-1001', format: 'code_128' }]
      }
    }
    Object.defineProperty(window, 'BarcodeDetector', {
      configurable: true,
      writable: true,
      value: FakeBarcodeDetector,
    })
    const fakeGetUserMedia = async () => {
      const canvas = document.createElement('canvas')
      canvas.width = 64
      canvas.height = 48
      const context = canvas.getContext('2d')
      let tick = 0
      const timer = setInterval(() => {
        context.fillStyle = tick % 2 ? '#f8fafc' : '#111827'
        context.fillRect(0, 0, canvas.width, canvas.height)
        context.fillStyle = tick % 2 ? '#111827' : '#f8fafc'
        context.fillRect(8 + (tick % 20), 8, 12, 32)
        tick += 1
      }, 80)
      const stream = canvas.captureStream(10)
      const track = stream.getVideoTracks()[0]
      const originalStop = track.stop.bind(track)
      track.stop = () => {
        clearInterval(timer)
        originalStop()
      }
      return stream
    }
    if (navigator.mediaDevices) {
      navigator.mediaDevices.getUserMedia = fakeGetUserMedia
    } else {
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: { getUserMedia: fakeGetUserMedia },
      })
    }
  })
})

test('摄像头/移动扫码：真实 getUserMedia+BarcodeDetector 接口识别条码、查真实商品回填调拨网格并支持能力不足提示', async ({ page }) => {
  await login(page, WAREHOUSE)
  await page.goto('/#/warehouse-center?tab=transfers')
  await page.getByRole('button', { name: '新建调拨单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await chooseOption(page, 'from-warehouse', '华东分仓（苏州）')
  await expect(page.locator('.source-summary')).not.toContainText('加载中')
  await chooseOption(page, 'to-warehouse', '主仓（上海）')
  await expect(page.locator('[data-test="open-camera-scan"]')).toBeVisible()

  await page.locator('[data-test="open-camera-scan"]').click()
  const dialog = page.locator('.el-dialog').filter({ hasText: '摄像头扫码' })
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('video')).toBeAttached()
  await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
  await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')
  await expect(cell(page, 0, 'from_location_code')).toHaveText('E-01')
  await expect(page.locator('.summary-row')).toContainText('明细 1 / 50 行')
  await expect(dialog).toBeHidden()
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'camera-scan-filled.png') })

  // 没有 BarcodeDetector 的浏览器：明确降级提示，不声称摄像头可用，原扫码枪/手输入口继续可用。
  await page.evaluate(() => { delete window.BarcodeDetector })
  await page.locator('[data-test="open-camera-scan"]').click()
  const fallback = page.locator('.el-dialog').filter({ hasText: '摄像头扫码' })
  await expect(fallback).toBeVisible()
  await expect(fallback.locator('.el-alert--error')).toContainText('BarcodeDetector')
  await page.screenshot({ path: resolve(QA_DIR, 'camera-scan-fallback.png') })
  await fallback.getByRole('button', { name: '关闭摄像头' }).click()
  const manualInput = page.getByPlaceholder('扫码/输入物料条码回车添加，或在网格直接录入')
  await manualInput.fill('SKU-1001')
  await manualInput.press('Enter')
  await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
})
