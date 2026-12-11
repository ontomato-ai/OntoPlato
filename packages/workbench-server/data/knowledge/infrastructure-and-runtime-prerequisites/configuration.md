# 配置

- **适用范围**：质量诊断能读到的当前有效非敏感配置，以及能解释失败阶段的配置依赖；不保存任何环境的当前值。
- **实现来源**：`packages/workbench-server/src/api/routes/ops-diagnosis.ts`、`packages/data-engine-core/src/main/java/io/ontomato/dataengine/controller/BusinessConfigController.java`、`service/impl/BusinessConfigServiceImpl.java`、`config/BusinessConfig.java`。

## 作用与依赖

- `ops.mjs config '{}'` 读取本体服务的 `/businessConfig/getConfigAndDesc`。`data.config` 是诊断用非敏感视图；`data.desc` 是后端给出的配置读取和生效说明。
- 该视图有意不返回密钥、密码、原始请求头和模型连接参数。模型选择与向量化执行归 agent 运行时；视图里没有模型参数，不是“模型未配置”的证据。
- 域业务配置拥有当前数据适配器、已保存连接事实、可选多源路由、业务语言和查询/知识参数。诊断视图只暴露指定的非敏感字段，连接是否正确仍需授权连接测试或具体查询错误证明。

## 现场证据

- 把返回配置当作本次读取到的有效事实，不把部署模板或别的环境当作现状。
- 区分三种状态：配置读取失败、所需值未配置、配置已读到但依赖调用失败。记录错误发生在哪个阶段。
- 可疑值只是候选原因，还要用失败调用、服务日志或授权管理入口的测试确认。

## 偏差传播与复核

- 配置偏差可表现为适配器创建失败、数据源连接失败、业务知识向量化失败或查询执行失败。不要把原因扩到证据没有覆盖的阶段。
- 授权修改后，先确认有效值已变化，再从原失败动作重测。连接测试成功只证明依赖可达，原业务链路仍要单独复核。
