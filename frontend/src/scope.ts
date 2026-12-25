// A trailing slash is always a directory boundary, so src/ never includes src-old/.
export const isFolder = (path: string) => path.endsWith('/')
export function includesPath(selected: string[], path: string) {
  return selected.some((entry) => entry === path || (isFolder(entry) && path.startsWith(entry)))
}
export function addPath(selected: string[], path: string) {
  if (includesPath(selected, path)) return selected
  const rest = isFolder(path) ? selected.filter((item) => !item.startsWith(path)) : selected
  return [...rest, path]
}
export function folders(paths: string[]) {
  const names = new Set<string>()
  for (const path of paths) {
    let slash = path.indexOf('/')
    while (slash >= 0) {
      names.add(path.slice(0, slash + 1))
      slash = path.indexOf('/', slash + 1)
    }
  }
  return [...names]
}
export function selectedScope(paths: string[]) {
  return paths.some(isFolder) ? '所选文件和目录' : '所选 ' + paths.length + ' 个文件'
}

// Only offer a one-click recovery for an explicit, unambiguous directory at the start of a question.
export function leadingFolder(goal: string, paths: string[]) {
  const input = goal.trimStart().replace(/^@/, '').replaceAll('\\', '/').replace(/^\.\//, '')
  return paths.find(
    (path) =>
      isFolder(path) &&
      input.startsWith(path) &&
      (!input[path.length] || /[\s，,、：:]/.test(input[path.length])),
  )
}
