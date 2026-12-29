import { expect, it, vi } from 'vitest'
import { readDocument } from '../../src/config/reference_routes'
import type { ConfigCatalog, VersionRecord } from '../../src/config/config_client'

const file = { template: 'nav', head: 'main', published: 'active', folder_id: 'rates' }
const source = '# first\ntask_group_template_id: "nav"\ntasks.fix.argv: ["fix"]'
const active = { ...file, version: 'active', official: 1, stamp: 'fixed', source } as unknown as VersionRecord
const head = { ...active, version: 'main', official: 2 }
const draft = { ...active, version: 'branch', official: null, branch: 'test', stamp: 'x' }
const catalog = { files: [file], versions: [active, head, draft] } as unknown as ConfigCatalog
const read = vi.fn(async (version) => version)
const route = { template: 'nav' }

it('opens the exact available publication and points at the group ID or task definition', async () => {
  expect(await readDocument({ ...route, definition: 'fix' }, catalog, read)).toEqual({ row: active, line: 3 })
  expect(await readDocument({ ...route, definition: '' }, catalog, read)).toEqual({ row: active, line: 2 })
  await expect(readDocument({ ...route, definition: 'deleted' }, catalog, read)).rejects.toThrow(/仍引用原 ID/)
  const disabled = { ...catalog, files: [{ ...file, disabled: true }] } as ConfigCatalog
  await expect(readDocument({ ...route, definition: 'fix' }, disabled, read)).rejects.toThrow(/激活/)
  const inactive = { ...catalog, files: [{ ...file, published: null }] } as ConfigCatalog
  await expect(readDocument({ ...route, definition: '' }, inactive, read)).rejects.toThrow(/激活/)
  expect((await readDocument(route, inactive, read)).row).toBe(head)
  await expect(readDocument({ template: 'private' }, catalog, read)).rejects.toThrow(/可访问/)
})

it('pins downstream source positions to their visible version and stamp', async () => {
  const ref = { ...route, version: 'branch', stamp: 'x', line: '2' }
  expect(await readDocument(ref, catalog, read)).toEqual({ row: draft, line: 2 })
  expect((await readDocument({ ...ref, line: '0' }, catalog, read)).line).toBeUndefined()
  await expect(readDocument({ ...ref, line: '99' }, catalog, read)).rejects.toThrow(/行号/)
  await expect(readDocument({ ...ref, stamp: 'old' }, catalog, read)).rejects.toThrow(/已变化/)
  await expect(readDocument({ ...ref, version: 'gone' }, catalog, read)).rejects.toThrow(/已变化/)
})
