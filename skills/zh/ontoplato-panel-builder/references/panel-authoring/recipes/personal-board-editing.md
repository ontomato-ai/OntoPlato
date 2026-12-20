# 修改用户的个人看板

用户在个人工作台（`/home`）某个个人看板页签上选了「用智能体编辑看板」，要求改该看板的布局、加图、换标题时用本配方。个人看板就是一个属于该用户的产品面板，页签标题取面板自己的 `name`。

## 边界：智能体不读不存个人看板

智能体运行是非交互登录（`interactiveLogin=false`），`GET /api/platform/home/boards/<panelId>/source` 与 `personalBoards.savePanel` 都会拒绝它。**不要**直接调这两个接口，也不要用 `panels.save`、`projections.save`、`metrics.save` 代存。闭环是：

1. **已登录的宿主读源码**：只有用户在本人某个个人看板页签菜单里明确选择「用智能体编辑看板」时，宿主才绑定该看板，只读取**这一个**看板的源码，并作为用户下一条消息的输入文件交给你：`inputs/personal-board-<panelId>-r<revision>.source.json`。普通消息即使旁边打开着看板也不会附带看板源码，之后的消息也不会再附一份。没有该文件说明用户并未发起编辑，请用户在要改的看板上选择「用智能体编辑看板」。候选稿只能写给所给源码的 `panelId`；指向其他看板的候选稿会被直接拒绝、不会读取。
2. **你在工作区改并校验**：按本技能的写法改源码，运行 `panel check`。
3. **输出候选稿**：写 `outputs/boards/<名称>.board.json`，内容恰好是 `personalBoards.savePanel` 的入参。
4. **用户预览并确认保存**：用户在对话结果上点「预览并确认保存」，看到候选稿的预览和变更内容，只有确认后宿主才以用户本人身份执行 `personalBoards.savePanel`。在用户确认前，看板没有任何变化；回复里要说清“这是草稿，确认后才会保存”。

## 源码文件

```json
{
  "kind": "ontoplato.personal-board-source",
  "panelId": "<看板面板 ID>",
  "name": "周经营看板",
  "revision": 7,
  "content": { "html": "…", "module": "…", "style": "…", "messages": { "zh-CN": { … } } },
  "manifest": { "state": { … }, "members": { … } },
  "theme": { … },
  "projections": [
    { "id": "<个人投影 ID>", "revision": 2, "definition": { "componentId": "@ontomato/sdk:MetricChart", … } }
  ]
}
```

`projections` 是看板自己的个人投影（钉板产生的图表、表格等）；面板成员通过 `target.projectionId` 引用它们。

## 可照做的步骤

```bash
# 1. 拆成一个可校验的面板目录（panel.json + panel.html + panel.mjs），个人投影单独放
mkdir -p work/board/panel work/board/projections
node -e '
const fs = require("fs");
const src = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
const dir = "work/board/panel";
fs.writeFileSync(`${dir}/panel.html`, src.content.html);
if (src.content.module) fs.writeFileSync(`${dir}/panel.mjs`, src.content.module);
if (src.content.style) fs.writeFileSync(`${dir}/panel.css`, src.content.style);
fs.writeFileSync(`${dir}/panel.json`, JSON.stringify({ name: src.name, description: "", visibility: "private",
  manifest: src.manifest, content: { messages: src.content.messages ?? {} }, ...(src.theme && { theme: src.theme }) }, null, 2));
for (const p of src.projections) fs.writeFileSync(`work/board/projections/${p.id}.json`, JSON.stringify(p.definition, null, 2));
' inputs/personal-board-<panelId>-r<revision>.source.json

# 2. 按用户要求修改 panel.html / panel.mjs / panel.json / projections/*.json，然后校验
panel check work/board/panel
```

按 `panel check` 的报错逐条修正，直到通过。看板自己的个人投影只对用户本人可读，`panel check` 可能把对它们的引用列为未核对项：保留这些引用，并在回复里如实说明哪些未能核对。改动保持最小：只动用户要求的成员与布局，已有成员 ID、投影 ID 不改名。新增的个人投影用新的 UUID 作为 ID，`expectedRevision` 写 `0`。图表成员沿用 `MetricChart`：`config.chartFile` 为存储图表文件（空数据集、无内嵌 `ontomato.metric`），`data.result` 读指标视图输出。

```bash
# 3. 组装候选稿（恰好是 personalBoards.savePanel 的入参）
node -e '
const fs = require("fs");
const src = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
const dir = "work/board/panel";
const panel = JSON.parse(fs.readFileSync(`${dir}/panel.json`, "utf8"));
const read = (f) => fs.existsSync(`${dir}/${f}`) ? fs.readFileSync(`${dir}/${f}`, "utf8") : undefined;
const before = new Map(src.projections.map((p) => [p.id, p.revision]));
const projections = fs.readdirSync("work/board/projections").map((f) => {
  const id = f.replace(/\.json$/, "");
  const definition = JSON.parse(fs.readFileSync(`work/board/projections/${f}`, "utf8"));
  const old = src.projections.find((p) => p.id === id);
  return old && JSON.stringify(old.definition) === JSON.stringify(definition) ? null
    : { id, expectedRevision: before.get(id) ?? 0, definition };
}).filter(Boolean);
const candidate = {
  panelId: src.panelId,
  expectedRevision: src.revision,
  content: { html: read("panel.html"), ...(read("panel.mjs") && { module: read("panel.mjs") }),
    ...(read("panel.css") && { style: read("panel.css") }), ...(panel.content?.messages && { messages: panel.content.messages }) },
  manifest: panel.manifest,
  ...(panel.theme && { theme: panel.theme }),
  projections,
};
fs.mkdirSync("outputs/boards", { recursive: true });
fs.writeFileSync(process.argv[2], JSON.stringify(candidate, null, 2));
' inputs/personal-board-<panelId>-r<revision>.source.json "outputs/boards/周经营看板.board.json"
```

候选稿规则：

- `expectedRevision` 必须是源码文件里的 `revision`；看板在此后被改过，保存会被拒绝，届时请用户在该看板上重新选择「用智能体编辑看板」，你基于新源码重做。
- `projections` 只放本次新增或修改的个人投影，各带它原来的 `revision`（新增为 `0`）。
- 不放代码之外的东西：不写数据行、不写查询结果、不写别的看板。

## 回复用户

在回复中用文件链接展示候选稿（`[周经营看板（候选）](outputs/boards/周经营看板.board.json)`），并简要列出改了哪些成员和布局、`panel check` 已通过。明确说明：**尚未保存**，请在该结果上点「预览并确认保存」；确认前看板保持原样。
