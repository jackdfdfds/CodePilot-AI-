import MarkdownIt from 'markdown-it'
import { highlight } from './markdown'
import hljs from 'highlight.js/lib/core'
import go from 'highlight.js/lib/languages/go'
import rust from 'highlight.js/lib/languages/rust'
import c from 'highlight.js/lib/languages/c'
import cpp from 'highlight.js/lib/languages/cpp'
import csharp from 'highlight.js/lib/languages/csharp'
import ini from 'highlight.js/lib/languages/ini'
import markdown from 'highlight.js/lib/languages/markdown'
import dockerfile from 'highlight.js/lib/languages/dockerfile'
import powershell from 'highlight.js/lib/languages/powershell'
import kotlin from 'highlight.js/lib/languages/kotlin'
import ruby from 'highlight.js/lib/languages/ruby'
import php from 'highlight.js/lib/languages/php'
import makefile from 'highlight.js/lib/languages/makefile'

for (const [id, grammar] of Object.entries({
  go,
  rust,
  c,
  cpp,
  csharp,
  ini,
  markdown,
  dockerfile,
  powershell,
  kotlin,
  ruby,
  php,
  makefile,
})) {
  hljs.registerLanguage(id, grammar)
}

export const languageName = (path: string) => {
  const ext = path.split('/').at(-1)?.split('.').at(-1)?.toLowerCase() || ''
  const names: Record<string, string> = {
    md: 'Markdown',
    markdown: 'Markdown',
    py: 'Python',
    pyi: 'Python',
    js: 'JavaScript',
    mjs: 'JavaScript',
    cjs: 'JavaScript',
    jsx: 'JSX',
    ts: 'TypeScript',
    tsx: 'TSX',
    vue: 'Vue',
    rs: 'Rust',
    java: 'Java',
    kt: 'Kotlin',
    txt: '纯文本',
    go: 'Go',
    yml: 'YAML',
    sh: 'Shell',
    ps1: 'PowerShell',
    toml: 'TOML',
    cs: 'C#',
    cpp: 'C++',
    hpp: 'C++',
    cc: 'C++',
    h: 'C',
    rb: 'Ruby',
    makefile: 'Makefile',
    dockerfile: 'Dockerfile',
    rst: 'reStructuredText',
  }
  return names[ext] || ext.toUpperCase()
}

export interface Heading {
  level: number
  text: string
  line: number
  anchor: string
}
const reader = new MarkdownIt({ html: false, linkify: false, breaks: false, typographer: false })
const escape = reader.utils.escapeHtml
// Local Markdown has its own renderer. Model replies still have only verified code citations.
interface DocumentEnv {
  filename: string
  workspace?: string
  images: number
}
reader.renderer.rules.image = (tokens, i, _options, env: DocumentEnv) => {
  const alt = escape(tokens[i].content || '图片')
  const target = resolveReference(env.filename, tokens[i].attrGet('src') || '')
  if (env.workspace && target && /\.(png|webp|jpe?g|gif)$/i.test(target.path) && env.images++ < 64) {
    const src =
      '/api/workspaces/' +
      encodeURIComponent(env.workspace) +
      '/image?file=' +
      encodeURIComponent(target.path)
    return '<img loading="lazy" decoding="async" src="' + escape(src) + '" alt="' + alt + '">'
  }
  return '<span class="image-alt">' + alt + '</span>'
}
reader.renderer.rules.link_open = (tokens, i) => {
  const target = tokens[i].attrGet('href') || ''
  if (/^https?:\/\//i.test(target))
    return '<a rel="noopener noreferrer" target="_blank" href="' + escape(target) + '">'
  if (!target || /^([a-z][\w+.-]*:|[\\/])/i.test(target)) return '<a>'
  return '<a href="#" data-link="' + escape(target) + '">'
}
// Keep overflow local to wide tables. Ordinary description columns can wrap like prose.
reader.renderer.rules.table_open = (tokens, i) =>
  '<div class="doc-table" data-line="' + ((tokens[i].map?.[0] ?? 0) + 1) + '"><table>'
reader.renderer.rules.table_close = () => '</table></div>\n'
reader.renderer.rules.fence = (tokens, i) => {
  const token = tokens[i]
  const name = token.info.trim().split(/\s/)[0].slice(0, 24)
  return (
    '<section class="doc-snippet" data-line="' +
    ((token.map?.[0] ?? 0) + 1) +
    '"><header><span>' +
    escape(name || '代码') +
    '</span><button type="button" data-copy>复制代码</button></header><pre><code>' +
    highlight(token.content, name.toLowerCase()) +
    '</code></pre></section>'
  )
}
const slug = (value: string) =>
  value
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{N}_\-\s]/gu, '')
    .replace(/\s+/g, '-') || 'section'
export function renderDocument(text: string, filename: string, workspace?: string) {
  const headings: Heading[] = []
  const anchors = new Map<string, number>()
  const tokens = reader.parse(text, {})
  for (const [i, token] of tokens.entries()) {
    if (token.nesting < 0 || !token.map) continue
    const line = token.map[0] + 1
    if (token.level === 0 || token.type === 'heading_open') token.attrSet('data-line', String(line))
    if (token.type === 'heading_open') {
      const next = tokens[i + 1]
      const label =
        next.children
          ?.filter((c) => c.type === 'text' || c.type === 'code_inline' || c.type === 'image')
          .map((c) => c.content)
          .join('') || next.content
      const stem = slug(label)
      let anchor = stem,
        count = anchors.get(stem) || 1
      while (anchors.has(anchor)) anchor = stem + '-' + count++
      anchors.set(stem, count)
      if (anchor !== stem) anchors.set(anchor, 1)
      token.attrSet('data-anchor', anchor)
      headings.push({ text: label, level: Number(token.tag.slice(1)), line, anchor })
    }
    if (
      token.type === 'inline' &&
      tokens[i - 2]?.type === 'list_item_open' &&
      token.children?.[0]?.type === 'text'
    ) {
      const first = token.children[0]
      const match = /^\[([xX ])\]\s+/.exec(first.content)
      if (match) {
        first.content = first.content.slice(match[0].length)
        tokens[i - 2].attrSet('class', match[1] === ' ' ? 'task-item' : 'task-item checked')
      }
    }
  }
  return {
    html: reader.renderer.render(tokens, reader.options, { filename, workspace, images: 0 }),
    headings,
  }
}

function resolveReference(file: string, href: string) {
  try {
    const [raw, fragment = ''] = href.split('#', 2)
    const anchor = decodeURIComponent(fragment)
    if (!raw) return { path: file, anchor }
    const value = decodeURIComponent(raw.split('?')[0])
    if (/^\/|[\\:\u0000-\u001f]/.test(value)) return
    const pieces = file.split('/').slice(0, -1)
    for (const part of value.split('/')) {
      if (!part || part === '.') continue
      if (part === '..') {
        if (!pieces.length) return
        pieces.pop()
      } else pieces.push(part)
    }
    return { path: pieces.join('/'), anchor }
  } catch {
    // Malformed percent escapes in a local link must not interrupt reading.
  }
}

export function localTarget(file: string, href: string, paths: string[]) {
  const target = resolveReference(file, href)
  if (!target) return
  const path = paths.includes(target.path)
    ? target.path
    : (target.path ? target.path + '/' : '') + 'README.md'
  if (paths.includes(path)) return { path, anchor: target.anchor }
}

// Reflow the original lexemes. Parsing and serializing again would round large integer IDs.
export function prettyJson(source: string) {
  if (!source.trim() || source.length > 250000) return
  try {
    JSON.parse(source)
  } catch {
    return
  }
  let depth = 0
  let previous = ''
  let output = ''
  const newline = () => '\n' + '  '.repeat(depth)
  for (const [token] of source.matchAll(/"(?:[^"\\]|\\.)*"|[^\s"\[\]{},:]+|[\[\]{},:]/g)) {
    const closing = token === ']' || token === '}'
    const empty = closing && (previous === '[' || previous === '{')
    if (closing) depth--
    if (!empty && (closing || previous === ',' || previous === '[' || previous === '{')) output += newline()
    output += token === ':' ? ': ' : token
    if (token === '[' || token === '{') depth++
    if (depth > 48 || output.length > 550000) return
    previous = token
  }
  return output
}

// Highlight blocks instead of individual lines so multiline strings and comments retain their color.
// Only highlight.js markup participates here. User text has already been escaped.
export function highlightedLines(lines: string[], language: string) {
  const rows: string[] = []
  let start = 0
  while (start < lines.length) {
    let end = start + 1,
      size = lines[start].length
    while (end < lines.length && size + lines[end].length + 1 <= 24000) size += lines[end++].length + 1
    const block = highlight(lines.slice(start, end).join('\n'), language)
    const stack: string[] = []
    for (const part of block.split('\n')) {
      const open = stack.join('')
      for (const [tag] of part.matchAll(/<span class="[^"]+">|<\/span>/g)) {
        if (tag === '</span>') stack.pop()
        else stack.push(tag)
      }
      rows.push(open + part + '</span>'.repeat(stack.length))
    }
    start = end
  }
  return rows
}
