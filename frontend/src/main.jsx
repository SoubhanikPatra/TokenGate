import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowUpRight, BookOpen, Boxes, CalendarDays, ChevronsUpDown, Database, Gauge,
  LayoutDashboard, ListTree, Menu, Play, RefreshCw, Settings2, SquareTerminal, Users, X } from 'lucide-react'
import '@fontsource-variable/geist'
import './style.css'
import { useWorkspace } from './workspace'
import { Settings } from './Settings'
import { Select, IconButton } from './ui'
import { Wave } from './Wave'
import { Dashboard } from './pages/Dashboard'
import { Logs } from './pages/Logs'
import { Tenants } from './pages/Tenants'
import { Cache } from './pages/Cache'
import { Playground } from './pages/Playground'
import { LoadTest } from './pages/LoadTest'

const pages = {
  dashboard: ['Dashboard', LayoutDashboard, Dashboard],
  logs: ['Request logs', ListTree, Logs],
  tenants: ['Tenants', Users, Tenants],
  cache: ['Prompt cache', Database, Cache],
  playground: ['Playground', SquareTerminal, Playground],
  test: ['Load test', Gauge, LoadTest],
}
const route = () => Object.keys(pages).find(key => location.hash === '#' + key) || 'dashboard'

function Workspace({ demo, switchMode }) {
  const [page, navigate] = useState(route)
  const [modal, open] = useState('')
  const [hours, setHours] = useState(24)
  const budgetKey = demo ? 'demoBudget' : 'apiBudget'
  const [budget, setBudget] = useState(() => Number(localStorage[budgetKey]) || (demo ? 750000 : 10000))
  const menu = modal === 'menu'
  const workspace = useWorkspace(demo)
  const { tenants, offline, ready, refresh } = workspace
  const [title, , Page] = pages[page]
  const active = tenants.filter(t => t.is_active).length
  const status = offline ? 'Gateway offline' : demo ? 'Demo gateway' : ready ? 'Gateway online' : 'Connecting'

  useEffect(() => {
    const change = () => { navigate(route()); open(''); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  useEffect(() => { document.title = title + ' · TokenGate' }, [title])

  function link(key) {
    const [name, Icon] = pages[key]
    return <a key={key} href={'#' + key} aria-current={page === key ? 'page' : undefined}
      onClick={() => open('')}><Icon/>{name}</a>
  }

  return <>
    {menu && <div className="overlay" onClick={() => open('')}/>}
    <aside className={menu ? 'open' : ''}>
      <a className="logo" href="#dashboard"><img src="/gate.svg" width="34" alt=""/>TokenGate</a>
      <IconButton icon={X} label="Close navigation" className="mobile plain" onClick={() => open('')}/>
      <nav><h3>Workspace</h3>{['dashboard','logs','tenants','cache'].map(link)}
        <h3>Developer</h3>{link('playground')}{link('test')}</nav>
      <nav className="bottom">
        <button onClick={() => open('docs')}><BookOpen/>API reference<ArrowUpRight className="end"/></button>
        <button onClick={() => open('settings')}><Settings2/>Settings</button>
      </nav>
      <button className="workspace" onClick={() => open('mode')}><i><Boxes/></i>
        <span>{demo ? 'Demo workspace' : 'API workspace'}<small>{demo ? 'Sample data' : 'FastAPI gateway'}</small></span>
        <ChevronsUpDown className="end"/></button>
    </aside>
    <main><Wave/>
      <div className="content stack">
        <header className="between">
          <div>
            <div className="row"><IconButton icon={Menu} label="Open navigation"
              className="mobile plain" onClick={() => open('menu')}/><h1>{title}</h1></div>
            <button className="subtitle row" onClick={() => open('mode')} title="Switch workspace">
              <span className={offline ? 'dot offline' : 'dot'}/>{status}
              <span className="divider"/>{active} active tenant{active === 1 ? '' : 's'}
            </button>
          </div>
          <div className="actions row">
            <IconButton label="Refresh data" icon={RefreshCw} className="refresh" onClick={refresh}/>
            {page === 'dashboard' && <Select icon={CalendarDays} label="Dashboard time range" value={hours}
              change={value => setHours(Number(value))} options={[[1,'Last 1 hour'],[6,'Last 6 hours'],[24,'Last 24 hours']]}/>}
            {page !== 'playground' && <a href="#playground" className="primary"><Play/>Playground</a>}
          </div>
        </header>
        {offline && <div role="alert" className="notice bad between">Gateway unavailable. {ready && 'Showing the last snapshot.'}
          <button onClick={() => open('mode')}>Connection</button></div>}
        <Page {...workspace} hours={hours} budget={budget} open={open}/>
      </div>
    </main>
    {modal && !menu && <Settings modal={modal} close={() => open('')} demo={demo} switchMode={switchMode}
      budget={budget} save={value => { localStorage[budgetKey] = value; setBudget(value) }}/>}
  </>
}

function App() {
  const [demo, setDemo] = useState(localStorage.workspace !== 'api')
  return <Workspace key={String(demo)} demo={demo} switchMode={next => {
    localStorage.workspace = next ? 'demo' : 'api'
    setDemo(next)
  }}/>
}
createRoot(document.getElementById('root')).render(<App/>)
