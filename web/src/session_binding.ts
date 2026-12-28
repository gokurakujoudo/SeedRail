import { useCallback, useEffect, useRef, useState } from 'react'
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

export function useSessionBinding() {
  const [session, setSession] = useState<DeskSession | null>()
  const [accounts, setAccounts] = useState<string[]>([])
  const [logoutWarning, setLogoutWarning] = useState(false)
  const lifetime = useRef(new AbortController())
  const serial = useRef(0)
  const switching = useRef(false)
  const last = useRef(0)

  const installBinding = useCallback((next: DeskSession | null, restore = false) => {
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
    setSession(next && { ...next, lifetime: lifetime.current.signal })
    coverDesk(false)
  }, [])

  useEffect(() => {
    const stored = sessionStorage.getItem(key)
    const generation = ++serial.current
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
        } else installBinding(result, true)
      } catch {
        if (generation === serial.current) installBinding(null)
      }
    }
    void recoverDocument()
    return () => {
      serial.current++
      lifetime.current.abort()
      coverDesk(false)
    }
  }, [installBinding])

  useEffect(() => {
    if (!session) return
    const owner = session
    async function verifySession(activity = false) {
      if (switching.current || owner.lifetime?.aborted) return
      const number = ++serial.current
      try {
        const fresh = await sendRequest<DeskSession>(
          activity ? 'session/activity' : 'session',
          owner,
          activity ? {} : undefined,
        )
        if (number !== serial.current) return
        if (
          fresh.tab !== owner.tab ||
          fresh.csrf !== owner.csrf ||
          fresh.principal !== owner.principal ||
          fresh.expires_at * 1000 <= Date.now()
        ) {
          installBinding(null)
          return
        }
        if (
          JSON.stringify([fresh.rights, fresh.folders, fresh.must_change]) !==
          JSON.stringify([owner.rights, owner.folders, owner.must_change])
        )
          installBinding(fresh)
        else setSession({ ...fresh, lifetime: owner.lifetime })
        coverDesk(false)
      } catch {
        if (number === serial.current) installBinding(null)
      }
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
    function protectHistory() {
      if (history.state?.scope && history.state.scope !== owner.channel) resetRoute(owner.channel)
      else history.replaceState({ scope: owner.channel }, '')
    }
    function refreshActivity() {
      if (!document.hidden && Date.now() - last.current > 10000) {
        last.current = Date.now()
        void verifySession(true)
      }
    }
    const channel = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('seedrail') : null
    if (channel)
      channel.onmessage = (e) => {
        if (e.data === 'session' || e.data === 'accounts') verifyVisibleSession()
      }
    window.addEventListener('verify-session', verifyVisibleSession)
    window.addEventListener('pagehide', coverPage)
    window.addEventListener('pageshow', restorePage)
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
      channel?.close()
      window.removeEventListener('verify-session', verifyVisibleSession)
      window.removeEventListener('pagehide', coverPage)
      window.removeEventListener('pageshow', restorePage)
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
    switching.current = true
    try {
      const next = await sendRequest<DeskSession>('session/login', session ?? undefined, values)
      if (generation === serial.current) installBinding(next)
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
