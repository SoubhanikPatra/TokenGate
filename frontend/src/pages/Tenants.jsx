import { useState } from 'react'
import { ArrowRight, Plus, Trash2 } from 'lucide-react'
import { format } from '../api'
import { ActionForm, CopyButton, Dialog, Table, Tenant } from '../ui'

export function Tenants({ tenants, call, refresh, remember, keys, apiKey, setKey }) {
  const [tenant, edit] = useState(null)
  const [removing, confirm] = useState(false)
  const close = () => { edit(null); confirm(false) }

  async function save({ name, limit, active }) {
    const body = { daily_limit: Number(limit), is_active: !!active }
    if (tenant.id) {
      const path = '/api/tenants/' + tenant.id
      if (removing) await call(path, 'DELETE')
      else await call(path, 'PATCH', body)
      if (removing && keys[tenant.id] === apiKey) setKey('')
      close()
    } else {
      if (!name.trim()) throw Error('Enter a tenant name.')
      const created = await call('/api/tenants', 'POST', { ...body, name: name.trim() })
      remember(created)
      edit(created)
    }
    refresh()
  }

  return <>
    <Table rows={tenants} empty="No tenants found." onSelect={edit}
      search={{ label: 'Search tenants', match: (t, q) => t.name.toLowerCase().includes(q.toLowerCase()) }}
      action={<button className="primary" onClick={() => edit({})}><Plus/>New tenant</button>}
      columns={{
        Tenant: t => <Tenant id={t.id} name={t.name}/>,
        'API key': t => t.masked_api_key,
        Status: t => t.is_active ? <span className="good">Active</span> : 'Disabled',
        'Used / limit · 24h': t => t.daily_used_86400s + ' / ' + t.daily_limit,
        Requests: t => format(t.total_requests),
        'Cache hits': t => format(t.cache_hits),
        Errors: t => t.error_count,
        '': () => <button>Manage</button>,
      }}/>
    {tenant && <Dialog title={removing ? 'Delete tenant?' : tenant.name || 'New tenant'} close={close}>
      {tenant.api_key && <>
        <p>Copy this key now. You can use it in the playground until you reload or switch workspaces.</p>
        <div className="row"><code>{tenant.api_key}</code><CopyButton text={tenant.api_key}/></div>
        <a className="primary" href="#playground">Open playground <ArrowRight/></a>
      </>}
      {removing && <ActionForm label="Delete tenant" danger submit={save}>
        <p>Revoke {tenant.name}’s key and permanently delete its request logs and cached responses.</p>
      </ActionForm>}
      {!tenant.api_key && !removing && <ActionForm label={tenant.id ? 'Save changes' : 'Create tenant'} submit={save}>
        {!tenant.id && <label>Tenant name<input name="name" maxLength="100" required placeholder="e.g. Atlas AI"/></label>}
        <label>Requests per rolling 24 hours<input type="number" min="1" max="10000" name="limit" defaultValue={tenant.daily_limit || 5} required/></label>
        <label className="row"><input type="checkbox" name="active" defaultChecked={tenant.is_active ?? true}/>Active</label>
        {tenant.id && <button type="button" onClick={() => confirm(true)} className="bad"><Trash2/>Delete tenant</button>}
      </ActionForm>}
    </Dialog>}
  </>
}
