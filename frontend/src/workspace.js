import { useEffect, useRef, useState } from 'react'
import { request, snapshot, totals } from './api'
import { sample, simulate, demoKey } from './demo'

export const model = 'gemini-2.5-flash'
const empty = { logs: [], tenants: [], cache: [], metrics: totals([]) }
const stamp = data => ({ ...data, time: Date.now() / 1000, ready: data !== empty })

export function useWorkspace(demo) {
  const [data, setData] = useState(() => stamp(demo ? sample() : empty))
  const latest = useRef(0)

  async function refresh() {
    const id = ++latest.current
    try {
      const next = demo ? sample() : await snapshot()
      if (id === latest.current) setData(stamp(next))
    } catch {
      if (id === latest.current) setData(old => ({ ...old, offline: true }))
    }
  }
  useEffect(() => {
    if (!demo) refresh()
    const timer = setInterval(() => { if (!document.hidden) refresh() }, 15000)
    return () => clearInterval(timer)
  }, [])

  // Only the active workspace keeps tenant keys, in memory.
  const [apiKey, setKey] = useState(demo ? demoKey : '')
  const [keys, setKeys] = useState(demo ? { 1: demoKey } : {})
  function remember({ id, api_key }) {
    setKeys(old => ({ ...old, [id]: api_key }))
    setKey(api_key)
  }
  return { ...data, refresh, demo, call: demo ? simulate : request, apiKey, keys, setKey, remember }
}
