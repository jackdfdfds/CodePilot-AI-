import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync, renameSync, unlinkSync } from 'node:fs'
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
async function attach(page: Page, path: string) {
  await button(page, '选择文件').click()
  await page.getByLabel('选取 ' + path, { exact: true }).check()
  await button(page, '完成').click()
  await expect(button(page, '移除 ' + path)).toBeVisible()
}
async function send(page: Page, question: string, automatic = false) {
  await ask(page).fill(question)
  if (automatic) await page.getByRole('checkbox', { name: /本次直接读取所选/ }).check()
  const sent = page.waitForResponse('**/api/runs')
  await button(page, '发送问题').click()
  const response = await sent
  expect(response.ok()).toBeTruthy()
  await expect(page).toHaveURL(new RegExp('run=' + (await response.json()).id))
  await expect(page.getByRole('dialog')).toHaveCount(0)
}
async function allow(page: Page, expected: string) {
  await expect(page.locator('.permission-card h3')).toContainText(expected)
  await button(page, '允许一次').click()
}
async function checkEditor(page: Page, text: string, line?: number, count = 1) {
  const editor = page.locator('.files-pane .monaco-container')
  await expect(editor.locator('.view-lines')).toContainText(text)
  if (line) {
    await expect(editor).toHaveAttribute('data-focus-line', String(line))
    await expect(editor.locator('.source-highlight')).toHaveCount(count)
    await expect(editor.locator('.source-highlight').first()).toBeInViewport()
    await expect(
      editor.locator('.line-numbers').filter({ hasText: new RegExp('^' + line + '$') }),
    ).toBeInViewport()
  }
}
async function noOverflow(page: Page) {
  const overflow = await page
    .locator(
      'body,main,.desk,.topbar,.brand,.pilot-brand,.el-dialog,.el-dialog__body,.el-dialog__footer,.ask-tools,.files-pane,.reply,.answer,.references,.prefs-content,.service-list,.model-menu,.service-detail,.decision,.grant-scope,.share-history,.ask-note,.access-menu,.doc-scroll,.project-doc,.reader-tools,.reader-popup,.pager,.reading-file,.source-code.wrapped,.undo-host,.undo-notice,.progress-pause,.pause-actions,.trace-op',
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
  for (const p of setup.providers) {
    if (p.source === 'session' || p.source === 'windows') {
      await request.delete('/api/providers/' + p.id + '/credential')
    }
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
  const icon = await page.locator('link[rel="icon"]').evaluate((link: HTMLLinkElement) => link.href)
  const mark = page.locator('.topbar .pilot-brand img')
  await expect(mark).toHaveJSProperty('src', icon)
  await mark.evaluate((image: HTMLImageElement) => image.decode())
  await expect(page.locator('.topbar .pilot-wordmark')).toBeVisible()
  await expect(page.locator('body')).not.toContainText(/回放|buggy_app|审批练习|策略对比/)
  await button(page, 'GitHub 仓库').click()
  await page.getByLabel('GitHub 仓库地址').fill('https://invalid.example/a/b')
  await button(page, '导入仓库').click()
  await expect(page.locator('.open-project [role="alert"]')).toContainText('公开仓库地址')
  await button(page, '本地文件夹').click()
  await page.getByLabel('本地项目路径').fill(makeSource('order-api'))
  await page.locator('.welcome form .primary').click()
  await expect(page.locator('.project-row .project-name')).toHaveText('order-api')
  await expect(page.locator('.sidebar .pilot-brand img')).toHaveJSProperty('src', icon)
  await expect(page.locator('.sidebar .pilot-wordmark')).toBeVisible()
  await expect(page.locator('.project-kind')).toContainText('4 个文件')
  await expect(ask(page)).toBeVisible()
  await expect(page.locator('.chat-list .nav-btn')).toHaveCount(0)
})

test('查找文件、定位行、连续阅读和选择范围，刷新后仍绑定当前项目', async ({ page }) => {
  const root = await openProject(page)
  await button(page, '项目文件').click()
  const term = page.getByLabel('搜索文件或代码')
  await term.fill('Main.java')
  await expect(page.locator('.tree-file')).toHaveCount(1)
  await term.fill('class Main')
  await term.press('Enter')
  await button(page, '第 2 行').click()
  await checkEditor(page, 'class Main', 2)
  await expect(button(page, '自动换行')).toHaveAttribute('aria-pressed', 'true')
  await button(page, '自动换行').click()
  await expect(button(page, '自动换行')).toHaveAttribute('aria-pressed', 'false')
  await button(page, '放大面板').click()
  await expect(page.locator('.files-pane.expanded')).toBeVisible()
  await expect(page.locator('.monaco-editor')).toBeVisible()
  await expect(page.locator('.pager')).toContainText('202 行')
  await button(page, '跳转到行').click()
  await page.locator('.line-form input').fill('202')
  await button(page, '跳转').click()
  await checkEditor(page, '// docs', 202)
  await button(page, '切换轻量视图').click()
  await expect(page.locator('.source-code [data-line]')).toHaveCount(202)
  await expect(page.locator('.source-code.wrapped')).toHaveCount(0)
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

async function holdRequest(page: Page, path: string) {
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route(
    path,
    async (route) => {
      await held
      await route.continue()
    },
    { times: 1 },
  )
  return { request: page.waitForRequest(path), release }
}

test('发送时右栏可继续阅读，首轮和追问都保留所选范围的搜索结果', async ({ page }) => {
  await openProject(page, 'panel-search')
  await button(page, '项目文件').click()
  const panel = page.getByRole('complementary', { name: '项目文件面板' })
  await page.getByLabel('选取 src/Main.java', { exact: true }).check()
  await button(page, '已选 1 / 12').click()
  const search = page.getByLabel('搜索文件或代码')
  await search.fill('class Main')
  await search.press('Enter')
  const line = button(page, '第 2 行')
  await expect(line).toBeVisible()
  await ask(page).fill('直接回答 入口')
  const { request, release } = await holdRequest(page, '**/api/runs')
  try {
    await ask(page).press('Enter')
    expect((await request).postDataJSON().selected_files).toEqual(['src/Main.java'])
    await expect(panel).toBeInViewport()
    await expect(panel).not.toHaveAttribute('inert', '')
    await line.click()
    await checkEditor(page, 'class Main', 2)
    await expect(panel.locator('.pager button.secondary')).toBeDisabled()
    await button(page, '返回文件列表').click()
  } finally {
    release()
  }
  await expect(page.locator('.answer')).toContainText('已收到问题')
  await expect(line).toBeVisible()
  await line.click()
  await checkEditor(page, 'class Main', 2)
  await send(page, '直接回答 继续')
  await expect(page.locator('.answer').last()).toContainText('收到上一个回答')
  await checkEditor(page, 'class Main', 2)
  await button(page, '返回文件列表').click()
  await expect(line).toBeVisible()
  await button(page, '移除 src/Main.java').click()
  await expect(line).toHaveCount(0)
  await expect(button(page, '显示全部')).toHaveCount(0)
  await noOverflow(page)
})

test('发送时右栏保持正在阅读的源码，提案生成后由用户打开审查', async ({ page }) => {
  await rangeProject(page, 'panel-source')
  await button(page, '项目文件').click()
  await page.locator('.tree-file[title="range_parser.py"]').click()
  await checkEditor(page, 'def parse_ranges')
  await propose(page, '修复区间右端点')
  await checkEditor(page, 'def parse_ranges')
  await expect(page.locator('.patch-pane')).toHaveCount(0)
  await button(page, '审查修改').click()
  await readyDiff(page)
  await expect(page.locator('.files-pane')).toHaveCount(1)
})

test('发送时右栏保留当前补丁及文件，直到新提案就绪或切换对话', async ({ page }) => {
  const { source } = await rangeProject(page, 'panel-followup')
  await propose(page)
  const first = currentAPI(page)
  await readyDiff(page)
  const panel = page.locator('.patch-pane')
  const selected = panel.locator('.patch-files button[title="old_notes.md"]')
  await selected.click()
  await expect(selected).toHaveAttribute('aria-pressed', 'true')
  await ask(page).fill('直接回答 解释原因')
  const { request, release } = await holdRequest(page, '**/api/runs')
  try {
    await ask(page).press('Enter')
    expect((await request).postDataJSON().parent_id).toBe(first.split('/').at(-1))
    await expect(panel).toBeInViewport()
    await expect(selected).toHaveAttribute('aria-pressed', 'true')
    await expect(button(page, '应用修改')).toBeDisabled()
  } finally {
    release()
  }
  await expect(page.locator('.answer').last()).toContainText('收到上一个回答')
  await expect(selected).toHaveAttribute('aria-pressed', 'true')
  await expect(button(page, '应用修改')).toBeEnabled()
  await send(page, '仅修复区间右端点')
  const latest = currentAPI(page)
  await expect(button(page, '本次都允许')).toBeVisible()
  await expect(selected).toHaveAttribute('aria-pressed', 'true')
  await expect(button(page, '应用修改')).toBeDisabled()
  await button(page, '本次都允许').click()
  await expect(page.locator('.patch-card')).toHaveCount(2)
  await expect(panel.locator('.patch-files button')).toHaveCount(1)
  await readyDiff(page)
  await expect(button(page, '应用修改')).toBeEnabled()
  const decision = page.waitForRequest((req) => req.method() === 'POST' && req.url().endsWith('/patch'))
  await button(page, '丢弃').click()
  expect(new URL((await decision).url()).pathname).toBe(latest + '/patch')
  await expect(panel.locator('.patch-status')).toHaveText('已丢弃')
  expect((await (await page.request.get(first)).json()).patch.status).toBe('pending')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  await page.keyboard.press('Control+k')
  await expect(panel).toHaveCount(0)
})

test('手机发送后主动打开文件，迟到的回执不会关闭阅读面板', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 })
  await openProject(page, 'panel-mobile')
  await ask(page).fill('直接回答 入口')
  const { request, release } = await holdRequest(page, '**/api/runs')
  const source = page.locator('.files-pane .source-code')
  try {
    await button(page, '发送问题').click()
    await request
    await button(page, '项目文件').click()
    await page.locator('.tree-file[title="run.py"]').click()
    await expect(source).toContainText('return 42')
  } finally {
    release()
  }
  await expect(page.locator('.answer')).toContainText('已收到问题')
  await expect(source).toBeInViewport()
  await expect(page.locator('main')).toHaveAttribute('inert', '')
  await button(page, '关闭项目文件').click()
  await expect(ask(page)).toBeEditable()
  await noOverflow(page)
})

test('发送后切回同名旧问题，迟到的回执不会打开旧提案', async ({ page }) => {
  await rangeProject(page, 'panel-same-question')
  const goal = '修复区间右端点'
  await propose(page, goal)
  await readyDiff(page)
  const original = currentAPI(page)
  await page.keyboard.press('Control+k')
  await ask(page).fill(goal)
  const { request, release } = await holdRequest(page, '**/api/runs')
  try {
    await ask(page).press('Enter')
    await request
    await page.locator('.chat-list .nav-btn').first().click()
    await expect(button(page, '审查修改')).toBeVisible()
    await expect(page.locator('.patch-pane')).toHaveCount(0)
  } finally {
    release()
  }
  await expect(page.locator('.chat-row')).toHaveCount(2)
  await expect(ask(page)).toBeEditable()
  expect(currentAPI(page)).toBe(original)
  await expect(page.locator('.patch-pane')).toHaveCount(0)
  await button(page, '审查修改').click()
  await readyDiff(page)
})

for (const width of [1440, 390]) {
  test('切换视图仍高亮手动跳转的正确行，宽度 ' + width, async ({ page }) => {
    const mobile = width < 760
    await page.setViewportSize({ width, height: mobile ? 844 : 900 })
    const root = await openProject(page)
    writeFileSync(
      join(root, 'src', 'Main.java'),
      Array.from({ length: 202 }, (_, i) => '// sample ' + (i + 1)).join('\r\n') + '\r\n',
    )
    await button(page, '项目文件').click()
    await page.locator('.tree-file[title="src/Main.java"]').click()
    await expect(button(page, '跳转到行')).toBeVisible()
    const verify = async (monaco: boolean, line: number) => {
      if (monaco) return checkEditor(page, '// sample ' + line, line)
      const hit = page.locator('.source-code .hit')
      await expect(hit).toHaveCount(1)
      await expect(hit).toHaveAttribute('data-line', String(line))
      await expect(hit.locator('code')).toHaveText('// sample ' + line)
      await expect(hit).toBeInViewport()
    }
    for (const line of [202, 150, 1]) {
      await page.keyboard.press('Control+g')
      await page.locator('.line-form input').fill(String(line))
      await page.locator('.line-form input').press('Enter')
      await verify(!mobile, line)
      await button(page, mobile ? '切换 Monaco 代码视图' : '切换轻量视图').click()
      await verify(mobile, line)
      await button(page, mobile ? '切换轻量视图' : '切换 Monaco 代码视图').click()
      await verify(!mobile, line)
    }
  })
}

test('自由滚动后切换视图保留阅读位置，不把首个可见行变成高亮', async ({ page }) => {
  await openProject(page)
  await button(page, '项目文件').click()
  await page.locator('.tree-file[title="src/Main.java"]').click()
  await button(page, '切换轻量视图').click()
  const rows = page.locator('.source-code')
  const hit = rows.locator('.hit')
  for (const jump of [false, true]) {
    if (jump) {
      await button(page, '跳转到行').click()
      await page.locator('.line-form input').fill('150')
      await button(page, '跳转').click()
      await expect(hit).toBeInViewport()
    }
    await rows.locator('[data-line="64"]').evaluate((el) => el.scrollIntoView({ block: 'start' }))
    await button(page, '切换 Monaco 代码视图').click()
    const editor = page.locator('.files-pane .monaco-container')
    await expect(editor.locator('.line-numbers').filter({ hasText: /^67$/ })).toBeInViewport()
    if (jump) await expect(editor).toHaveAttribute('data-focus-line', '150')
    else await expect(editor).not.toHaveAttribute('data-focus-line')
    await button(page, '切换轻量视图').click()
    await expect(rows.locator('[data-line="67"]')).toBeInViewport()
    await expect(hit).toHaveCount(jump ? 1 : 0)
    if (jump) await expect(hit).toHaveAttribute('data-line', '150')
  }
})

test('按回车直接发送，重复点击不会放行下一项，可在拒绝前填写反馈', async ({ page }) => {
  await openProject(page)
  await attach(page, 'README.md')
  await attach(page, 'run.py')
  await ask(page).fill('入口脚本作用')
  await ask(page).press('Shift+Enter')
  await ask(page).pressSequentially('run')
  await expect(ask(page)).toHaveValue('入口脚本作用\nrun')
  await expect(button(page, '移除 README.md')).toBeVisible()
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.locator('.budget-link')).toContainText('按量计费')
  await ask(page).press('Enter')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.permission-card')).toContainText('查看项目目录')
  await button(page, '允许一次').dblclick()
  await expect(page.locator('.permission-card h3')).toContainText('README.md')
  await button(page, '填写拒绝原因').click()
  await page.getByRole('textbox', { name: '拒绝原因', exact: true }).fill('只检查启动脚本')
  await button(page, '拒绝').click()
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
  await attach(page, 'run.py')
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
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await checkEditor(page, 'def replacement', 1)
  await expect(page.locator('.pager')).toContainText('引用内容已变化')
  await button(page, '查看读取片段').click()
  await expect(page.locator('.files-pane .hit')).toContainText('def run')
  await expect(page.locator('.reader-language')).toContainText('第 1–2 行')
  await button(page, '查看当前文件').click()
  await checkEditor(page, 'def replacement', 1)
  await button(page, '关闭项目文件').click()
  await ask(page).fill('如何调整？')
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.locator('.budget-link')).toHaveAttribute('title', /上一轮问答/)
  await button(page, '发送问题').click()
  await expect(answer.last()).toContainText('收到上一个回答')
  await expect(page.locator('.chat-list .nav-btn')).toHaveCount(1)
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
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.inline-status')).toContainText('已停止')
  await button(page, '重新提问').click()
  await expect(ask(page)).toHaveValue('检查文件')
  const events = await (await request.get(path + '/events')).json()
  expect(events.filter((e: { kind: string }) => e.kind === 'action.executed')).toHaveLength(1)
  expect(events.at(-1).kind).toBe('run.cancelled')
})
test('长回复保留文字，继续回答可先编辑再直接发送', async ({ page }) => {
  await openProject(page)
  await attach(page, 'run.py')
  await send(page, '停止输出', true)
  await expect(page.locator('.inline-status')).toContainText('长度上限')
  await expect(page.locator('.answer')).toContainText('run.py:1')
  await button(page, '继续回答').click()
  await expect(ask(page)).toHaveValue(/继续回答/)
  await expect(page.locator('.exchange')).toHaveCount(1)
  await expect(page.locator('.permission input')).not.toBeChecked()
  await button(page, '发送问题').click()
  await expect(page.locator('.answer').last()).toContainText('收到上一个回答')
})
test('设置保存后触发压缩，显示真实的请求记录、用量和原始结果', async ({ page }) => {
  await openProject(page)
  await button(page, '选择模型').click()
  await page.getByRole('menuitem', { name: '高级设置' }).click()
  await page.getByLabel('上下文策略').selectOption('truncate')
  await page.getByLabel('保留比例').press('End')
  await expect(button(page, '保存设置')).toBeDisabled()
  await page.getByLabel('保留比例').press('Home')
  await page.getByLabel('上下文策略').selectOption('compact')
  await page.getByLabel('目标窗口').selectOption('1024')
  await button(page, '保存设置').click()
  await page.reload()
  await connected(page)
  await attach(page, 'run.py')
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
  await page.locator('.op-target').first().click()
  await expect(page.locator('.files-pane .raw-result')).toContainText('run.py')
  await page.locator('.op-target').last().click()
  await checkEditor(page, 'def run')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})
test('修改预算撤掉临时读取授权，请求失败时草稿和选择保留，重试不产生新编号', async ({ page }) => {
  await openProject(page)
  await attach(page, 'run.py')
  const outgoing: Record<string, unknown>[] = []
  await page.route('**/api/runs', async (route) => {
    outgoing.push(route.request().postDataJSON())
    await route.fulfill({ status: 409, json: { detail: '测试请求暂不可用' } })
  })
  await ask(page).fill('分析入口')
  await page.locator('.permission input').check()
  await page.locator('.budget-link').click()
  await page.getByLabel('请求上限', { exact: true }).selectOption('6')
  await page.getByLabel('上下文策略').selectOption('truncate')
  await button(page, '保存设置').click()
  await expect(ask(page)).toHaveValue('分析入口')
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.locator('.budget-link')).toContainText('6 次')
  expect(outgoing).toHaveLength(0)
  await button(page, '发送问题').click()
  await expect(page.locator('.alert.global')).toContainText('暂不可用')
  await expect(page.locator('.alert.global')).toBeInViewport()
  expect(outgoing).toHaveLength(1)
  expect(outgoing[0]).toMatchObject({
    consent: true,
    intent: 'auto',
    max_calls: 6,
    goal: '分析入口',
    allow_selected: false,
    selected_files: ['run.py'],
    context: { strategy: 'truncate' },
  })
  await expect(ask(page)).toHaveValue('分析入口')
  await expect(button(page, '移除 run.py')).toBeVisible()
  await expectUnifiedComposer(page)
  await ask(page).press('Enter')
  await expect(page.locator('.alert.global')).toContainText('暂不可用')
  expect(outgoing).toHaveLength(2)
  expect(outgoing[1]).toEqual(outgoing[0])
})
test('未配置模型仍能搜索和预览本地项目，无付费请求入口', async ({ page }) => {
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch()
    const data: Setup = await response.json()
    await route.fulfill({
      response,
      json: {
        ...data,
        deepseek_enabled: false,
        providers: data.providers.map((p) => ({ ...p, configured: false, source: 'none' })),
      },
    })
  })
  await openProject(page)
  await expect(page.locator('.ask-note')).toContainText('尚未配置')
  await ask(page).fill('入口脚本')
  await button(page, '发送问题').click()
  await expect(page.getByRole('dialog')).toContainText('添加 API Key')
  await expect(button(page, '添加 DeepSeek')).toBeVisible()
  await expect(button(page, '确认发送')).toHaveCount(0)
  await button(page, '关闭设置').click()
  await button(page, '项目文件').click()
  await page.locator('.tree-file[title="run.py"]').click()
  await checkEditor(page, 'return 42')
})

test('项目间切换保留各自的草稿和选择，快捷键搜索对话并切换主题', async ({ page }) => {
  const root = await openProject(page, 'worker')
  await send(page, '直接回答 解析异常', false)
  await expect(page.locator('.answer')).toContainText('已收到问题')
  await page.keyboard.press('Control+k')
  await expect(page.locator('.home')).toBeVisible()
  await ask(page).fill('第一份草稿')
  await attach(page, 'run.py')
  await button(page, '添加项目').click()
  await page.getByLabel('本地项目路径').fill(makeSource('gateway'))
  await button(page, '打开项目').click()
  await expect(page.locator('.project-row .project-name')).toHaveText('gateway')
  await expect(ask(page)).toHaveValue('')
  await expect(page.locator('.attachments')).toHaveCount(0)
  await expect(page.locator('.chat-list .nav-btn')).toHaveCount(0)
  await button(page, '切换项目').click()
  await page.locator('.space-list button').filter({ hasText: root }).click()
  await expect(ask(page)).toHaveValue('第一份草稿')
  await expect(button(page, '移除 run.py')).toBeVisible()
  await page.keyboard.press('Control+p')
  const search = page.getByLabel('搜索全部对话')
  await search.fill('解析异常')
  await search.press('Enter')
  await expect(page.locator('.answer')).toContainText('已收到问题')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await button(page, '切换浅色').click()
  await page.reload()
  await connected(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.keyboard.press('Control+b')
  await expect(page.locator('.sidebar')).toBeHidden()
  await button(page, '展开侧栏').click()
  await button(page, '切换深色').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
})
test('笔记本和平板手机均能使用文件面板、直接发送、阅读和引用', async ({ page }) => {
  await openProject(page, 'a-very-long-repository-name-that-needs-to-fit')
  for (const width of [1280, 1024, 941, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 720 })
    await noOverflow(page)
    await button(page, '项目文件').click()
    await expect(page.locator('.files-pane')).toBeVisible()
    await noOverflow(page)
    await button(page, '关闭项目文件').click()
  }
  await button(page, '选择模型').click()
  await page.getByRole('menuitem', { name: '管理模型' }).click()
  await noOverflow(page)
  await button(page, '关闭设置').click()
  await attach(page, 'run.py')
  await ask(page).fill('检查格式' + 'a'.repeat(150))
  await noOverflow(page)
  await page.locator('.permission input').check()
  await button(page, '发送问题').click()
  await expect(page.locator('.answer .citation')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'CodePilot', exact: true })).toBeVisible()
  await noOverflow(page)
  await page.locator('.answer .citation').click()
  await expect(page.locator('.files-pane .hit')).toContainText('def run')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await noOverflow(page)
  await button(page, '关闭项目文件').click()
  await expect(page.locator('.answer .citation')).toBeFocused()
  await page.locator('.references button').click()
  await expect(page.locator('.files-pane .source-code')).toContainText('def run')
  await button(page, '查看读取片段').click()
  await noOverflow(page)
  await page.keyboard.press('Escape')
  await expect(page.locator('.references button')).toBeFocused()
  await button(page, '上下文与用量').click()
  await noOverflow(page)
  await button(page, '完成').click()
  await button(page, '展开侧栏').click()
  await expect(page.locator('.sidebar')).toBeVisible()
  await button(page, '收起侧栏').click()
})

test('底部同名文件在右栏切换，Markdown 直接排版，浏览和返回均保留草稿与范围', async ({ page }) => {
  const root = await openProject(page)
  writeFileSync(join(root, 'src', 'README.md'), '# Source notes\n\n[启动脚本](../run.py)\n')
  await page.reload()
  await connected(page)
  await attach(page, 'README.md')
  await attach(page, 'src/README.md')
  await send(page, '对照两份说明', true)
  const refs = page.locator('.references button')
  await expect(refs).toHaveText(['README.md', 'src/README.md'])
  await button(page, '移除 src/README.md').click()
  await ask(page).fill('继续追问的草稿')
  const sent: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && !req.url().endsWith('/preview')) sent.push(req.url())
  })
  await refs.first().click()
  const pane = page.locator('.files-pane')
  await expect(pane.locator('.project-doc h1')).toHaveText('Project notes')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(refs.first()).toHaveAttribute('aria-current', 'true')
  await expect(page.locator('main')).not.toHaveAttribute('inert', '')
  await expect(ask(page)).toBeEditable()
  const chat = await page.locator('main').boundingBox()
  expect((await pane.boundingBox())!.x).toBeGreaterThanOrEqual(chat!.x + chat!.width - 1)
  await refs.last().click()
  await expect(pane).toHaveCount(1)
  await expect(pane.locator('.project-doc h1')).toHaveText('Source notes')
  await expect(refs.last()).toHaveAttribute('aria-current', 'true')
  await expect(refs.first()).not.toHaveAttribute('aria-current', 'true')
  await pane.getByText('启动脚本').click()
  await checkEditor(page, 'def run')
  await expect(page.locator('.references [aria-current]')).toHaveCount(0)
  await button(page, '返回上一文件').click()
  await expect(pane.locator('.project-doc h1')).toHaveText('Source notes')
  await expect(refs.last()).toHaveAttribute('aria-current', 'true')
  await page.locator('.answer .citation').last().click()
  await expect(pane.locator('.hit')).toContainText('# Source notes')
  await expect(button(page, '源码')).toHaveAttribute('aria-pressed', 'true')
  await noOverflow(page)
  await page.keyboard.press('Escape')
  await expect(pane).toHaveCount(0)
  await expect(ask(page)).toHaveValue('继续追问的草稿')
  await expect(page.locator('.attachments button')).toHaveCount(1)
  await expect(button(page, '移除 README.md')).toBeVisible()
  expect(sent).toEqual([])
})

test('连续切换底部文件时迟到结果不覆盖选择，文件移走后仍可查看读取片段和重试', async ({ page }) => {
  const root = await openProject(page)
  await attach(page, 'README.md')
  await attach(page, 'run.py')
  await send(page, '入口和说明', true)
  const refs = page.locator('.references button')
  await expect(refs).toHaveCount(2)
  let release!: () => void
  const gate = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/preview', async (route) => {
    if (route.request().postDataJSON().file === 'run.py') await gate
    await route.continue()
  })
  const response = page.waitForResponse(
    (r) => r.url().endsWith('/preview') && r.request().postDataJSON().file === 'run.py',
  )
  try {
    await refs.last().click()
    await expect(page.locator('.reader-title h2')).toHaveText('run.py')
    await refs.first().click()
    await expect(page.locator('.project-doc h1')).toHaveText('Project notes')
  } finally {
    release()
  }
  await (await response).finished()
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))
  await expect(page.locator('.project-doc h1')).toHaveText('Project notes')
  renameSync(join(root, 'run.py'), join(root, 'moved.py'))
  await refs.last().click()
  await expect(page.locator('.pager')).toContainText('当前文件暂不可用')
  await expect(page.locator('.reader-language')).toContainText('读取片段')
  await expect(page.locator('.files-pane .source-code')).toContainText('def run')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  renameSync(join(root, 'moved.py'), join(root, 'run.py'))
  await button(page, '重试').click()
  await expect(button(page, '查看读取片段')).toBeVisible()
  await expect(page.locator('.source-changed')).toHaveCount(0)
  await button(page, '返回文件列表').click()
  await expect(page.locator('.references [aria-current]')).toHaveCount(0)
})

test('引用与原文核对后才定位，刷新和复制均保留纠正后的行号', async ({ page }) => {
  await openProject(page)
  await attach(page, 'run.py')
  await send(page, '核对返回行', true)
  const link = page.locator('.answer .citation')
  await expect(link).toHaveText('run.py:2')
  await expect(link).toHaveAttribute('title', 'return 42')
  await expect(page.locator('.inline-status')).toContainText('1 处')
  await link.click()
  await checkEditor(page, 'return 42', 2)
  await button(page, '切换轻量视图').click()
  await expect(page.locator('.source-code .hit code')).toHaveText('return 42')
  await page.reload()
  await connected(page)
  await expect(link).toHaveText('run.py:2')
  await page.evaluate(() => {
    navigator.clipboard.writeText = async (value) => {
      document.body.dataset.copied = value
    }
  })
  await button(page, '复制回答').click()
  await expect(page.locator('body')).toHaveAttribute(
    'data-copied',
    '`run.py:2` 的 `return 42` 是返回语句。run.py 的 `return 77` 无法确认。',
  )
})

test('长回答定位整段引用，跨页保留高亮，重新点击与关闭时不丢失阅读位置', async ({ page }) => {
  const root = await openProject(page)
  const file = join(root, 'src', 'Main.java')
  writeFileSync(
    file,
    Array.from(
      { length: 1750 },
      (_, i) => '// row ' + (i + 1) + (i < 789 ? ' example'.repeat(11) : ''),
    ).join('\r\n'),
  )
  await attach(page, 'src/Main.java')
  await send(page, '核对引用行', true)
  const links = page.locator('.answer .citation')
  await expect(links).toHaveText(['src/Main.java:796-804', 'src/Main.java#L810-L812'])
  const ref = page.locator('.references button')
  await expect(ref).toHaveCount(1)
  await expect(ref).toContainText('L790')
  await links.first().evaluate((el) => el.scrollIntoView({ block: 'center' }))
  const position = async () => (await links.first().boundingBox())!.y
  const top = await position()
  await links.first().click()
  const hits = page.locator('.files-pane .hit')
  await expect(hits).toHaveCount(5)
  await expect(hits.first()).toHaveAttribute('data-line', '796')
  await expect(hits.first()).toBeInViewport()
  await expect(page.locator('.source-changed')).toHaveCount(0)
  expect(Math.abs((await position()) - top)).toBeLessThan(12)
  await button(page, '切换 Monaco 代码视图').click()
  await checkEditor(page, '// row 796', 796, 9)
  await button(page, '切换轻量视图').click()
  await expect(hits).toHaveCount(5)
  await expect(hits.first()).toHaveAttribute('data-line', '796')
  await expect(hits.first()).toBeInViewport()
  await button(page, '下一段').click()
  await expect(hits).toHaveCount(4)
  await expect(hits.last()).toHaveAttribute('data-line', '804')
  await links.last().click()
  await expect(hits).toHaveCount(3)
  await expect(hits.first()).toHaveAttribute('data-line', '810')
  await page.locator('.source-code').evaluate((el) => (el.scrollTop = el.scrollHeight))
  await links.last().click()
  await expect(hits.first()).toBeInViewport()
  await button(page, '查看读取片段').click()
  await expect(hits).toHaveCount(3)
  await expect(hits.last()).toHaveAttribute('data-line', '812')
  await page.keyboard.press('Escape')
  await expect(page.locator('.files-pane')).toHaveCount(0)
  expect(Math.abs((await position()) - top)).toBeLessThan(12)
  await ref.click()
  await expect(hits).toHaveCount(1)
  await expect(hits).toHaveAttribute('data-line', '790')
  await expect(hits).toBeInViewport()
  await expect(ref).toBeInViewport()
  await page.keyboard.press('Escape')
  await expect(page.locator('.files-pane')).toHaveCount(0)
  await expect(ref).toBeInViewport()
  await ref.click()
  await expect(hits).toBeInViewport()
  await expect(ref).toBeInViewport()
  await button(page, '自动换行').click()
  await expect(hits).toBeInViewport()
  await button(page, '自动换行').click()
  await expect(hits).toBeInViewport()
  await page.setViewportSize({ width: 768, height: 800 })
  await expect(hits).toBeInViewport()
  await expect(page.locator('main')).not.toHaveAttribute('inert', '')
  const other = page.locator('.source-code [data-line="450"]')
  await other.evaluate((el) => el.scrollIntoView({ block: 'start' }))
  await expect(hits).not.toBeInViewport()
  await button(page, '放大面板').click()
  await expect(other).toBeInViewport()
  await button(page, '收起面板').click()
  await expect(other).toBeInViewport()
  writeFileSync(file, 'class Shortened {}\n')
  await ref.click()
  await expect(page.locator('.reader-language')).toContainText('读取片段')
  await expect(hits).toHaveAttribute('data-line', '790')
  await button(page, '查看当前文件').click()
  await checkEditor(page, 'class Shortened')
  await noOverflow(page)
})

async function expectWorkbenchInPlace(page: Page) {
  const layout = await page.evaluate(() => {
    const root = document.scrollingElement!
    return {
      scroll: window.scrollY,
      overflow: root.scrollHeight - root.clientHeight,
      top: document.querySelector('.topbar')!.getBoundingClientRect().top,
      gap: window.innerHeight - document.querySelector('.shell')!.getBoundingClientRect().bottom,
    }
  })
  expect(layout).toEqual({ scroll: 0, overflow: 0, top: 0, gap: 0 })
}

test('长工单生成补丁时只滚动对话，展开的目录、顶栏和输入区保持原位', async ({ page }) => {
  await page.setViewportSize({ width: 1728, height: 800 })
  await page.addInitScript(() => {
    localStorage.setItem('cp.settings', JSON.stringify({ limit: 6, policy: { strategy: 'compact' } }))
  })
  await rangeProject(page, 'fixed-workbench')
  await send(page, '纠正替换片段，修复区间右端点\n' + '参考流程逐一核对。\n'.repeat(71))
  await button(page, '本次都允许').click()
  await expect(page.locator('.progress-pause')).toBeVisible()
  await page.locator('.details-toggle').click()
  await page.locator('.op-target').first().click()
  await expect(page.locator('.files-pane .raw-result')).toContainText('range_parser.py')
  await button(page, '回到最新消息').click()
  const pane = page.locator('.files-pane')
  const original = await pane.boundingBox()
  await button(page, '继续修正提案').click()
  await expect(page.locator('.patch-card')).toBeVisible()
  await expectWorkbenchInPlace(page)
  expect(await pane.boundingBox()).toEqual(original)
  await expect(page.locator('.answer')).toBeInViewport()
  await expect(page.locator('.patch-card')).toBeInViewport()
  await expect(ask(page)).toBeInViewport({ ratio: 1 })
  await page.reload()
  await connected(page)
  await expect(page.locator('.answer')).toBeInViewport()
  await expectWorkbenchInPlace(page)
})

test('上翻阅读时收到完整回答，保留当前位置，仍能回到最新消息', async ({ page, request }) => {
  await openProject(page)
  await send(page, '核对返回行\n' + '检查下面的调用方式。\n'.repeat(60))
  await expect(page.locator('.permission-card')).toBeVisible()
  const url = currentAPI(page)
  const pending: Run = await (await request.get(url)).json()
  const main = page.locator('main')
  await main.evaluate((el) => (el.scrollTop = 120))
  await expect(button(page, '回到最新消息')).toBeVisible()

  // Coalesce the approval and completion events, as when another tab approved the read.
  let release!: () => void
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route('**' + url, async (route) => {
    await held
    await route.continue()
  })
  try {
    const action = pending.rounds[0].actions[0]
    const response = await request.post(url + '/actions/' + action.id, { data: { allow: true } })
    expect(response.ok()).toBeTruthy()
    await expect.poll(async () => (await (await request.get(url)).json()).status).toBe('completed')
  } finally {
    release()
  }
  await expect(page.locator('.answer')).toContainText('返回语句')
  expect(await main.evaluate((el) => el.scrollTop)).toBe(120)
  await expectWorkbenchInPlace(page)
  await button(page, '回到最新消息').click()
  await expect(page.locator('.answer')).toBeInViewport()
})

test('打开长回复定位到首段，搜索中间问题可以返回当时的回答', async ({ page }) => {
  await openProject(page)
  await send(page, '长段落\n' + '核对边界。\n'.repeat(48))
  const heading = page.getByRole('heading', { name: '回答起点' })
  await expect(heading).toBeInViewport()
  await expectWorkbenchInPlace(page)
  await page.reload()
  await connected(page)
  await expect(heading).toBeInViewport()
  await expectWorkbenchInPlace(page)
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
        rounds: [
          {
            number: 1,
            actions: [
              {
                id: 'old-read',
                file: 'run.py',
                tool: 'read_file',
                status: 'done',
                start_line: 20,
                result: 'historical_content()',
              },
            ],
          },
        ],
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
  const previews: string[] = []
  page.on('request', (req) => {
    if (req.url().endsWith('/preview')) previews.push(req.url())
  })
  await page.locator('.references button').click()
  await expect(page.locator('.files-pane .hit')).toContainText('historical_content()')
  await expect(page.locator('.pager')).toContainText('项目已归档')
  await expect(button(page, '返回文件列表')).toHaveCount(0)
  expect(previews).toEqual([])
  await page.keyboard.press('Control+k')
  await expect(page.locator('.files-pane')).toHaveCount(0)
  await expect(page.locator('.project-row .project-name')).toHaveText('query-engine')
  await expect(ask(page)).toHaveValue('')
})

test('快捷提问只生成草稿，回车发起一次任务，读取仍需授权', async ({ page }) => {
  await openProject(page)
  const submissions: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().endsWith('/api/runs')) submissions.push(req.url())
  })
  for (const [buttonText, phrase] of [
    ['梳理项目', '目录结构'],
    ['排查报错', '报错'],
    ['代码审查', '逻辑错误'],
  ]) {
    await button(page, buttonText).click()
    await expect(ask(page)).toBeFocused()
    expect(await ask(page).inputValue()).toContain(phrase)
    await expect(page.locator('.starters')).toHaveCount(0)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await ask(page).fill('')
  }
  await button(page, '排查报错').click()
  await ask(page).pressSequentially('TypeError')
  await expect(ask(page)).toHaveValue(/报错.*\n\nTypeError$/)
  expect(submissions).toEqual([])
  await ask(page).press('Enter')
  await expect(page.locator('.question')).toContainText('TypeError')
  await expect(page.locator('.permission-card')).toBeVisible()
  expect(submissions).toHaveLength(1)
})
test('输入 @ 筛选路径并用键盘引用，文件去重且不误触发送', async ({ page }) => {
  await openProject(page)
  const input = ask(page)
  const list = page.getByRole('listbox')
  await input.fill('test@example.org')
  await expect(list).toHaveCount(0)
  await input.fill('请分析@src/')
  await expect(list.getByRole('option')).toHaveCount(3)
  await expect(list.getByRole('option', { name: 'src/', exact: true })).toBeVisible()
  await input.press('ArrowDown')
  await input.press('ArrowDown')
  await expect(list.getByRole('option', { name: 'src/Other.java' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await input.press('Enter')
  await expect(input).toHaveValue('请分析')
  await expect(button(page, '移除 src/Other.java')).toBeVisible()
  await expect(list).toHaveCount(0)
  await input.fill('请分析 @other')
  await input.press('Tab')
  await expect(input).toBeFocused()
  await expect(page.locator('.attachments button')).toHaveCount(1)
  await input.fill('请分析 @run')
  await input.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
  await expect(list).toBeVisible()
  await input.press('Enter')
  await expect(button(page, '移除 run.py')).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await input.fill('请分析 @xyz')
  await expect(page.locator('.mentions')).toContainText('没有匹配的文件')
  await input.press('Enter')
  await expect(list).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await input.fill('请分析')
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.locator('.exchange')).toHaveCount(0)
  await input.press('Enter')
  await expect(page.locator('.permission-card')).toContainText('所选 2 个文件')
  await page.locator('.permission-card summary').click()
  await expect(page.locator('.permission-card details')).toContainText('src/Other.java')
  await expect(page.locator('.permission-card details')).toContainText('run.py')
})
test('手机点选文件与追问，打开项目搜索后不残留 @，Esc 逐层关闭', async ({ page }) => {
  await openProject(page)
  const input = ask(page)
  await page.setViewportSize({ width: 360, height: 640 })
  await input.fill('检查 @')
  await button(page, '浏览项目文件').click()
  await expect(page.locator('.files-pane')).toBeVisible()
  await button(page, '完成').click()
  await expect(input).toHaveValue('检查 ')
  await input.fill('检查 @run')
  await page.getByRole('option', { name: 'run.py' }).click()
  await expect(button(page, '移除 run.py')).toBeVisible()
  await send(page, '直接回答 使用入口', true)
  await expect(page.locator('.answer')).toBeVisible()
  await input.fill('继续 @rea')
  await expect(page.getByRole('option', { name: 'README.md' })).toBeInViewport()
  await input.press('Enter')
  await expect(button(page, '移除 README.md')).toBeVisible()
  await expect(page.locator('.exchange')).toHaveCount(1)
  await page.setViewportSize({ width: 1100, height: 720 })
  await page.keyboard.press('Control+Shift+f')
  await expect(page.getByLabel('搜索文件或代码')).toBeFocused()
  await input.fill('继续 @')
  await input.press('Escape')
  await expect(page.locator('.mentions')).toHaveCount(0)
  await expect(page.locator('.files-pane')).toBeVisible()
  await input.press('Escape')
  await expect(page.locator('.files-pane')).toHaveCount(0)
})
test('长对话在展开文件、切换手机布局时跟随阅读位置，可返回最新消息', async ({ page }) => {
  await openProject(page, 'long-project-name-used-while-reading')
  await send(page, '长段落')
  const replyStart = page.getByRole('heading', { name: '回答起点' })
  await expect(replyStart).toBeInViewport()
  await button(page, '项目文件').click()
  await expect(replyStart).toBeInViewport()
  await button(page, '关闭项目文件').click()
  await button(page, '回到最新消息').click()
  const footer = page.locator('.assistant > footer').last()
  await expect(footer).toBeInViewport()
  await page.setViewportSize({ width: 360, height: 610 })
  await expect(footer).toBeInViewport()
  await noOverflow(page)
  await page.setViewportSize({ width: 1130, height: 740 })
  await button(page, '项目文件').click()
  await expect(footer).toBeInViewport()
  await button(page, '关闭项目文件').click()
  await page.locator('main').evaluate((el) => el.scrollTo(0, 0))
  await expect(replyStart).toBeInViewport()
  await page.setViewportSize({ width: 390, height: 740 })
  await expect(replyStart).toBeInViewport()
  await expect(footer).not.toBeInViewport()
})
test('文件预览可拖宽、用键盘调整、记住宽度并恢复默认值', async ({ page }) => {
  await openProject(page)
  await button(page, '项目文件').click()
  const separator = page.getByRole('separator', { name: '调整文件面板宽度' })
  const width = () => page.locator('.files-pane').evaluate((el) => el.clientWidth)
  const initial = await width()
  const rect = await separator.boundingBox()
  expect(rect).not.toBeNull()
  const x = rect!.x + rect!.width / 2
  await page.mouse.move(x, 200)
  await page.mouse.down()
  await page.mouse.move(x - 95, 200, { steps: 6 })
  await page.mouse.up()
  await expect.poll(width).toBeGreaterThan(initial + 90)
  const changed = await width()
  await button(page, '完成').click()
  await button(page, '项目文件').click()
  await expect.poll(width).toEqual(changed)
  await separator.press('ArrowRight')
  await expect.poll(width).toEqual(changed - 32)
  await separator.press('End')
  await noOverflow(page)
  await separator.dblclick()
  await expect.poll(width).toEqual(initial)
  await page.setViewportSize({ width: 768, height: 600 })
  await expect(separator).toBeVisible()
  await expect(page.locator('main')).not.toHaveAttribute('inert', '')
  await noOverflow(page)
  await page.setViewportSize({ width: 767, height: 600 })
  await expect(separator).toHaveCount(0)
  await noOverflow(page)
})
test('同名文件显示相对路径，达到 12 个文件后无法扩大范围', async ({ page }) => {
  const root = await openProject(page)
  for (let i = 0; i < 12; i++) {
    const folder = join(root, 'src', 'mod' + i)
    mkdirSync(folder)
    writeFileSync(join(folder, 'index.ts'), 'export const id = ' + i)
  }
  await button(page, '选择文件').click()
  await button(page, '刷新文件').click()
  const options = page.getByRole('checkbox', { name: /选取 src\/mod\d+\/index.ts/ })
  await expect(options).toHaveCount(12)
  for (let i = 0; i < 12; i++) await options.nth(i).check()
  await expect(page.getByLabel('选取 run.py')).toBeDisabled()
  await button(page, '完成').click()
  await expect(button(page, '移除 src/mod0/index.ts')).toContainText('src/mod0/index.ts')
  await expect(button(page, '移除 src/mod1/index.ts')).toContainText('src/mod1/index.ts')
  await ask(page).fill('检查 @run')
  await expect(page.getByRole('option', { name: 'run.py' })).toBeDisabled()
  await expect(page.locator('.mentions')).toContainText('已选满 12 项')
  await ask(page).press('Enter')
  await expect(page.locator('.attachments button')).toHaveCount(12)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await button(page, '清空选择').click()
  await ask(page).fill('检查 @run')
  await ask(page).press('Tab')
  await expect(button(page, '移除 run.py')).toBeVisible()
  await expect(page.locator('.attachments button')).toHaveCount(1)
})

test('波形连续起伏，暂停与恢复不影响输入，尊重系统减少动态效果设置', async ({ page }) => {
  await openProject(page)
  const wave = page.locator('.intro .signal')
  const changed = () =>
    wave.evaluate(async (svg) => {
      const lines = [...svg.querySelectorAll('path')]
      const before = lines.map((path) => path.getAttribute('d'))
      const start = performance.now()
      do {
        await new Promise(requestAnimationFrame)
      } while (performance.now() - start < 120)
      return lines.filter((path, i) => path.getAttribute('d') !== before[i]).length
    })
  // The test suite defaults to reduced motion.
  await expect(button(page, '播放波形动画')).toBeVisible()
  expect(await changed()).toBe(0)
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await expect.poll(changed).toBe(17)
  const title = page.locator('.intro h1')
  const layout = await title.boundingBox()
  await ask(page).fill('入口在哪里')
  await button(page, '暂停波形动画').click()
  await expect(button(page, '播放波形动画')).toBeVisible()
  expect(await changed()).toBe(0)
  await button(page, '播放波形动画').press('Space')
  await expect.poll(changed).toBe(17)
  await expect(ask(page)).toHaveValue('入口在哪里')
  expect(await title.boundingBox()).toEqual(layout)
  await button(page, '设置').click()
  await expect(page.getByRole('dialog')).toBeVisible()
  expect(await changed()).toBe(0)
  await button(page, '关闭设置').click()
  await expect.poll(changed).toBe(17)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(button(page, '播放波形动画')).toBeVisible()
  expect(await changed()).toBe(0)
})

test('输入框切换模型支持键盘、关闭与草稿隔离，默认值跨刷新生效', async ({ page }) => {
  await openProject(page)
  await attach(page, 'run.py')
  await ask(page).fill('保留我的问题')
  const picker = button(page, '选择模型')
  await expect(picker).toContainText('DeepSeek Flash')
  await picker.press('ArrowDown')
  const checked = page.getByRole('menuitemradio', { checked: true })
  await expect(checked).toHaveText('DeepSeek Flash')
  await expect(checked).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(picker).toBeFocused()
  await expect(page.getByRole('menu')).toHaveCount(0)
  await picker.click()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await expect(picker).toContainText('DeepSeek V4 Pro')
  await expect(ask(page)).toHaveValue('保留我的问题')
  await expect(button(page, '移除 run.py')).toBeVisible()
  await picker.click()
  await page.getByRole('menuitem', { name: '管理模型' }).click()
  await expect(page.getByLabel('新对话默认模型')).toHaveValue('deepseek-flash')
  await expect(page.getByRole('dialog')).not.toContainText(/触发阈值|历史截断|全量保留/)
  await expect(page.locator('.service-list button')).toHaveCount(6)
  await page.getByLabel('新对话默认模型').selectOption('deepseek-v4-pro')
  await button(page, '管理 DeepSeek').click()
  await expect(page.locator('.credential-source')).toContainText('DEEPSEEK_API_KEY')
  await expect(page.locator('input[type="password"]')).toHaveCount(0)
  await expect(button(page, '移除密钥')).toHaveCount(0)
  await button(page, '关闭设置').click()
  await page.reload()
  await connected(page)
  await expect(picker).toContainText('DeepSeek V4 Pro')
  await send(page, '直接回答')
  await expect(page.locator('.turn-model')).toHaveText('DeepSeek V4 Pro')
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  expect(run.model).toBe('deepseek-v4-pro')
  expect(run.provider).toBe('deepseek')
})

test('新增与移除 OpenAI 密钥，跨厂商问答必须单独同意并保留旧模型', async ({ page }) => {
  await openProject(page)
  await send(page, '直接回答')
  await expect(page.locator('.answer')).toContainText('已收到问题')
  const original: Run = await (await page.request.get(currentAPI(page))).json()
  const submitted: Record<string, unknown>[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().endsWith('/api/runs')) submitted.push(req.postDataJSON())
  })
  await ask(page).fill('继续看')
  await attach(page, 'run.py')
  await button(page, '设置').click()
  await button(page, '添加 OpenAI').click()
  const input = page.getByLabel('API Key', { exact: true })
  await expect(input).toHaveAttribute('type', 'password')
  await expect(button(page, '保存并使用模型')).toBeDisabled()
  await expect(page.locator('.provider-address a')).toHaveAttribute('rel', /noreferrer/)
  await input.fill('few')
  await button(page, '保存并使用模型').click()
  await expect(page.locator('.service-detail [role=alert]')).toContainText('API Key')
  const fake = 'qa-value-for-browser-tests'
  await input.fill(fake)
  await page.getByRole('radio', { name: 'GPT-5.4', exact: true }).check()
  const response = page.waitForResponse('**/api/providers/openai/credential')
  await button(page, '保存并使用模型').click()
  expect(await (await response).text()).not.toContain(fake)
  await expect(page.locator('.model')).toContainText('GPT-5.4')
  await expect(ask(page)).toHaveValue('继续看')
  await expect(button(page, '移除 run.py')).toBeVisible()
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(fake)
  expect(await page.content()).not.toContain(fake)
  await expect(page.locator('.share-history')).toContainText('OpenAI')
  await expect(page.locator('.share-history')).toContainText('DeepSeek')
  await expect(button(page, '发送问题')).toHaveCount(0)
  await page.locator('.permission input').check()
  await ask(page).press('Enter')
  await expect(button(page, '仅发新问题')).toBeFocused()
  expect(submitted).toHaveLength(0)
  await button(page, '选择模型').click()
  await page.getByRole('menuitemradio', { name: 'DeepSeek Flash', exact: true }).click()
  await expect(page.locator('.share-history')).toHaveCount(0)
  await expect(page.locator('.permission input')).not.toBeChecked()
  await button(page, '选择模型').click()
  await page.getByRole('menuitemradio', { name: 'GPT-5.4', exact: true }).click()
  expect(submitted).toHaveLength(0)
  await button(page, '附上并发送').click()
  await expect(page.locator('.answer').last()).toContainText('收到上一个回答')
  expect(submitted).toHaveLength(1)
  expect(submitted[0]).toMatchObject({
    provider: 'openai',
    model: 'gpt-5.4',
    share_history: true,
    parent_id: original.id,
    allow_selected: false,
  })
  expect(JSON.stringify(submitted)).not.toContain(fake)
  await page.reload()
  await connected(page)
  await expect(page.locator('.turn-model')).toHaveText(['DeepSeek Flash', 'GPT-5.4'])
  await expect(page.locator('.model')).toContainText('GPT-5.4')
  await button(page, '上下文与用量').click()
  await expect(page.locator('.usage-model')).toContainText('gpt-5.4')
  await button(page, '完成').click()
  await button(page, '设置').click()
  await button(page, '管理 OpenAI').click()
  await button(page, '更换密钥').click()
  await expect(input).toHaveValue('')
  await button(page, '取消').click()
  await button(page, '移除密钥').click()
  await button(page, '确认移除').click()
  await expect(button(page, '添加 OpenAI')).toBeVisible()
  await button(page, '关闭设置').click()
  await expect(page.locator('.ask-note')).toContainText('尚未配置')
  await expect(page.locator('.turn-model').last()).toHaveText('GPT-5.4')
  await button(page, '选择模型').click()
  await expect(page.getByRole('menuitemradio', { name: 'GPT-5.4', exact: true })).toHaveCount(0)
})

test('不同尺寸下管理服务商、确认输出上限和多模型菜单', async ({ page }) => {
  await openProject(page)
  for (const width of [1024, 680, 390, 320]) {
    await page.setViewportSize({ width, height: width === 320 ? 520 : 740 })
    await button(page, '选择模型').click()
    await page.getByRole('menuitem', { name: '管理模型' }).click()
    await noOverflow(page)
    for (const name of ['Anthropic', '通义千问', '智谱 AI', 'Kimi']) {
      await button(page, '添加 ' + name).click()
      await expect(page.locator('.service-models label')).toHaveCount(2)
      await noOverflow(page)
      await button(page, '返回模型服务').click()
    }
    await button(page, '高级').click()
    await page.getByLabel('上下文策略').selectOption('truncate')
    await noOverflow(page)
    await button(page, '关闭设置').click()
  }
  await button(page, '选择模型').click()
  await page.getByRole('menuitem', { name: '管理模型' }).click()
  await button(page, '添加 Kimi').click()
  await page.getByLabel('API Key', { exact: true }).fill('offline-moonshot-for-ui')
  await button(page, '保存并使用模型').click()
  await expect(page.locator('.model')).toContainText('Kimi K3')
  await ask(page).fill('检查项目')
  await expect(page.locator('.budget-link')).toHaveAttribute('title', /16,000 Token/)
  await page.locator('.budget-link').click()
  await expect(page.getByRole('dialog')).toContainText('16,000 Token')
  await noOverflow(page)
  await button(page, '取消').click()
  await button(page, '选择模型').click()
  await expect(page.getByRole('menuitemradio')).toHaveCount(4)
  await page.getByRole('menuitemradio', { name: 'Kimi K3.1 Pro' }).click()
  await expect(page.locator('.model')).toContainText('Kimi K3.1 Pro')
  await send(page, '检查项目')
  await expect(page.locator('.permission-card')).toContainText('发送到 Kimi')
  await button(page, '停止').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.inline-status')).toContainText('已停止')
})

test('六家服务商同时配置时菜单整行显示，窄屏可用键盘选到最后一个型号', async ({ page }) => {
  const existing: Setup = await (await page.request.get('/api/bootstrap')).json()
  for (const provider of existing.providers.filter((p) => !p.configured)) {
    const response = await page.request.post('/api/providers/' + provider.id + '/credential', {
      data: { key: 'ui-test-menu-' + provider.id },
    })
    expect(response.ok()).toBeTruthy()
  }
  await openProject(page)
  await ask(page).fill('草稿仍可编辑')
  for (const [width, height] of [
    [1440, 900],
    [1024, 768],
    [320, 560],
  ]) {
    await page.setViewportSize({ width, height })
    await button(page, '选择模型').click()
    const list = page.locator('.model-options')
    await expect(page.getByRole('menuitemradio')).toHaveCount(12)
    await expect(page.getByRole('menuitem', { name: '管理模型' })).toBeInViewport({ ratio: 1 })
    await expect
      .poll(() =>
        list.evaluate((el) => {
          const btn = el.querySelector('button')!
          return el.clientHeight % btn.offsetHeight
        }),
      )
      .toBe(0)
    await page.keyboard.press('End')
    await page.keyboard.press('ArrowUp')
    await page.keyboard.press('ArrowUp')
    const last = page.getByRole('menuitemradio', { name: 'Kimi K3.1 Pro' })
    await expect(last).toBeFocused()
    await expect(last).toBeInViewport({ ratio: 1 })
    await page.keyboard.press('Enter')
    await expect(button(page, '选择模型')).toHaveText('Kimi K3.1 Pro')
    await expect(ask(page)).toHaveValue('草稿仍可编辑')
  }
})

test('重复的服务商密钥会提示单独配置，旧型号只用于展示', async ({ page }) => {
  const patch = async (data: Setup) => {
    data.providers = data.providers.map((p) =>
      p.id === 'qwen' ? { ...p, configured: false, source: 'conflict' } : p,
    )
    return data
  }
  await page.route(/\/api\/(bootstrap|providers)$/, async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: await patch(await response.json()) })
  })
  await openProject(page)
  await button(page, '设置').click()
  await expect(button(page, '添加 通义千问')).toContainText('密钥重复')
  await button(page, '添加 通义千问').click()
  await expect(page.locator('.credential-input')).toContainText('DASHSCOPE_API_KEY')
  await expect(button(page, '保存并使用模型')).toBeDisabled()
  await button(page, '关闭设置').click()
  await button(page, '选择模型').click()
  await expect(page.getByRole('menuitemradio', { name: /Qwen/ })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await send(page, '直接回答检查旧版')
  await expect(page.locator('.answer')).toBeVisible()
  const runPath = currentAPI(page)
  await page.route('**' + runPath, async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), model: 'deepseek-chat' } })
  })
  await page.reload()
  await connected(page)
  await expect(page.locator('.turn-model')).toHaveText('deepseek-chat')
  await expect(button(page, '选择模型')).toContainText('DeepSeek Flash')
  await button(page, '选择模型').click()
  await expect(page.getByRole('menuitemradio', { name: 'deepseek-chat' })).toHaveCount(0)
})

test('认证失败可直接替换工作台密钥，不自动重试，移除替换后恢复环境变量', async ({ page }) => {
  await openProject(page)
  let requests = 0
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().endsWith('/api/runs')) requests++
  })
  await send(page, '直接回答凭证检查')
  await expect(page.locator('.assistant .alert')).toContainText('HTTP 401')
  await button(page, '更换密钥').click()
  const input = page.getByLabel('API Key', { exact: true })
  await expect(input).toHaveValue('')
  await expect(page.locator('.env-override')).toContainText('不修改系统环境变量')
  const replacement = 'browser-alternate-test-key'
  await input.fill(replacement)
  await button(page, '保存并使用模型').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(requests).toBe(1)
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(
    replacement,
  )
  await button(page, '重新提问').click()
  await expect(ask(page)).toHaveValue('直接回答凭证检查')
  await button(page, '发送问题').click()
  await expect(page.locator('.answer')).toHaveText('已收到问题。')
  expect(requests).toBe(2)
  await button(page, '设置').click()
  await button(page, '管理 DeepSeek').click()
  await expect(page.locator('.credential-source')).toContainText('本次服务')
  await button(page, '恢复环境变量').click()
  await expect(page.getByRole('dialog')).toContainText('DEEPSEEK_API_KEY')
  await button(page, '确认恢复').click()
  await button(page, '管理 DeepSeek').click()
  await expect(page.locator('.credential-source')).toContainText('环境变量')
  await expect(button(page, '恢复环境变量')).toHaveCount(0)
  expect(requests).toBe(2)
})

test('追问保留输入框和展开的记录，不重读已显示的消息', async ({ page }) => {
  await openProject(page, 'follow-up')
  await send(page, '直接回答 第一轮')
  await expect(page.locator('.answer')).toHaveText('已收到问题。')
  const details = page.locator('.details-toggle').first()
  await details.click()
  const input = await ask(page).elementHandle()
  const first = await page.locator('.exchange').elementHandle()
  const history = new Set<string>()
  const reads: string[] = []
  page.on('request', (req) => {
    const path = new URL(req.url()).pathname
    if (req.method() === 'GET' && history.has(path)) reads.push(path)
  })
  for (const n of [2, 3]) {
    history.add(currentAPI(page))
    await send(page, '直接回答 第' + n + '轮')
    await expect(page.locator('.answer')).toHaveCount(n)
    expect(await input.evaluate((el) => el.isConnected)).toBe(true)
    expect(await first.evaluate((el) => el.isConnected)).toBe(true)
    await expect(details).toHaveAttribute('aria-expanded', 'true')
    await expect(ask(page)).toHaveValue('')
  }
  expect(reads).toEqual([])
})

test('实时进度先于首条发送回执时，不插入返回提示或打开页', async ({ page }) => {
  await openProject(page, 'early-events')
  const flashes = await page.evaluateHandle(() => {
    const seen: string[] = []
    const observer = new MutationObserver((records) => {
      for (const record of records)
        for (const node of record.addedNodes)
          if (node instanceof Element && node.matches('.empty.loading, .return-running'))
            seen.push(node.className)
    })
    observer.observe(document.querySelector('main')!, { childList: true })
    return seen
  })
  let release!: () => void
  const gate = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/api/runs', async (route) => {
    const response = await route.fetch()
    await gate
    await route.fulfill({ response })
  })
  try {
    await ask(page).fill('核对返回行')
    await ask(page).press('Enter')
    await expect(page.locator('.chat-row .pending')).toBeVisible()
    await expect(ask(page)).toHaveAttribute('readonly', '')
    await expect(button(page, '发送问题').locator('.spin')).toBeVisible()
  } finally {
    release()
  }
  await expect(page.locator('.permission-card')).toContainText('run.py')
  const seen = await flashes.jsonValue()
  await button(page, '停止').click()
  await expect(page.locator('.inline-status')).toContainText('已停止')
  expect(seen).toEqual([])
})

test('停止后从上一条有效回答继续，保留输入框但清除单次授权', async ({ page }) => {
  await openProject(page, 'cancelled-follow-up')
  await send(page, '直接回答 原问题')
  await expect(page.locator('.answer')).toHaveText('已收到问题。')
  const parent = currentAPI(page)
  const input = await ask(page).elementHandle()
  await send(page, '逐段介绍请求流程')
  await expect(page.locator('.answer').last()).toContainText('第 1 段')
  await button(page, '停止').click()
  await expect(page.locator('.inline-status')).toContainText('已保留')
  await attach(page, 'run.py')
  await send(page, '直接回答 接着原问题', true)
  await expect(page.locator('.question p')).toHaveText(['直接回答 原问题', '直接回答 接着原问题'])
  await expect(page.locator('.answer').last()).toHaveText('收到上一个回答。')
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  expect('/api/runs/' + run.parent_id).toBe(parent)
  expect(run.allow_selected).toBe(true)
  expect(await input.evaluate((el) => el.isConnected)).toBe(true)
  await expect(page.locator('.permission input')).not.toBeChecked()
})

test('普通提问和追问各提交一次，中文组词和长按回车不会发送', async ({ page }) => {
  await openProject(page)
  const outgoing: Record<string, unknown>[] = []
  await page.route('**/api/runs', async (route) => {
    outgoing.push(route.request().postDataJSON())
    await route.continue()
  })
  const input = ask(page)
  await input.fill('直接回答 第一个问题')
  await input.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
  await input.dispatchEvent('keydown', { key: 'Enter', keyCode: 229 })
  await input.dispatchEvent('keydown', { key: 'Enter', repeat: true })
  await expect(input).toHaveValue('直接回答 第一个问题')
  expect(outgoing).toHaveLength(0)
  await input.press('Enter')
  await expect(page.locator('.answer')).toHaveText('已收到问题。')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(outgoing).toHaveLength(1)
  expect(outgoing[0]).toMatchObject({
    consent: true,
    share_history: false,
    parent_id: null,
    allow_selected: false,
  })
  const id = new URL(page.url()).searchParams.get('run')
  await input.fill('再问一次')
  await button(page, '发送问题').dblclick()
  await expect(page.locator('.answer').last()).toHaveText('收到上一个回答。')
  await expect(page.locator('.exchange')).toHaveCount(2)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(outgoing).toHaveLength(2)
  expect(outgoing[1]).toMatchObject({ parent_id: id, share_history: false, allow_selected: false })
  expect(outgoing[1].request_id).not.toEqual(outgoing[0].request_id)
})

test('选择本次都允许后自动完成目录和两个文件，授权不影响下一次提问', async ({ page }) => {
  await openProject(page)
  const decisions: Record<string, unknown>[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().includes('/actions/')) decisions.push(req.postDataJSON())
  })
  await send(page, '检查项目中的文件')
  await expect(page.locator('.grant-scope')).toContainText('整个项目')
  await expect(page.locator('.permission-card')).toContainText('DeepSeek')
  for (const width of [1280, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 670 })
    await expect(button(page, '本次都允许')).toBeInViewport({ ratio: 1 })
    await noOverflow(page)
  }
  await button(page, '本次都允许').click()
  await expect(page.locator('.answer')).toContainText('run.py:1')
  expect(decisions).toEqual([{ allow: true, allow_for_run: true }])
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  const actions = run.rounds.flatMap((step) => step.actions)
  expect(run.read_grant_id).toBe(actions[0].id)
  expect(actions.map((op) => [op.status, op.scoped])).toEqual([
    ['done', true],
    ['done', true],
    ['done', true],
  ])
  await page.reload()
  await connected(page)
  await page.locator('.details-toggle').click()
  await expect(page.locator('.trace')).toContainText('本次都允许')
  await page.keyboard.press('Control+k')
  await send(page, '检查另一个文件')
  await expect(button(page, '允许一次')).toBeEnabled()
  await button(page, '拒绝').click()
  await expect(page.locator('.answer')).toContainText('没有更多可读取的文件')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(decisions).toEqual([
    { allow: true, allow_for_run: true },
    { allow: false, feedback: '' },
  ])
})

test('改变文件选择会清除预授权，运行中授权仅限当前选中的文件', async ({ page }) => {
  await openProject(page)
  await attach(page, 'README.md')
  const permission = page.locator('.permission input')
  await permission.check()
  await attach(page, 'run.py')
  await expect(permission).not.toBeChecked()
  await permission.check()
  await button(page, '移除 README.md').click()
  await expect(permission).not.toBeChecked()
  await send(page, '分析这个文件')
  await expect(page.locator('.grant-scope')).toContainText('所选 1 个文件')
  await button(page, '本次都允许').click()
  await expect(page.locator('.answer')).toContainText('run.py:1')
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  expect(JSON.stringify(run)).not.toContain('README.md')
  expect(run.selected_files).toEqual(['run.py'])
  await expect(permission).not.toBeChecked()
})

test('跨厂商可以只发新问题，回车不外发历史，切换后不保留临时授权', async ({ page }) => {
  const response = await page.request.post('/api/providers/openai/credential', {
    data: { key: 'qa-new-provider-no-history' },
  })
  expect(response.ok()).toBeTruthy()
  await openProject(page)
  await send(page, '直接回答 仅供上轮使用')
  await expect(page.locator('.answer')).toBeVisible()
  await attach(page, 'run.py')
  await page.locator('.permission input').check()
  await ask(page).fill('直接回答 新问题')
  await button(page, '选择模型').click()
  await page.getByRole('menuitemradio', { name: 'GPT-5.4 mini', exact: true }).click()
  await expect(page.locator('.permission input')).not.toBeChecked()
  await expect(page.locator('.share-history')).toContainText('OpenAI')
  for (const width of [1024, 390, 320]) {
    await page.setViewportSize({ width, height: 660 })
    await noOverflow(page)
  }
  await ask(page).press('Enter')
  await expect(button(page, '仅发新问题')).toBeFocused()
  await expect(page.locator('.exchange')).toHaveCount(1)
  await button(page, '仅发新问题').click()
  await expect(page.locator('.turn-model')).toHaveText('GPT-5.4 mini')
  await expect(page.locator('.answer')).toHaveText('已收到问题。')
  await expect(page.locator('.exchange')).toHaveCount(1)
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  expect(run).toMatchObject({
    provider: 'openai',
    parent_id: null,
    share_history: false,
    allow_selected: false,
    selected_files: ['run.py'],
  })
  expect(JSON.stringify(run)).not.toContain('仅供上轮使用')
})

test('发送尚未返回时切换项目，旧请求完成不会带走新项目的草稿和文件', async ({ page }) => {
  const root = await openProject(page, 'keep-draft')
  await ask(page).fill('留在本项目的草稿')
  await attach(page, 'README.md')
  await button(page, '添加项目').click()
  await page.getByLabel('本地项目路径').fill(makeSource('slow-project'))
  await button(page, '打开项目').click()
  await expect(page.locator('.project-row .project-name')).toHaveText('slow-project')
  await attach(page, 'run.py')
  let release!: () => void
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/api/runs', async (route) => {
    await gate
    await route.continue()
  })
  const result = page.waitForResponse('**/api/runs')
  try {
    await ask(page).fill('直接回答 慢请求')
    await ask(page).press('Enter')
    await expect(ask(page)).toHaveAttribute('readonly', '')
    await expect(button(page, '移除 run.py')).toBeDisabled()
    await button(page, '切换项目').click()
    await page.locator('.space-list button').filter({ hasText: root }).click()
    await expect(ask(page)).toHaveValue('留在本项目的草稿')
  } finally {
    release()
  }
  expect((await result).ok()).toBeTruthy()
  await expect(ask(page)).toBeEditable()
  await expect(page.locator('.project-row .project-name')).toHaveText('keep-draft')
  await expectUnifiedComposer(page)
  await expect(ask(page)).toHaveValue('留在本项目的草稿')
  await expect(button(page, '移除 README.md')).toBeVisible()
  await expect(button(page, '移除 run.py')).toHaveCount(0)
  expect(new URL(page.url()).searchParams.has('run')).toBeFalsy()
})

test('最近对话一键删除整段，其他标签页同步，撤销后完整恢复', async ({ page, context }) => {
  await openProject(page)
  await send(page, '直接回答 保留这一条')
  await expect(page.locator('.answer')).toBeVisible()
  await page.keyboard.press('Control+k')
  await send(page, '直接回答 清理这段对话')
  await expect(page.locator('.answer')).toBeVisible()
  await send(page, '第二个问题')
  await expect(page.locator('.answer')).toHaveCount(2)
  const old = page.url()
  const url = currentAPI(page)
  const extra = await context.newPage()
  await extra.goto(old)
  await connected(extra)
  await expect(extra.locator('.answer')).toHaveCount(2)
  const row = page.locator('.chat-row').filter({ hasText: '清理这段对话' })
  await row.hover()
  await row.getByTitle('删除对话').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(row).toHaveCount(0)
  await expect(page.locator('.home')).toBeVisible()
  await expect(page.locator('.chat-list .nav-btn')).toHaveCount(1)
  await expect(extra.locator('.home')).toBeVisible()
  await expect(extra.locator('.chat-list .nav-btn')).toHaveCount(1)
  expect((await page.request.get(url)).status()).toBe(404)
  await page.keyboard.press('Control+p')
  await page.getByLabel('搜索全部对话').fill('第二个问题')
  await expect(page.locator('.search-entry')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await button(page, '撤销').click()
  await expect(extra.locator('.chat-list .nav-btn')).toHaveCount(2)
  await extra.close()
  await row.locator('.nav-btn').click()
  await expect(page.locator('.answer')).toHaveCount(2)
  expect(page.url()).toBe(old)
  await page.reload()
  await connected(page)
  await expect(page.locator('.answer')).toHaveCount(2)
})
test('手机从搜索删除其他对话不丢草稿，刷新后不会复现，运行中不可删', async ({ page }) => {
  await openProject(page)
  await send(page, '直接回答 可删除的对话')
  await expect(page.locator('.answer')).toBeVisible()
  await page.keyboard.press('Control+k')
  await ask(page).fill('当前项目草稿')
  await page.setViewportSize({ width: 320, height: 650 })
  await page.keyboard.press('Control+p')
  const entry = page.locator('.search-entry').filter({ hasText: '可删除的对话' })
  await entry.getByTitle('删除对话').first().click()
  await expect(entry).toHaveCount(0)
  await noOverflow(page)
  await page.keyboard.press('Escape')
  await expect(ask(page)).toHaveValue('当前项目草稿')
  await page.reload()
  await connected(page)
  await send(page, '不要删除进行中的任务')
  await expect(page.locator('.permission-card')).toBeVisible()
  await button(page, '展开侧栏').click()
  await expect(page.locator('.chat-list .nav-btn')).toHaveCount(1)
  await expect(page.locator('.chat-list .remove-chat')).toHaveCount(0)
})

test('Markdown 连续阅读、目录跳转、代码复制与项目内链接，不运行 HTML 或加载远程图片', async ({
  page,
  context,
}) => {
  const root = await openProject(page)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const clipboard = async () =>
    (await page.evaluate(() => navigator.clipboard.readText())).replaceAll('\r\n', '\n')
  const fixture = [
    '# 服务文档',
    '',
    '参见 [部署说明](#部署说明) 和 [外部资料](https://example.invalid/docs)。',
    '',
    '> 先运行测试',
    '',
    '- [x] 服务就绪',
    '- [ ] 发布应用',
    '',
    '| 名称 | 说明 |',
    '| --- | --- |',
    '| 接口 | \x60/api\x60 |',
    '| 项目使用说明 | 说明列应该自动换行，也应允许读取较长的内容，不能把第二列挤到屏幕外面。 |',
    '',
    '\x60\x60\x60python',
    'print("中文")',
    '\x60\x60\x60',
    '',
    '<script>document.body.hidden=true</script>',
    '',
    '![说明图](https://example.invalid/media.png)',
    '',
    '[错误路径](../../missing.md)',
    '',
    ...Array(100).fill('正文\n'),
    '## 部署说明',
    '',
    '[启动入口](./run.py#L2)',
    '',
    ...Array(30).fill('尾部内容\n'),
  ].join('\n')
  writeFileSync(join(root, 'README.md'), fixture)
  const network: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('example.invalid') || r.url().endsWith('/api/runs')) network.push(r.url())
  })
  await button(page, '切换浅色').click()
  await button(page, '项目文件').click()
  await page.locator('.tree-file[title="README.md"]').click()
  const reader = page.locator('.project-doc')
  await expect(reader.locator('h1')).toHaveText('服务文档')
  await expect(reader.locator('blockquote')).toContainText('先运行测试')
  await expect(reader.locator('.task-item')).toHaveCount(2)
  await expect(reader.locator('.task-item.checked')).toHaveText('服务就绪')
  await expect(reader.locator('table code')).toHaveText('/api')
  await expect(reader.locator('img,script')).toHaveCount(0)
  await expect(reader).toContainText('<script>')
  await expect(reader.getByText('外部资料')).toHaveAttribute('rel', /noreferrer/)
  await expect(reader.locator('h2')).not.toBeInViewport()
  await reader.getByRole('button', { name: '复制代码' }).click()
  await expect(page.locator('.reader-feedback')).toHaveText('已复制')
  expect(await clipboard()).toBe('print("中文")\n')
  await reader.getByText('错误路径').click()
  await expect(page.locator('.reader-feedback')).toContainText('没有找到')
  await button(page, '文档大纲').click()
  await page.keyboard.press('Escape')
  await expect(page.locator('.outline-list')).toHaveCount(0)
  await expect(reader).toBeVisible()
  await button(page, '文档大纲').click()
  await page.locator('.outline-list button').filter({ hasText: '部署说明' }).click()
  await expect(reader.locator('h2')).toBeInViewport()
  await reader.getByText('启动入口').click()
  await checkEditor(page, 'return 42', 2)
  await button(page, '返回上一文件').click()
  await expect(reader.locator('h2')).toBeInViewport()
  await button(page, '源码').click()
  await expect(page.locator('.source-code .hit')).toContainText('## 部署说明')
  await button(page, '预览').click()
  await expect(reader.locator('h2')).toBeInViewport()
  await reader.getByText('部署说明', { exact: true }).first().click()
  await expect(reader.locator('h2')).toBeInViewport()
  await button(page, '复制全文').click()
  await expect.poll(clipboard).toBe(fixture)
  await page.setViewportSize({ width: 320, height: 644 })
  await button(page, '文档大纲').click()
  await noOverflow(page)
  await page.locator('.outline-list button').first().click()
  await expect(reader.locator('h1')).toBeInViewport()
  expect(
    await reader.locator('.doc-table').evaluate((el) => el.scrollWidth - el.clientWidth),
  ).toBeLessThanOrEqual(1)
  await button(page, '返回文件列表').click()
  const find = page.getByLabel('搜索文件或代码')
  await find.fill('## 部署说明')
  await find.press('Enter')
  await page.locator('.hits button').first().click()
  await expect(page.locator('.source-code .hit')).toContainText('## 部署说明')
  await expect(button(page, '源码')).toHaveAttribute('aria-pressed', 'true')
  await noOverflow(page)
  expect(network).toEqual([])
})

test('在 Markdown 预览和 JSON 格式化之间往返不改变原文定位', async ({ page }) => {
  const root = await openProject(page)
  writeFileSync(join(root, 'README.md'), '# 说明\n\n' + '同一段落的内容\n'.repeat(80))
  writeFileSync(join(root, 'data.json'), '[\n  3,\n  4\n]\n')
  await button(page, '项目文件').click()
  await button(page, '刷新文件').click()
  for (const [file, mode, line] of [
    ['README.md', '预览', '53'],
    ['data.json', '格式化', '3'],
  ]) {
    await page.locator('.tree-file[title="' + file + '"]').click()
    await button(page, '跳转到行').click()
    await page.locator('.line-form input').fill(line)
    await button(page, '跳转').click()
    const hit = page.locator('.source-code .hit')
    await expect(hit).toHaveAttribute('data-line', line)
    await button(page, mode).click()
    await expect(hit).toHaveCount(0)
    await button(page, '源码').click()
    await expect(hit).toHaveAttribute('data-line', line)
    await expect(hit).toBeInViewport()
    await button(page, '返回文件列表').click()
  }
})

test('JSON 格式化保留大整数和转义，文本与无效 JSON 均能查看原文', async ({ page }) => {
  const root = await openProject(page)
  const original = '{"id":9007199254740993,"list":[false,null,{},[]],"note":"a\\\"b,:[]","scale":1.20e+10}'
  writeFileSync(join(root, 'records.json'), original)
  writeFileSync(join(root, 'broken.json'), '{"missing":')
  writeFileSync(join(root, 'notes.txt'), 'first line\n<script>not a tag</script>\n')
  await button(page, '项目文件').click()
  await button(page, '刷新文件').click()
  await page.locator('.tree-file[title="records.json"]').click()
  await expect(button(page, '格式化')).toHaveAttribute('aria-pressed', 'true')
  const rows = page.locator('.source-code code')
  await expect(rows).toHaveCount(11)
  expect((await rows.allTextContents()).join('').replaceAll(' ', '')).toBe(original)
  await button(page, '源码').click()
  await expect(rows).toHaveCount(1)
  await expect(rows).toHaveText(original)
  await button(page, '返回文件列表').click()
  await page.locator('.tree-file[title="broken.json"]').click()
  await checkEditor(page, '{"missing":')
  await expect(button(page, '格式化')).toHaveCount(0)
  await button(page, '返回文件列表').click()
  await page.locator('.tree-file[title="notes.txt"]').click()
  await expect(page.locator('.plain-text')).toContainText('<script>not a tag</script>')
  await button(page, '源码').click()
  await expect(rows).toHaveCount(2)
})

test('长源码按段渲染，跨行高亮、跳转、分页和行号都与原文一致', async ({ page }) => {
  const root = await openProject(page)
  writeFileSync(
    join(root, 'src', 'Main.java'),
    '/* block\r\nreference\r\n*/\r\n' + '// docs\r\n'.repeat(1600) + 'class Last {}\r\n',
  )
  await button(page, '项目文件').click()
  await page.locator('.tree-file[title="src/Main.java"]').click()
  await expect(page.locator('.source-code [data-line="2"] .hljs-comment')).toHaveText('reference')
  await expect(page.locator('.source-pager')).toContainText('1–800 / 1604')
  await button(page, '下一段').click()
  await expect(page.locator('.source-pager')).toContainText('801–1600 / 1604')
  await page.keyboard.press('Control+g')
  await page.getByLabel('跳转到行', { exact: true }).and(page.locator('input')).fill('1604')
  await page.keyboard.press('Enter')
  await expect(page.locator('.source-code .hit')).toContainText('class Last')
  await expect(page.locator('.source-code .hit')).toBeInViewport()
  await expect(button(page, '下一段')).toBeDisabled()
  await button(page, '上一段').click()
  await expect(page.locator('.source-code [data-line]').first()).toHaveAttribute('data-line', '801')
  await noOverflow(page)
})

test('引用目录会替换子文件，自动读取只看所选目录，切回询问后仍能手动批准', async ({ page }) => {
  await openProject(page)
  const access = button(page, '读取权限')
  await expect(access).toContainText('读取前询问')
  await attach(page, 'src/Main.java')
  await ask(page).fill('请梳理 @src/')
  await ask(page).press('Enter')
  await expect(button(page, '移除 src/')).toBeVisible()
  await expect(page.locator('.attachments button')).toHaveCount(1)
  await expect(page.locator('.ask-note')).toContainText('所选 2 个文件')
  await button(page, '项目文件').click()
  const folder = page.getByLabel('选取目录 src', { exact: true })
  const child = page.getByLabel('选取 src/Other.java', { exact: true })
  await expect(folder).toBeChecked()
  await expect(child).toBeChecked()
  await expect(child).toBeDisabled()
  await folder.uncheck()
  await expect(child).toBeEnabled()
  await folder.check()
  await button(page, '完成').click()
  await access.click()
  await page.locator('.access-menu button').filter({ hasText: '自动读取' }).click()
  await expect(page.locator('.ask-note')).toContainText('仅自动读取所选范围 · 2 个文件')
  const request = page.waitForRequest('**/api/runs')
  await send(page, '这部分做什么')
  expect((await request).postDataJSON()).toMatchObject({
    selected_files: ['src/'],
    allow_selected: true,
    allow_project: false,
  })
  await expect(page.locator('.answer')).toContainText('src/Other.java')
  await expect(page.locator('.answer')).toContainText('src/Main.java')
  await expect(page.locator('.answer')).not.toContainText('README.md')
  await expect(page.locator('.permission-card')).toHaveCount(0)
  await page.keyboard.press('Control+k')
  await access.click()
  await page.locator('.access-menu button').first().click()
  await send(page, '先问我')
  await expect(page.locator('.permission-card')).toBeVisible()
})
test('自动读取按项目和服务商记忆，未选文件时按需读取项目，手机可关闭并同步到其他标签', async ({
  page,
  context,
}) => {
  const root = await openProject(page, 'sample-worker')
  const access = button(page, '读取权限')
  await access.click()
  await page.locator('.access-menu button').last().click()
  await page.reload()
  await connected(page)
  await expect(access).toContainText('自动读取')
  await button(page, '添加项目').click()
  await page.getByLabel('本地项目路径').fill(makeSource('second-project'))
  await button(page, '打开项目').click()
  await expect(page.locator('.project-row .project-name')).toHaveText('second-project')
  await expect(access).toContainText('读取前询问')
  await button(page, '切换项目').click()
  await page.locator('.space-list button').filter({ hasText: root }).click()
  await expect(access).toContainText('自动读取')
  await button(page, '设置').click()
  await button(page, '添加 OpenAI').click()
  await page.getByLabel('API Key', { exact: true }).fill('qa-auto-read-switch')
  await button(page, '保存并使用模型').click()
  await expect(access).toContainText('读取前询问')
  await button(page, '选择模型').click()
  await page.getByRole('menuitemradio', { name: 'DeepSeek Flash', exact: true }).click()
  await expect(access).toContainText('自动读取')
  const request = page.waitForRequest('**/api/runs')
  await send(page, '按需查看项目')
  expect((await request).postDataJSON()).toMatchObject({
    selected_files: [],
    allow_selected: false,
    allow_project: true,
  })
  await expect(page.locator('.answer')).toContainText('run.py')
  const extra = await context.newPage()
  await extra.goto(page.url())
  await connected(extra)
  await expect(button(extra, '读取权限')).toContainText('自动读取')
  await page.setViewportSize({ width: 320, height: 640 })
  await access.click()
  await expect(page.locator('.access-menu')).toBeInViewport({ ratio: 1 })
  await noOverflow(page)
  await page.locator('.access-menu button').first().click()
  await expect(button(extra, '读取权限')).toContainText('读取前询问')
  await extra.close()
  await page.reload()
  await connected(page)
  await expect(access).toHaveAttribute('title', '读取前询问')
})
test('搜索弹窗内可直接撤销删除并继续搜索', async ({ page }) => {
  await openProject(page)
  await send(page, '直接回答 可撤销')
  await expect(page.locator('.answer')).toBeVisible()
  await page.keyboard.press('Control+p')
  const search = page.getByLabel('搜索全部对话')
  await search.fill('可撤销')
  const row = page.locator('.search-entry').filter({ hasText: '可撤销' })
  await row.getByTitle('删除对话').first().click()
  await expect(row).toHaveCount(0)
  await button(page, '撤销').click()
  await expect(row).toHaveCount(1)
  await expect(search).toHaveValue('可撤销')
  await row.locator('.open-result').click()
  await expect(page.locator('.answer')).toBeVisible()
})

test('文档只加载项目内的配图，跨目录链接可以返回，模型看不到图片', async ({ page }) => {
  const root = await openProject(page)
  const bytes = await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 18
    canvas.height = 10
    return canvas.toDataURL('image/png').split(',')[1]
  })
  writeFileSync(join(root, '图 表.png'), Buffer.from(bytes, 'base64'))
  writeFileSync(
    join(root, 'src', 'guide.md'),
    [
      '# 文档',
      '',
      '![图表](../%E5%9B%BE%20%E8%A1%A8.png)',
      '![外部](//example.invalid/chart.png)',
      '![外部](https://example.invalid/other.png)',
      '![隐藏](../../hidden.png)',
      '![矢量](../diagram.svg)',
      '',
      '[上一级](../README.md)',
    ].join('\n'),
  )
  const loads: string[] = []
  page.on('request', (r) => {
    if (r.resourceType() === 'image' || r.url().endsWith('/api/runs')) loads.push(r.url())
  })
  await button(page, '项目文件').click()
  await button(page, '刷新文件').click()
  await page.locator('.tree-file[title="src/guide.md"]').click()
  const image = page.locator('.project-doc img')
  await expect(image).toHaveCount(1)
  await expect(image).toHaveJSProperty('naturalWidth', 18)
  await expect(page.locator('.image-alt')).toHaveCount(4)
  expect(loads.filter((u) => !u.includes('/pilot.svg'))).toHaveLength(1)
  expect(loads.some((u) => u.includes('/image?file='))).toBeTruthy()
  await page.getByRole('link', { name: '上一级' }).click()
  await expect(page.locator('.project-doc h1')).toHaveText('Project notes')
  await button(page, '返回上一文件').click()
  await expect(page.locator('.project-doc h1')).toHaveText('文档')
  await button(page, '返回文件列表').click()
  await expect(page.locator('.tree-file[title$=".png"]')).toHaveCount(0)
})

test('旧版目录查询失败可以引用目录并带回原问题，不自动重试或授权', async ({ page }) => {
  await openProject(page)
  await send(page, '直接回答 旧版查询')
  await expect(page.locator('.answer')).toHaveCount(1)
  const url = currentAPI(page)
  const task: Run = await (await page.request.get(url)).json()
  const failed = {
    ...task,
    status: 'failed',
    goal: 'src/ 看看这个目录',
    answer: null,
    error: '该工具、路径或参数不在本次工作区授权范围内。',
  }
  await page.route('**' + url, (route) => route.fulfill({ json: failed }))
  const submissions: string[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/api/runs')) submissions.push(r.url())
  })
  await page.reload()
  await connected(page)
  await expect(page.locator('.assistant .alert')).toContainText('选择要分析的文件或目录')
  await button(page, '引用 src/').click()
  await expect(ask(page)).toHaveValue(failed.goal)
  await expect(button(page, '移除 src/')).toBeVisible()
  await expect(page.locator('.permission input')).not.toBeChecked()
  expect(submissions).toEqual([])
})

test('窄屏删除长标题时撤销和关闭仍可操作，连续两次点击不会误删下一条', async ({ page }) => {
  await openProject(page)
  await send(page, '直接回答 保留的对话')
  await expect(page.locator('.answer')).toBeVisible()
  await page.keyboard.press('Control+k')
  await send(page, '直接回答 ' + '很长的对话标题'.repeat(7))
  await expect(page.locator('.answer')).toBeVisible()
  await page.setViewportSize({ width: 320, height: 650 })
  await button(page, '展开侧栏').click()
  const rows = page.locator('.chat-row')
  await expect(rows).toHaveCount(2)
  await rows.first().getByTitle('删除对话').dblclick()
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('保留的对话')
  await expect(button(page, '关闭删除提示')).toBeInViewport({ ratio: 1 })
  await expect(button(page, '撤销')).toBeInViewport({ ratio: 1 })
  await noOverflow(page)
  await button(page, '撤销').click()
  await expect(rows).toHaveCount(2)
})

test('连续删除只有一条提示，切到搜索仍能一次撤销全部，关闭后单独计数', async ({ page }) => {
  await openProject(page)
  for (const name of ['接口', '路由', '数据']) {
    await send(page, '直接回答 批量-' + name)
    await expect(page.locator('.answer')).toBeVisible()
    await page.keyboard.press('Control+k')
  }
  await ask(page).fill('暂存草稿')
  await page.setViewportSize({ width: 941, height: 680 })
  const rows = page.locator('.chat-row')
  const notice = page.locator('.undo-notice')
  const restore = page.waitForRequest('**/api/conversations/restore')
  await page.clock.install()
  for (let i = 1; i <= 3; i++) {
    await rows.first().hover()
    await rows.first().getByTitle('删除对话').click()
    await expect(rows).toHaveCount(3 - i)
    await expect(notice).toHaveCount(1)
    await expect(notice).toContainText(i === 1 ? '对话已删除' : '已删除 ' + i + ' 个对话')
    await noOverflow(page)
    await page.clock.fastForward(500)
  }
  await page.keyboard.press('Control+p')
  await expect(page.locator('.el-dialog .undo-notice')).toHaveCount(1)
  await button(page, '全部撤销').click()
  expect((await restore).postDataJSON().also).toHaveLength(2)
  await expect(notice).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(rows).toHaveCount(3)
  await expect(ask(page)).toHaveValue('暂存草稿')
  await rows.first().hover()
  await rows.first().getByTitle('删除对话').click()
  await button(page, '关闭删除提示').click()
  await expect(notice).toHaveCount(0)
  await page.clock.fastForward(500)
  await rows.first().hover()
  await rows.first().getByTitle('删除对话').click()
  await button(page, '撤销').click()
  await expect(rows).toHaveCount(2)
})

test('撤销数量按各自时限更新，收起侧栏后提示不会盖住对话', async ({ page }) => {
  await openProject(page)
  for (const name of ['应用入口', '目录权限']) {
    await send(page, '直接回答 ' + name)
    await expect(page.locator('.answer')).toBeVisible()
    await page.keyboard.press('Control+k')
  }
  await page.clock.install()
  const row = page.locator('.chat-row').first()
  const notice = page.locator('.undo-notice')
  await row.hover()
  await row.getByTitle('删除对话').click()
  await expect(notice).toContainText('对话已删除')
  await page.clock.fastForward(6000)
  await row.hover()
  await row.getByTitle('删除对话').click()
  await expect(notice).toContainText('已删除 2 个对话')
  await page.setViewportSize({ width: 320, height: 640 })
  await expect(page.locator('.desk-undo .undo-notice')).toBeVisible()
  const bottom = await notice.evaluate((el) => el.getBoundingClientRect().bottom)
  expect(
    await page.locator('main').evaluate((el) => el.getBoundingClientRect().top),
  ).toBeGreaterThanOrEqual(bottom)
  await page.clock.fastForward(5500)
  await expect(notice).toHaveCount(1)
  await expect(notice).toContainText('对话已删除')
  await button(page, '撤销').click()
  await expect(notice).toHaveCount(0)
  await button(page, '展开侧栏').click()
  await expect(page.locator('.chat-row')).toHaveCount(1)
  await expect(row).toContainText('应用入口')
})

test('生成中可用键盘打开引用和起草追问，完成后继续阅读，切换对话清空右栏', async ({ page }) => {
  await openProject(page)
  await attach(page, 'run.py')
  await send(page, '流式核对入口', true)
  const answer = page.locator('.answer')
  const link = answer.locator('.citation')
  const pane = page.locator('.files-pane')
  await expect(answer).toHaveAttribute('aria-busy', 'true')
  await expect(answer).toContainText('返回值见 run.py 的 return 42')
  await expect(link).toHaveText(['run.py:1-2'])
  await link.press('Enter')
  await expect(pane).toBeFocused()
  await checkEditor(page, 'def run', 1, 2)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(link).toBeFocused()
  await page.locator('.references button').click()
  await checkEditor(page, 'def run')
  await expect(answer).toHaveAttribute('aria-busy', 'true')
  await ask(page).fill('请再分析返回值')
  await expect(answer).toHaveAttribute('aria-busy', 'false', { timeout: 10000 })
  await expect(link).toHaveText(['run.py:1-2', 'run.py:2'])
  await checkEditor(page, 'return 42')
  await expect(page.locator('.references button')).toHaveAttribute('aria-current', 'true')
  await expect(ask(page)).toHaveValue('请再分析返回值')
  await page.keyboard.press('Control+k')
  await expect(pane).toHaveCount(0)
  await expect(ask(page)).toHaveValue('')
})

test('流式正文先于完成事件到达，保留已排版的块，滚动不抢阅读位置', async ({ page }) => {
  await openProject(page)
  const destinations = await page.evaluateHandle(() => {
    const seen: string[] = []
    new MutationObserver(() => {
      const value = document.querySelector('.answer')?.textContent ?? ''
      if (value.includes('docs.invalid')) seen.push(value)
    }).observe(document.body, { childList: true, subtree: true })
    return seen
  })
  const snapshots: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'GET' && r.url().includes('/api/runs/')) snapshots.push(r.url())
  })
  await send(page, '逐段介绍请求流程')
  const answer = page.locator('.answer')
  await expect(answer).toHaveAttribute('aria-busy', 'true')
  await expect(page.locator('.generation-label')).toContainText('正在生成回答')
  await expect(page.locator('.assistant')).not.toContainText('未知 Token')
  await ask(page).fill('请解释第二步')
  await ask(page).press('Enter')
  await expect(button(page, '发送问题')).toHaveCount(0)
  await expect(page.locator('.exchange')).toHaveCount(1)
  await expect(answer.locator('strong')).toHaveText('请求入口')
  expect((await (await page.request.get(currentAPI(page))).json()).answer).toBeNull()
  await expect(answer.locator('table td').first()).toHaveText('run.py')
  await expect(answer).toContainText('参数说明')
  expect(await destinations.jsonValue()).toEqual([])
  const heading = answer.locator('h2')
  await heading.evaluate((el) => el.setAttribute('data-stable', 'yes'))
  await expect(answer.locator('pre code .hljs-keyword').first()).toHaveText('def')
  await expect(answer).toContainText('第 10 段')
  await expect(answer.locator('p').last()).toBeInViewport()
  const selectionTop = await answer
    .locator('p')
    .last()
    .evaluate((el) => {
      window.getSelection()!.selectAllChildren(el)
      return el.closest('main')!.scrollTop
    })
  await expect(button(page, '回到最新消息')).toBeVisible()
  await expect(answer).toContainText('第 17 段')
  expect(await page.locator('main').evaluate((el) => el.scrollTop)).toBe(selectionTop)
  await page.evaluate(() => window.getSelection()!.removeAllRanges())
  await page.locator('main').evaluate((el) => el.scrollTo(0, 0))
  await expect(button(page, '回到最新消息')).toBeVisible()
  await expect(answer).toContainText('第 25 段')
  await expect(heading).toBeInViewport()
  await button(page, '回到最新消息').click()
  await expect(answer.locator('p').last()).toBeInViewport()
  await expect(answer).toContainText('第 34 段')
  await expect(answer.locator('p').last()).toBeInViewport()
  await page.locator('main').evaluate((el) => el.scrollTo(0, 0))
  await expect(answer).toHaveAttribute('aria-busy', 'false', { timeout: 9000 })
  await expect(heading).toBeInViewport()
  await expect(heading).toHaveAttribute('data-stable', 'yes')
  await expect(answer.locator('p').last()).toHaveText('流程结束。')
  await expect(answer).not.toContainText('private-planning')
  await expect(button(page, '停止')).toHaveCount(0)
  await expect(button(page, '发送问题')).toBeEnabled()
  await expect(ask(page)).toHaveValue('请解释第二步')
  await expect(page.locator('.usage-link')).toContainText('239 Token')
  expect(snapshots.length).toBeLessThan(6)
})

test('流式生成中换对话、刷新和停止，已读文字不重复也不会串到下一题', async ({ page }) => {
  await openProject(page)
  await page.setViewportSize({ width: 360, height: 680 })
  await send(page, '逐段介绍请求流程')
  const path = currentAPI(page)
  const answer = page.locator('.answer')
  await expect(answer).toContainText('第 1 段')
  await page.keyboard.press('Control+k')
  await expect(answer).toHaveCount(0)
  await page.locator('.return-running').click()
  await expect(answer.locator('h2')).toHaveCount(1)
  await page.reload()
  await connected(page)
  await expect(answer).toContainText('第 4 段')
  await expect(answer.locator('h2')).toHaveCount(1)
  await ask(page).fill('这个草稿请保留')
  await noOverflow(page)
  await button(page, '停止').click()
  await expect(page.locator('.inline-status')).toContainText('已保留')
  await expect(answer).toHaveAttribute('aria-busy', 'false')
  await expect(ask(page)).toHaveValue('这个草稿请保留')
  const stopped: Run = await (await page.request.get(path)).json()
  expect(stopped.status).toEqual('cancelled')
  expect(stopped.answer).toContain('第 4 段')
  expect(stopped.answer).not.toContain('流程结束')
  await page.reload()
  await connected(page)
  await expect(answer).toContainText('第 4 段')
  await send(page, '直接回答 新问题')
  await expect(answer).toHaveText('已收到问题。')
  expect((await (await page.request.get(currentAPI(page))).json()).parent_id).toBeNull()
})

const rangeSource = [
  'def parse_ranges(spec: str) -> list[int]:',
  '    def expand(start: int, end: int):',
  '        """Expand a closed interval."""',
  '        return range(start, end)',
  '',
  '    values = []',
  '    for item in spec.split(","):',
  '        item = item.strip()',
  '        if "-" in item:',
  '            start, end = map(int, item.split("-"))',
  '            if start > end:',
  '                raise ValueError(item)',
  '            values.extend(expand(start, end))',
  '        elif item:',
  '            values.append(int(item))',
  '    return values',
  '',
].join('\r\n')
const rangeFixed = rangeSource.replace('range(start, end)', 'range(start, end + 1)')
const proposed = '修复区间解析器漏掉右端点的问题，补齐测试并删除过期说明。'
async function rangeProject(page: Page, name = 'range-utils') {
  const dir = await openProject(page, name)
  const source = join(dir, 'range_parser.py')
  const notes = join(dir, 'old_notes.md')
  const added = join(dir, 'tests', 'test_ranges.py')
  writeFileSync(source, rangeSource)
  writeFileSync(notes, '# 旧版区间规则\n\n暂时忽略区间右端点。\n')
  await page.reload()
  await connected(page)
  await expect(page.locator('.project-kind')).toContainText('6 个文件')
  return { source, notes, added }
}
async function expectUnifiedComposer(page: Page) {
  await expect(ask(page)).toHaveAttribute('placeholder', /提问或描述要改的代码/)
  await expect(page.getByRole('button', { name: /^(问答|修改)模式$/ })).toHaveCount(0)
}
async function propose(page: Page, goal = proposed) {
  await expectUnifiedComposer(page)
  await send(page, goal)
  await button(page, '本次都允许').click()
  await expect(button(page, '审查修改')).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
}
async function readyDiff(page: Page) {
  const editor = page.locator('.patch-pane .monaco-container')
  await expect(editor).toHaveAttribute('aria-busy', 'false')
  await expect(editor.locator('.monaco-diff-editor')).toBeVisible()
  await expect(editor.locator('.diff-fallback')).toHaveCount(0)
}
async function capture(page: Page, name: string) {
  const directory = process.env.CODEPILOT_SCREENSHOT_DIR
  if (!directory) return
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: join(directory, name + '.png'), animations: 'disabled' })
}
async function pauseLookup(page: Page, limit: number) {
  await page.addInitScript((limit) => {
    localStorage.setItem('cp.settings', JSON.stringify({ limit, policy: { strategy: 'compact' } }))
  }, limit)
  await openProject(page, 'request-router')
  await send(page, '帮我定位请求分发入口，看看 dispatchRequest 在哪里定义。')
  await button(page, '本次都允许').click()
  const pause = page.getByRole('region', { name: '任务已暂停' })
  await expect(pause).toContainText('连续 3 轮')
  await expect(pause).toContainText('dispatchRequest')
  await expect(pause).toContainText('剩余 ' + (limit - 3) + ' 次请求')
  await expect(page.locator('.generation-label')).toHaveText('已暂停 · 等待选择')
  await expect(page.locator('.response-loading,.permission-card,[role="dialog"]')).toHaveCount(0)
}
test('重复查询暂停后刷新和跨标签继续，找到新资料会恢复', async ({ page, context }) => {
  await pauseLookup(page, 6)
  await capture(page, 'progress-pause')
  await page.reload()
  await connected(page)
  await expect(button(page, '继续查找')).toBeEnabled()
  const other = await context.newPage()
  await other.goto(page.url())
  await connected(other)
  await expect(other.locator('.progress-pause')).toBeVisible()
  await button(other, '继续查找').click()
  for (const tab of [page, other]) {
    await expect(tab.locator('.answer')).toContainText('已检查 run.py')
    await expect(tab.locator('.progress-pause')).toHaveCount(0)
    await expect(tab.locator('.details-toggle')).toContainText('5 次请求')
    await tab.locator('.details-toggle').click()
    await expect(tab.locator('.progress-note')).toHaveCount(3)
    await expect(tab.locator('.trace')).toContainText('已提醒模型调整方法')
    await expect(tab.locator('.trace')).toContainText('已选择继续查找')
    await expect(tab.locator('.trace')).toContainText('已获得新的查询结果')
    await expect(tab.locator('.trace')).toContainText('匹配 0 个文件')
    await noOverflow(tab)
  }
  await capture(page, 'progress-recovered')
})
test('多文件修改只执行前三项查询，补读后生成提案，刷新仍可核对', async ({ page }) => {
  const { source, notes, added } = await rangeProject(page, 'batch-recovery')
  await propose(page, '并行读取四个文件，' + proposed)
  await readyDiff(page)
  await page.reload()
  await connected(page)
  await expect(button(page, '审查修改')).toBeVisible()
  await expect(page.locator('.details-toggle')).toContainText('3 次请求')
  await page.locator('.details-toggle').click()
  const rounds = page.locator('.trace section')
  await expect(rounds).toHaveCount(3)
  await expect(rounds.first()).toContainText('末尾 1 项未执行')
  await expect(rounds.first().locator('.trace-op')).toHaveCount(3)
  await expect(rounds.first()).not.toContainText('old_notes.md')
  await expect(rounds.nth(1)).toContainText('old_notes.md')
  await expect(rounds.last()).toContainText('生成待审查的修改')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  expect(existsSync(notes)).toBe(true)
  expect(existsSync(added)).toBe(false)
  await noOverflow(page)
})
test('补丁反复被拒时显示文件与原因，刷新后可在剩余一次请求内修正', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('cp.settings', JSON.stringify({ limit: 6, policy: { strategy: 'compact' } }))
  })
  const { source, notes, added } = await rangeProject(page, 'patch-retry')
  await send(page, '纠正替换片段，' + proposed)
  await button(page, '本次都允许').click()
  const pause = page.getByRole('region', { name: '任务已暂停' })
  await expect(pause).toContainText('剩余 1 次请求')
  await page.reload()
  await connected(page)
  await expect(pause).toContainText('检查拟议修改 · range_parser.py')
  await expect(pause).toContainText('第 1 处替换未生效')
  await expect(pause).toContainText('未匹配原文')
  await expect(pause).not.toContainText('old_notes.md')
  await expect(button(page, '继续查找')).toHaveCount(0)
  await page.setViewportSize({ width: 360, height: 780 })
  await noOverflow(page)
  await capture(page, 'patch-retry')
  await page.setViewportSize({ width: 1366, height: 768 })
  await button(page, '继续修正提案').click()
  await expect(button(page, '审查修改')).toBeVisible()
  await readyDiff(page)
  await expect(page.locator('.details-toggle')).toContainText('6 次请求')
  await page.locator('.details-toggle').click()
  await expect(page.locator('.trace')).toContainText('已选择继续修正提案')
  await expect(page.locator('.trace')).not.toContainText('invalid-argument-never-shown')
  await expect(page.locator('.trace section').last()).toContainText('工作副本已更新')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  expect(existsSync(notes)).toBe(true)
  expect(existsSync(added)).toBe(false)
  await noOverflow(page)
})
test('重复查询后可用最后一次请求生成提案，原件保持不变', async ({ page }) => {
  const { source } = await rangeProject(page, 'paused-review')
  await send(page, '复查区间边界，修复右端点缺失的问题。')
  await button(page, '本次都允许').click()
  await expect(page.locator('.progress-pause')).toContainText('剩余 1 次请求')
  await expect(page.locator('.progress-pause')).toContainText('直接回答只返回文字')
  await expect(button(page, '继续查找')).toHaveCount(0)
  await button(page, '继续处理').click()
  await expect(button(page, '审查修改')).toBeVisible()
  await readyDiff(page)
  await expect(page.locator('.details-toggle')).toContainText('4 次请求')
  await expect(page.locator('.test-state')).toHaveText('未运行测试')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  await page.locator('.details-toggle').click()
  await expect(page.locator('.trace')).toContainText('已选择继续处理')
  await expect(page.locator('.trace')).toContainText('工作副本已更新')
})
test('重复查询只剩最后一次请求可直接回答，无二次弹窗', async ({ page }) => {
  const sent: string[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/progress')) sent.push(r.postDataJSON().choice)
  })
  await pauseLookup(page, 4)
  await expect(button(page, '继续查找')).toHaveCount(0)
  await button(page, '直接回答').dblclick()
  await expect(page.locator('.answer')).toContainText('目前没有找到')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.details-toggle')).toContainText('4 次请求')
  expect(sent).toEqual(['answer'])
  await page.locator('.details-toggle').click()
  await expect(page.locator('.trace')).toContainText('已选择直接回答')
})
test('重复查询可在窄屏查看和停止，停止后不继续请求', async ({ page }) => {
  await pauseLookup(page, 6)
  await button(page, '切换浅色').click()
  await capture(page, 'progress-light')
  for (const width of [768, 390, 320]) {
    await page.setViewportSize({ width, height: 780 })
    await expect(button(page, '停止任务')).toBeInViewport({ ratio: 1 })
    await expect(button(page, '直接回答')).toBeInViewport({ ratio: 1 })
    await expect(page.locator('.generation-label')).toHaveText('已暂停')
    await noOverflow(page)
    if (width === 390) await capture(page, 'progress-mobile')
  }
  await button(page, '停止任务').click()
  await expect(page.locator('.inline-status')).toContainText('已停止')
  await expect(page.locator('.details-toggle')).toContainText('3 次请求')
  await expect(page.locator('.progress-pause,.permission-card,.answer')).toHaveCount(0)
  await page.locator('.details-toggle').click()
  await expect(page.locator('.trace')).toContainText('任务已停止')
  await noOverflow(page)
})

test('独立验证没有原版用例时保持未验证，不能用补丁新增的测试替代', async ({ page }) => {
  const { source, added } = await rangeProject(page)
  await propose(page)
  const box = page.getByRole('region', { name: '补丁验证' })
  await box.getByRole('button', { name: /验证补丁/ }).click()
  await expect(box).toContainText('本机 Docker')
  const req = page.waitForRequest('**/patch/verify')
  await button(page, '开始验证').click()
  expect((await req).postDataJSON()).toMatchObject({ consent: true })
  await expect(box.locator('.test-state')).toHaveText('未验证')
  await expect(box).toContainText('未找到原有 unittest 测试')
  await expect(button(page, '应用修改')).toBeEnabled()
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  expect(existsSync(added)).toBeFalsy()
  await button(page, '丢弃').click()
  await expect(box).toContainText('验证记录')
  await expect(button(page, '重新验证')).toHaveCount(0)
})

test('仅公开测试通过时提示缺少独立验收，补齐后可在同一提案重新验证', async ({ page }) => {
  test.skip(process.env.CODEPILOT_VERIFY_DOCKER !== '1', 'requires the local Python image')
  test.setTimeout(180000)
  const { source } = await rangeProject(page)
  const directory = join(source, '..')
  const body = 'from range_parser import parse_ranges\nimport unittest\nclass Ranges(unittest.TestCase):\n'
  writeFileSync(
    join(directory, 'test_parser.py'),
    body + "    def test_end(self): self.assertEqual(parse_ranges('1-3'), [1,2,3])\n",
  )
  await propose(page, '修复区间右端点')
  const box = page.getByRole('region', { name: '补丁验证' })
  const state = box.locator('.test-state')
  await box.getByRole('button', { name: /验证补丁/ }).click()
  await button(page, '开始验证').click()
  await expect(state).toHaveText('仅公开测试通过', { timeout: 80000 })
  await expect(box).toContainText('没有运行独立验收')
  await expect(box).toContainText('acceptance/')
  await expect(button(page, '应用修改')).toBeEnabled()
  await page.reload()
  await connected(page)
  await button(page, '审查修改').click()
  await expect(state).toHaveText('仅公开测试通过')
  await box.getByRole('button', { name: /验证补丁/ }).click()
  await page.setViewportSize({ width: 320, height: 780 })
  await expect(button(page, '重新验证')).toBeVisible()
  await noOverflow(page)
  await capture(page, 'v5-public-only')
  mkdirSync(join(directory, 'acceptance'))
  writeFileSync(
    join(directory, 'acceptance', 'test_extra.py'),
    body + "    def test_point(self): self.assertEqual(parse_ranges('4-4'), [4])\n",
  )
  await button(page, '重新验证').click()
  await expect(state).toHaveText('测试通过', { timeout: 80000 })
  await expect(box.locator('tbody tr').last()).toContainText('2 / 2')
  await expect(box.locator('tbody tr').last()).toContainText('1 / 1')
  await expect(box).not.toContainText('没有运行独立验收')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})

test('独立验证在 Docker 比较补丁前后结果，刷新保留验收记录，变更后失效', async ({ page }) => {
  test.skip(process.env.CODEPILOT_VERIFY_DOCKER !== '1', 'requires the local Python image')
  test.setTimeout(110000)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { source } = await rangeProject(page)
  const directory = join(source, '..')
  const tests = join(directory, 'test_parser.py')
  const body = 'from range_parser import parse_ranges\nimport unittest\nclass Ranges(unittest.TestCase):\n'
  writeFileSync(
    tests,
    body +
      "    def test_end(self): self.assertEqual(parse_ranges('1-3'), [1,2,3])\n    def test_number(self): self.assertEqual(parse_ranges('7'),[7])\n",
  )
  mkdirSync(join(directory, 'acceptance'))
  writeFileSync(
    join(directory, 'acceptance', 'test_holdout.py'),
    body + "    def test_point(self): self.assertEqual(parse_ranges('4-4'),[4])\n",
  )
  await propose(page, '修复区间右端点')
  const box = page.getByRole('region', { name: '补丁验证' })
  await box.getByRole('button', { name: /验证补丁/ }).click()
  await button(page, '开始验证').click()
  await expect(box.locator('.test-state')).toHaveText('验证中')
  await expect(button(page, '应用修改')).toBeDisabled()
  await expect(box.locator('.test-state')).toHaveText('测试通过', { timeout: 90000 })
  await expect(box).toContainText('修复 2 项 · 回退 0 项')
  await expect(box.locator('tbody tr').last()).toContainText('3 / 3')
  await expect(box.locator('tbody tr').last()).toContainText('1 / 1')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  await readyDiff(page)
  await noOverflow(page)
  await capture(page, 'v5-verification')
  await page.reload()
  await connected(page)
  await button(page, '审查修改').click()
  await expect(box.locator('.test-state')).toHaveText('测试通过')
  await box.getByRole('button', { name: /验证补丁/ }).click()
  await page.setViewportSize({ width: 320, height: 760 })
  await expect(box.locator('table')).toBeVisible()
  await noOverflow(page)
  await capture(page, 'v5-mobile')
  writeFileSync(tests, body + '    def test_other(self): pass\n')
  await button(page, '重新比较').click()
  await expect(box.locator('.test-state')).toHaveText('结果已过期')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})

test('补丁更改公开函数的默认参数时，刷新后仍显示兼容性提示并允许应用与撤销', async ({ page }) => {
  const { source } = await rangeProject(page, 'public-parameters')
  const original =
    'start, end = 1, 3\n\ndef parse_ranges(values=range(start, end)):\n    return list(values)\n'
  writeFileSync(source, original)
  await propose(page, '修复默认区间遗漏右端点的问题。')
  const risk = page.locator('.patch-pane .patch-caution')
  await expect(risk).toContainText('公开函数或方法的参数有变化')
  await page.reload()
  await connected(page)
  await button(page, '审查修改').click()
  await expect(risk).toContainText('请核对原有调用是否兼容')
  await expect(risk).toBeInViewport()
  expect(readFileSync(source, 'utf8')).toBe(original)
  await button(page, '应用修改').click()
  await expect(button(page, '撤销修改')).toBeEnabled()
  await expect(risk).toHaveCount(0)
  expect(readFileSync(source, 'utf8')).toBe(original.replace('range(start, end)', 'range(start, end + 1)'))
  await button(page, '撤销修改').click()
  await expect(page.locator('.patch-pane .patch-status')).toHaveText('已撤销')
  expect(readFileSync(source, 'utf8')).toBe(original)
})

test('补丁审查涵盖文件增删改，支持行内与并排、主题切换、一次应用和跨标签撤销', async ({
  page,
  context,
  baseURL,
}) => {
  const errors: string[] = []
  const requests: string[] = []
  const origin = new URL('/', baseURL).href
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  page.on('request', (r) => {
    if (!r.url().startsWith(origin) && !r.url().startsWith('data:')) errors.push(r.url())
    if (r.method() === 'POST' && r.url().endsWith('/patch')) requests.push(r.postDataJSON().action)
  })
  await page.setViewportSize({ width: 1500, height: 872 })
  const { source, notes, added } = await rangeProject(page)
  const originalNotes = readFileSync(notes)
  await capture(page, 'project-home')
  await propose(page)
  const panel = page.locator('.patch-pane')
  await expect(panel).toBeVisible()
  await expect(panel.locator('.test-state')).toHaveText('未运行测试')
  await expectUnifiedComposer(page)
  await expect(button(page, '审查修改')).toContainText('3 个文件')
  const list = panel.locator('.patch-files button')
  await expect(list).toHaveCount(3)
  await expect(list.nth(0)).toContainText('修改')
  await expect(list.nth(1)).toContainText('新增')
  await expect(list.nth(2)).toContainText('删除')
  await expect(panel.locator('.patch-caution')).toContainText('删除 1 个文件')
  await expect(panel.locator('.patch-caution')).not.toContainText('公开函数或方法的参数有变化')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  expect(readFileSync(notes)).toEqual(originalNotes)
  expect(existsSync(added)).toBeFalsy()
  await readyDiff(page)
  await expect(panel.locator('.change-count')).toContainText('1 处改动')
  await expect(panel.locator('.monaco-diff-editor')).toContainText('range(start, end + 1)')
  await expect(panel.locator('.monaco-diff-editor')).toContainText('range(start, end)')
  await noOverflow(page)
  await capture(page, 'patch-review')
  await button(page, '放大面板').click()
  await expect(button(page, '切换行内对比')).toBeVisible()
  await expect(panel.locator('.diff-labels')).toContainText('修改前')
  await expect(panel.locator('.original .view-lines')).toContainText('range(start, end)')
  await expect(panel.locator('.modified .view-lines')).toContainText('range(start, end + 1)')
  await button(page, '切换浅色').click()
  await expect(panel.locator('.monaco-editor-background').first()).toHaveCSS(
    'background-color',
    'rgb(255, 255, 255)',
  )
  await capture(page, 'patch-split')
  await button(page, '收起面板').click()
  await button(page, '切换并排对比').click()
  await button(page, '切换行内对比').click()
  await list.nth(1).click()
  await readyDiff(page)
  await expect(panel.locator('.patch-caution')).toContainText('测试文件')
  await expect(panel.locator('.monaco-diff-editor')).toContainText('test_inclusive_range')
  await list.nth(2).click()
  await readyDiff(page)
  await expect(panel.locator('.monaco-diff-editor')).toContainText('旧版区间规则')
  await list.first().click()
  await readyDiff(page)
  await expect(page.locator('.answer .citation')).toHaveText('range_parser.py:4')
  await page.locator('.answer .citation').click()
  await checkEditor(page, 'return range(start, end)', 4)
  await button(page, '审查修改').click()
  await readyDiff(page)
  const second = await context.newPage()
  await second.goto(page.url())
  await connected(second)
  await button(second, '审查修改').click()
  await readyDiff(second)
  await panel.locator('.primary').dblclick()
  await expect(button(page, '撤销修改')).toBeEnabled()
  await expect(button(second, '撤销修改')).toBeEnabled()
  await expect(page.locator('.patch-card')).toContainText('已应用')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(readFileSync(source, 'utf8')).toBe(rangeFixed)
  expect(readFileSync(added, 'utf8')).toContain('test_inclusive_range')
  expect(existsSync(notes)).toBeFalsy()
  await button(second, '撤销修改').click()
  await expect(panel.locator('.patch-status')).toHaveText('已撤销')
  await expect(page.locator('.patch-card')).toContainText('已撤销')
  await expect(button(page, '撤销修改')).toHaveCount(0)
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  expect(readFileSync(notes)).toEqual(originalNotes)
  expect(existsSync(added)).toBeFalsy()
  expect(requests).toEqual(['apply'])
  await second.close()
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  expect(errors).toEqual([])
})
test('补丁保护本地修改，应用与撤销前均检查整批文件，重新比较不发送新问题', async ({ page }) => {
  const { source, notes, added } = await rangeProject(page, 'parser-conflict')
  await propose(page)
  const panel = page.locator('.patch-pane')
  await readyDiff(page)
  const requests: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST') requests.push(r.url())
  })
  const manual = rangeSource + '# My local work\r\n'
  writeFileSync(source, manual)
  await panel.locator('.primary').click()
  const warning = panel.locator('.patch-conflicts')
  await expect(warning).toContainText('已暂停应用')
  await expect(panel.locator('.primary')).toBeDisabled()
  expect(readFileSync(source, 'utf8')).toBe(manual)
  expect(existsSync(notes)).toBeTruthy()
  expect(existsSync(added)).toBeFalsy()
  await button(page, '对比本地').click()
  await readyDiff(page)
  await expect(panel.locator('.monaco-diff-editor')).toContainText('My local work')
  await expect(panel.locator('.diff-labels')).toContainText('当前本地')
  await noOverflow(page)
  await capture(page, 'patch-conflict')
  writeFileSync(source, rangeSource + '# Newer change on disk\r\n')
  await button(page, '重新比较').click()
  await expect(panel.locator('.monaco-diff-editor')).toContainText('Newer change on disk')
  await expect(panel.locator('.monaco-diff-editor')).not.toContainText('My local work')
  writeFileSync(source, rangeSource.replaceAll('\r\n', '\n'))
  await button(page, '重新比较').click()
  await expect(panel.locator('.patch-format')).toContainText('UTF-8 · LF → UTF-8 · CRLF')
  await expect(button(page, '应用修改')).toBeDisabled()
  await button(page, '原补丁').click()
  await readyDiff(page)
  await expect(panel.locator('.monaco-diff-editor')).not.toContainText('My local work')
  writeFileSync(source, rangeSource)
  await warning.getByRole('button', { name: '重新比较' }).click()
  await expect(warning).toHaveCount(0)
  await panel.locator('.primary').click()
  await expect(button(page, '撤销修改')).toBeEnabled()
  const addedSource = readFileSync(added)
  writeFileSync(added, '# user tests\n')
  await button(page, '撤销修改').click()
  await expect(warning).toContainText('已暂停撤销')
  await expect(button(page, '撤销修改')).toBeDisabled()
  await expect(panel.locator('.patch-files [aria-pressed=true]')).toContainText('test_ranges.py')
  expect(readFileSync(added, 'utf8')).toBe('# user tests\n')
  expect(readFileSync(source, 'utf8')).toBe(rangeFixed)
  expect(existsSync(notes)).toBeFalsy()
  await button(page, '对比本地').click()
  await expect(panel.locator('.diff-labels')).toContainText('撤销目标')
  writeFileSync(added, addedSource)
  await warning.getByRole('button', { name: '重新比较' }).click()
  await button(page, '撤销修改').click()
  await expect(panel.locator('.patch-status')).toHaveText('已撤销')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  expect(requests).toEqual(Array(4).fill(new URL(currentAPI(page) + '/patch', page.url()).href))
})
test('补丁可在追问后丢弃、刷新并从变更记录再次打开，无写入或重复确认', async ({ page }) => {
  const { source } = await rangeProject(page, 'interval-history')
  await propose(page, '修正区间上下界，保留注释')
  const first = currentAPI(page)
  await readyDiff(page)
  await button(page, '关闭修改审查').click()
  await send(page, '直接回答 解释原因')
  await expect(page.locator('.answer').last()).toContainText('收到上一个回答')
  await button(page, '审查修改').press('Enter')
  const panel = page.locator('.patch-pane')
  await expect(panel).toBeFocused()
  await button(page, '丢弃').click()
  await expect(panel.locator('.patch-status')).toHaveText('已丢弃')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.patch-card')).toContainText('已丢弃')
  await expect(button(page, '撤销修改')).toHaveCount(0)
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  await page.reload()
  await connected(page)
  await expect(page.locator('.patch-card')).toContainText('已丢弃')
  await page.keyboard.press('Control+p')
  await button(page, '变更记录').click()
  await page.getByLabel('搜索全部对话').fill('interval-history')
  const entry = page.locator('.search-entry .open-result')
  await expect(entry).toHaveCount(1)
  await expect(entry).toContainText('已丢弃')
  await entry.click()
  await readyDiff(page)
  expect(currentAPI(page)).toBe(first)
  await expect(page.locator('.answer')).toContainText('不包含结束值')
  await expect(panel.locator('.monaco-diff-editor')).toContainText('range(start, end + 1)')
  await expect(panel.locator('.patch-actions button')).toHaveCount(0)
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})
test('补丁审查在手机上从回答打开，窄屏操作可见且不遮住草稿', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 })
  const { source } = await rangeProject(page, 'mobile-parser')
  await propose(page)
  await expect(page.locator('.patch-pane')).toHaveCount(0)
  await ask(page).fill('下一步补齐异常输入的处理')
  await button(page, '审查修改').click()
  await readyDiff(page)
  const panel = page.locator('.patch-pane')
  await expect(page.locator('main')).toHaveAttribute('inert', '')
  for (const [width, height] of [
    [390, 780],
    [320, 568],
    [650, 375],
  ]) {
    await page.setViewportSize({ width, height })
    await noOverflow(page)
    await expect(panel.locator('.primary')).toBeInViewport({ ratio: 1 })
    await expect(panel.locator('.monaco-container')).toBeInViewport()
    if (width === 390) await capture(page, 'patch-mobile')
  }
  await button(page, '丢弃').click()
  await expect(panel.locator('.patch-status')).toHaveText('已丢弃')
  await button(page, '关闭修改审查').click()
  await expect(ask(page)).toHaveValue('下一步补齐异常输入的处理')
  await expectUnifiedComposer(page)
  await expect(button(page, '查看修改')).toBeVisible()
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})
test('拒绝读取后不生成变更，重新编辑和追问无需选择模式', async ({ page }) => {
  const { source } = await rangeProject(page, 'no-access')
  await send(page, '修复区间解析问题')
  await button(page, '拒绝').click()
  await expect(page.locator('.answer')).toContainText('未获准查看实现，没有生成变更')
  await expect(page.locator('.patch-card')).toHaveCount(0)
  await button(page, '重新编辑问题').click()
  await expectUnifiedComposer(page)
  await expect(ask(page)).toHaveValue('修复区间解析问题')
  await send(page, '直接回答 区间端点如何处理')
  await expect(page.locator('.answer').last()).toContainText('收到上一个回答')
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  expect(run.intent).toBe('auto')
  expect(run.patch).toBeNull()
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})

test('补丁状态先于 HTTP 回执到达也能撤销，切换对话保留独立草稿', async ({ page }) => {
  const { source } = await rangeProject(page, 'event-before-post')
  await propose(page, '仅修复区间右端点')
  await readyDiff(page)
  let acknowledge!: () => void
  const held = new Promise<void>((resolve) => {
    acknowledge = resolve
  })
  await page.route('**/patch', async (route) => {
    if (route.request().method() !== 'POST' || route.request().postDataJSON().action !== 'apply')
      return route.continue()
    const response = await route.fetch()
    await held
    await route.fulfill({ response })
  })
  await button(page, '应用修改').click()
  try {
    await expect(page.locator('.patch-card')).toContainText('已应用')
  } finally {
    acknowledge()
  }
  await expect(button(page, '撤销修改')).toBeEnabled()
  await button(page, '撤销修改').click()
  await expect(page.locator('.patch-card')).toContainText('已撤销')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
  await button(page, '关闭修改审查').click()
  await expectUnifiedComposer(page)
  await ask(page).fill('保留这条修改草稿')
  await page.keyboard.press('Control+k')
  await expect(ask(page)).toHaveValue('')
  await page.locator('.chat-list .nav-btn').first().click()
  await expectUnifiedComposer(page)
  await expect(ask(page)).toHaveValue('保留这条修改草稿')
})

test('同一输入框先问再改，刷新后继续解释或修复，前一轮授权不继承', async ({ page }) => {
  const { source } = await rangeProject(page, 'unified-follow-up')
  await expectUnifiedComposer(page)
  await expect(page.locator('.ask-note')).toContainText('确认应用后才写入项目')
  await send(page, '区间右端点为什么缺失？先只解释。')
  await button(page, '本次都允许').click()
  await expect(page.locator('.answer')).toContainText('上界加一')
  await expect(page.locator('.no-patch,.patch-card,.patch-pane')).toHaveCount(0)
  const first: Run = await (await page.request.get(currentAPI(page))).json()
  expect(first).toMatchObject({ intent: 'auto', patch: null })

  await send(page, '按刚才的方案修好它')
  await expect(page.locator('.permission-card')).toBeVisible()
  const second = currentAPI(page)
  expect(await (await page.request.get(second)).json()).toMatchObject({
    intent: 'auto',
    allow_selected: false,
    allow_project: false,
    read_grant_id: null,
    parent_id: first.id,
  })
  await button(page, '本次都允许').click()
  await readyDiff(page)
  await expect(page.locator('.patch-card')).toHaveCount(1)
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)

  await page.reload()
  await connected(page)
  await expectUnifiedComposer(page)
  await send(page, '为什么要加一？先不要再修改。')
  await expect(page.locator('.answer').last()).toContainText('上界不包含在返回值中')
  const third: Run = await (await page.request.get(currentAPI(page))).json()
  expect(third).toMatchObject({ intent: 'auto', patch: null, parent_id: second.split('/').at(-1) })
  expect(third.rounds).toHaveLength(1)
  await expect(page.locator('.patch-card')).toHaveCount(1)
  await expect(page.locator('.no-patch')).toHaveCount(0)

  await send(page, '再修复区间右端点')
  await expect(page.locator('.permission-card')).toBeVisible()
  await button(page, '拒绝').click()
  await expect(page.locator('.answer').last()).toContainText('没有生成变更')
  expect((await (await page.request.get(second)).json()).patch.status).toBe('pending')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})

test('重开旧版修改任务仍能审查，追问使用统一入口且不继承自动读取', async ({ page }) => {
  const { source } = await rangeProject(page, 'legacy-edit')
  const workspace = new URL(page.url()).searchParams.get('workspace')
  const response = await page.request.post('/api/runs', {
    data: {
      intent: 'edit',
      workspace_id: workspace,
      request_id: 'legacy_edit_' + workspace,
      consent: true,
      allow_project: true,
      goal: '修复区间右端点',
    },
  })
  expect(response.ok()).toBeTruthy()
  const old: Run = await response.json()
  await page.goto('/?run=' + old.id)
  await connected(page)
  await expect(button(page, '审查修改')).toBeVisible()
  await expectUnifiedComposer(page)
  await send(page, '为什么要加一？先不要再修改。')
  await expect(page.locator('.answer').last()).toContainText('上界不包含')
  const follow: Run = await (await page.request.get(currentAPI(page))).json()
  expect(follow).toMatchObject({ intent: 'auto', patch: null, parent_id: old.id, allow_project: false })
  await button(page, '审查修改').click()
  await readyDiff(page)
  await button(page, '丢弃').click()
  await expect(page.locator('.patch-card')).toContainText('已丢弃')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})

test('公开仓库只提供问答和浏览', async ({ page }) => {
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch()
    const data: Setup = await response.json()
    await route.fulfill({
      response,
      json: { ...data, workspaces: data.workspaces.map((w) => ({ ...w, kind: 'github' })) },
    })
  })
  await openProject(page, 'snapshot')
  await expect(button(page, '修改模式')).toHaveCount(0)
  await expect(page.locator('.ask-note')).toContainText('只读问答')
  await send(page, '直接回答 项目有哪些模块')
  await expect(page.locator('.answer')).toContainText('已收到问题')
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  expect(run.intent).toBe('ask')
  await button(page, '项目文件').click()
  await page.locator('.tree-file[title="run.py"]').click()
  await checkEditor(page, 'def run')
})

test('补丁对比模块加载失败仍可核对完整原文并安全丢弃，源码退回轻量视图', async ({ page }) => {
  const { source } = await rangeProject(page, 'reader-offline')
  await page.route('**/assets/monaco-*.js', (route) => route.abort())
  await propose(page, '检查区间错误并尝试修复')
  const fallback = page.locator('.diff-fallback')
  await expect(fallback.locator('pre').first()).toHaveText(rangeSource)
  await expect(fallback.locator('pre').last()).toHaveText(rangeFixed)
  await button(page, '丢弃').click()
  await expect(page.locator('.patch-card')).toContainText('已丢弃')
  await page.locator('.answer .citation').click()
  await expect(page.locator('.source-code .hit')).toContainText('return range(start, end)')
  expect(readFileSync(source, 'utf8')).toBe(rangeSource)
})

const intervalQuestion = '区间结束值在哪里处理，哪些测试覆盖它？'
async function openIntervalProject(page: Page) {
  // Monaco adds a decoration per visual row when a line wraps.
  await page.addInitScript(() => localStorage.setItem('cp.wrap', 'off'))
  const folder = test.info().outputPath('retrieval')
  const python = process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python'
  execFileSync(python, ['-B', '-m', 'zipfile', '-e', '../backend/bench/corpus.zip', folder])
  const path = join(folder, 'sample')
  const ws = await page.request.post('/api/workspaces', { data: { path } })
  expect(ws.ok()).toBeTruthy()
  await page.goto('/?workspace=' + (await ws.json()).id)
  await connected(page)
  return path
}

test('智能检索直接定位实现和测试，检查旧行号并追踪改名与删除', async ({ page }) => {
  const root = await openIntervalProject(page)
  await button(page, '项目文件').click()
  const input = page.getByLabel('搜索文件或代码')
  await input.fill(intervalQuestion)
  const smart = button(page, '智能检索')
  await smart.click()
  const list = page.locator('.matches')
  await expect(list).toBeVisible({ timeout: 15000 })
  if (await list.locator('.search-warning').count()) {
    await expect(list).toContainText('关键词')
    await input.fill('parse_ranges 测试')
    await smart.click()
  }
  const implementation = page.locator('.located[title="range_parser.py"]')
  await expect(implementation).toContainText('parse_ranges')
  await expect(list).toContainText('test_inclusive_range')
  await expect(list).toContainText('test_single_element_range')
  if (process.env.CODEPILOT_QA_SHOTS) await page.screenshot({ path: '../.state/v4-search.png' })
  await implementation.click()
  await checkEditor(page, 'end + 1', 4, 15)
  const back = button(page, '返回文件列表')
  await back.click()
  await page.locator('.located').filter({ hasText: 'test_single_element_range' }).click()
  await checkEditor(page, '4-4', 13, 2)
  await back.click()
  const file = join(root, 'range_parser.py')
  writeFileSync(file, '\n' + readFileSync(file, 'utf8'))
  await implementation.click()
  await expect(page.locator('.files-pane [role="alert"]')).toContainText('重新搜索')
  await expect(page.locator('.source-highlight')).toHaveCount(0)
  await back.click()
  await smart.click()
  await expect(implementation).toContainText('5–19')
  renameSync(file, join(root, 'new_name.py'))
  await smart.click()
  await expect(list).toContainText('new_name.py')
  await expect(implementation).toHaveCount(0)
  unlinkSync(join(root, 'new_name.py'))
  await smart.click()
  await expect(list).toContainText('test_range_parser.py')
  await expect(list).not.toContainText('new_name.py')
  await noOverflow(page)
})

test('智能检索工具按授权读取实际候选，回答三处引用可逐一跳转并回看', async ({ page }) => {
  const root = await openIntervalProject(page)
  const hasModel = existsSync(
    join(process.env.CODEPILOT_BGE_DIR || '../.state/models/bge-small-zh-v1.5', 'model.onnx'),
  )
  await send(page, intervalQuestion + (hasModel ? '' : ' parse_ranges'))
  await expect(page.locator('.permission-card')).toContainText('智能检索')
  await expect(page.locator('.permission-card')).toContainText('仅返回路径、符号和行号')
  await button(page, '本次都允许').click()
  const answers = page.locator('.answer .citation')
  await expect(answers).toHaveText(
    ['range_parser.py:15', 'test_range_parser.py:10-11', 'test_range_parser.py:13-14'],
    { timeout: 15000 },
  )
  await expect(page.locator('.answer')).toContainText('右端点包含')
  await expect(page.locator('.answer')).toContainText('单点区间 4-4 只返回 [4]')
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  const ops = run.rounds.flatMap((r) => r.actions)
  expect(ops.map((op) => op.tool)).toEqual(['search_code', 'read_file', 'read_file'])
  expect(ops[0].mode).toBe('smart')
  expect(ops[0].result).not.toContain('end + 1')
  expect(ops[1].result).toContain('end + 1')
  for (const [i, text, line, count] of [
    [0, 'end + 1', 15, 1],
    [1, '1-3, 5', 10, 2],
    [2, '4-4', 13, 2],
  ] as const) {
    await answers.nth(i).click()
    await checkEditor(page, text, line, count)
    if (process.env.CODEPILOT_QA_SHOTS && i === 2)
      await page.screenshot({ path: '../.state/v4-answer.png' })
  }
  await page.reload()
  await connected(page)
  await page.locator('.details-toggle').click()
  await expect(page.locator('.trace')).toContainText('智能检索')
  await page.locator('.op-target').first().click()
  await expect(page.locator('.raw-result')).toContainText('仅供定位')
  await expect(answers).toHaveCount(3)
  const file = join(root, 'range_parser.py')
  writeFileSync(file, '\n' + readFileSync(file, 'utf8'))
  await answers.first().click()
  await expect(page.locator('.pager')).toContainText('显示回答时的原文')
  await expect(page.locator('.source-code .hit')).toContainText('end + 1')
  await button(page, '查看当前文件').click()
  await checkEditor(page, 'end + 1')
  await expect(page.locator('.source-highlight')).toHaveCount(0)
})

test('智能检索在暗色窄屏显示降级和空状态，迟到响应不会替换新结果', async ({ page }) => {
  await openProject(page)
  if (await button(page, '切换深色').isVisible()) await button(page, '切换深色').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.setViewportSize({ width: 320, height: 670 })
  await button(page, '项目文件').click()
  let release!: () => void
  const delay = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/workspaces/*/search', async (route) => {
    const data = route.request().postDataJSON()
    if (data.query === '等待结果') {
      await delay
      await route.fulfill({
        json: { engine: 'bm25', scanned: 1, skipped: 0, limited: false, matches: [], warning: '旧请求' },
      })
    } else if (data.query === '空的结果') {
      await route.fulfill({
        json: {
          engine: 'bm25',
          scanned: 1,
          skipped: 0,
          limited: false,
          matches: [],
          warning: '本机向量检索不可用，已使用关键词检索。',
        },
      })
    } else await route.continue()
  })
  const input = page.getByLabel('搜索文件或代码')
  const smart = button(page, '智能检索')
  await input.fill('等待结果')
  await smart.click()
  await expect(page.locator('.files-pane')).toContainText('正在更新本地索引')
  await input.fill('空的结果')
  await smart.click()
  await expect(page.locator('.matches')).toContainText('未找到匹配的代码')
  await expect(page.locator('.search-warning')).toContainText('关键词')
  const late = page.waitForResponse(
    (r) => r.url().endsWith('/search') && r.request().postDataJSON().query === '等待结果',
  )
  release()
  await late
  await expect(page.locator('.search-warning')).not.toContainText('旧请求')
  await input.fill('run')
  await smart.click()
  await expect(page.locator('.located[title="run.py"]')).toBeVisible()
  await noOverflow(page)
  await page.locator('.located[title="run.py"]').click()
  await expect(page.locator('.files-pane .hit')).toHaveCount(2)
  await noOverflow(page)
  await button(page, '返回文件列表').click()
  await input.fill('return 42')
  await button(page, '精确搜索').click()
  await button(page, '第 2 行').click()
  await expect(page.locator('.files-pane .hit')).toHaveAttribute('data-line', '2')
})

test('旧版服务加载新页面仍可筛选文件和精确搜索，不发送旧接口不支持的字段', async ({ page }) => {
  await page.route('**/api/bootstrap', async (route) => {
    const response = await route.fetch()
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        version: '3.0.0',
        smart_search: undefined,
        unified_tasks: undefined,
      },
    })
  })
  await openProject(page)
  await button(page, '项目文件').click()
  const input = page.getByLabel('搜索文件或代码')
  await input.fill('run.py')
  await expect(page.locator('.tree-file')).toHaveCount(1)
  await expect(button(page, '智能检索')).toHaveCount(0)
  await input.fill('return 42')
  const sent = page.waitForRequest('**/workspaces/*/search')
  await input.press('Enter')
  expect((await sent).postDataJSON()).toEqual({ query: 'return 42' })
  await button(page, '第 2 行').click()
  await checkEditor(page, 'return 42', 2)
  await expect(page.locator('.ask-note')).toContainText('只读问答')
  await send(page, '直接回答 项目入口在哪')
  await expect(page.locator('.answer')).toContainText('已收到问题')
  const run: Run = await (await page.request.get(currentAPI(page))).json()
  expect(run.intent).toBe('ask')
})
