import { test, expect, type Page } from '@playwright/test'

const delta = 'data: {"choices":[{"delta":{"content":"你好"}}],"model":"stream-model"}\r\n\r\n'
const done = 'data: [DONE]\r\n\r\n'
const failed = 'data: {"error":{"message":"上游中断"}}\n\n'
const record = {
  request_id: 'req_real',
  api_key_hash: 'test',
  created_at: new Date().toISOString(),
  requested_model: 'smart',
  provider: 'backup',
  upstream_model: 'actual-model',
  first_token_ms: 80,
  latency_ms: 215,
  retries: 1,
  fallbacks: 1,
  input_tokens: 123,
  output_tokens: 42,
  cost_usd: 0.001234,
  status: 'success',
}

async function setup(page: Page) {
  const state = { session: true, calls: 0, fail: false, ledger: 0 }
  await page.route('**/admin/**', async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/admin/session') {
      if (route.request().method() === 'DELETE') {
        state.session = false
        return route.fulfill({ status: 204 })
      }
      return route.fulfill({ status: state.session ? 200 : 401, json: { name: '管理员', role: 'admin' } })
    }
    if (!state.session || state.fail) return route.fulfill({ status: state.session ? 500 : 401, json: {} })
    if (url.pathname === '/admin/config/runtime') {
      return route.fulfill({ json: { version: 0, config: { catalog: {}, models: {}, providers: {}, pricing: {} } } })
    }
    if (url.pathname === '/admin/usage') {
      if (url.searchParams.has('request_id')) {
        expect(url.searchParams.get('request_id')).toBe('req_real')
        if (!state.ledger++) return route.fulfill({ json: { data: [] } })
      }
      return route.fulfill({ json: { data: [record] } })
    }
    return route.fulfill({ json: { models: {}, providers: {}, circuits: {} } })
  })
  await page.route('**/v1/models', (route) => route.fulfill({ json: { data: [{ id: 'smart' }] } }))
  await page.route('**/v1/prompts', (route) =>
    route.fulfill({
      status: state.fail ? 500 : 200,
      json: [
        { id: 'translate', version: 3, is_active: false, content: '{{ wrong }}' },
        { id: 'translate', version: 2, is_active: true, content: '{{ role }} {{ language }} {{ role }}' },
      ],
    }),
  )
  return state
}

async function open(page: Page) {
  await page.goto('/console/playground')
  await page.getByLabel('业务密钥（调用方）').fill('test-business')
  await page.getByLabel('消息', { exact: true }).fill('测试')
}

test('激活模板预览、发送、延迟入账、进入日志', async ({ page }) => {
  const state = await setup(page)
  const vars = { role: '译员', language: '中文' }
  await page.route('**/v1/prompts/translate/render', (route) => {
    expect(route.request().postDataJSON()).toEqual({ version: 2, variables: vars })
    return route.fulfill({ json: { id: 'translate', version: 2, content: '译员 中文 译员' } })
  })
  await page.route('**/v1/chat/completions', (route) => {
    const data = route.request().postDataJSON()
    expect(data.gateway_prompt).toEqual({ id: 'translate', version: 2, variables: vars })
    expect(data.stream_options.include_usage).toBe(true)
    return route.fulfill({
      contentType: 'text/event-stream',
      headers: { 'X-Request-ID': 'req_real' },
      body: delta + done,
    })
  })
  await open(page)
  await page.getByLabel('Prompt 模板').selectOption('translate')
  await expect(page.getByText('发送', { exact: true })).toBeDisabled()
  await page.getByLabel('role', { exact: true }).fill(vars.role)
  await page.getByLabel('language', { exact: true }).fill(vars.language)
  await page.getByText('预览提示词').click()
  await expect(page.locator('pre')).toHaveText('译员 中文 译员')
  await page.getByText('发送', { exact: true }).click()
  await expect(page.locator('.requestInfo')).toContainText('backup / actual-model')
  expect(state.ledger).toBe(2)
  for (const text of ['80ms', '215ms', '123', '42', '$0.001234', '重试 1 次'])
    await expect(page.locator('.requestInfo')).toContainText(text)
  await page.getByText(/查看日志/).click()
  await expect(page.getByText('调用详情')).toBeVisible()
  await expect(page.locator('.drawerPanel')).toContainText('$0.001234')
})

test('错误帧、保留部分回答、连接提前结束与重新生成', async ({ page }) => {
  const state = await setup(page)
  const responses = [failed + done, delta + failed + done, delta, delta + done]
  await page.route('**/v1/chat/completions', (route) => {
    expect(route.request().postDataJSON().messages).toEqual([{ role: 'user', content: '测试' }])
    return route.fulfill({ contentType: 'text/event-stream', body: responses[state.calls++] })
  })
  await open(page)
  await page.getByText('发送', { exact: true }).click()
  await expect(page.getByRole('alert')).toHaveText('上游中断')
  await page.getByText('重新生成').click()
  await expect(page.locator('.playTurn')).toContainText('你好')
  await expect(page.getByRole('alert')).toHaveText('上游中断')
  await page.getByText('重新生成').click()
  await expect(page.getByRole('alert')).toContainText('连接提前关闭')
  await page.getByText('重新生成').click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.locator('.requestInfo')).toContainText('stream-model')
  await expect(page.locator('.bubble.user')).toHaveCount(1)
})

test('停止及切页中止请求，保留已生成文本', async ({ page }) => {
  await setup(page)
  await page.addInitScript(() => {
    const send = window.fetch
    window.fetch = (input, init) => {
      if (input !== '/v1/chat/completions') return send(input, init)
      const body = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('data: {"choices":[{"delta":{"content":"部分回答"}}]}\n\n'))
          init?.signal?.addEventListener('abort', () => {
            sessionStorage.setItem('aborts', String(Number(sessionStorage.getItem('aborts')) + 1))
            controller.error(new DOMException('Cancelled', 'AbortError'))
          })
        },
      })
      return Promise.resolve(new Response(body))
    }
  })
  await open(page)
  await page.getByText('发送', { exact: true }).click()
  await expect(page.locator('.playTurn')).toContainText('部分回答')
  await page.getByText('停止生成').click()
  await expect(page.getByText('已停止生成')).toBeVisible()
  await expect(page.locator('.playTurn')).toContainText('部分回答')
  await page.getByText('重新生成').click()
  await expect(page.getByText('停止生成')).toBeVisible()
  await page.getByRole('link', { name: '模型列表' }).click()
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('aborts'))).toBe('2')
})

test('保留刷新状态，手动清除、主动登出和会话失效均移除业务密钥', async ({ page }) => {
  const state = await setup(page)
  await open(page)
  await page.reload()
  const key = page.getByLabel('业务密钥（调用方）')
  await expect(key).toHaveValue('test-business')
  await page.getByText('清除密钥').click()
  await expect(key).toHaveValue('')
  const stored = () => page.evaluate(() => sessionStorage.getItem('gw-playground-key'))
  expect(await stored()).toBeNull()
  await key.fill('test')
  await page.getByLabel('退出登录').click()
  await expect(page).toHaveURL(/login/)
  expect(await stored()).toBeNull()
  state.session = true
  await open(page)
  state.session = false
  await page.reload()
  await expect(page).toHaveURL(/login/)
  expect(await stored()).toBeNull()
  state.session = true
  await open(page)
  state.session = false
  await page.getByRole('link', { name: '供应商' }).click()
  await expect(page).toHaveURL(/login/)
  expect(await stored()).toBeNull()
})

test('供应商、模型、路由、模板接口故障可重试', async ({ page }) => {
  const state = await setup(page)
  for (const path of ['providers', 'models', 'routes', 'prompts']) {
    state.fail = true
    await page.goto('/console/' + path)
    await expect(page.getByRole('alert')).toContainText('加载失败')
    state.fail = false
    await page.getByText('重试', { exact: true }).click()
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(page.locator('main')).not.toContainText('加载中')
  }
})

test('业务密钥错误不触发管理会话退出', async ({ page }) => {
  await setup(page)
  await page
    .context()
    .addCookies([{ name: 'gw_admin_session', value: 'admin-test', url: 'http://127.0.0.1:5189' }])
  await page.route('**/v1/chat/completions', async (route) => {
    const headers = await route.request().allHeaders()
    expect(headers.authorization).toBe('Bearer test-business')
    expect(headers.cookie).toBeUndefined()
    return route.fulfill({ status: 401, json: { error: { message: '业务密钥无效' } } })
  })
  await open(page)
  await page.getByText('发送', { exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('业务密钥无效')
  await expect(page).toHaveURL(/playground/)
})

test('会话到期自动探活，失效后清除密钥', async ({ page }) => {
  await setup(page)
  await page.clock.install()
  let valid = true
  await page.route('**/admin/session', (route) =>
    route.fulfill({
      status: valid ? 200 : 401,
      json: { name: '管理员', role: 'admin', expires_at: new Date(Date.now() + 60000).toISOString() },
    }),
  )
  await open(page)
  valid = false
  await page.clock.fastForward(62000)
  await expect(page).toHaveURL(/login/)
  expect(await page.evaluate(() => sessionStorage.getItem('gw-playground-key'))).toBeNull()
})

test('严格模式只查询一次已入账记录，渲染 Markdown 和上游尝试', async ({ page }) => {
  await setup(page)
  let calls = 0
  const attempts = [
    { provider: 'primary', model: 'first', http_status: 404, result: 'http', elapsed_ms: 50 },
    { provider: 'backup', model: 'actual-model', http_status: null, result: 'success', elapsed_ms: 165 },
  ]
  await page.route('**/admin/usage?**', async (route) => {
    calls++
    await new Promise((resolve) => setTimeout(resolve, 100))
    return route.fulfill({ json: { data: [{ ...record, metadata_json: JSON.stringify({ attempts }) }] } })
  })
  const content = [
    '**加粗**',
    '- 列表',
    '',
    '```python',
    'print(42)',
    '```',
    '',
    '|指标|值|',
    '|---|---|',
    '|耗时|215|',
    '',
    '<script>alert(1)</script>',
    '![远端图片](https://example.org/test.png)',
  ].join('\n')
  await page.route('**/v1/chat/completions', (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      headers: { 'X-Request-ID': 'req_real' },
      body: 'data: ' + JSON.stringify({ choices: [{ delta: { content } }] }) + '\n\n' + done,
    }),
  )
  await open(page)
  await page.getByText('发送', { exact: true }).click()
  await expect(page.locator('.requestInfo')).toContainText('actual-model')
  expect(calls).toBe(1)
  await expect(page.locator('.markdownAnswer strong')).toHaveText('加粗')
  await expect(page.locator('.markdownAnswer code .hljs-number')).toHaveText('42')
  await expect(page.locator('.markdownAnswer table')).toContainText('215')
  await expect(page.locator('.markdownAnswer img, .markdownAnswer script')).toHaveCount(0)
  await page.getByText(/查看日志/).click()
  await expect(page.locator('.drawerPanel')).toContainText('HTTP 404')
  await expect(page.locator('.drawerPanel')).toContainText('尝试 2')
})

test('供应商目录标记未列出的本地模型', async ({ page }) => {
  await setup(page)
  await page.route('**/admin/config', (route) =>
    route.fulfill({
      json: { providers: { demo: { enabled: true, base_url: 'https://example.org', timeout_seconds: 5 } } },
    }),
  )
  await page.route('**/admin/providers/demo/check', (route) =>
    route.fulfill({ json: { listed: ['model-a'], missing: ['model-b'] } }),
  )
  await page.goto('/console/providers')
  await page.getByText('检测模型目录').click()
  await expect(page.getByRole('status')).toContainText('未列出 model-b')
})

test('多会话隔离、非流式参数、原始报文和示例，登出清除记录', async ({ page }) => {
  await setup(page)
  const reply = { choices: [{ message: { content: '非流式回答' } }], model: 'actual-model' }
  let body: unknown
  await page.route('**/v1/chat/completions', (route) => {
    body = route.request().postDataJSON()
    return route.fulfill({ json: reply })
  })
  await open(page)
  await page.getByLabel('会话名称').fill('回归会话')
  await page.getByLabel('System Prompt').fill("it's a test")
  await page.getByLabel('流式输出').uncheck()
  await page.getByLabel('Top P').press('ArrowLeft')
  await page.getByLabel('最大输出 Token').fill('-5')
  const send = page.getByRole('button', { name: '发送', exact: true })
  await expect(send).toBeDisabled()
  await page.getByLabel('最大输出 Token').fill('123')
  await send.click()
  await expect(page.locator('.markdownAnswer')).toContainText('非流式回答')
  expect(body).toEqual({
    model: 'smart',
    messages: [
      { role: 'system', content: "it's a test" },
      { role: 'user', content: '测试' },
    ],
    temperature: 0.7,
    top_p: 0.95,
    max_tokens: 123,
    stream: false,
  })
  await page.getByText('查看报文与代码').click()
  const code = page.locator('.rawContent')
  expect(JSON.parse(await code.innerText())).toEqual(body)
  await page.getByRole('button', { name: '原始响应', exact: true }).click()
  expect(JSON.parse(await code.innerText())).toEqual(reply)
  for (const name of ['cURL', 'Python', 'Java']) {
    await page.getByRole('button', { name, exact: true }).click()
    await expect(code).toContainText('GATEWAY_API_KEY')
    await expect(code).not.toContainText('test-business')
    await expect(code).toContainText('/v1/chat/completions')
  }
  await page.keyboard.press('Escape')
  await page.getByText('新建会话', { exact: true }).click()
  await expect(page.getByLabel('System Prompt')).toHaveValue('')
  await expect(page.getByLabel('流式输出')).toBeChecked()
  await expect(page.locator('.playTurn')).toHaveCount(0)
  await page.getByLabel('历史会话').selectOption({ label: '回归会话' })
  await page.reload()
  await expect(page.getByLabel('System Prompt')).toHaveValue("it's a test")
  await expect(page.locator('.markdownAnswer')).toContainText('非流式回答')
  const stored = () => page.evaluate(() => sessionStorage.getItem('gw-playground-history-v1') ?? '')
  expect(await stored()).not.toContain('test-business')
  await page.getByLabel('退出登录').click()
  await expect(page).toHaveURL(/login/)
  expect(await stored()).not.toContain('回归会话')
})

test('流式报文与移动端布局', async ({ page }) => {
  await setup(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/v1/chat/completions', (r) =>
    r.fulfill({ contentType: 'text/event-stream', body: delta + done }),
  )
  await open(page)
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await page.getByText('查看报文与代码').click()
  await page.getByRole('button', { name: '原始响应', exact: true }).click()
  await expect(page.locator('.rawContent')).toContainText('[DONE]')
  await expect(page.locator('.rawContent')).toContainText('你好')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await page.keyboard.press('Escape')
  await expect(page.locator('.drawerPanel')).toBeHidden()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

test('并行对比独立失败、回查入账费用与端到端速度', async ({ page }) => {
  await setup(page)
  await page.route('**/v1/models', (r) => r.fulfill({ json: { data: [{ id: 'smart' }, { id: 'slow' }] } }))
  await page.route('**/v1/chat/completions', (r) =>
    r.request().postDataJSON().model === 'slow'
      ? r.fulfill({ status: 503, json: { error: { message: '暂时不可用' } } })
      : r.fulfill({
          headers: { 'X-Request-ID': 'req_real' },
          json: { choices: [{ message: { content: '正常回答' } }] },
        }),
  )
  await open(page)
  await page.goto('/console/compare')
  await page.getByLabel('测试消息').fill('问题')
  await page.getByLabel('目标 1').fill('smart')
  await page.getByLabel('目标 2').fill('slow')
  await page.getByText('开始对比').click()
  await expect(page.getByText(/暂时不可用/)).toBeVisible()
  await expect(page.locator('.requestInfo')).toContainText('$0.001234')
  await expect(page.locator('.requestInfo')).toContainText('195.3 Token/s')
  await expect(page.locator('.markdownAnswer')).toContainText('正常回答')
})
