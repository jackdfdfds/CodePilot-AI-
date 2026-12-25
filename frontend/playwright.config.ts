import { defineConfig } from '@playwright/test'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('..', import.meta.url))
const win = process.platform === 'win32'
const python = win ? '.venv\\Scripts\\python.exe' : '.venv/bin/python'
const chrome = [
  process.env.CODEPILOT_BROWSER,
  win ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : '/usr/bin/google-chrome',
  win ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : '/usr/bin/chromium',
].find((file) => file && existsSync(file))
const port = 18771
const baseURL = 'http://127.0.0.1:' + port
export default defineConfig({
  testDir: './e2e',
  reporter: 'list',
  workers: 1,
  timeout: 25000,
  use: {
    baseURL,
    locale: 'zh-CN',
    viewport: { width: 1366, height: 768 },
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
    launchOptions: { executablePath: chrome },
  },
  webServer: {
    command: python + ' -B backend/tests/browser_server.py ' + port,
    url: baseURL + '/api/bootstrap',
    cwd: root,
    env: {
      CODEPILOT_TEST_DB: resolve(root, '.state', 'e2e-' + Date.now() + '.sqlite3'),
      CODEPILOT_TEST_BUILD: process.env.CODEPILOT_TEST_BUILD || resolve(root, 'frontend/dist'),
      DEEPSEEK_API_KEY: '',
      OPENAI_API_KEY: '',
      ANTHROPIC_API_KEY: '',
      DASHSCOPE_API_KEY: '',
      ZHIPUAI_API_KEY: '',
      MOONSHOT_API_KEY: '',
    },
    reuseExistingServer: false,
    timeout: 20000,
  },
})
