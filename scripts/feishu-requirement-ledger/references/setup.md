# 引导与分发（技能内置，不是让人敲命令）

本技能的授权全部由 `--action setup` 完成。人的参与被压到两种可能：
① 表格所有者在她自己机器上扫一次码（把应用加成协作者，一次即永久）；
② 若走个人身份，每个使用者扫一次码。

## 一次性引导（表格所有者）

```bash
node scripts/feishu_ledger.js --action setup --json
```

自动执行：

| 步骤 | 说明 |
| --- | --- |
| 装 CLI | 没有 `lark-cli` 时自动 `npm i -g @larksuite/cli`（约 48MB，二进制从 GitHub Releases 下载并校验 SHA256） |
| 写凭据 | 读技能目录的 `credentials.json`，用 `--app-secret-stdin` 非交互写进 lark-cli，密钥进 OS 密钥链 |
| 写配置 | `config init --app-id ... --brand feishu`，已配置同 app 则跳过 |
| 加协作者 | `as: bot` 且 bot 读不到表时，自动 `drive +member-add --member-type appid --perm edit` 把自己加成可编辑协作者 |
| 授权 | 只有 `as: user` 且未登录才需要：自动起设备码流程、生成 PNG 二维码、把链接给你扫一次 |
| 自检 | 跑 `doctor`，返回 8 项结果 |

返回 `needs_authorization: true` 时，AI 会把 `verification_url` + `qr_path` 图发给用户；用户扫完说一声，AI 执行：

```bash
node scripts/feishu_ledger.js --action setup --continue --json
```

`--scope all` 用于一次要齐全部范围（所有者机器上做一次，之后不再补授权）；默认只申请台账需要的最小集：
`base:app:read` `base:table:read` `base:field:read` `base:record:read` `base:record:create` `base:record:update` `docs:permission.member:create` `drive:drive.metadata:readonly`。

## 凭据文件

`credentials.json`（技能目录内，模板见 `credentials.example.json`）：

```json
{ "app_id": "cli_xxxxxxxx", "app_secret": "xxxxxxxx", "brand": "feishu" }
```

也可以临时用环境变量 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`，或命令行一次写入：

```bash
node scripts/feishu_ledger.js --action setup --app-id cli_xxx --app-secret yyy
```

**风险提示（必须让接收方知道）**：包里带 `app_secret` 意味着谁拿到这份文件，谁就能以该应用身份动它被授权的表。
- 把应用权限限制到只要这几张表（协作者模型天然如此）；
- 外发/交接/离职时轮换 secret（开放平台可重置），并重新分发；
- 不要把整个技能目录提交到公开仓库。

## 分发（同事端零操作）

把**整个技能目录**（含 `credentials.json`、`config.json`、`scripts/`、`SKILL.md`、`references/`）拷给同事，放进他机器的技能目录（如 `%USERPROFILE%\.agents\skills\feishu-requirement-ledger`）。

同事只需让 AI 用它，AI 第一次会跑：

```bash
node scripts/feishu_ledger.js --action setup --json
```

`config.json` 里 `as: bot` 时，这一步不需要同事做任何操作：自动装 CLI、自动写凭据、自动加协作者（如果还没加）、自检通过就能记账。

## 身份怎么选

| 模式 | 谁要授权 | 写入人显示 | 适用 |
| --- | --- | --- | --- |
| `as: bot`（推荐给团队） | 只有表格所有者一次 | 应用 + 「操作人」字段 | 同事零操作、无人值守 |
| `as: user` | 每个使用者各一次扫码 | 本人（`created_by/updated_by` 只读） | 需要精确到人的审计 |

切身份：改 `config.json` 的 `"as"`，或命令加 `--as bot|user`。

## 表格权限

- `as: user`：成员被加成表格「可编辑」协作者即可，**不需要**给应用授权。
- `as: bot`：必须把**应用**加成「可编辑」协作者（`setup` 会自动做，前提是执行者本人对该表有管理权限）。

## 附加：应用级权限

bot 身份走 tenant_access_token，用的是**应用在开放平台开通的权限**，与个人扫码授权的范围是两套。若 bot 读不到表，按这个顺序查：

1. 应用是否已是表格协作者（`setup` 的「加协作者」步骤是否 ✓）
2. 开放平台「权限管理」是否开通 `bitable:app`（多维表格读写）
3. 是否**发布过版本**并生效（没发布 = 权限不生效）

## 错误对照

| 现象 | 处理 |
| --- | --- |
| `cmd not found: lark-cli` | `setup` 会自动装；装不上看 npm 全局目录权限与网络 |
| `not_configured` | `credentials.json` 缺或写错；`setup` 会重写 |
| `missing_scope: …` | `setup --scope all` 再授权一次（所有者机器） |
| `unauthorized` / 401 | 登录过期：`setup --continue` 或重跑 `setup` 走设备码 |
| forbidden / 1254001 / 91403 | 身份对表没权限：加协作者，或换 `--as` |
| 1254291 | 并发写冲突：串行、退避重试 |
| 91402 | base_token / table_id 不对：`init --url "<链接>"` |
| 字段名不存在 | 字段被改名：`init --url "<链接>" --force` |
| 退出码 10 | 高风险写门禁：向用户确认后按提示追加确认参数 |
| `_notice` 提示 | CLI 或 skills 落后：`npm i -g @larksuite/cli@latest` |
