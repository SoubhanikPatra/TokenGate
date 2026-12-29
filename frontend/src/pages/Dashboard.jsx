import { useState } from 'react'
import { curveMonotoneX, line } from 'd3-shape'
import { Activity, ArrowDownRight, ArrowUpRight, Coins, DatabaseZap, Pencil, Timer } from 'lucide-react'
import { format, clock, sum, totals } from '../api'
import { IconButton, Select } from '../ui'
import { Recent } from './Logs'

function buckets(logs, since, duration, count) {
  const bins = Array.from({length: count}, () => [])
  for (const log of logs) {
    const index = Math.floor((log.created_at - since) * count / duration)
    bins[Math.min(index, count - 1)]?.push(log)
  }
  return bins.map(totals)
}

function Curve({ values, id, color = 'var(--green)', max = Math.max(...values), spark }) {
  const min = spark ? Math.min(...values) : 0
  const path = line().curve(curveMonotoneX)
    .x((_, i) => 600 * i / (values.length - 1))
    .y(value => 200 - (value - min) * 200 / (max - min || 1))(values)
  return <svg viewBox="0 0 600 200" preserveAspectRatio="none" aria-hidden="true" className={spark ? 'spark' : 'line'}>
    <defs><linearGradient id={id} x2="0" y2="1">
      <stop stopColor={color} stopOpacity={spark ? '.32' : '.23'}/><stop offset="1" stopColor={color} stopOpacity="0"/>
    </linearGradient></defs>
    <path d={path + ' L600 200 H0Z'} fill={'url(#' + id + ')'}/>
    <path d={path} fill="none" stroke={color} strokeWidth={spark ? 1.7 : 2.4} strokeLinecap="round" vectorEffect="non-scaling-stroke"/>
  </svg>
}

const cards = [
  ['Total requests', Activity, 'total_requests', ''],
  ['Cache hit rate', DatabaseZap, 'cache_hit_ratio_pct', '%'],
  ['Avg. latency', Timer, 'avg_latency_ms', 'ms'],
  ['Tokens saved', Coins, 'est_tokens_saved', ''],
]

function Stats({ current, previous, series, hours }) {
  return <div className="stats">{cards.map(([name, Icon, field, unit]) => {
    const delta = previous?.[field] ? (current[field] / previous[field] - 1) * 100 : null
    const Arrow = delta < 0 ? ArrowDownRight : ArrowUpRight
    const good = field === 'avg_latency_ms' ? delta <= 0 : delta >= 0
    const value = unit === '%' ? current[field].toFixed(1) : format(current[field])
    return <section key={name} className="stat">
      <div className="row"><Icon/>{name}</div>
      <strong className={value.length > 7 ? 'long' : ''}>{value}<span>{unit}</span></strong>
      {delta != null ? <div className="trend" title={'Compared with the previous ' + hours + 'h'}>
        <span className={good ? 'good' : 'bad'}><Arrow/>{Math.abs(delta).toFixed(1)}%</span>
        <span>vs prev. {hours}h</span>
      </div> : <small>Last {hours}h</small>}
      <Curve values={series.map(row => row[field])} id={field} spark/>
    </section>
  })}</div>
}

function Traffic({ logs, tenants, since, duration }) {
  const [tenant, filter] = useState('')
  const [index, hover] = useState(null)
  const options = [['', 'All tenants'], ...tenants.map(t => [t.id, t.name])]
  const data = buckets(tenant ? logs.filter(l => l.tenant_id === +tenant) : logs, since, duration, 48)
  const peak = Math.max(...data.map(d => d.total_requests))
  const step = [1, 2, 5, 10, 20, 25, 50, 100, 125, 150, 200, 250, 500, 1000].find(n => n * 4 >= peak) || Math.ceil(peak / 4)
  const last = data.length - 1
  const series = [['Requests','total_requests','var(--green)'],['Cache hits','est_api_calls_saved','var(--violet)']]
  const label = i => clock(since + i * duration / data.length).slice(0,5)
  return <section className="traffic">
    <div className="between"><h2>Request traffic</h2>
      <Select label="Filter request traffic by tenant" value={tenant} change={filter} options={options}/>
    </div>
    <div className="legend row">{series.map(([name,, color]) =>
      <span className="row" key={name}><b style={{ background: color }}/>{name}</span>)}</div>
    <div className="plot" role="img" aria-label={`Request traffic in ${duration/data.length/60}-minute intervals. Peak ${peak} requests.`}
      onPointerLeave={() => hover(null)} onPointerMove={e => {
        const rect = e.currentTarget.getBoundingClientRect()
        hover(Math.max(0, Math.min(last, Math.round(last * (e.clientX - rect.left) / rect.width))))
      }}>
      {[0,1,2,3,4].map(i => <div key={i} className="gridline" style={{bottom: i * 25 + '%'}}><span>{step * i}</span></div>)}
      {[0,8,16,24,32,40,48].map(i => <span className="tick" style={{left: i / 48 * 100 + '%'}} key={i}>{i === 48 ? 'Now' : label(i)}</span>)}
      {series.map(([,field,color]) => <Curve key={field} id={field + '-line'} values={data.map(d => d[field])} max={4 * step} color={color}/>)}
      {index !== null && <div className="cursor" style={{ left: index / last * 100 + '%' }}>
        {series.map(([,field,color]) => <b key={field} style={{background:color,bottom: data[index][field] / (4 * step) * 100 + '%'}}/>)}
        <div className={'tip ' + (index > last / 2 ? 'left' : '')}>
          {label(index)} – {label(index + 1)}
          {series.map(([name,field,color]) => <div key={field} className="between">{name}<strong style={{color}}>{data[index][field]}</strong></div>)}
        </div>
      </div>}
    </div>
  </section>
}

function Budget({ used, budget, open, partial }) {
  const percent = used / budget * 100
  return <section className="budget">
    <div className="between"><h2>Daily token budget</h2>
      <IconButton label="Edit daily budget" icon={Pencil} onClick={() => open('budget')}/>
    </div>
    <div className="meter">
      <svg viewBox="0 0 240 184" aria-hidden="true">
        {Array.from({length: 72}, (_, i) => <rect key={i} x="118" y="10" width="4" height="21" rx="1.4"
          transform={`rotate(${-124 + 248 * i / 71} 120 119)`}
          fill={i + .5 > percent * .72 ? '#303337' : percent > 100 ? '#ffae67' : `hsl(${114 - i * .72} 95% 65%)`}/>)}
      </svg>
      <div><strong>{percent > 999 ? '999+' : percent.toFixed(1)}<span>%</span></strong>
        <small>{partial ? 'Tracked today' : 'Used today'}</small></div>
    </div>
    <div className="budget-foot">
      <div><small>Tokens used</small>{format(used)}</div>
      <div><small>Daily limit</small>{format(budget)}</div>
    </div>
  </section>
}

export function Dashboard({ logs, tenants, time, hours, metrics, ready, offline, budget, open }) {
  const duration = hours * 3600
  const since = time - duration
  const current = logs.filter(l => l.created_at >= since)
  const prior = logs.filter(l => l.created_at < since && l.created_at >= since - duration)
  const midnight = new Date(time * 1000).setHours(0,0,0,0) / 1000
  const used = sum(logs.filter(l => l.created_at >= midnight && !l.cache_hit && l.status_code === 200), 'est_tokens')
  const partial = start => metrics.total_requests > logs.length && start < logs.at(-1)?.created_at
  return <>
    {ready && !offline && !tenants.length && <p className="notice">
      <a href="#tenants">Create your first tenant</a> to get an API key, then send a prompt in the playground.</p>}
    {partial(Math.min(since,midnight)) && <p className="notice">
      Charts and budget use the latest 500 requests. All-time totals are in <a href="#logs">Request logs</a>.</p>}
    <Stats current={totals(current)} previous={!partial(since-duration) && totals(prior)}
      series={buckets(current, since, duration, 19)} hours={hours}/>
    <div className="charts">
      <Traffic logs={current} tenants={tenants} since={since} duration={duration}/>
      <Budget budget={budget} open={open} used={used} partial={partial(midnight)}/>
    </div>
    <Recent logs={current.slice(0,5)} time={time}/>
  </>
}
