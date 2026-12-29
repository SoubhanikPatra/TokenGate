import { useState } from 'react'
import { Check, ChevronDown, Copy, Hexagon, Layers, Orbit, Triangle, X, Zap, Box, Search } from 'lucide-react'

export function IconButton({ label, icon: Icon, className = 'plain', onClick }) {
  return <button type="button" title={label} aria-label={label} className={className} onClick={onClick}><Icon/></button>
}

export function Select({ icon: Icon, label, value, change, options, field, disabled, name }) {
  const select = <select name={name} aria-label={label} disabled={disabled} value={value} onChange={e => change(e.target.value)}>
    {options.map(([id, text]) => <option key={id} value={id}>{text}</option>)}
  </select>
  if (field) return <label>{label}{select}</label>
  return <span className="select">{Icon && <Icon size={16}/>}{select}<ChevronDown size={15}/></span>
}

export function SearchBox({ label, change }) {
  return <label className="search"><Search/><input type="search" placeholder={label} aria-label={label}
    onChange={e => change(e.target.value)}/></label>
}

export function Table({ columns, rows, empty, onSelect, search, action }) {
  const [query, setQuery] = useState('')
  const visible = search ? rows.filter(row => search.match(row, query)) : rows
  const headers = Object.keys(columns)
  const table = <div className="scroll"><table>
    <thead><tr>{headers.map(name => <th key={name}>{name}</th>)}</tr></thead>
    <tbody>{visible.map(row => <tr key={row.id ?? row.prompt_hash} onClick={() => onSelect?.(row)}>
      {headers.map(name => <td key={name}>{columns[name](row)}</td>)}
    </tr>)}
    {!visible.length && <tr><td className="empty" colSpan={headers.length}>{empty}</td></tr>}</tbody>
  </table></div>
  if (!search) return table
  return <>
    <div className="between wrap"><SearchBox label={search.label} change={setQuery}/>{action}</div>
    <section className="records">{table}</section>
  </>
}

const showDialog = el => el?.showModal()
export function Dialog({ title, close, children }) {
  return <dialog ref={showDialog} aria-label={title} onCancel={close}
    onClick={e => e.target === e.currentTarget && close()}>
    <div className="stack">
      <div className="between"><h2>{title}</h2><IconButton label="Close" icon={X} onClick={close}/></div>
      {children}
    </div>
  </dialog>
}

export function CopyButton({ text }) {
  const [copied, setCopied] = useState(false)
  return <IconButton label="Copy" icon={copied ? Check : Copy} onClick={async () => {
    await navigator.clipboard.writeText(text)
    setCopied(true)
    setTimeout(() => setCopied(false), 1700)
  }}/>
}

const marks = [[Triangle,'#c2a4ff'], [Layers,'#6bbcff'], [Orbit,'#ffaa68'],
  [Box,'#5ce1be'], [Zap,'#f487af'], [Hexagon,'#ffd560']]

export function Tenant({ id, name }) {
  const [Icon, color] = marks[(id - 1) % marks.length]
  return <span className="tenant"><i style={{color}}><Icon size={15} strokeWidth={2.3}/></i><span>{name}</span></span>
}

export function Status({ code }) {
  const [tone, label] = code >= 200 && code < 300 ? ['good','OK']
    : code >= 300 && code < 400 ? ['warn','Redirect'] : code === 429 ? ['warn','Limited'] : ['bad','Error']
  return <span className={'badge ' + tone}><b/>{code} {label}</span>
}

export function ActionForm({ submit, children, label, danger }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  return <form className="stack" onSubmit={async e => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try { await submit(Object.fromEntries(new FormData(e.currentTarget))) }
    catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }}>
    {children}
    {error && <p className="bad" role="alert">{error}</p>}
    <button disabled={busy} className={danger ? 'danger' : 'primary'}>{busy ? 'Working…' : label}</button>
  </form>
}
