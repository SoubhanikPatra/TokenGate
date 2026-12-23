import { useState } from 'react'
import { Eraser, Trash2 } from 'lucide-react'
import { ActionForm, CopyButton, Dialog, IconButton, Table } from '../ui'

const short = hash => hash.slice(0, 12) + '…' + hash.slice(-6)

export function Cache({ cache, call, refresh }) {
  const [target, choose] = useState(null)
  const all = target === 'all'
  async function remove() {
    await call(all ? '/api/cache' : '/api/cache/' + target, 'DELETE')
    choose(null)
    refresh()
  }
  return <>
    <Table rows={cache} empty="No cached prompts found."
      search={{ label: 'Search hash or model', match: (c, q) => (c.prompt_hash + c.model).includes(q.trim()) }}
      action={<button disabled={!cache.length} onClick={() => choose('all')}><Eraser/>Flush cache</button>}
      columns={{
        'Prompt hash': ({ prompt_hash: hash }) =>
          <div className="row"><span title={hash}>{short(hash)}</span><CopyButton text={hash}/></div>,
        Model: row => row.model,
        Hits: row => row.hit_count,
        Created: row => new Date(row.created_at).toLocaleString(),
        '': row => <IconButton label="Delete cache entry" icon={Trash2} onClick={() => choose(row.prompt_hash)}/>,
      }}/>
    {target && <Dialog title={all ? 'Flush the cache?' : 'Delete cached prompt?'} close={() => choose(null)}>
      <ActionForm danger label={all ? 'Flush cache' : 'Delete entry'} submit={remove}>
        <p>Remove {all ? 'all ' + cache.length + ' cached prompts across all tenants' : 'the response for ' + short(target)}.
          This cannot be undone.</p>
      </ActionForm>
    </Dialog>}
  </>
}
