import { mkdirSync, renameSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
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

async function completePractice(page: Page) {
  for (const op of ['list_files', 'read_file("range_parser.py")', 'read_file("test_range_parser.py")']) {
    await expect(page.locator('.command pre')).toContainText(op)
    await page.getByRole('button', { name: '同意执行' }).click()
  }
  await expect(page.locator('.state')).toHaveText('已完成')
}

test('离线对比使用相同输入，压缩后原始结果、摘要和预算均可回看', async ({ page, request }) => {
  const before = await (await request.get('/api/bootstrap')).json()
  await page.goto('/?run=sample-analysis')
  await page.getByLabel('上下文管理').click()
  await expect(page.locator('.bar-chart button')).toHaveCount(3)
  await page.getByRole('button', { name: '当前任务', exact: true }).click()
  await expect(page.locator('.legacy-info')).toContainText('未保存上下文策略')
  await expect(page.locator('.context-task')).toContainText('16,874')
  await page.getByRole('button', { name: '离线策略对比' }).click()
  const comparisons = await (await request.get('/api/context/comparison')).json()
  for (const [index, row] of comparisons.entries()) {
    await page.locator('.bar-chart button').nth(index).click()
    await expect(page.locator('.comparison-info code')).toHaveText(
      row.context.before + ' → ' + row.context.after,
    )
  }
  expect((await (await request.get('/api/bootstrap')).json()).cursor).toBe(before.cursor)
  await page.getByRole('button', { name: '用此策略练习' }).click()
  await expect(page.locator('.strategy-tabs [aria-pressed="true"]')).toHaveText('智能压缩')
  await page.getByRole('button', { name: '开始练习' }).click()
  await completePractice(page)
  await expect(page.locator('.step')).toHaveCount(4)
  await expect(page.locator('.context-change')).toContainText('已压缩历史')
  await page.locator('.context-change').click()
  await expect(page.locator('.context-facts')).toContainText('4 / 4')
  await expect(page.locator('.context-facts')).toContainText('无计费')
  await page.locator('.context-log summary').click()
  await expect(page.locator('.context-log details')).toContainText('第 16 行')
  await page.keyboard.press('Escape')
  await page.reload()
  await page.locator('.step').nth(2).click()
  await expect(page.locator('.answer')).toContainText('本机预设摘要')
  await page.locator('.step').nth(1).click()
  await expect(page.locator('.source-code')).toContainText('def parse_ranges')
  await page.locator('.op-picker button').last().click()
  await expect(page.locator('.source-code')).toContainText('test_single_numbers')
})

test('请求预算只有三次时优先作答，保留工具结果并说明降级原因', async ({ page }) => {
  await page.goto('/')
  await page.locator('.create').click()
  await page.getByRole('button', { name: '预算设置' }).click()
  await page.getByLabel('请求上限').selectOption('3')
  await page.getByRole('button', { name: '历史截断' }).click()
  await page.getByLabel('截断保留目标').press('End')
  await expect(page.getByRole('button', { name: '开始练习' })).toBeDisabled()
  await page.getByLabel('截断保留目标').press('Home')
  await page.getByRole('button', { name: '智能压缩' }).click()
  await page.getByRole('button', { name: '开始练习' }).click()
  await completePractice(page)
  await expect(page.locator('.step')).toHaveCount(3)
  await expect(page.locator('.context-change')).toContainText('已截断历史')
  await page.locator('.context-chip').click()
  await expect(page.locator('.context-log')).toContainText('保留最后一次请求')
  await expect(page.locator('.context-facts')).toContainText('3 / 3')
  await expect(page.locator('.context-log details')).toHaveCount(0)
})

async function openExample(page: Page) {
  const root = test.info().outputPath('demo-project')
  mkdirSync(join(root, 'src'), { recursive: true })
  writeFileSync(join(root, 'README.md'), '# Workspace test')
  writeFileSync(join(root, 'src', 'Main.java'), 'package demo;\nclass Main {}\n' + '// docs\n'.repeat(200))
  writeFileSync(join(root, 'src', 'Other.java'), 'class Other {}')
  writeFileSync(join(root, '.env'), 'IGNORED=dummy')
  await page.goto('/')
  await page.getByRole('button', { name: '切换工作区' }).click()
  await page.getByLabel('本地项目路径').fill(root)
  await page.getByRole('button', { name: '打开工作区', exact: true }).click()
  await expect(page.locator('.meta')).toContainText('3 个可用文件')
  return root
}

test('新工作区搜索、分段预览、限定文件和审批，切换与刷新不扩大范围', async ({ page, request }) => {
  await openExample(page)
  const space = new URL(page.url()).searchParams.get('workspace')
  const term = page.getByLabel('搜索项目文件与代码')
  await term.fill('class Main')
  await term.press('Enter')
  await page.getByRole('button', { name: '第 2 行', exact: true }).click()
  await expect(page.locator('.source-code .hit')).toContainText('class Main')
  await page.getByRole('button', { name: '下一段' }).click()
  await expect(page.locator('.pager')).toContainText('161–202')
  await page.getByRole('button', { name: '选入任务', exact: true }).click()
  await page.getByRole('button', { name: '已选 1 / 12' }).click()
  await expect(page.locator('.file-row')).toHaveCount(1)
  await page.reload()
  await expect(page.getByLabel('选取 src/Main.java')).toBeChecked()
  await page.locator('.create').click()
  await expect(page.locator('.file-tags')).toHaveText('src/Main.java')
  await page.getByRole('button', { name: '开始练习' }).click()
  await expect(page.locator('.command pre')).toContainText('list_files')
  await page.locator('.review-scope summary').click()
  await expect(page.locator('.review-scope code')).toHaveText('src/Main.java')
  const id = new URL(page.url()).searchParams.get('run')
  await page.getByRole('button', { name: '同意执行' }).click()
  await expect(page.locator('.command pre')).toContainText('src/Main.java')
  await page.locator('.samples button').first().click()
  await expect(page.locator('.project')).toHaveText('buggy_app')
  await expect(page.locator('.recent [aria-current]')).toHaveCount(0)
  await page.locator('.return-live').click()
  await expect(page.locator('.project')).toHaveText('demo-project')
  await page.reload()
  await page.getByRole('button', { name: '同意执行' }).click()
  await expect(page.locator('.state')).toHaveText('已完成')
  const run = await (await request.get('/api/runs/' + id)).json()
  expect(run.workspace_id).toBe(space)
  expect(run.selected_files).toEqual(['src/Main.java'])
  expect(run.rounds[0].actions[0].result).toBe('src/Main.java')
  expect(run.rounds.flatMap((s: { actions: unknown[] }) => s.actions)).toHaveLength(2)
  expect(JSON.stringify(run)).not.toContain('Other.java')
  await page.getByRole('button', { name: '项目文件', exact: true }).click()
  await expect(page.getByLabel('选取 src/Main.java')).toBeChecked()
  await expect(page.locator('.recent button')).toHaveCount(1)
  await page.locator('.recent button').first().click()
  await expect(page.locator('.meta')).toContainText('限定 1 个文件')
  await expect(page.locator('.answer')).toContainText('src/Main.java 已读取')
})

test('已选文件消失时显示失效项，清空需要显式操作', async ({ page }) => {
  const root = await openExample(page)
  await page.getByLabel('选取 src/Main.java').check()
  renameSync(join(root, 'src', 'Main.java'), join(root, 'src', 'Renamed.java'))
  await page.getByLabel('刷新文件').click()
  await expect(page.locator('.scope-warning')).toContainText('src/Main.java')
  await expect(page.locator('.start-here')).toBeDisabled()
  await page.getByRole('button', { name: '清空选择，恢复全部范围' }).click()
  await expect(page.locator('.start-here')).toBeEnabled()
  await expect(page.locator('.scope-footer')).toContainText('全部可用文件')
})

test('窄屏可打开工作区、上下文对比和预算，无页面溢出', async ({ page }) => {
  await openExample(page)
  const widthCheck = async () => {
    const overflow = await page
      .locator('main,.bar,.el-dialog,.el-dialog__body,.el-dialog__footer')
      .evaluateAll((items) => Math.max(...items.map((el) => el.scrollWidth - el.clientWidth)))
    expect(overflow).toBeLessThanOrEqual(1)
  }
  for (const width of [820, 390, 320]) {
    await page.setViewportSize({ width, height: 765 })
    await widthCheck()
  }
  await page.getByLabel('切换工作区').click()
  await page.getByRole('button', { name: 'GitHub 仓库' }).click()
  await page.getByLabel('GitHub 仓库地址').fill('https://example.org/owner/repo')
  await page.getByRole('button', { name: '导入公开仓库' }).click()
  await expect(page.locator('.open-project [role="alert"]')).toContainText('公开仓库地址')
  await widthCheck()
  await page.getByRole('button', { name: '取消' }).click()
  await page.getByLabel('上下文管理').click()
  await expect(page.locator('.bar-chart button')).toHaveCount(3)
  await widthCheck()
  await page.locator('.bar-chart button').nth(1).click()
  await page.getByRole('button', { name: '用此策略练习' }).click()
  await expect(page.locator('.strategy-tabs [aria-pressed="true"]')).toHaveText('历史截断')
  await expect(page.locator('.project-info')).toContainText('examples/buggy_app')
  await page.getByRole('button', { name: '预算设置' }).click()
  await widthCheck()
  await page.getByRole('button', { name: '取消' }).click()
})

test('真实分析须明确确认，改问题、策略或预算后重新确认', async ({ page }) => {
  // Only the browser sees an enabled provider. No model key is configured and all submissions are intercepted.
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch()
    const setup = await response.json()
    await route.fulfill({ response, json: { ...setup, deepseek_enabled: true } })
  })
  const submitted: Record<string, unknown>[] = []
  await page.route('**/api/runs', async (route) => {
    submitted.push(route.request().postDataJSON())
    await route.fulfill({ status: 409, json: { detail: '已拦截测试请求' } })
  })
  await openExample(page)
  await page.getByLabel('选取 src/Main.java').check()
  await page.locator('.create').click()
  await page.locator('.choices button').last().click()
  await expect(page.locator('.send-info code')).toHaveText('src/Main.java')
  await expect(page.locator('.policy-facts')).toContainText('65,536')
  const start = page.getByRole('button', { name: '开始分析' })
  const consent = page.locator('.consent input')
  await expect(start).toBeDisabled()
  await consent.check()
  await expect(start).toBeEnabled()
  await page.locator('#question').fill('解释 Main 类')
  await expect(consent).not.toBeChecked()
  await consent.check()
  await page.getByRole('button', { name: '历史截断' }).click()
  await expect(consent).not.toBeChecked()
  await consent.check()
  await page.getByRole('button', { name: '预算设置' }).click()
  await page.getByLabel('请求上限').selectOption('6')
  await expect(consent).not.toBeChecked()
  await expect(start).toBeDisabled()
  await expect(page.locator('.consent')).toContainText('6 次')
  expect(submitted).toHaveLength(0)
  await consent.check()
  await start.click()
  await expect(page.locator('#new-task [role=alert]')).toContainText('已拦截测试请求')
  expect(submitted).toHaveLength(1)
  expect(submitted[0]).toMatchObject({
    consent: true,
    mode: 'deepseek',
    max_calls: 6,
    goal: '解释 Main 类',
    selected_files: ['src/Main.java'],
    context: { strategy: 'truncate', window: 65536 },
  })
})
