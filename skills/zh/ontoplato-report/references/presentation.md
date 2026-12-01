# 将报告转为演示文稿（PPTX）

编写幻灯片清单前先通读实际报告，严格忠实于报告中的结论与限制。将结论、图表和表格完整带入演示文稿，按需拆分多页。将 JSON 幻灯片清单写入 `work/slides.json`（它是确定性渲染脚本的编排清单，不是第二份报告或数据存储）。每页聚焦一个核心观点；文本使用纯文本，不写任意 Markdown 或 HTML。报告中嵌入的每一张图表和每一个数据集都必须出现在 PPT 中，否则渲染脚本会拒绝清单。

```json
{
  "report": "outputs/reports/sales/report.md",
  "title": "销售复盘",
  "cover": {"title":"销售复盘","subtitle":"11 月结果","style":"business"},
  "slides": [
    {"layout":"text","title":"增长集中在单一区域","bullets":["保留报告中经核实的结论。","保留口径与限制说明。"]},
    {"layout":"chart","title":"各区域销售对比","takeaway":"概括报告对应结论。","chart":"outputs/sales.chart.json"},
    {"layout":"table","title":"经核实的区域明细","dataset":"outputs/sales.dataset.json"}
  ]
}
```

按用户自定义要求调整编排，同时保留报告事实、来源与限制。若用户提供了封面配置，原样写入 `cover`：`false` 表示不要封面，否则设置 `title`（最多 120 字）、可选 `subtitle`（最多 160 字）与 `style`（`business` 或 `minimal`）；若含 `image` 路径或 `accent` 主题色也原样复制，渲染器会按比例将 PNG/JPEG 排布在封面文字旁。无对应字段时省略。

每页必填 `title` 与 `layout`，可选 `takeaway`。`text` 页使用 `bullets`；`chart` 页指定一份 `.chart.json`；`table` 页指定一份原始 `.dataset.json`。路径必须已在报告中引用，且相对于工作区根目录而非报告目录。不要把数据值手工抄进清单，也不要重查数据或抄写浏览器筛选后的表格状态。渲染器直接读取原始 ECharts 配置与数据集列行，保留列标签中的单位以及零值、布尔 false 与空值；完整表格自动分页并重复表头和来源/截断注记。若需有意识展示子集，设置 `range: [start, end]`（从 0 起始、左闭右开）与用户语言 `summary` 说明范围，渲染器会标注精确区间与总行数，严禁静默丢行或遗漏截断警告。

```sh
node <this-skill>/scripts/render.cjs work/slides.json
```

保持原报告路径（包括文件名非 `report.md` 的报告），不重命名也不建软链接。输出 `.pptx` 位于报告同目录、与报告同名。中间清单留在 `work/`，技能目录为只读。在最终回复正文中给出实际 `.pptx` 链接。渲染器使用内置 ECharts SVG SSR（关闭动画）+ resvg WASM 转 PNG 后写入 PptxGenJS，不嵌入 SVG；依赖运行镜像中的文泉驿微米黑（`WenQuanYi Micro Hei`）与 `DejaVu Sans` 字体，运行期不装包。

图表配色沿用随包发布的 `resources/chart-theme.json`（源自平台设计令牌），切勿另造配色方案。阿拉伯语标签使用 `fontFamily: "DejaVu Sans"`，中文标签使用 `WenQuanYi Micro Hei`。
