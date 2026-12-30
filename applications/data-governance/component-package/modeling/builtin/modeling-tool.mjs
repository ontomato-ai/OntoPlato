// The runtime supplies a session callback, never a platform token or an arbitrary URL.
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

export async function invokeModeling(input, env = process.env, exchange = fetch) {
  const url = new URL(env.ONTOMATO_WORKBENCH_URL)
  if (!env.ONTOMATO_EXECUTION_CALLBACK || !['http:', 'https:'].includes(url.protocol)
      || url.search || url.hash || url.username || url.password
      || !/\/business\/workbench\/?$/.test(url.pathname))
    throw Error('缺少当前会话的运行授权')
  url.pathname = url.pathname.replace(/\/$/, '') + '/api/gewu/modeling'
  const response = await exchange(url, {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(35000),
    headers: { 'Content-Type': 'application/json',
      'X-Ontomato-Callback-Credential': env.ONTOMATO_EXECUTION_CALLBACK },
    body: JSON.stringify(input),
  })
  if (!response.ok) throw Error(response.status === 409 ? '建模范围或草稿已改变，重新读取后再继续'
    : '建模工具未完成，状态 ' + response.status)
  const result = await response.json()
  if (result.operation !== input.operation || !result.data) throw Error('无法核实工具回执')
  return result.data
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const input = JSON.parse(readFileSync(0, 'utf8'))
    console.log(JSON.stringify(await invokeModeling(input)))
  } catch (error) {
    console.error(/^(建模|缺少当前|无法核实)/.test(error.message) ? error.message : '无法执行建模工具，请检查输入与运行环境')
    process.exitCode = 1
  }
}
