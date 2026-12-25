import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'
import { mkdirSync, writeFileSync, renameSync } from 'node:fs'
import { join } from 'node:path'
import type { Run, Setup } from '../src/types'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const ask = (page: Page) => page.getByLabel('输入问题')
const currentAPI = (page: Page) => '/api/runs/' + new URL(page.url()).searchParams.get('run')
const connected = async (page: Page) =>
  expect(page.locator('.connection')).toContainText('已连接', { timeout: 10000 })

function makeSource(name = 'query-engine') {
  const root = test.info().outputPath(name)
  mkdirSync(join(root, 'src'), { recursive: true })
  writeFileSync(join(root, 'README.md'), '# Project notes\n')
  writeFileSync(join(root, 'run.py'), 'def run():\n    return 42\n')
  writeFileSync(
    join(root, 'src', 'Main.java'),
    'package project;\nclass Main {}\n' + '// docs\n'.repeat(200),
  )
  writeFileSync(join(root, 'src', 'Other.java'), 'class Other {}')
  writeFileSync(join(root, '.env'), 'IGNORED=dummy')
  return root
}
async function openProject(page: Page, name?: string) {
  const root = makeSource(name)
  const resp = await page.request.post('/api/workspaces', { data: { path: root } })
  expect(resp.ok()).toBeTruthy()
  const { id } = await resp.json()
  await page.goto('/?workspace=' + id)
  await connected(page)
  await expect(page.locator('.project-kind')).toContainText('4 个文件')
  return root
}
async function send(page: Page, question: string, automatic = false) {
  await ask(page).fill(question)
  await button(page, '发送问题').click()
  await expect(page.locator('.send-question')).toHaveText(question)
  if (automatic) await page.locator('.permission input').check()
  await button(page, '确认发送').click()
  await expect(page.locator('.send-question')).toHaveCount(0)
}
async function allow(page: Page, expected: string) {
  await expect(page.locator('.permission-card h3')).toContainText(expected)
  await button(page, '允许一次').click()
}
async function noOverflow(page: Page) {
  const overflow = await page
    .locator(
      'body,main,.desk,.topbar,.el-dialog,.el-dialog__body,.el-dialog__footer,.ask-tools,.files-pane,.reply,.answer',
    )
    .evaluateAll((items) =>
      items
        .filter((item) => item.scrollWidth - item.clientWidth > 1)
        .map((item) => [item.className, item.scrollWidth - item.clientWidth]),
    )
  expect(overflow).toEqual([])
}
test.afterEach(async ({ request }) => {
  const setup: Setup = await (await request.get('/api/bootstrap')).json()
  for (const run of setup.runs) {
    if (['running', 'waiting'].includes(run.status))
      await request.post('/api/runs/' + run.id + '/cancel', { data: {} })
  }
})

test('首次打开直接选项目，兼容旧书签，不显示回放或练习', async ({ page }) => {
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), workspaces: [], runs: [] } })
  })
  await page.goto('/?run=sample-repair')
  await connected(page)
  await expect(page.locator('.welcome h1')).toHaveText('打开一个项目')
  await expect(page.locator('body')).not.toContainText(/回放|buggy_app|审批练习|策略对比/)
  await button(page, 'GitHub 仓库').click()
  await page.getByLabel('GitHub 仓库地址').fill('https://invalid.example/a/b')
  await button(page, '导入仓库').click()
  await expect(page.locator('.open-project [role="alert"]')).toContainText('公开仓库地址')
  await button(page, '本地文件夹').click()
  await page.getByLabel('本地项目路径').fill(makeSource('order-api'))
  await page.locator('.welcome form .primary').click()
  await expect(page.locator('.intro h1')).toHaveText('order-api')
  await expect(page.locator('.project-kind')).toContainText('4 个文件')
  await expect(ask(page)).toBeVisible()
  await expect(page.locator('.chat-list button')).toHaveCount(0)
})

test('查找文件、定位行、翻页和选择范围，刷新后仍绑定当前项目', async ({ page }) => {
  const root = await openProject(page)
  await button(page, '项目文件').click()
  const term = page.getByLabel('搜索文件或代码')
  await term.fill('Main.java')
  await expect(page.locator('.tree-file')).toHaveCount(1)
  await term.fill('class Main')
  await term.press('Enter')
  await button(page, '第 2 行').click()
  await expect(page.locator('.source-code .hit')).toContainText('class Main')
  await expect(button(page, '自动换行')).toHaveAttribute('aria-pressed', 'true')
  await button(page, '自动换行').click()
  await expect(page.locator('.source-code.wrapped')).toHaveCount(0)
  await button(page, '放大面板').click()
  await expect(page.locator('.files-pane.expanded')).toBeVisible()
  await button(page, '下一段').click()
  await expect(page.locator('.pager')).toContainText('161–202')
  await button(page, '上一段').click()
  await expect(page.locator('.pager')).toContainText('1–160')
  await page.locator('.pager .secondary').click()
  await button(page, '返回文件列表').click()
  await button(page, '已选 1 / 12').click()
  await expect(page.locator('.tree-file')).toHaveCount(1)
  await button(page, '完成').click()
  await page.reload()
  await connected(page)
  await expect(button(page, '移除 src/Main.java')).toBeVisible()
  await ask(page).fill('入口在哪里')
  await button(page, '项目文件').click()
  await expect(page.getByLabel('选取 src/Main.java')).toBeChecked()
  renameSync(join(root, 'src', 'Main.java'), join(root, 'src', 'Modified.java'))
  await button(page, '刷新文件').click()
  await expect(page.locator('.danger-note')).toContainText('已选文件不可用')
  await button(page, '关闭项目文件').click()
  await expect(button(page, '发送问题')).toBeDisabled()
  await button(page, '移除 src/Main.java').click()
  await expect(button(page, '发送问题')).toBeEnabled()
})

test('发送前确认范围，重复点击不会放行下一项，拒绝后可以继续', async ({ page }) => {
  await openProject(page)
  await button(page, '添加 README.md').click()
  await button(page, '添加 run.py').click()
  await ask(page).fill('入口脚本作用')
  await ask(page).press('Shift+Enter')
  await ask(page).pressSequentially('run')
  await expect(ask(page)).toHaveValue('入口脚本作用\nrun')
  await ask(page).press('Enter')
  await expect(page.locator('.scope-list')).toContainText('README.md')
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.getByRole('dialog')).toContainText('按量计费')
  await button(page, '确认发送').click()
  await expect(page.locator('.permission-card')).toContainText('查看项目目录')
  await button(page, '允许一次').dblclick()
  await expect(page.locator('.permission-card h3')).toContainText('README.md')
  await button(page, '拒绝').click()
  await page.getByLabel('拒绝原因').fill('只检查启动脚本')
  await button(page, '确认拒绝').click()
  await allow(page, 'run.py')
  await expect(page.locator('.answer')).toContainText('run.py:1')
  await page.locator('.details-toggle').click()
  await expect(page.locator('.trace')).toContainText('只检查启动脚本')
  await expect(page.locator('.trace')).toContainText('已拒绝')
  const doc: Run = await (await page.request.get(currentAPI(page))).json()
  expect(doc.rounds.flatMap((s) => s.actions.map((a) => a.status))).toEqual(['done', 'rejected', 'done'])
  expect(JSON.stringify(doc)).not.toContain('Project notes')
})

test('一次授权所选文件，回答可引用本次代码，追问默认不续授权', async ({ page, context }) => {
  const root = await openProject(page)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await button(page, '添加 run.py').click()
  const outgoing: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('invalid.example')) outgoing.push(req.url())
  })
  await send(page, '检查格式及入口', true)
  const answer = page.locator('.answer')
  await expect(answer.locator('table')).toHaveCount(1)
  await expect(answer).toContainText('<script>alert(1)</script>')
  await expect(answer.locator('script,img,iframe,a')).toHaveCount(0)
  expect(outgoing).toEqual([])
  await button(page, '复制代码').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("print('ok')")
  await button(page, '复制回答').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('## 分析结果')
  const doc: Run = await (await page.request.get(currentAPI(page))).json()
  expect(doc.selected_files).toEqual(['run.py'])
  expect(doc.rounds.flatMap((s) => s.actions).every((a) => a.scoped)).toBeTruthy()
  expect(JSON.stringify(doc)).not.toContain('Other.java')
  writeFileSync(join(root, 'run.py'), 'def replacement():\n    return 1\n')
  await answer.locator('.citation').click()
  await expect(page.locator('.snapshot .hit')).toContainText('def run')
  await button(page, '查看当前文件').click()
  await expect(page.locator('.files-pane .hit')).toContainText('def replacement')
  await button(page, '关闭项目文件').click()
  await ask(page).fill('如何调整？')
  await button(page, '发送问题').click()
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.getByRole('dialog')).toContainText('上一轮问题')
  await button(page, '确认发送').click()
  await expect(answer.last()).toContainText('收到上一个回答')
  await expect(page.locator('.chat-list button')).toHaveCount(1)
  await page.reload()
  await connected(page)
  await expect(answer).toHaveCount(2)
  const next: Run = await (await page.request.get(currentAPI(page))).json()
  expect(next.parent_id).toBe(doc.id)
  expect(next.allow_selected).toBe(false)
  await page.keyboard.press('Control+k')
  await expect(page.locator('.home .attachments')).toHaveCount(0)
})

test('断线期间的批准只执行一次，重连和刷新能继续，停止后保留记录', async ({ page, context, request }) => {
  const sockets: WebSocketRoute[] = []
  await page.routeWebSocket(/\/api\/updates/, (ws) => {
    sockets.push(ws, ws.connectToServer())
  })
  await openProject(page)
  await send(page, '检查文件')
  await expect(page.locator('.permission-card')).toContainText('查看项目目录')
  const path = currentAPI(page)
  const doc: Run = await (await request.get(path)).json()
  await context.setOffline(true)
  try {
    expect(sockets).toHaveLength(2)
    await Promise.all(sockets.map((socket) => socket.close()))
    await expect(page.locator('.connection')).toContainText('重连中')
    await expect(button(page, '允许一次')).toBeDisabled()
    const response = await request.post(path + '/actions/' + doc.rounds[0].actions[0].id, {
      data: { allow: true },
    })
    expect(response.ok()).toBeTruthy()
  } finally {
    await context.setOffline(false)
  }
  await connected(page)
  expect(sockets.length).toBeGreaterThanOrEqual(4)
  await expect(page.locator('.permission-card h3')).toContainText('README.md')
  await page.keyboard.press('Control+k')
  await expect(page.locator('.return-running')).toContainText('返回当前对话')
  await page.locator('.return-running').click()
  await expect(page.locator('.permission-card')).toBeVisible()
  await page.reload()
  await connected(page)
  await expect(page.locator('.permission-card')).toContainText('README.md')
  await button(page, '停止').click()
  await button(page, '确认停止').click()
  await expect(page.locator('.inline-status')).toContainText('已停止')
  await button(page, '重新提问').click()
  await expect(ask(page)).toHaveValue('检查文件')
  const events = await (await request.get(path + '/events')).json()
  expect(events.filter((e: { kind: string }) => e.kind === 'action.executed')).toHaveLength(1)
  expect(events.at(-1).kind).toBe('run.cancelled')
})
test('长回复保留文字并需用户确认后继续', async ({ page }) => {
  await openProject(page)
  await button(page, '添加 run.py').click()
  await send(page, '停止输出', true)
  await expect(page.locator('.inline-status')).toContainText('长度上限')
  await expect(page.locator('.answer')).toContainText('run.py:1')
  await button(page, '继续回答').click()
  await expect(ask(page)).toHaveValue(/继续回答/)
  await expect(page.locator('.exchange')).toHaveCount(1)
  await button(page, '发送问题').click()
  await expect(page.locator('.permission input')).not.toBeChecked()
  await button(page, '确认发送').click()
  await expect(page.locator('.answer').last()).toContainText('收到上一个回答')
})
test('设置保存后触发压缩，显示真实的请求记录、用量和原始结果', async ({ page }) => {
  await openProject(page)
  await button(page, '模型与上下文设置').click()
  await button(page, '历史截断').click()
  await page.getByLabel('保留比例').press('End')
  await expect(button(page, '保存设置')).toBeDisabled()
  await page.getByLabel('保留比例').press('Home')
  await button(page, '智能压缩').click()
  await page.getByLabel('目标窗口').selectOption('1024')
  await button(page, '保存设置').click()
  await page.reload()
  await connected(page)
  await button(page, '添加 run.py').click()
  await send(page, '分析启动', true)
  await expect(page.locator('.answer')).toBeVisible()
  await button(page, '上下文与用量').click()
  await expect(page.locator('.metrics')).toContainText('4 / 4')
  await expect(page.locator('.metrics')).toContainText('3,198')
  await expect(page.locator('.log-list')).toContainText('压缩历史')
  await page.locator('.log-list summary').click()
  await expect(page.locator('.log-list details')).toContainText('已检查项目')
  await button(page, '完成').click()
  await page.locator('.details-toggle').click()
  await page.locator('.op-target').last().click()
  await expect(page.locator('.snapshot')).toContainText('def run')
})
test('修改预算要求重新确认所选范围，避免误发，保留草稿', async ({ page }) => {
  await openProject(page)
  await button(page, '添加 run.py').click()
  const outgoing: Record<string, unknown>[] = []
  await page.route('**/api/runs', async (route) => {
    outgoing.push(route.request().postDataJSON())
    await route.fulfill({ status: 409, json: { detail: '测试请求暂不可用' } })
  })
  await ask(page).fill('分析入口')
  await button(page, '发送问题').click()
  await page.locator('.permission input').check()
  await page.locator('.budget-link').click()
  await page.getByLabel('请求上限').selectOption('6')
  await button(page, '历史截断').click()
  await button(page, '保存设置').click()
  await expect(ask(page)).toHaveValue('分析入口')
  await button(page, '发送问题').click()
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.locator('.budget-link')).toContainText('6 次')
  expect(outgoing).toHaveLength(0)
  await button(page, '确认发送').click()
  await expect(page.locator('.el-dialog [role=alert]')).toContainText('暂不可用')
  expect(outgoing).toHaveLength(1)
  expect(outgoing[0]).toMatchObject({
    consent: true,
    max_calls: 6,
    goal: '分析入口',
    allow_selected: false,
    selected_files: ['run.py'],
    context: { strategy: 'truncate' },
  })
  await button(page, '取消').click()
  await expect(ask(page)).toHaveValue('分析入口')
})
test('未配置模型仍能搜索和预览本地项目，无付费请求入口', async ({ page }) => {
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), deepseek_enabled: false } })
  })
  await openProject(page)
  await expect(page.locator('.ask-note')).toContainText('尚未配置')
  await ask(page).fill('入口脚本')
  await button(page, '发送问题').click()
  await expect(page.getByRole('dialog')).toContainText('DEEPSEEK_API_KEY')
  await expect(button(page, '确认发送')).toHaveCount(0)
  await button(page, '取消').click()
  await page.locator('.file-open[title="run.py"]').click()
  await expect(page.locator('.source-code')).toContainText('return 42')
})

test('项目间切换保留各自的草稿和选择，快捷键搜索对话并切换主题', async ({ page }) => {
  const root = await openProject(page, 'worker')
  await send(page, '直接回答 解析异常', false)
  await expect(page.locator('.answer')).toContainText('已收到问题')
  await page.keyboard.press('Control+k')
  await expect(page.locator('.home')).toBeVisible()
  await ask(page).fill('第一份草稿')
  await button(page, '添加 run.py').click()
  await button(page, '添加项目').click()
  await page.getByLabel('本地项目路径').fill(makeSource('gateway'))
  await button(page, '打开项目').click()
  await expect(page.locator('.intro h1')).toHaveText('gateway')
  await expect(ask(page)).toHaveValue('')
  await expect(page.locator('.attachments')).toHaveCount(0)
  await expect(page.locator('.chat-list button')).toHaveCount(0)
  await button(page, '切换项目').click()
  await page.locator('.space-list button').filter({ hasText: root }).click()
  await expect(ask(page)).toHaveValue('第一份草稿')
  await expect(button(page, '移除 run.py')).toBeVisible()
  await page.keyboard.press('Control+p')
  const search = page.getByLabel('搜索全部对话')
  await search.fill('解析异常')
  await search.press('Enter')
  await expect(page.locator('.answer')).toContainText('已收到问题')
  await button(page, '切换深色').click()
  await page.reload()
  await connected(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.keyboard.press('Control+b')
  await expect(page.locator('.sidebar')).toBeHidden()
  await button(page, '展开侧栏').click()
  await button(page, '切换浅色').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
})
test('笔记本和平板手机均能使用文件面板、确认发送、阅读和引用', async ({ page }) => {
  await openProject(page, 'a-very-long-repository-name-that-needs-to-fit')
  for (const width of [1280, 1024, 941, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 720 })
    await noOverflow(page)
    await button(page, '项目文件').click()
    await expect(page.locator('.files-pane')).toBeVisible()
    await noOverflow(page)
    await button(page, '关闭项目文件').click()
  }
  await button(page, '模型与上下文设置').click()
  await noOverflow(page)
  await button(page, '取消').click()
  await button(page, '添加 run.py').click()
  await ask(page).fill('检查格式' + 'a'.repeat(150))
  await button(page, '发送问题').click()
  await noOverflow(page)
  await page.locator('.permission input').check()
  await button(page, '确认发送').click()
  await expect(page.locator('.answer .citation')).toBeVisible()
  await noOverflow(page)
  await page.locator('.answer .citation').click()
  await expect(page.locator('.snapshot .hit')).toContainText('def run')
  await noOverflow(page)
  await button(page, '关闭').click()
  await button(page, '上下文与用量').click()
  await noOverflow(page)
  await button(page, '完成').click()
  await button(page, '展开侧栏').click()
  await expect(page.locator('.sidebar')).toBeVisible()
  await button(page, '收起侧栏').click()
})

test('打开长回复定位到首段，搜索中间问题可以返回当时的回答', async ({ page }) => {
  await openProject(page)
  await send(page, '长段落')
  const heading = page.getByRole('heading', { name: '回答起点' })
  await expect(heading).toBeInViewport()
  await page.reload()
  await connected(page)
  await expect(heading).toBeInViewport()
  await send(page, '请分析中间的依赖关系')
  await expect(page.locator('.answer')).toHaveCount(2)
  await send(page, '最后的问题')
  await expect(page.locator('.answer')).toHaveCount(3)
  await page.keyboard.press('Control+p')
  await page.getByLabel('搜索全部对话').fill('中间的依赖关系')
  const hit = page.locator('.search-list button').first()
  await expect(hit).toContainText('中间的依赖关系')
  await hit.click()
  await expect(page.locator('.answer')).toHaveCount(2)
  await expect(page.locator('.question').last()).toContainText('中间的依赖关系')
})
test('未关联项目的旧问答只出现在归档，对新项目和发送范围没有影响', async ({ page }) => {
  const legacyId = 'a'.repeat(32)
  const old = {
    id: legacyId,
    workspace_id: 'practice',
    parent_id: null,
    status: 'completed',
    created_at: null,
    revision: 4,
    title: '早期的真实问题',
  }
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch()
    const setup = await response.json()
    await route.fulfill({ response, json: { ...setup, runs: [old, ...setup.runs] } })
  })
  await page.route('**/api/runs/' + legacyId, async (route) => {
    await route.fulfill({
      json: {
        ...old,
        goal: old.title,
        answer: '保留的历史回答',
        selected_files: [],
        rounds: [],
        max_calls: 4,
      },
    })
  })
  await openProject(page)
  await page.keyboard.press('Control+p')
  await expect(page.locator('.search-list')).not.toContainText(old.title)
  await button(page, '已归档').click()
  await page.locator('.search-list button').filter({ hasText: old.title }).click()
  await expect(page.locator('.answer')).toHaveText('保留的历史回答')
  await expect(ask(page)).toHaveCount(0)
  await page.keyboard.press('Control+k')
  await expect(page.locator('.intro h1')).toHaveText('query-engine')
  await expect(ask(page)).toHaveValue('')
})
