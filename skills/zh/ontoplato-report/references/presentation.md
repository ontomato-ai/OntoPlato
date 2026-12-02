# 将报告转为演示文稿（PPTX）

编写幻灯片清单前先通读实际报告正文，严格忠实于报告中的结论与限制。将结论、图表和表格完整带入演示文稿，按需拆分多页。将 JSON 幻灯片清单写入 `work/slides.json`（它是确定性渲染脚本的编排清单，不是第二份报告或数据存储）。每页聚焦一个核心观点；所有文本字段必须为纯文本，不写任意 Markdown 或 HTML。**报告中嵌入的每一张 `.chart.json` 和每一个 `.dataset.json` 都必须出现在幻灯片清单中**，否则渲染脚本会直接报错拒绝。

先安排决策摘要，再按证据组织正文，最后交代限制与下一步。标题直接写判断。仅在报告有明确、已核实的核心指标时使用 `summary` 版式。趋势用折线，类别或排名比较用条形，需查阅精确值时用表格。避免重复绘制同一结论。

## 清单示例

```json
{
  "report": "outputs/reports/sales/report.md",
  "title": "销售复盘",
  "cover": {"title":"销售复盘","subtitle":"11 月结果","style":"business"},
  "slides": [
    {"layout":"summary","title":"增长集中在单一区域","metric":{"value":"72%","label":"该区域贡献的新增销售额占比"},"bullets":["与报告一致地保留比较期和分母。"]},
    {"layout":"chart","title":"各区域销售对比","takeaway":"概括报告对应结论。","chart":"outputs/sales.chart.json"},
    {"layout":"table","title":"经核实的区域明细","dataset":"outputs/sales.dataset.json"}
  ]
}
```

## 字段规范

- **顶层字段**：`report`（以 `outputs/` 开头且不含 `..` 的 `.md` 路径）、`title`（非空标题）、可选 `cover` 与非空 `slides` 数组；不接受未声明字段。
- **封面配置 `cover`**：按用户自定义要求调整编排并保留报告事实与限制。若用户提供了封面配置，原样写入 `cover`：`false` 表示不生成封面；否则填写 `title`（最多 120 字）、可选 `subtitle`（最多 160 字）与 `style`（`business` 或 `minimal`，默认 `business`）；若提供 `accent`（`#rrggbb` 十六进制主题色）或已上传的 `image`（PNG/JPEG 路径），同样原样复制，渲染器会保持纵横比将封面图排布在文字旁。未提供对应字段时省略。 省略 `cover` 时，渲染器使用文稿标题和内置插画生成商务封面。可提供短副标题说明范围或时间。`business` 在没有上传图片时也会使用内置插画，无需额外素材。
- **单页配置 `slides[]`**：每页必填 `title` 与 `layout`，可选 `takeaway`：
  - `layout: "text"`：必填非空 `bullets` 字符串数组；
  - `layout: "summary"`：`metric` 只含 `value`（1–20 字符，保留单位）与 `label`（1–72 字符，说明指标口径）。填写 1–3 条 `bullets`（每条最多 150 字符）支撑结论，保留必要限制。
  - `layout: "chart"`：必填 `chart`（`outputs/` 下 `.chart.json` 路径）；
  - `layout: "table"`：必填 `dataset`（`outputs/` 下 `.dataset.json` 路径），可选 `range` 与 `summary`。
- **路径与数据保真**：`chart` 与 `dataset` 路径必须已在报告中引用，且相对于工作区根目录而非报告目录。除已核实的摘要指标外，严禁把图表和表格的数据值手工抄进清单、重查数据或抄写浏览器筛选后的表格状态。渲染器直接读取原始 ECharts 配置与数据集列行，保留列标签中的单位以及零值、`false` 与 `null`；完整表格自动分页并重复表头与来源/截断注记。若需有意识展示子集，设置 `range: [start, end]`（从 0 起始、左闭右开）并配用户语言 `summary` 说明范围，渲染器会标注精确区间与总行数，严禁静默丢行或遗漏截断警告。

## 执行渲染

从工作区根目录执行（`<this-skill>` 指 `ontoplato-report` 技能目录；如需自定义字体目录可附 `--font-root <path>`）：

```sh
node <this-skill>/scripts/render.cjs work/slides.json
```

- 保持原报告路径不变（包括文件名不是 `report.md` 的报告），严禁重命名或建软链接；输出快照要求普通文件。
- 渲染器在与报告同目录下写出与报告同名的 `.pptx` 文件。中间清单留在 `work/`，技能目录为只读；在最终回复正文中链接实际生成的 `.pptx`。
- 渲染器使用内置 ECharts SVG SSR（关闭动画）+ resvg WASM 转 PNG 后写入 PptxGenJS，不嵌入 SVG。图表损坏、来源无效或字体缺失属于必须修复的错误。运行依赖镜像中的文泉驿微米黑（`WenQuanYi Micro Hei`，`fonts-wqy-microhei`）与 `DejaVu Sans`（`fonts-dejavu-core`）字体，运行期不装包。
- **`--font-root` 目录结构**：默认字体根目录为 `/usr/share/fonts/truetype`，脚本固定读取其下两个相对路径——`wqy/wqy-microhei.ttc` 与 `dejavu/DejaVuSans.ttf`。在平台外（例如 macOS 或无系统 Linux 字体目录的环境）渲染时，先准备一个包含上述两处相对路径的目录（可将本机可用中文字体与无衬线字体复制或软链到 `<font-root>/wqy/wqy-microhei.ttc` 和 `<font-root>/dejavu/DejaVuSans.ttf`），再传 `--font-root <font-root>` 执行。
- 图表配色沿用随包发布的 `resources/chart-theme.json`（源自平台设计令牌），切勿另造或替换平台配色。阿拉伯语标签使用 `fontFamily: "DejaVu Sans"`，中文标签使用 `WenQuanYi Micro Hei`。
