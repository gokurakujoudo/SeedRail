import { expect, it } from 'vitest'
import { checkPreview, directChanges, folderPaths, sourceLabel } from '../src/accounts/access_model'
import { listing, review, root } from './account_fixture'

it('will not treat orphaned, duplicated or cyclic paths as a complete account tree', () => {
  const directory = { folder_id: 'uk', parent_id: 'fund', name: 'UK' }
  for (const rows of [
    [directory],
    [directory, { folder_id: 'fund', name: '基金', parent_id: 'uk' }],
    [directory, directory],
    [{ ...directory, folder_id: '', parent_id: '' }],
  ]) {
    expect(folderPaths(rows).complete).toBe(false)
  }
})

it('considers the complete root and retired grants when counting explicit edits', () => {
  const record = listing().accounts[0]
  const next = { principal: 'Lin', rights: ['task_view'], folders: { lon: ['task_group_config_approval'] } }
  const edits = directChanges(record, next)
  expect(edits).toEqual(
    expect.arrayContaining([
      { id: 'retired', right: 'one_off_task_execute', add: false },
      { id: '', right: 'task_view', add: true },
      { id: 'lon', right: 'task_view', add: false },
      { id: 'funds', right: 'task_execute', add: false },
    ]),
  )
  expect(directChanges(next, next)).toEqual([])
})

it('rejects inconsistent snapshots and grants for unlisted operations or paths', () => {
  const list = listing()
  const tree = folderPaths(list.folders)
  const source = { right: 'task_execute', folder_id: 'funds' }
  const change = { folder_id: 'funds', gained: [], lost: ['task_view'] }
  const sample = review()
  const valid = (override: object) => checkPreview({ ...sample, ...override }, list.accounts[0], 'lon', tree)
  expect(valid({})).toBe(true)
  for (const override of [
    { enabled: false },
    { revision: 'wrong' },
    { folder_id: 'us' },
    { confirmation: '' },
    { changes: [change, change] },
    { changes: [{ ...change, lost: ['unknown'] }] },
    { changes: [{ ...change, folder_id: 'retired' }] },
    { after: { ...sample.after, task_view: [{ ...source, right: 'unknown' }] } },
    { before: { ...sample.before, task_view: [{ ...source, folder_id: 'retired' }] } },
  ])
    expect(valid(override)).toBe(false)
  expect(sourceLabel({ folder_id: '', right: 'audit' }, 'lon', 'read_formal', tree)).toContain('全局审计')
  expect(sourceLabel({ folder_id: '', right: 'task_execute' }, 'lon', 'task_view', tree)).toContain('根目录 · ' + root)
})
