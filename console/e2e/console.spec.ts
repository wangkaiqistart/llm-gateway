import { test, expect, type Page } from '@playwright/test'

async function setup(page: Page, count = 2) {
  const state = { fail: false, requests: [] as URL[] }
  const rows = Array.from({ length: count }, (_, i) => ({
    request_id: 'req-' + i,
    requested_model: 'smart',
    api_key_hash: 'caller-a',
    created_at: new Date(Date.now() - 60000 * (i + 1)).toISOString(),
    provider: 'primary',
    upstream_model: 'upstream-' + i,
    status: i ? 'success' : 'cancelled',
    input_tokens: 5,
    output_tokens: 3,
    latency_ms: 50,
    cost_usd: 0.01,
  }))
  await page.route('**/admin/**', async (route) => {
    const url = new URL(route.request().url())
    state.requests.push(url)
    const params = url.searchParams
    if (url.pathname === '/admin/session') return route.fulfill({ json: { name: '管理员', role: 'admin' } })
    if (state.fail) return route.fulfill({ status: 500, json: {} })
    if (url.pathname === '/admin/routes') return route.fulfill({ json: { circuits: {} } })
    if (url.pathname === '/admin/usage/analytics')
      return route.fulfill({
        json: {
          buckets: [{ ts: params.get('since'), requests: count, tokens: 8 * count, cost: 0.01 * count }],
          flows: count ? [{ ...rows[0], requests: count }] : [],
          latency: { p50: 50, p95: 75, p99: 90 },
          ttft: null,
          tokens_per_second: 12.5,
          traced: count,
          switched: 1,
          providers: [{ name: 'primary', attempts: count, success: count - 1, timeout: 1, switches: 1 }],
        },
      })
    if (url.pathname === '/admin/usage/summary') {
      await new Promise((resolve) => setTimeout(resolve, 250))
      return route.fulfill({
        json: {
          groups: count
            ? [
                {
                  key: params.get('group_by') === 'model' ? 'smart' : 'caller-a',
                  requests: count,
                  success: count - 1,
                  error: 0,
                  cancelled: 1,
                  cost_usd: count * 0.01,
                  input_tokens: count * 5,
                  output_tokens: count * 3,
                },
              ]
            : [],
        },
      })
    }
    const offset = Number(params.get('offset'))
    const filtered = rows.filter(
      (r) =>
        (!params.get('status') || params.get('status') === r.status) &&
        r.request_id.includes(params.get('q') ?? ''),
    )
    return route.fulfill({ json: { data: filtered.slice(offset, offset + Number(params.get('limit'))) } })
  })
  return state
}

test('延迟聚合、成功率、滚动时间窗、图表和导航联动', async ({ page }) => {
  const state = await setup(page)
  await page.clock.install()
  await page.goto('/console?period=7d')
  await expect(page.locator('.figure').last()).toHaveText('50.0%')
  await expect(page.locator('.node')).toHaveCount(3)
  await expect(page.locator('.performanceStats')).toContainText('50ms / 75ms / 90ms')
  await expect(page.locator('.performanceStats')).toContainText('12.5 Token/s')
  expect(state.requests.find((u) => u.pathname.endsWith('/analytics'))?.searchParams.get('bucket_hours')).toBe('6')
  await expect(page.locator('.ribbon')).toHaveCount(2)
  const ends = () =>
    state.requests.filter((u) => u.pathname === '/admin/usage').map((u) => u.searchParams.get('until')!)
  const initial = ends()[0]
  await page.clock.fastForward(31000)
  await expect.poll(() => ends().at(-1)! > initial).toBe(true)
  await page.locator('.node.r').click()
  await expect(page).toHaveURL(/logs\?period=7d&model=smart/)
  await expect(page.locator('.date select')).toHaveValue('7d')
  await page.getByText('清除', { exact: true }).click()
  await expect(page).not.toHaveURL(/model=/)
  await page.getByRole('link', { name: '用量与成本' }).click()
  await expect(page.locator('.figure').last()).toHaveText('50.0%')
  await expect(page.locator('.date select')).toHaveValue('7d')
})

test('空状态、菜单布局和窄屏切页', async ({ page }) => {
  await setup(page, 0)
  await page.goto('/console/')
  await expect(page.getByText('暂无趋势数据')).toBeVisible()
  await expect(page.getByText('暂无供应商熔断记录')).toBeVisible()
  await expect(page.locator('.metric button, button.metric')).toHaveCount(0)
  const links = page.locator('nav a')
  await expect(links.first()).toHaveCSS('display', 'flex')
  expect((await links.nth(4).boundingBox())!.y - (await links.nth(3).boundingBox())!.y).toBeGreaterThanOrEqual(36)
  await page.locator('.date select').selectOption('30d')
  await page.reload()
  await expect(page.locator('.date select')).toHaveValue('30d')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByLabel('打开菜单').click()
  await page.keyboard.press('Escape')
  await expect(page.locator('aside')).toBeHidden()
  await page.getByLabel('打开菜单').click()
  await page.getByRole('link', { name: '调用日志' }).click()
  await expect(page.getByRole('heading', { name: '调用日志' })).toBeVisible()
  await expect(page.locator('aside')).toBeHidden()
  await expect(page.locator('.date select')).toHaveValue('30d')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

test('错误与空态分开，支持重试', async ({ page }) => {
  const state = await setup(page)
  state.fail = true
  await page.goto('/console/')
  await expect(page.getByRole('alert')).toHaveCount(5)
  await expect(page.locator('.figure')).toHaveCount(0)
  await expect(page.getByText('当前时间范围内没有调用数据')).toHaveCount(0)
  state.fail = false
  await page.getByText('重试').first().click()
  await expect(page.locator('.figure').first()).toHaveText('2')
})

test('分页后修改筛选重置页码，导出当前页', async ({ page }) => {
  const state = await setup(page, 52)
  await page.goto('/console/logs')
  await page.getByText('下一页').click()
  await expect(page.locator('tbody tr')).toHaveCount(2)
  await page.getByLabel('状态筛选').selectOption('已取消')
  await expect(page.locator('tbody tr')).toHaveCount(1)
  expect(state.requests.at(-1)?.searchParams.get('offset')).toBe('0')
  const download = page.waitForEvent('download')
  await page.getByText('导出本页').click()
  expect((await download).suggestedFilename()).toBe('gateway-logs.csv')
})

test('范围内早于最近千条的记录可检索', async ({ page }) => {
  await setup(page, 1005)
  await page.goto('/console/logs?period=7d')
  await page.getByRole('searchbox').fill('req-1003')
  await expect(page.locator('tbody tr')).toHaveCount(1)
  await expect(page.getByText('upstream-1003')).toBeVisible()
})
