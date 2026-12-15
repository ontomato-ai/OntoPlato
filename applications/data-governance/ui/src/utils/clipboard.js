import { message } from 'ant-design-vue'
import { t } from '@/i18n'


/**
 * 复制文本到剪贴板（带降级方案）。
 * 成功后提示「XX已复制」，失败提示手动复制；返回是否成功。
 */
export async function copyText(text, label = t('内容')) {
  const value = String(text ?? '').trim()
  if (!value) return false
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value)
    } else {
      const textarea = document.createElement('textarea')
      textarea.value = value
      textarea.setAttribute('readonly', '')
      textarea.style.position = 'fixed'
      textarea.style.opacity = '0'
      document.body.appendChild(textarea)
      textarea.select()
      const succeeded = document.execCommand('copy')
      document.body.removeChild(textarea)
      if (!succeeded) throw new Error('execCommand copy failed')
    }
    message.success(t('{0}已复制', [label]))
    return true
  } catch (error) {
    console.error('Copy to clipboard failed:', error)
    message.error(t('复制失败，请手动复制'))
    return false
  }
}
