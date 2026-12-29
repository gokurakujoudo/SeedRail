import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SessionContext } from '../../src/desk_client'
import { TemporaryDesk } from '../../src/temporary_desk'
import { makeNetwork, profile } from '../monitor_fixture'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it.each(['edit', 'leave'])('ignores an obsolete temporary command preview on %s', async (action) => {
  history.replaceState({}, '', '/#page=new')
  const { handle } = makeNetwork()
  const root = render(
    <QueryClientProvider client={new QueryClient()}>
      <SessionContext.Provider value={profile}>
        <TemporaryDesk route={{ page: 'new' }} />
      </SessionContext.Provider>
    </QueryClientProvider>,
  )
  const submit = screen.getByRole<HTMLButtonElement>('button', { name: '预览命令' })
  await waitFor(() => expect(submit.disabled).toBe(false))
  const program = screen.getByLabelText<HTMLInputElement>('可执行文件')
  fireEvent.change(screen.getByLabelText('业务日期'), { target: { value: '2026-12-18' } })
  fireEvent.change(program, { target: { value: 'first.exe' } })
  let respond!: (result: Response) => void
  handle.mockImplementationOnce(
    () =>
      new Promise<Response>((resolve) => {
        respond = resolve
      }),
  )
  fireEvent.click(submit)
  if (action === 'edit') fireEvent.change(program, { target: { value: 'revised.exe' } })
  else {
    history.replaceState({}, '', '/#page=tasks')
    root.unmount()
  }
  await act(async () => {
    respond(Response.json({ preview_id: 'old' }))
  })
  expect(location.hash).toBe(action === 'edit' ? '#page=new' : '#page=tasks')
  if (action === 'edit') {
    expect(program.value).toBe('revised.exe')
    expect(submit.disabled).toBe(false)
    fireEvent.click(submit)
    await waitFor(() => expect(location.hash).toContain('preview=tmp77'))
  }
})
