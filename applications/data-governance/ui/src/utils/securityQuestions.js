/**
 * 密保问题共享定义（2026-10-19）
 *
 * 背景：当前部署没有邮件 / 短信发送能力，「忘记密码」改为密保问题自助找回。
 * 后端只存题目 code 与答案哈希；题目文案按 code 走多语言，前后端用同一份 code 清单。
 * 后端事实源：`backend/services/security_question_service.py::SECURITY_QUESTION_CATALOG`。
 */
export const SECURITY_QUESTION_KEYS = {
  birth_city: '你出生的城市是？',
  primary_school: '你的第一所小学名称是？',
  mother_name: '你母亲的姓名是？',
  first_employer: '你的第一份工作单位名称是？',
  favorite_book: '你最喜欢的一本书是？',
  first_car: '你的第一辆车是什么品牌？',
}

export const SECURITY_QUESTION_CODES = Object.keys(SECURITY_QUESTION_KEYS)

export const MIN_SECURITY_QUESTIONS = 2
export const MAX_SECURITY_QUESTIONS = 3

/**
 * 按 code 取密保问题文案；未知 code 回退为 code 本身（避免空白）。
 * @param {string} code
 * @param {(key: string) => string} t i18n 翻译函数
 */
export function securityQuestionLabel(code, t) {
  const key = SECURITY_QUESTION_KEYS[code]
  return key ? t(key) : String(code || '')
}
