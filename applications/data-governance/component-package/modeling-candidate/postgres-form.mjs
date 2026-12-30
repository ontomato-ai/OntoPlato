// Translate the original Workbench relational form to the platform's connection fields.
// Never split a multi-host URL, a credential-bearing URL, or an unfamiliar format.
export function parsePg(fields, type, connection) {
  if (type !== 'postgresql' || !['url','user','password'].every(name=>fields.some(f=>f.name===name))) return null
  const url = String(connection.url || '')
  const m = url.match(/^jdbc:postgresql:\/\/(\[[0-9a-fA-F:]+\]|[\w.-]+)(?::(\d+))?\/([^/?#]+)(?:\?([^#]*))?$/)
  if (url && !m) return null
  try {
    const query = new URLSearchParams(m?.[4] || '')
    if ([...query.keys()].some(k=>/^(user|password|sslpassword)$/i.test(k))) return null
    const timeout = query.get('connectTimeout')
    if (timeout !== null && (!/^\d+$/.test(timeout) || +timeout<1 || +timeout>300)) return null
    if (query.getAll('currentSchema').length>1 || query.getAll('connectTimeout').length>1) return null
    return {host:m?.[1] || '',port:m?.[2] || '5432',database:decodeURIComponent(m?.[3] || ''),
      schema:query.get('currentSchema') || '',timeout:timeout===null ? null : Number(timeout),
      username:connection.user || '', password:'', pg:true}
  } catch {return null}
}
export function pgConnection(f) {
  const port=String(f.port??'')
  if (!/^(?:\[[0-9a-fA-F:]+\]|[\w.-]+)$/.test(f.host)||!/^\d{1,5}$/.test(port)||+port<1||+port>65535||!f.database.trim()||!f.username.trim()||/[\x00-\x1f]/.test(f.database+f.schema)) throw Error('pg')
  if(f.timeout!=null && (!Number.isInteger(f.timeout)||f.timeout<1||f.timeout>300)) throw Error('pg')
  const query=new URLSearchParams(String(f.connection.url||'').split('?').slice(1).join('?'))
  if(f.schema.trim()) query.set('currentSchema',f.schema.trim());else query.delete('currentSchema')
  if(f.timeout!=null) query.set('connectTimeout',String(f.timeout));else query.delete('connectTimeout')
  const suffix=query.toString()
  const url=`jdbc:postgresql://${f.host}:${port}/${encodeURIComponent(f.database)}${suffix?'?'+suffix:''}`
  return {...f.connection,url,user:f.username,password:f.password}
}
