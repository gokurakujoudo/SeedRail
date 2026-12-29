import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { loadSection } from '../src/lazy_section'

afterEach(cleanup)

it('passes the current route to the loaded view and remembers only the module', async () => {
  const open = vi.fn(async () => ({ id }: { id: string }) => <p>{id}</p>)
  const Page = loadSection('临时任务', open)
  const view = render(<Page id="first" />)
  view.rerender(<Page id="second" />)
  await screen.findByText('second')
  expect(screen.queryByText('first')).toBeNull()
  view.unmount()
  render(<Page id="third" />)
  expect(screen.getByText('third')).toBeTruthy()
  expect(open).toHaveBeenCalledTimes(1)
})

it('loads on first use and retries a failed module without reloading the account', async () => {
  const open = vi.fn(async () => () => <p>编辑目录</p>).mockRejectedValueOnce(Error('offline'))
  const Directory = loadSection('配置', open)
  expect(open).not.toHaveBeenCalled()
  const view = render(<Directory />)
  expect(screen.getByRole('status').textContent).toContain('正在加载配置')
  expect(await screen.findByRole('button', { name: '重新加载页面' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '重试加载配置' }))
  await screen.findByText('编辑目录')
  view.unmount()
  render(<Directory />)
  expect(screen.getByText('编辑目录')).toBeTruthy()
  expect(open).toHaveBeenCalledTimes(2)
})
