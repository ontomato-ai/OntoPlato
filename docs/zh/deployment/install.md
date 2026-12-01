# 安装 OntoPlato

需要从安装包部署一套全新实例、完成首次登录并建好第一个业务域时，按本页操作。

## 安装前准备

先确认目标服务器的 CPU 架构（`amd64` 或 `arm64`）和镜像仓库连通性。宿主机需要提前安装 **Docker 26+**（含 Docker Compose v2 插件）和 **Python 3.8+**。

<!-- 草稿：公开仓按 Docker Compose 编排文件加少量命令的部署写法正由文档线更新，当前编排与配置模板见 deploy/README.md。 -->

<a name="run-the-installer"></a>

## 执行全新安装

解压安装包并进入解压目录，执行交互式安装脚本：

```bash
tar -xf <安装包文件名>.tar
cd <解压后的目录>
sudo ./install.sh
```

按终端提示依次填写两项核心输入，其余选项直接按回车使用默认值即可：
1. **浏览器访问地址（`--public-host`）**：填写浏览器实际访问这台服务器的 IP 或域名。
2. **初始超管密码**：全新安装时，脚本会要求为 `superAdmin` 设置登录密码，并将明文写入权限为 `0600` 的 `.env` 文件中的 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD`。

注意事项：
- **不必预先编辑 `.env.example`**：数据库密码、服务内部密钥、登录令牌签名密钥和口令盐都会由安装脚本自动生成。
- **失败重跑会自动带出输入**：安装中途报错时，按提示解决环境或网络问题后直接重跑原命令即可，脚本会记住上次未完成时的选择。如果要在同一台机器部署第二套独立实例，需要换一个新的部署目录并指定不同的 `--project` 名称。

### 非交互安装

不想在终端逐项回答时，可以加上 `-y` 并通过参数与环境变量一次性传入：

```bash
sudo ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD='<初始密码>' ./install.sh -y --public-host <访问IP或域名>
```

- 交互问题里的 `--参数` 与命令行选项含义完全一致，常用选项（如 `--deploy-dir`、`--frontend-port`、`--project`、`--version` 等）可通过 `./install.sh --help` 查看。
- 全新非交互安装（`-y`）**必须**提前通过环境变量传入 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD`，缺少时会直接报错中止，不会等待输入。
- 已有 `superAdmin` 账号的数据库在重跑或更新时，不会读取也不会覆盖原有超管密码。详情见[配置初始超管](configuration.md#configure-the-initial-super-administrator)。

如果服务启动失败，进入部署目录执行 `sudo docker compose ps` 和 `sudo docker compose logs --tail 100` 查看容器状态与日志，处理完原因后再重跑安装命令；更多排障入口见[运维](operations.md)。

<a name="sign-in-as-the-initial-super-administrator"></a>

## 首次登录与超管权限边界

安装完成后，打开脚本最后打印的访问地址，用账号 `superAdmin` 和刚才设置的初始密码登录。

- **超管没有业务域**：`superAdmin` 登录后只会进入 **超管控制台**，只能管理业务域、管理全局账号、设置页签外观，以及在 **系统监控** 里核对当前运行版本。配置模型、连接数据源、建本体或查业务数据，都必须改用有相应权限的域管理员或域内成员账号登录。
- **及时修改初始密码**：可在页面右上角打开 **修改我的密码** 改密。改密后使用新密码登录，`.env` 里的 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` 只在空库第一次创建 `superAdmin` 时生效；重跑或更新已有部署时，实例会继续沿用库里现有的账号和凭据。详见[配置初始超管](configuration.md#configure-the-initial-super-administrator)。

<a name="create-a-domain"></a>

## 创建第一个业务域

1. 使用 `superAdmin` 在 **超管控制台 → 域** 点击 **新建域**。
2. 填写域名称与域管理员账号。**域管理员登录名在整个平台内必须唯一**——如果与平台里任意已有有效账号重名，建域会被直接拒绝并报错 `Admin account already exists!`。
3. 在 **域管理员密码** 栏手动输入一个非空密码并提交（平台不再给域管理员设置默认密码）。
4. 退出超管，改用刚创建的域管理员账号和密码登录，确认能够正常进入新域。

进域之后，先按[配置运行中的域](configuration.md#configure-a-running-domain)配好模型服务商和数据源连接，再用[快速入门](../quickstart.md)跑通一次只读查询验证。

如果需要用 Agent 自动化建域，按本仓 [Process Admin 技能](../../../agent-skills/zh/ontomato-process-admin/SKILL.md) 中 `domain-create` 命令的约定，显式传入 `adminPassword`。
