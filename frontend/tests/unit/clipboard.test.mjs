import assert from 'node:assert/strict'
import test from 'node:test'

import { parseClipboardText, serializeClipboardMatrix } from '../../src/components/spreadsheet/clipboard.js'

test('parses multi-row multi-column TSV from spreadsheets', () => {
  assert.deepEqual(parseClipboardText('SKU-1001\tA-01\t2\tA-02\nSKU-1002\tB-01\t3\tB-02\r\n'), [
    ['SKU-1001', 'A-01', '2', 'A-02'],
    ['SKU-1002', 'B-01', '3', 'B-02'],
  ])
})

test('keeps quoted tabs, newlines, quotes and empty cells', () => {
  const matrix = [['A', 'line one\nline two', 'he said "ok"'], ['', 'last', '']]
  const text = serializeClipboardMatrix(matrix)
  assert.deepEqual(parseClipboardText(text), matrix)
})

test('does not add an empty row for a trailing newline but keeps internal blank rows', () => {
  assert.deepEqual(parseClipboardText('a\tb\n\nc\td'), [
    ['a', 'b'],
    [''],
    ['c', 'd'],
  ])
})

test('does not trust a malformed quote boundary', () => {
  const rows = parseClipboardText('"unterminated\tvalue')
  assert.equal(rows.length, 1)
  assert.match(rows[0][0], /unterminated/)
})
