import { expect, test } from '@playwright/test'

// 不同账号登录后由后端返回不同菜单，且直接访问/调用接口也无法绕过
const ADMIN = { username: 'admin', password: 'admin123' }
const SALES = { username: 'sales01', password: '123456' }

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

test('管理员可见系统设置与财务，销售账号的菜单被后端裁剪', async ({ page }) => {
  await login(page, ADMIN)
  const adminNav = page.locator('.sidebar')
  await expect(adminNav.getByText('系统设置').first()).toBeVisible({ timeout: 20_000 })
  await expect(adminNav.getByText('财务管理').first()).toBeVisible()

  await page.goto('/#/access-control')
  await expect(page.getByText('账号与标签权限').first()).toBeVisible({ timeout: 20_000 })
  await page.getByRole('tab', { name: '标签权限' }).click()
  await expect(page.getByText('角色模板')).toBeVisible()
  await expect(page.locator('.role-list').getByText('销售经理').first()).toBeVisible()

  await page.evaluate(() => localStorage.clear())
  await login(page, SALES)
  const salesNav = page.locator('.sidebar')
  await expect(salesNav.getByText('销售管理').first()).toBeVisible({ timeout: 20_000 })
  await expect(salesNav.getByText('财务管理')).toHaveCount(0)
  await expect(salesNav.getByText('系统设置')).toHaveCount(0)

  // 直接访问无权限页面应被路由守卫拦截并跳转
  await page.goto('/#/access-control')
  await expect(page).not.toHaveURL(/access-control/, { timeout: 20_000 })
})

test('未授权账号调用管理接口与财务接口均被服务端拒绝', async ({ page, request }) => {
  await login(page, SALES)
  const token = await page.evaluate(() => localStorage.getItem('erp_token'))
  const headers = { Authorization: `Bearer ${token}` }

  const roles = await request.get('/api/access/roles', { headers })
  expect(roles.status()).toBe(403)
  const access = await request.get('/api/access/users/1', { headers })
  expect(access.status()).toBe(403)
  const payables = await request.get('/api/payables', { headers })
  expect([401, 403]).toContain(payables.status())

  // 销售自己的菜单接口不包含财务与系统设置
  const menus = await request.get('/api/auth/menus', { headers })
  expect(menus.ok()).toBeTruthy()
  const data = await menus.json()
  const groups = (data.menu || []).map((group) => group.name)
  expect(groups).not.toContain('财务管理')
  expect(groups).not.toContain('系统设置')
  expect(data.perm_version).toBeGreaterThan(0)
})
