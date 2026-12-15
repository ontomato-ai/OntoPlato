# AI 消息反馈功能

## 功能说明
在 AI 对话框（GlobalAIWorkbench.vue）的每条 AI 回复消息下方添加了反馈按钮（👍 有用 / 👎 无用）。

## 实现细节

### 1. 新增组件
- **文件**: `frontend/src/components/ai/MessageFeedback.vue`
- **功能**: 独立的反馈按钮组件，负责显示反馈按钮和处理反馈提交

### 2. 修改文件
- **文件**: `frontend/src/components/ai/GlobalAIWorkbench.vue`
- **修改内容**:
  - 导入 `MessageFeedback` 组件
  - 在每条 assistant 类型消息的 `message-content` 之后添加 `<MessageFeedback>` 组件

### 3. 反馈按钮特性
- **显示条件**: 仅在 `role === 'assistant'` 且消息 ID 存在且不是欢迎消息时显示
- **按钮样式**: 
  - 小巧简洁，使用 emoji 图标 + 文字
  - 边框按钮，hover 时高亮
  - 不影响消息阅读体验
- **交互状态**:
  - `idle`: 显示两个按钮（👍 有用 / 👎 无用）
  - `submitting`: 显示"提交中..."
  - `submitted_positive` / `submitted_negative`: 显示"👍 已反馈" / "👎 已反馈"（不可重复点击）

### 4. API 调用
- **接口**: `POST /api/v1/evolution/feedback`
- **请求体**:
  ```json
  {
    "object_type": "conversation_message",
    "object_id": "消息ID",
    "content": "消息内容摘要（前100字符）",
    "approved": true/false,
    "comment": ""
  }
  ```
- **API 方法**: 使用 `frontend/src/api/index.js` 中的 `evolution.submitFeedback()`

### 5. 样式设计
- 使用 scoped 样式，不影响父组件
- 按钮尺寸: `font-size: 12px`, `padding: 2px 8px`
- 颜色: 默认灰色 `#8c8c8c`，hover 时蓝色 `#1890ff`
- 间距: `margin-top: 6px`, `gap: 8px`

## 使用场景
用户在与 AI 对话时，可以对每条 AI 回复进行反馈，帮助系统收集用户对 AI 回复质量的评价，用于后续的模型优化和演化学习。

## 注意事项
1. 欢迎消息（`id === 'workbench-welcome'`）不显示反馈按钮
2. 用户消息不显示反馈按钮
3. 反馈提交后状态持久化在组件内存中（刷新页面后重置）
4. 反馈失败时会显示错误提示，状态回退到 `idle`
5. 内容摘要自动截取前 100 字符，去除 HTML 标签
