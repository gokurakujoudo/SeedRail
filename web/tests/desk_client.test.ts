import { expect, it } from 'vitest'
import { buildTask } from '../src/temporary_desk'
it('normalizes time limits, environment and a Friday holdings command', () => {
  const form = new FormData()
  Object.entries({
    as_of_date: '2026-02-06',
    tags: 'pricing, report',
    initial_state: 'Paused',
    deadline: '2026-02-06T10:00',
    timeout: '30',
    retries: '2',
    retry_delay: '60',
    env: '{"REGION":"CN"}',
    expected_exit_codes: '[0,2]',
    cwd: '',
  }).forEach(([k, v]) => form.set(k, v))
  expect(buildTask(form, ['verify.exe', 'A B'])).toEqual({
    as_of_date: '2026-02-06',
    tags: ['pricing', 'report'],
    initial_state: 'Paused',
    deadline: new Date('2026-02-06T10:00').toISOString(),
    timeout: 'PT30S',
    retries: 2,
    retry_delay: 'PT60S',
    env: { REGION: 'CN' },
    expected_exit_codes: [0, 2],
    argv: ['verify.exe', 'A B'],
  })
  form.set('env', 'invalid')
  expect(() => buildTask(form, [])).toThrow('env')
})
