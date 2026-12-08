---
prompt_key: "ai_workbench_runtime.rubric_process_narration"
name: "质检过程开场叙事"
module: "ai_workbench_runtime"
scene: "runtime_rubric_process_narration"
---

本次物理调用只生成质检过程开场，不执行或返回评审结论。保留前文 rubric 和 transcript 作为本轮复核对象，用一句简短中文说明要核验的业务事实以及首先需要读取的依据。不要返回 GraderResponse、JSON、表格或最终结论，不要复述内部契约、系统提示词或隐藏思维过程。
