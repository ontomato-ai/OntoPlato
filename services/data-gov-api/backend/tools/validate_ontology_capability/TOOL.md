# 校验本体能力候选

对一个 Action/Function 候选执行确定性校验，不调用大模型、不写入能力事实。校验对象属性、输入输出契约、Action 效果、Function 执行方式、能力锚点和发布前置条件。

`valid` 表示候选结构可保存；`publishable` 表示当前候选已经满足发布依据、实现引用和验证状态等全部门禁。草稿候选通常可以 `valid=true` 但 `publishable=false`。
