import { message, notification } from 'ant-design-vue'
import { createFeedbackDeduplicator, readableFeedbackText } from './feedbackText.js'

// 数据同步独立构建，同步维护其 src/utils/globalFeedback.js。
const isDuplicateFeedback = createFeedbackDeduplicator()

const feedbackTypes = ['info', 'success', 'error', 'warning']
let configured = false
let nextFeedbackKey = 0

function isMessageArgs(content) {
  return content !== null
    && typeof content === 'object'
    && Object.prototype.hasOwnProperty.call(content, 'content')
}

function openFeedbackNotification(type, content, duration, onClose) {
  const args = isMessageArgs(content) ? content : { content }
  let resolvedDuration = duration
  let resolvedOnClose = onClose
  if (typeof duration === 'function') {
    resolvedOnClose = duration
    resolvedDuration = undefined
  }

  const text = type === 'error' ? readableFeedbackText(args.content) : args.content
  if (typeof content === 'string' && duration === undefined && !resolvedOnClose && isDuplicateFeedback(type, text)) {
    return Object.assign(() => {}, { then: (resolve, reject) => Promise.resolve(true).then(resolve, reject) })
  }

  const key = String(args.key ?? `global-feedback-${++nextFeedbackKey}`)
  let resolveClosed
  const closed = new Promise((resolve) => {
    resolveClosed = resolve
  })
  const handleClose = () => {
    args.onClose?.()
    resolvedOnClose?.()
    resolveClosed(true)
  }

  notification[type]({
    key,
    message: text,
    duration: args.duration ?? resolvedDuration,
    icon: args.icon,
    onClick: args.onClick,
    onClose: handleClose,
    class: ['global-feedback-notification', args.class].filter(Boolean).join(' '),
  })

  const close = () => notification.close(key)
  close.then = (fulfilled, rejected) => closed.then(fulfilled, rejected)
  return close
}

export function configureGlobalFeedback() {
  if (configured) return
  configured = true

  message.config({
    top: '76px',
    duration: 4.5,
    maxCount: 4,
  })
  notification.config({
    placement: 'topRight',
    top: '76px',
    duration: 4.5,
    maxCount: 4,
  })

  const originalOpen = message.open.bind(message)
  message.open = (args) => {
    const type = args?.type || 'info'
    return feedbackTypes.includes(type)
      ? openFeedbackNotification(type, args)
      : originalOpen(args)
  }
  feedbackTypes.forEach((type) => {
    message[type] = (content, duration, onClose) => (
      openFeedbackNotification(type, content, duration, onClose)
    )
  })
  message.warn = message.warning
}
