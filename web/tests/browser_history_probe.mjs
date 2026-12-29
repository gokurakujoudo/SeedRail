// Install before entering the group so the Grid's four-second interval is observable.
// The probe leaves the browser clock, network, responses and application state alone.
export function installHistoryProbe(target) {
  const original = { fetch, setInterval, setTimeout }
  let cause = 'direct'
  let armed = false
  let started
  let result
  let queued = false
  const clicks = []
  const requests = { total: 0, direct: 0, interval: 0, timeout: 0, endpoints: {} }

  // A timer counts only when its callback issues a request. A second GET can also
  // come from a user action, so never infer a refresh from a repeated URL.
  function observeTimer(schedule, kind) {
    return (callback, delay, ...args) => {
      if (typeof callback !== 'function') return schedule(callback, delay, ...args)
      return schedule(
        function (...values) {
          const previous = cause
          cause = kind
          try {
            return callback.apply(this, values)
          } finally {
            cause = previous
          }
        },
        delay,
        ...args,
      )
    }
  }
  window.setInterval = observeTimer(setInterval, 'interval')
  window.setTimeout = observeTimer(setTimeout, 'timeout')
  window.fetch = (input, init) => {
    if (started !== undefined && !result) {
      const url = new URL(input instanceof Request ? input.url : input, location.href)
      if (url.origin === location.origin && url.pathname.startsWith('/v1/')) {
        const path = url.pathname.slice(4).replace(/^executions\/\d+\/logs$/, 'logs')
        const allowed = ['grid', 'instances/detail', 'executions', 'logs', 'session']
        const label = allowed.includes(path) ? path : 'other'
        const counts = requests.endpoints
        counts[label] = (counts[label] ?? 0) + 1
        requests.total++
        requests[cause]++
      }
    }
    return original.fetch.call(window, input, init)
  }

  function capture(event) {
    if (!armed || !event.isTrusted || result) return
    started ??= performance.now()
    const button = event.target.closest('button')
    if (button?.matches('.matrixCell, .matrixForecast')) {
      clicks.push(button.getAttribute('aria-label') === target ? 'cell' : 'wrong-cell')
    } else if (button?.matches('.instanceName')) {
      clicks.push(button.textContent.trim() === target.split(' ')[0] ? 'details' : 'wrong-details')
    } else if (button?.matches('.runs button')) {
      clicks.push(/#1 · v0\s+Failure/.test(button.textContent) ? 'failure' : 'wrong-run')
    } else clicks.push('other')
  }
  function outcomeVisible() {
    const selected = document.querySelector('.detail .runs [aria-pressed=true]')
    if (!selected || !/#1 · v0\s+Failure/.test(selected.textContent)) return false
    return [...document.querySelectorAll('.detail p')].some(
      (line) => line.getClientRects().length && /退出码 2\b/.test(line.textContent),
    )
  }
  const observer = new MutationObserver(() => {
    if (started === undefined || queued || !outcomeVisible()) return
    queued = true
    requestAnimationFrame(() => {
      queued = false
      if (!outcomeVisible()) return
      result = {
        elapsedMs: Math.round((performance.now() - started) * 10) / 10,
        clicks: clicks.length,
        actions: clicks,
        wrongSelections: clicks.filter((step) => step.startsWith('wrong-')).length,
        requests,
      }
      observer.disconnect()
      document.removeEventListener('click', capture, true)
      Object.assign(window, original)
    })
  })
  document.addEventListener('click', capture, true)
  window.historyProbe = {
    arm() {
      armed = true
      observer.observe(document.body, { subtree: true, attributes: true, childList: true, characterData: true })
    },
    read: () => result,
  }
}
