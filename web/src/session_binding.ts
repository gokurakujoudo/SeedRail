import { useCallback, useEffect, useRef, useState } from 'react'
import { DeskAccess, isTransient } from './desk_access'
import { type DeskSession, sendRequest, notifyTabs } from './desk_client'

type ProfileList = { accounts: string[] }
const key = 'seedrail.document'
const locked = 'locked'

function resetRoute(scope?: string) {
  history.replaceState({ scope }, '', location.pathname)
}
function coverDesk(hidden: boolean) {
  document.documentElement.toggleAttribute('data-checking-session', hidden)
}
function matchesBinding(fresh: DeskSession, owner: DeskSession) {
  return (
    fresh.tab === owner.tab &&
    fresh.csrf === owner.csrf &&
    fresh.channel === owner.channel &&
    fresh.principal === owner.principal &&
    fresh.expires_at * 1000 > Date.now()
  )
}

export function useSessionBinding() {
  const [session, setSession] = useState<DeskSession | null>()
  const [accounts, setAccounts] = useState<string[]>([])
  const [logoutWarning, setLogoutWarning] = useState(false)
  const lifetime = useRef(new AbortController())
  const serial = useRef(0)
  const notifications = useRef(0)
  const switching = useRef(false)
  const last = useRef(0)

  const installBinding = useCallback((next: DeskSession | null, restore = false, recheck = false) => {
    serial.current++
    switching.current = false
    last.current = 0
    lifetime.current.abort()
    lifetime.current = new AbortController()
    sessionStorage.setItem(key, next?.tab ?? locked)
    if (!restore || (history.state?.scope && history.state.scope !== next?.channel)) resetRoute(next?.channel)
    else history.replaceState({ scope: next?.channel }, '')
    setAccounts([])
    setLogoutWarning(false)
    setSession(next && { ...next, lifetime: lifetime.current.signal, access: new DeskAccess(serial.current, recheck) })
    coverDesk(false)
  }, [])

  const acceptBinding = useCallback(
    async (next: DeskSession, generation: number, seen: number, restore = false) => {
      // Other tabs can revoke access or extend the idle deadline while a response is in flight.
      while (
        generation === serial.current &&
        (seen !== notifications.current || next.expires_at * 1000 <= Date.now())
      ) {
        seen = notifications.current
        const fresh = await sendRequest<DeskSession>('session', next).catch(() => null)
        if (!fresh || !matchesBinding(fresh, next)) {
          if (generation === serial.current) installBinding(null)
          return
        }
        next = fresh
      }
      if (generation === serial.current) installBinding(next, restore)
    },
    [installBinding],
  )

  useEffect(() => {
    const channel = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('seedrail') : null
    if (channel)
      channel.onmessage = (e) => {
        if (e.data === 'session' || e.data === 'accounts') {
          notifications.current++
          window.dispatchEvent(new Event('verify-session'))
        }
      }
    const stored = sessionStorage.getItem(key)
    const generation = ++serial.current
    const seen = notifications.current
    async function recoverDocument() {
      try {
        // Duplicates inherit a reference. Each document gets its own binding and write guard.
        const result =
          stored === locked
            ? await sendRequest<ProfileList>('session/accounts')
            : await sendRequest<DeskSession | ProfileList>(
                'session/bind',
                undefined,
                {},
                undefined,
                stored || undefined,
              )
        if (generation !== serial.current) return
        if ('accounts' in result) {
          installBinding(null, !stored)
          setAccounts(result.accounts)
        } else await acceptBinding(result, generation, seen, true)
      } catch {
        if (generation === serial.current) installBinding(null)
      }
    }
    void recoverDocument()
    return () => {
      channel?.close()
      serial.current++
      lifetime.current.abort()
      coverDesk(false)
    }
  }, [installBinding, acceptBinding])

  useEffect(() => {
    if (!session) return
    const owner = session
    async function verifySession(activity = false, retry = false) {
      if (switching.current || owner.lifetime?.aborted) return
      const number = ++serial.current
      try {
        const fresh = await sendRequest<DeskSession>(
          activity ? 'session/activity' : 'session',
          owner,
          activity ? {} : undefined,
        )
        if (number !== serial.current) return
        if (!matchesBinding(fresh, owner) || sessionStorage.getItem(key) !== owner.tab) {
          installBinding(null)
          return
        }
        if (
          JSON.stringify([fresh.rights, fresh.folders, fresh.must_change]) !==
          JSON.stringify([owner.rights, owner.folders, owner.must_change])
        )
          installBinding(fresh, false, owner.access?.needsRecheck())
        else {
          owner.access?.verified(retry)
          setSession({ ...fresh, lifetime: owner.lifetime, access: owner.access })
        }
        coverDesk(false)
      } catch (error) {
        if (number !== serial.current) return
        const covered = document.documentElement.hasAttribute('data-checking-session')
        if (isTransient(error) && !covered && owner.expires_at * 1000 > Date.now()) owner.access?.suspend()
        else installBinding(null)
      }
    }
    function retryAccess() {
      if (!document.hidden) void verifySession(false, true)
    }
    function rejectSession(event: Event) {
      if ((event as CustomEvent).detail === owner.access && !owner.lifetime?.aborted) installBinding(null)
    }
    function verifyVisibleSession() {
      if (!document.hidden) void verifySession()
    }
    function coverPage() {
      coverDesk(true)
    }
    function resumePage() {
      if (document.hidden) return
      if (sessionStorage.getItem(key) !== owner.tab) {
        installBinding(null)
        return
      }
      coverPage()
      void verifySession()
    }
    function restorePage(event: PageTransitionEvent) {
      if (event.persisted) resumePage()
    }
    function resumeHistory(event: PopStateEvent) {
      // New fragment navigation has no scope until protectHistory stamps the entry.
      if (event.state?.scope) resumePage()
    }
    function protectHistory() {
      if (history.state?.scope && history.state.scope !== owner.channel) resetRoute(owner.channel)
      else history.replaceState({ scope: owner.channel }, '')
    }
    function refreshActivity() {
      if (!document.hidden && !owner.access?.snapshot().offline && Date.now() - last.current > 10000) {
        last.current = Date.now()
        void verifySession(true)
      }
    }
    window.addEventListener('session-rejected', rejectSession)
    window.addEventListener('retry-access', retryAccess)
    window.addEventListener('online', verifyVisibleSession)
    window.addEventListener('verify-session', verifyVisibleSession)
    window.addEventListener('pagehide', coverPage)
    window.addEventListener('pageshow', restorePage)
    window.addEventListener('popstate', resumeHistory)
    window.addEventListener('hashchange', protectHistory, true)
    document.addEventListener('visibilitychange', resumePage)
    window.addEventListener('pointerdown', refreshActivity)
    window.addEventListener('keydown', refreshActivity)
    const timer = setInterval(verifyVisibleSession, 10000)
    // Another document may have extended this account's idle deadline.
    const lock = setTimeout(
      () => {
        coverPage()
        void verifySession()
      },
      Math.max(0, owner.expires_at * 1000 - Date.now()),
    )
    return () => {
      clearTimeout(lock)
      clearInterval(timer)
      window.removeEventListener('session-rejected', rejectSession)
      window.removeEventListener('retry-access', retryAccess)
      window.removeEventListener('online', verifyVisibleSession)
      window.removeEventListener('verify-session', verifyVisibleSession)
      window.removeEventListener('pagehide', coverPage)
      window.removeEventListener('pageshow', restorePage)
      window.removeEventListener('popstate', resumeHistory)
      window.removeEventListener('hashchange', protectHistory, true)
      document.removeEventListener('visibilitychange', resumePage)
      window.removeEventListener('pointerdown', refreshActivity)
      window.removeEventListener('keydown', refreshActivity)
    }
  }, [session, installBinding])

  function leaveDesk(reset = false) {
    const previous = { ...session!, lifetime: undefined }
    installBinding(null)
    const generation = serial.current
    if (!reset)
      void sendRequest('session/logout', previous, {})
        .catch(() => {
          if (generation === serial.current) setLogoutWarning(true)
        })
        .finally(() => notifyTabs('session'))
  }
  async function authenticateAccount(values: object) {
    const generation = ++serial.current
    const seen = notifications.current
    switching.current = true
    try {
      const next = await sendRequest<DeskSession>('session/login', session ?? undefined, values)
      await acceptBinding(next, generation, seen)
    } catch (error) {
      if (generation === serial.current) {
        switching.current = false
        window.dispatchEvent(new Event('verify-session'))
      }
      throw error
    }
  }
  return { session, accounts, logoutWarning, authenticateAccount, leaveDesk }
}
