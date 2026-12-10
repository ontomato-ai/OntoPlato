# 使用 Python OOXML 制作可编辑演示文稿

基于当前会话的完整报告和已有数据集制作。保留结论、统计范围、单位、分母、来源及重要限制。报告中嵌入的每张图表和每份数据集都须在 PPT 中体现，不得静默省略证据；不适合正文的明细放入附录。

## 叙事与版式

- 使用 16:9 页面（13.333 × 7.5 英寸），白底，深蓝文字 `#1F2A44`，灰色辅助文字 `#5B6478`，蓝色强调 `#3B6FE0`，浅色分隔线 `#E4E8F0`。
- 封面：左侧窄蓝条、简短主题标签、左对齐标题、说明范围的副标题，以及最多四个已核实的指标标签。保留充分留白。
- 摘要：最多四张指标卡，说明名称、单位和简短解释；需要时加入浅蓝结论条和浅橙限制框。
- 证据页：每页回答一个问题，用清晰标题和短蓝线组织页面，以可编辑图表或表格为主体，旁边写简洁解读。保留坐标、单位、刻度、图例、空值分组和截断警告，区分零值与缺失值。
- 风险：使用橙色标记（`#B45309`），需要时加浅橙底色（`#FFF7ED`），用短标题和有限定条件的说明表述。
- 建议：用蓝色编号列出报告有依据的责任方、动作和预期效果，不编造建议。
- 使用 PowerPoint 可编辑文本、原生表格、形状和线段。不把图表或整页渲染成 PNG/SVG 图片。饼图或面积图需要时直接构造 OOXML 几何，或采用同样忠实的可编辑条形图，不得改变图表含义。
- 页标题约 21–28 pt，正文约 10–16 pt，脚注约 8–9 pt。内容过多时先拆页，不要过度缩字。表格续页重复表头及来源、截断说明。
- 证据页注明来源；路径过长时在证据附录保留完整路径。不得重新查询或在脚本中手抄数据数组，必须直接读取来源 JSON。

## 使用 Python 标准库生成

在 `work/build_pptx.py` 编写本次报告的页面编排，从工作区根目录执行 `python3 work/build_pptx.py`。不调用 `render.cjs`，不安装 `pip`、`python-pptx` 或其他包。技能目录只读，中间文件保存在 `work/`。

通过 `importlib.util.spec_from_file_location` 从实际挂载路径加载随包助手（`<this-skill>` 是本 `SKILL.md` 所在目录）：

```python
import importlib.util
import json
from pathlib import Path

helper_path = Path("<this-skill>/scripts/ooxml.py")
spec = importlib.util.spec_from_file_location("report_ooxml", helper_path)
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)
deck = o.Deck()

# Replace these example labels with verified report content.
shapes = o.page_title(deck, "Verified finding", "Evidence")
shapes += o.bullet(deck, 0.72, 1.6, 11.9, 1.0,
                   "Finding", "Explain its scope and limitation.")
o.footer(deck, shapes, "outputs/reports/example/report.md")
deck.page(shapes)
output = Path("outputs/reports/example/report.pptx")
o.pack(deck, str(output), title="Example report")
assert o.validate(str(output)) == len(deck.slides)
print(output)
```

助手的几何坐标使用英寸，字号使用百分之一点。提供 `Deck.shape`、`Deck.text`、`Deck.seg`、`Deck.table`、`Deck.page`、`run`、`para`、`page_title`、`bullet`、`bars`、`footer`、`pack`、`validate`。`bars` 用形状绘制共用零基线的可编辑条形图，支持负值和零值。原生表格需按实际文字计算行高并明确拆页，基础函数不会自动分页。默认每页不超过 12 行数据，正文至少 10 pt；含长名称或多行说明时进一步减少行数。基础函数会估算换行所需行高并拒绝延伸到页脚的表格；表后说明与最后一行至少间隔 0.15 英寸。

保持原报告路径不变，在其旁边的 `outputs/` 子目录写出真实 PPTX。交付前检查 ZIP/XML 和内部引用、证据覆盖与总数；有预览工具时逐页查看，修复溢出、重叠、难读标签、缺失证据和空白页后再提供链接。无法完成的预览检查如实说明。报告修改不会自动更新已有 PPT。
