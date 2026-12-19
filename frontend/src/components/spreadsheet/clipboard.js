/**
 * 解析电子表格剪贴板文本为二维矩阵。
 *
 * Excel / WPS 使用 TSV（Tab 分列、换行分行）；含 Tab、换行或双引号的
 * 单元格会被双引号包围，内部双引号写成两个双引号。这里只做文本解析，
 * 结果必须经过列 autocomplete / validator / 后端校验后才能保存。
 *
 * @param {string} text
 * @returns {string[][]}
 */
export function parseClipboardText(text) {
  const source = String(text ?? '').replace(/^\uFEFF/, '')
  if (!source) return []

  const rows = [[]]
  let value = ''
  let quoted = false
  let cellStarted = false

  const pushCell = () => {
    rows[rows.length - 1].push(value)
    value = ''
    cellStarted = false
  }

  for (let i = 0; i < source.length; i += 1) {
    const ch = source[i]
    if (quoted) {
      if (ch === '"') {
        if (source[i + 1] === '"') {
          value += '"'
          i += 1
        } else {
          quoted = false
        }
      } else {
        value += ch
      }
      continue
    }

    if (ch === '"' && value === '' && !cellStarted) {
      quoted = true
      cellStarted = true
    } else if (ch === '\t') {
      pushCell()
    } else if (ch === '\r') {
      if (source[i + 1] === '\n') i += 1
      pushCell()
      rows.push([])
    } else if (ch === '\n') {
      pushCell()
      rows.push([])
    } else {
      value += ch
      cellStarted = true
    }
  }

  // 终止符（复制自 Excel 时通常没有）或行尾换行不产生额外的空行。
  if (quoted) {
    // 不完整引号按原文保留，交给字段校验而不是静默丢掉用户数据。
    value = `"${value}`
  }
  pushCell()
  while (rows.length > 1 && rows[rows.length - 1].length === 1 && rows[rows.length - 1][0] === '') {
    rows.pop()
  }
  return rows
}

/**
 * 将二维矩阵序列化为可粘贴到 Excel / WPS 的 TSV 文本。
 *
 * @param {unknown[][]} matrix
 * @returns {string}
 */
export function serializeClipboardMatrix(matrix) {
  return (matrix || [])
    .map((row) =>
      (row || [])
        .map((raw) => {
          const text = raw === null || raw === undefined ? '' : String(raw)
          return /[\t\r\n"]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
        })
        .join('\t'),
    )
    .join('\n')
}

export default { parseClipboardText, serializeClipboardMatrix }
