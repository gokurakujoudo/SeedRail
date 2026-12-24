import React, { useMemo } from 'react'
import { diffArrays, diffWordsWithSpace } from 'diff'
import { highlightLine } from './lcl_scanner'

export type LineSide = 'before' | 'after'
type SourceCell = { number: number; text: string }
type ComparisonRow = { before?: SourceCell; after?: SourceCell; changed: boolean }

function splitLines(source: string) {
  return source ? source.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n') : []
}
export function alignLines(original: string, source: string) {
  const left = splitLines(original),
    right = splitLines(source)
  const changes = diffArrays(left, right, { maxEditLength: 2000 })
  const rows: ComparisonRow[] = []
  let a = 0,
    b = 0
  function addLines(deleted: number, added: number, changed: boolean) {
    for (let i = 0; i < Math.max(deleted, added); i++)
      rows.push({
        before: i < deleted ? { text: left[a], number: ++a } : undefined,
        after: i < added ? { text: right[b], number: ++b } : undefined,
        changed,
      })
  }
  if (!changes) addLines(left.length, right.length, true)
  else
    for (let i = 0; i < changes.length; i++) {
      const part = changes[i]
      if (part.removed) addLines(part.count, changes[i + 1]?.added ? changes[++i].count : 0, true)
      else addLines(part.added ? 0 : part.count, part.count, part.added)
    }
  return rows
}
function renderCode(text: string) {
  const tokens = highlightLine(text)
  return (
    <>
      {text.slice(0, tokens[0]?.startIndex)}
      {tokens.map((part, i) => (
        <span key={part.startIndex} data-token={part.scopes}>
          {text.slice(part.startIndex, tokens[i + 1]?.startIndex)}
        </span>
      ))}
    </>
  )
}

export function LineComparison({
  original,
  source,
  gutter,
  thread,
  selected,
  compact = false,
}: {
  original: string
  compact?: boolean
  source: string
  gutter?: (side: LineSide, line: number) => React.ReactNode
  thread?: (side: LineSide, line: number) => React.ReactNode
  selected?: (side: LineSide, line: number) => boolean
}) {
  const rows = useMemo(() => alignLines(original, source), [original, source])
  return (
    <div className="lineGrid">
      {rows.map((row, index) => {
        if (compact && !rows.slice(Math.max(0, index - 2), index + 3).some((line) => line.changed)) {
          return index === 0 || rows[index - 3]?.changed ? (
            <div className="omittedLines" key={index}>
              ···
            </div>
          ) : null
        }
        const parts =
          row.changed && row.before && row.after
            ? diffWordsWithSpace(row.before.text, row.after.text, { maxEditLength: 160 })
            : null
        return (
          <React.Fragment key={index}>
            {(['before', 'after'] as const).map((side) => {
              const cell = row[side]
              if (!cell) return <div className="missingLine" key={side} />
              const { number, text } = cell
              return (
                <div
                  key={side}
                  className="sourceLine"
                  data-side={side}
                  data-change={row.changed}
                  data-active={selected?.(side, number)}
                >
                  {gutter ? gutter(side, number) : <span className="lineIndex">{number}</span>}
                  <code>
                    <i>{row.changed ? (side === 'before' ? '−' : '+') : ' '}</i>
                    {parts
                      ? parts.map((p, i) =>
                          (side === 'before' ? p.added : p.removed) ? null : p.added || p.removed ? (
                            <mark key={i}>{p.value}</mark>
                          ) : (
                            p.value
                          ),
                        )
                      : renderCode(text)}
                  </code>
                </div>
              )
            })}
            {row.before && thread?.('before', row.before.number)}
            {row.after && thread?.('after', row.after.number)}
          </React.Fragment>
        )
      })}
    </div>
  )
}
