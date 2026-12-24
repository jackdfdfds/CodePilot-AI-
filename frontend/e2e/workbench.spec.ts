import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'

test.afterEach(async ({ request }) => {
  // A failed assertion must not leave the isolated test server waiting for an approval.
  const { runs } = await (await request.get('/api/bootstrap')).json()
  for (const run of runs) {
    if (run.mode === 'demo' && ['waiting', 'running'].includes(run.status)) {
      await request.post('/api/runs/' + run.id + '/cancel', { data: {} })
    }
  }
})

async function demo(page: Page) {
  await page.goto('/')
  await page.locator('.create').click()
  await page.getByRole('button', { name: '开始练习' }).click()
  await expect(page.locator('.command pre')).toContainText('list_files')
  await expect(page.locator('.state')).toHaveText('待审批')
}

test('回放、播放暂停、无动作轮与原始测试输出', async ({ page }) => {
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.method() !== 'GET') writes.push(r.url())
  })
  await page.goto('/')
  await expect(page.locator('.step')).toHaveCount(6)
  await expect(page.locator('.test-view tbody tr')).toHaveCount(4)
  await expect(page.locator('.state')).toHaveText('已提交')
  await expect(page.locator('.meta')).toContainText('Token 未知')
  await page.getByRole('button', { name: '原始输出', exact: true }).click()
  await expect(page.locator('.output.output pre').last()).toContainText('Ran 4 tests')
  await page.locator('.play').click()
  await expect(page.locator('.n-tag')).toHaveText('第 1 轮')
  await expect(page.locator('.test-lead')).toContainText('2 项测试失败')
  await expect(page.locator('.n-tag')).toHaveText('第 2 轮')
  await page.locator('.play').click()
  await page.keyboard.press('ArrowRight')
  await expect(page.locator('.warning')).toContainText('FormatError')
  await expect(page.locator('.command')).toHaveCount(0)
  await expect(page.locator('.empty-step')).toBeVisible()
  await page.locator('.step').last().click()
  await expect(page.locator('.submit-box')).toContainText('Submitted')
  await expect(page.locator('.review')).toHaveCount(0)
  expect(writes).toEqual([])
})

test('真实样例保留 8 轮 9 个动作，未结束不能当成成功', async ({ page }) => {
  await page.goto('/?run=sample-analysis')
  await expect(page.locator('.step')).toHaveCount(8)
  await expect(page.locator('.meta')).toContainText('9 个动作')
  await expect(page.locator('.meta')).toContainText('16,874')
  await expect(page.locator('.state')).toHaveText('未记录结束')
  await page.locator('.op-picker button').last().click()
  await expect(page.locator('.source-code')).toContainText('test_single_numbers')
  await page.locator('.step').nth(6).click()
  await expect(page.locator('.warning')).toContainText('目录清单')
  await expect(page.locator('.rc')).toHaveText('返回码 0')
  await page.reload()
  await expect(page.locator('.n-tag')).toHaveText('第 7 轮')
})

test('确认、刷新、拒绝反馈、跨页面恢复审批', async ({ page }) => {
  await demo(page)
  await page.reload()
  await page.getByRole('button', { name: '同意执行' }).click()
  await expect(page.locator('.review')).toContainText('读取这个练习文件')
  await page.getByRole('button', { name: '拒绝', exact: true }).click()
  await page.locator('#feedback').fill('只需阅读测试')
  await page.getByRole('button', { name: '确认拒绝' }).click()
  await expect(page.locator('.command pre')).toContainText('test_range_parser.py')
  await page.locator('.samples button').first().click()
  await page.locator('.return-live').click()
  await page.reload()
  await expect(page.locator('.command pre')).toContainText('test_range_parser.py')
  await page.getByRole('button', { name: '同意执行' }).click()
  await expect(page.locator('.answer')).toContainText('range_parser.py 已拒绝')
  await expect(page.locator('.answer')).toContainText('test_range_parser.py 第 6')
  await page.locator('.step').nth(1).click()
  await expect(page.locator('.notice')).toContainText('只需阅读测试')
  await expect(page.locator('.source-code')).toHaveCount(0)
  await page.reload()
  await expect(page.locator('.state')).toHaveText('已完成')
})

test('双击同意不会连带放行下一份文件', async ({ page, request }) => {
  await demo(page)
  const path = '/api/runs/' + new URL(page.url()).searchParams.get('run')
  const approve = page.getByRole('button', { name: '同意执行' })
  await approve.click()
  await expect(page.locator('.command pre')).toContainText('read_file("range_parser.py")')
  await approve.dblclick({ delay: 60 })
  await expect(page.locator('.command pre')).toContainText('test_range_parser.py')
  await expect(approve).toBeEnabled()
  const task = await (await request.get(path)).json()
  expect(task.rounds[1].actions.map((op: { status: string }) => op.status)).toEqual(['done', 'waiting'])
})

test('断线时由另一客户端审批，重新连接不重复执行，取消后保留已执行步骤', async ({
  page,
  context,
  request,
}) => {
  // Chromium keeps an established loopback WebSocket alive when only HTTP is offline.
  const sockets: WebSocketRoute[] = []
  await page.routeWebSocket(/\/api\/updates/, (ws) => {
    sockets.push(ws, ws.connectToServer())
  })
  await demo(page)
  const id = new URL(page.url()).searchParams.get('run')
  const path = '/api/runs/' + id
  const doc = await (await request.get(path)).json()
  await context.setOffline(true)
  expect(sockets).toHaveLength(2)
  await Promise.all(sockets.map((socket) => socket.close()))
  await expect(page.locator('.connection')).toHaveText('正在连接')
  const post = await request.post(path + '/actions/' + doc.rounds[0].actions[0].id, {
    data: { allow: true },
  })
  expect(post.ok()).toBeTruthy()
  await context.setOffline(false)
  await expect(page.locator('.connection')).toContainText('已连接', { timeout: 10000 })
  expect(sockets.length).toBeGreaterThanOrEqual(4)
  await expect(page.locator('.command pre')).toContainText('range_parser.py')
  await page.getByRole('button', { name: '停止任务' }).click()
  await page.getByRole('button', { name: '确认停止' }).click()
  await expect(page.locator('.state')).toHaveText('已取消')
  await page.reload()
  await expect(page.locator('.state')).toHaveText('已取消')
  await page.locator('.step').first().click()
  await expect(page.locator('.output pre').last()).toContainText('test_range_parser.py')
  const events = await (await request.get(path + '/events')).json()
  expect(events.filter((e: { kind: string }) => e.kind === 'action.executed')).toHaveLength(1)
})

test('无密钥时保留本地练习，明确告知付费范围', async ({ page }) => {
  await page.goto('/')
  await page.locator('.create').click()
  await page.locator('.choices button').last().click()
  await expect(page.locator('.send-info')).toContainText('test_range_parser.py')
  await expect(page.locator('.error-text')).toContainText('DEEPSEEK_API_KEY')
  await expect(page.getByRole('button', { name: '开始分析' })).toBeDisabled()
  await page.getByRole('button', { name: '取消' }).click()
  await page.getByRole('button', { name: '使用指南' }).click()
  await expect(page.getByText('逐项同意', { exact: false })).toBeVisible()
})

test('窄屏定位选中轮次，切换回放和动作时没有横向页面溢出', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.test-view')).toBeVisible()
  for (const width of [1280, 1000, 820, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 765 })
    await expect(page.locator('[aria-current="step"]')).toBeInViewport({ ratio: 0.8 })
    const overflow = await page.locator('main').evaluate((e) => e.scrollWidth - e.clientWidth)
    expect(overflow).toBeLessThanOrEqual(1)
  }
  await page.getByRole('button', { name: '切换任务侧栏' }).click()
  await page.locator('.samples button').last().click()
  await expect(page.locator('.op-picker')).toBeVisible()
  await page.locator('.op-picker button').last().click()
  await expect(page.locator('.source-code')).toContainText('test_single_element_range')
  expect(await page.locator('main').evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1)
})
