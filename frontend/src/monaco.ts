// Keep the editor, diff worker and syntax grammars out of the chat's initial bundle.
import { editor } from 'monaco-editor/editor'
import EditorWorker from 'monaco-editor/editor/editor.worker.js?worker'
import 'monaco-editor/features/codeEditor/register'
import 'monaco-editor/features/diffEditor/register'
import 'monaco-editor/features/clipboard/register'
import 'monaco-editor/features/find/register'
import 'monaco-editor/features/codicon/register'
import 'monaco-editor/features/tokenization/register'
import 'monaco-editor/editor/browser/coreCommands'
import 'monaco-editor/languages/definitions/python/register'
import 'monaco-editor/languages/definitions/javascript/register'
import 'monaco-editor/languages/definitions/typescript/register'
import 'monaco-editor/languages/definitions/java/register'
import 'monaco-editor/languages/definitions/html/register'
import 'monaco-editor/languages/definitions/css/register'
import 'monaco-editor/languages/definitions/scss/register'
import 'monaco-editor/languages/definitions/less/register'
import 'monaco-editor/languages/definitions/markdown/register'
import 'monaco-editor/languages/definitions/shell/register'
import 'monaco-editor/languages/definitions/cpp/register'
import 'monaco-editor/languages/definitions/csharp/register'
import 'monaco-editor/languages/definitions/go/register'
import 'monaco-editor/languages/definitions/rust/register'
import 'monaco-editor/languages/definitions/kotlin/register'
import 'monaco-editor/languages/definitions/swift/register'
import 'monaco-editor/languages/definitions/sql/register'
import 'monaco-editor/languages/definitions/xml/register'
import 'monaco-editor/languages/definitions/yaml/register'
import 'monaco-editor/languages/definitions/ini/register'
import 'monaco-editor/languages/definitions/dockerfile/register'
import 'monaco-editor/languages/definitions/powershell/register'
import 'monaco-editor/languages/definitions/php/register'
import 'monaco-editor/languages/definitions/ruby/register'
import 'monaco-editor/languages/definitions/lua/register'
import 'monaco-editor/languages/definitions/dart/register'

globalThis.MonacoEnvironment = { getWorker: () => new EditorWorker() }
export { editor }

const extensions: Record<string, string> = {
  py: 'python',
  pyi: 'python',
  js: 'javascript',
  jsx: 'javascript',
  mjs: 'javascript',
  cjs: 'javascript',
  ts: 'typescript',
  tsx: 'typescript',
  java: 'java',
  html: 'html',
  vue: 'html',
  svelte: 'html',
  css: 'css',
  scss: 'scss',
  less: 'less',
  md: 'markdown',
  markdown: 'markdown',
  sh: 'shell',
  zsh: 'shell',
  bash: 'shell',
  c: 'c',
  h: 'c',
  cpp: 'cpp',
  cc: 'cpp',
  hpp: 'cpp',
  cs: 'csharp',
  go: 'go',
  rs: 'rust',
  kt: 'kotlin',
  kts: 'kotlin',
  swift: 'swift',
  sql: 'sql',
  xml: 'xml',
  yml: 'yaml',
  yaml: 'yaml',
  ini: 'ini',
  toml: 'ini',
  dockerfile: 'dockerfile',
  ps1: 'powershell',
  php: 'php',
  rb: 'ruby',
  lua: 'lua',
  dart: 'dart',
  json: 'javascript',
  jsonc: 'javascript',
}
export function languageOf(path: string) {
  return extensions[path.split('/').at(-1)?.split('.').at(-1)?.toLowerCase() || ''] || 'plaintext'
}
export function theme() {
  return document.documentElement.dataset.theme === 'dark' ? 'pilot-dark' : 'pilot-light'
}
for (const dark of [true, false]) {
  const background = dark ? '#151719' : '#ffffff'
  editor.defineTheme(dark ? 'pilot-dark' : 'pilot-light', {
    base: dark ? 'vs-dark' : 'vs',
    inherit: true,
    rules: [
      { token: 'comment', foreground: dark ? '87938f' : '627773', fontStyle: 'italic' },
      { token: 'keyword', foreground: dark ? 'd6a2ff' : '8a36a0' },
      { token: 'string', foreground: dark ? '91d7b5' : '0b7250' },
      { token: 'number', foreground: dark ? 'f3b986' : '9f500e' },
    ],
    colors: {
      'editor.background': background,
      'editorGutter.background': background,
      'editor.foreground': dark ? '#dce3e6' : '#1f2930',
      'editorLineNumber.foreground': dark ? '#74818a' : '#89949c',
      'editorLineNumber.activeForeground': dark ? '#82e8c0' : '#067151',
      'editor.selectionBackground': dark ? '#28534c' : '#cceee3',
      'editor.lineHighlightBackground': dark ? '#1d2226' : '#f4f8f7',
      'diffEditor.insertedLineBackground': dark ? '#29ba7c22' : '#34c78522',
      'diffEditor.insertedTextBackground': dark ? '#24cf8654' : '#19c67e46',
      'diffEditor.removedLineBackground': dark ? '#f56d7621' : '#ea454518',
      'diffEditor.removedTextBackground': dark ? '#ff66784a' : '#ed546739',
      'diffEditorGutter.insertedLineBackground': dark ? '#15402f' : '#d4f6e4',
      'diffEditorGutter.removedLineBackground': dark ? '#4d272e' : '#ffe4e6',
      'diffEditor.diagonalFill': dark ? '#394047' : '#e4e9e9',
      'diffEditor.border': dark ? '#343b40' : '#e5eaed',
      'scrollbarSlider.background': dark ? '#999da730' : '#66778328',
    },
  })
}
