import { useState } from 'react'
import { ArrowRight, ChevronRight, Zap } from 'lucide-react'
import { format, clock } from '../api'
import { Dialog, IconButton, SearchBox, Select, Status, Table, Tenant } from '../ui'

const pageSize = 20
const types = [['','All requests'], ['hits','Cache hits'], ['errors','Errors']]
const tenant = row => <Tenant id={row.tenant_id} name={row.tenant_name}/>
const timestamp = row => new Date(row.created_at * 1000).toLocaleString()
function elapsed(seconds) {
  if (seconds < 60) return Math.max(0, Math.floor(seconds)) + 's ago'
  return seconds < 3600 ? Math.floor(seconds / 60) + 'm ago' : Math.floor(seconds / 3600) + 'h ago'
}

export function Recent({ logs, time, full }) {
  const [log, inspect] = useState(null)
  const empty = full ? 'No matching requests.' : <>No requests yet. <a href="#playground">Send a prompt</a></>
  return <section className={full ? 'records' : 'records recent'}>
    {!full && <div className="between"><h2>Recent requests</h2><a className="more" href="#logs">View all <ArrowRight/></a></div>}
    <Table rows={logs} empty={empty} onSelect={inspect} columns={{
      Tenant: tenant,
      Upstream: r => r.upstream_mode === 'live_gemini' ? 'Gemini' : r.upstream_mode.replace('mock_', 'Mock ').replace('proxy', 'HTTP proxy'),
      Status: r => <Status code={r.status_code}/>,
      Cache: r => r.cache_hit ? <span className="good row"><Zap size={14}/>Hit</span> : r.upstream_mode === 'proxy' ? 'No hit' : r.status_code === 200 ? 'Miss' : '—',
      Latency: r => format(r.latency_ms) + ' ms',
      Tokens: r => format(r.est_tokens),
      Time: r => <span title={timestamp(r)}>{full ? clock(r.created_at) : elapsed(time - r.created_at)}</span>,
      '': r => <IconButton label={'Inspect request ' + r.id} icon={ChevronRight}/>,
    }}/>
    {log && <Dialog title={'Request #' + log.id} close={() => inspect(null)}>
      <div className="between">{tenant(log)}<Status code={log.status_code}/></div>
      {log.error_message && <p className="bad">{log.error_message}</p>}
      <p>{timestamp(log)} · {log.upstream_mode}</p>
      <p>{log.latency_ms.toFixed(2)} ms · {log.est_tokens} estimated tokens · {log.cache_hit ? 'Cache hit' : 'No cache hit'}</p>
      {log.prompt_hash && <div><small>Cache hash</small><code>{log.prompt_hash}</code></div>}
    </Dialog>}
  </section>
}

export function Logs({ logs, time, metrics }) {
  const [query, search] = useState('')
  const [status, select] = useState('')
  const [page, move] = useState(0)
  const matches = logs.filter(row => {
    if (status === 'hits' && !row.cache_hit) return false
    if (status === 'errors' && row.status_code < 400) return false
    return [row.tenant_name, row.prompt_hash, row.status_code, row.upstream_mode].join(' ').toLowerCase().includes(query)
  })
  const count = Math.max(1, Math.ceil(matches.length / pageSize))
  const current = Math.min(page, count - 1)
  return <>
    <div className="row summary"><strong>All time</strong>{format(metrics.total_requests)} requests
      <span>{format(metrics.est_api_calls_saved)} API calls saved</span><span>{format(metrics.error_count)} errors</span></div>
    <div className="between wrap">
      <SearchBox label="Search tenant, status or hash" change={q => { search(q.toLowerCase()); move(0) }}/>
      <Select label="Request type" options={types} value={status} change={value => { select(value); move(0) }}/>
    </div>
    <Recent full time={time} logs={matches.slice(current * pageSize, (current + 1) * pageSize)}/>
    <div className="between wrap"><small>{format(matches.length)} matches in the latest {format(logs.length)} requests</small>
      <div className="row"><button disabled={!current} onClick={() => move(current-1)}>Previous</button>
        {current+1} / {count}<button disabled={current+1 >= count} onClick={() => move(current+1)}>Next</button></div>
    </div>
  </>
}
