"""按插件提供可下载的语言示例；外部插件可声明自己的模板文件。"""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import zipfile

from .script_runtime import LANGUAGES

PYTHON = '''"""示例只操作 sync_example 测试表。正式任务使用平台注入的连接引用。"""
import json
import os
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

# 本地可手工配置同名环境变量；平台执行时由 target_ids 授权连接自动注入。
connection_id = os.environ.get("DATAGOV_EXAMPLE_CONNECTION_ID", "1")
connection = json.loads(os.environ["DATAGOV_CONNECTION_" + connection_id])
config = connection["config"]
auth = connection["auth_config"]
driver = "postgresql+psycopg" if connection["target_type"] == "postgresql" else "mysql+pymysql"
url = URL.create(driver, username=auth.get("username") or config.get("username"),
                 password=auth.get("password") or config.get("password"),
                 host=config["host"], port=int(config["port"]), database=config["database"])
# 连接池属于本任务进程，不为每一行重新建连接。参数由现场容量统一控制。
engine = create_engine(url, pool_size=2, max_overflow=0, pool_pre_ping=True, pool_recycle=1800)
try:
    # begin 正常退出自动提交；任何异常自动回滚，连接自动归还池。
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS sync_example (id BIGINT PRIMARY KEY, name VARCHAR(100))"))
        # 演示使用固定测试 ID，重复运行先清理该 ID，不触碰其他记录。
        conn.execute(text("DELETE FROM sync_example WHERE id=:id"), {"id": 900001})
        conn.execute(text("INSERT INTO sync_example(id,name) VALUES (:id,:name)"), {"id": 900001, "name": "示例"})
        conn.execute(text("UPDATE sync_example SET name=:name WHERE id=:id"), {"id": 900001, "name": "修改后"})
        result = conn.execute(text("SELECT id,name FROM sync_example WHERE id=:id"), {"id": 900001}).mappings().all()
        print(json.dumps({"records": [dict(row) for row in result]}, ensure_ascii=False))
        conn.execute(text("DELETE FROM sync_example WHERE id=:id"), {"id": 900001})
finally:
    # 释放本任务的全部连接。不要把连接配置或密码输出到日志。
    engine.dispose()
'''

JAVASCRIPT = '''// 示例只操作 sync_example；连接来自已授权的目标插件。
const connectionId = process.env.DATAGOV_EXAMPLE_CONNECTION_ID || '1';
const connection = JSON.parse(process.env['DATAGOV_CONNECTION_' + connectionId]);
const config = connection.config;
const auth = connection.auth_config;

async function main() {
  const options = { host: config.host, port: Number(config.port), database: config.database,
    user: auth.username || config.username, password: auth.password || config.password };
  const postgres = connection.target_type === 'postgresql';
  // 驱动随离线执行器交付，运行时不 npm install。
  const pool = postgres ? new (require('pg').Pool)({ ...options, max: 2 })
    : require('mysql2/promise').createPool({ ...options, connectionLimit: 2 });
  const client = postgres ? await pool.connect() : await pool.getConnection();
  const query = async (sql, values = []) => client.query(sql, values);
  const marker = index => postgres ? '$' + index : '?';
  try {
    // MySQL 的 DDL 会隐式提交，先在业务事务外准备测试表。
    await query('CREATE TABLE IF NOT EXISTS sync_example (id BIGINT PRIMARY KEY, name VARCHAR(100))');
    await query('BEGIN');
    await query('DELETE FROM sync_example WHERE id=' + marker(1), [900001]);
    await query('INSERT INTO sync_example(id,name) VALUES (' + marker(1) + ',' + marker(2) + ')', [900001, '示例']);
    await query('UPDATE sync_example SET name=' + marker(1) + ' WHERE id=' + marker(2), ['修改后', 900001]);
    const rows = await query('SELECT id,name FROM sync_example WHERE id=' + marker(1), [900001]);
    console.log(JSON.stringify({ records: postgres ? rows.rows : rows[0] }));
    await query('DELETE FROM sync_example WHERE id=' + marker(1), [900001]);
    await query('COMMIT');
  } catch (error) {
    await query('ROLLBACK');
    throw error;
  } finally {
    client.release(); // 归还连接，最后关闭本任务的连接池。
    await pool.end();
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
'''

JAVA = '''import java.sql.*;
import java.util.concurrent.ArrayBlockingQueue;

/** Java JDBC 示例：只操作 sync_example，使用平台按连接引用注入的环境变量。
 * JDBC 驱动 JAR 随执行器离线提供，发布阶段编译，正式执行不再次编译。
 */
public class Main {
    // 这个最小池用于展示获取/归还/释放契约；生产可换成经插件验证的 HikariCP。
    static final class ConnectionPool implements AutoCloseable {
        private final ArrayBlockingQueue<Connection> connections = new ArrayBlockingQueue<>(2);
        ConnectionPool(String url, String user, String password) throws SQLException {
            try {
                for (int i = 0; i < 2; i++) connections.add(DriverManager.getConnection(url, user, password));
            } catch (SQLException error) { close(); throw error; }
        }
        Connection acquire() throws InterruptedException { return connections.take(); }
        void release(Connection connection) { connections.add(connection); }
        public void close() {
            Connection connection;
            while ((connection = connections.poll()) != null) {
                try { connection.close(); } catch (SQLException ignored) { }
            }
        }
    }
    public static void main(String[] args) throws Exception {
        String id = System.getenv().getOrDefault("DATAGOV_EXAMPLE_CONNECTION_ID", "1");
        String prefix = "DATAGOV_CONNECTION_" + id + "_";
        try (ConnectionPool pool = new ConnectionPool(System.getenv(prefix + "JDBC_URL"),
                System.getenv(prefix + "USERNAME"), System.getenv(prefix + "PASSWORD"))) {
            Connection connection = pool.acquire();
            try {
                // DDL 与数据事务分开，兼容 MySQL 的隐式提交。
                try (Statement statement = connection.createStatement()) {
                    statement.execute("CREATE TABLE IF NOT EXISTS sync_example (id BIGINT PRIMARY KEY, name VARCHAR(100))");
                }
                connection.setAutoCommit(false);
                try (PreparedStatement delete = connection.prepareStatement("DELETE FROM sync_example WHERE id=?");
                     PreparedStatement insert = connection.prepareStatement("INSERT INTO sync_example(id,name) VALUES (?,?)");
                     PreparedStatement update = connection.prepareStatement("UPDATE sync_example SET name=? WHERE id=?");
                     PreparedStatement select = connection.prepareStatement("SELECT id,name FROM sync_example WHERE id=?")) {
                    delete.setLong(1, 900001); delete.executeUpdate();
                    insert.setLong(1, 900001); insert.setString(2, "示例"); insert.executeUpdate();
                    update.setString(1, "修改后"); update.setLong(2, 900001); update.executeUpdate();
                    select.setLong(1, 900001);
                    try (ResultSet rows = select.executeQuery()) {
                        while (rows.next()) System.out.println("example_id=" + rows.getLong("id"));
                    }
                    delete.executeUpdate();
                    connection.commit();
                } catch (Exception error) { connection.rollback(); throw error; }
            } finally { pool.release(connection); }
        }
    }
}
'''

SOURCE_PYTHON = '''"""复用数据源插件分页查询，不接触源库密码；先在脚本发布时声明 source_refs。"""
import json
import os
import urllib.request

def query_source(scan_id, after_row_index=-1, batch_size=1000, after_row_key=None):
    body = json.dumps({"scan_id": scan_id, "after_row_index": after_row_index,
        "after_row_key": after_row_key, "batch_size": batch_size}).encode()
    request = urllib.request.Request(os.environ["DATAGOV_SOURCE_ENDPOINT"], data=body,
        headers={"Content-Type": "application/json", "X-Script-Source-Grant": os.environ["DATAGOV_SOURCE_GRANT"]})
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)["data"]

# 示例：按游标有界分页，循环中逐批转换并用 main.py 中的目标连接池写入。
# cursor = -1
# key_cursor = None  # v2 来源必须同时传稳定行键；仅行号会重复读取第一页。
# while True:
#     page = query_source("替换为血缘中的 scan_id", cursor, after_row_key=key_cursor)
#     for record in page["rows"]:
#         source_values = record["data"]
#         # 在这里按冻结血缘转换，不重新调用 AI 识别字段。
#     if not page["has_more"]: break
#     cursor = page["next_row_index"]
#     key_cursor = page["next_row_key"]
'''

SOURCE_JAVASCRIPT = '''// 先在脚本发布时声明 source_refs；只允许读取冻结血缘中的表。
async function querySource(scanId, afterRowIndex = -1, batchSize = 1000, afterRowKey = null) {
  const response = await fetch(process.env.DATAGOV_SOURCE_ENDPOINT, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Script-Source-Grant': process.env.DATAGOV_SOURCE_GRANT },
    body: JSON.stringify({ scan_id: scanId, after_row_index: afterRowIndex, after_row_key: afterRowKey, batch_size: batchSize }),
    signal: AbortSignal.timeout(300000)
  });
  if (!response.ok) throw new Error('来源插件查询失败，HTTP ' + response.status);
  return (await response.json()).data;
}
// 按 page.rows[i].data 读取源字段；下一页同时传 next_row_index 和 next_row_key。
// 将本函数合入 main.js，复用其目标连接池执行转换写入，不把整表装入内存。
'''

SOURCE_JAVA = '''import java.net.URI;
import java.net.http.*;
import java.time.Duration;

/** 来源插件的只读查询；发布时 source_refs 必须包含实际 scan_id。
 * 返回 JSON 的 data.rows[].data 为源字段；下一页同时传 next_row_index 与 next_row_key。
 * 将该方法合入 Main，JSON 解析库作为已验证离线依赖提供。
 */
public class SourceRead {
    private static final HttpClient CLIENT = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
    public static String querySource(String scanId, long cursor, int pageSize, String afterRowKey) throws Exception {
        String quoted = scanId.replace("\\\\", "\\\\\\\\").replace("\\\"", "\\\\\\\"");
        String key = afterRowKey == null ? "null" : "\\\"" + afterRowKey.replace("\\\\", "\\\\\\\\").replace("\\\"", "\\\\\\\"") + "\\\"";
        String body = "{\\\"scan_id\\\":\\\"" + quoted + "\\\",\\\"after_row_index\\\":" + cursor + ",\\\"after_row_key\\\":" + key + ",\\\"batch_size\\\":" + pageSize + "}";
        HttpRequest request = HttpRequest.newBuilder(URI.create(System.getenv("DATAGOV_SOURCE_ENDPOINT")))
            .header("Content-Type", "application/json")
            .header("X-Script-Source-Grant", System.getenv("DATAGOV_SOURCE_GRANT"))
            .timeout(Duration.ofSeconds(300)).POST(HttpRequest.BodyPublishers.ofString(body)).build();
        HttpResponse<String> response = CLIENT.send(request, HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() != 200) throw new IllegalStateException("来源插件查询失败，HTTP " + response.statusCode());
        return response.body();
    }
}
'''


def build_template(plugin, language: str, *, lineage: dict | None = None, targets: list | None = None) -> bytes:
    if language not in LANGUAGES:
        raise ValueError("不支持的脚本语言")
    manifest = plugin.manifest
    targets = targets or []
    target_id = targets[0]['id'] if targets else 1
    custom = (manifest.get("script_templates") or {}).get(language)
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        if custom:
            root = plugin.package_path.resolve()
            template = (root / str(custom)).resolve()
            if root not in template.parents or not template.is_dir():
                raise ValueError("插件模板目录无效")
            for file in sorted(template.rglob("*")):
                if file.is_file():
                    if root not in file.resolve().parents or file.stat().st_size > 1024 * 1024:
                        raise ValueError("插件模板包含非法路径或超大文件")
                    archive.write(file, str(file.relative_to(template)))
        else:
            if plugin.target_type not in {"postgresql", "mysql"}:
                raise ValueError("该插件尚未提供此语言模板，请先完成适配验证")
            filename, source = {"python": ("main.py", PYTHON), "javascript": ("main.js", JAVASCRIPT),
                                "java": ("Main.java", JAVA)}[language]
            # 使用真实授权引用；连接密钥仍由运行时注入，不能写进下载包。
            source = source.replace('"DATAGOV_EXAMPLE_CONNECTION_ID", "1"', f'"DATAGOV_EXAMPLE_CONNECTION_ID", "{target_id}"')
            source = source.replace("process.env.DATAGOV_EXAMPLE_CONNECTION_ID || '1'", f"process.env.DATAGOV_EXAMPLE_CONNECTION_ID || '{target_id}'")
            source = source.replace('"DATAGOV_EXAMPLE_CONNECTION_ID", "1")', f'"DATAGOV_EXAMPLE_CONNECTION_ID", "{target_id}")')
            archive.writestr(filename, source)
            source_name, source_code = {"python": ("source_read.py", SOURCE_PYTHON),
                "javascript": ("source_read.js", SOURCE_JAVASCRIPT), "java": ("SourceRead.java", SOURCE_JAVA)}[language]
            archive.writestr(source_name, source_code)
            archive.writestr("connection.example.json", json.dumps({"connection_id": target_id,
                "target_type": plugin.target_type, "config": ({k: (targets[0].get('config') or {}).get(k) for k in ('host', 'port', 'database', 'schema')} if targets else {"host": "localhost",
                "port": 5432 if plugin.target_type == "postgresql" else 3306, "database": "sync_test"}),
                "auth_config": {"username": "test_user", "password": "<通过环境变量提供>"}}, ensure_ascii=False, indent=2))
            archive.writestr("manifest.json", json.dumps({"contract": "data-sync-script/v1", "language": language,
                "entrypoint": "Main", "target_ids": [t['id'] for t in targets] or [1],
                "source_refs": [s['scan_id'] for s in ((lineage or {}).get('plan') or {}).get('sources', [])], "timeout_seconds": 300,
                "dependencies": {"python": ["SQLAlchemy", "psycopg", "PyMySQL"],
                                 "javascript": ["pg", "mysql2"], "java": ["对应数据库 JDBC 驱动"]}[language]}, ensure_ascii=False, indent=2))
            archive.writestr("使用说明.txt", "示例仅操作 sync_example 测试表。\n"
                "连接 ID 1 替换为授权的测试目标 ID；平台运行时自动注入，模板不含现场密码。\n"
                "本地调试按 connection.example.json 设置 DATAGOV_CONNECTION_<ID> JSON 环境变量。\n"
                "Java 使用 DATAGOV_CONNECTION_<ID>_JDBC_URL、_USERNAME、_PASSWORD。\n"
                "source_read 示例复用数据源插件，只读访问发布时声明的 source_refs，凭据由运行时短期注入。\n"
                "驱动依赖需随离线执行器提供；事务示例不代表跨数据库全局事务。\n"
                "运行时 stdin 为 JSON，包含 inputs 和 upstream；向 DATAGOV_RESULT_PATH 写 JSON 作为节点输出。\n"
                "发布时可设置 input_schema/output_schema、lineage_refs、resource_budget；运行环境变化需要重新发布。\n"
                "Linux memory_mb 限制虚拟地址空间，Java 请同时合理设置堆内存；不代表不可信代码沙箱。\n")
        if lineage is not None:
            # 仅导出可解释的建模事实，不导出 access_ref、冻结连接或运行时凭据。
            plan = lineage.get('plan') or {}
            sources = [{k: s.get(k) for k in ('scan_id', 'datasource_id', 'datasource_type', 'table_name', 'schema_name', 'fields', 'row_count')}
                       for s in plan.get('sources', [])]
            ontology = plan.get('ontology') or {}
            classes = [{k: c.get(k) for k in ('class_name', 'class_alias', 'source_table', 'identity_rule')}
                       for c in ontology.get('classes', [])]
            mappings = []
            for rule in (plan.get('mapping') or {}).get('rules', []):
                ir = rule.get('mapping_ir') or {}
                mappings.append({k: ir.get(k) for k in ('mapping_definition_id', 'mapping_type', 'source_refs', 'target_ref', 'execution_plan', 'error_policy')})
            relations = [{k: r.get(k) for k in ('relationship_key', 'edge_alias', 'from_class', 'to_class', 'relationship_rule')}
                         for r in ontology.get('relationships', [])]
            facts = {'project_id': lineage.get('project_id'), 'lineage_checksum': lineage.get('checksum'),
                     'sources': sources, 'classes': classes, 'mappings': mappings, 'relationships': relations}
            archive.writestr('project-lineage.json', json.dumps(facts, ensure_ascii=False, indent=2))
            # 白名单输出连接定位信息，endpoint 可能携带密码，故不直接导出。
            connections = [{'connection_id': t['id'], 'name': t.get('name'), 'target_type': t.get('target_type'),
                            'config': {k: (t.get('config') or {}).get(k) for k in ('host', 'port', 'database', 'schema')},
                            'environment': f"DATAGOV_CONNECTION_{t['id']}"} for t in targets]
            archive.writestr('project-connections.json', json.dumps({'targets': connections, 'sources': sources,
                'source_access': 'DATAGOV_SOURCE_ENDPOINT + DATAGOV_SOURCE_GRANT'}, ensure_ascii=False, indent=2))
            if sources:
                ids = [s['scan_id'] for s in sources]
                if language == 'python':
                    code = '# 当前来源表引用；查询复用平台连接器，不需要安装来源数据库驱动。\nSOURCE_REFS = ' + repr(ids) + '\n' + SOURCE_PYTHON.replace('替换为血缘中的 scan_id', ids[0])
                    archive.writestr('project_source_read.py', code)
                elif language == 'javascript':
                    archive.writestr('project_source_read.js', '// 当前来源引用，调用 querySource(SOURCE_REFS[0])。\nconst SOURCE_REFS = ' + json.dumps(ids) + ';\n' + SOURCE_JAVASCRIPT)
                else:
                    archive.writestr('project-source-refs.json', json.dumps(ids, ensure_ascii=False, indent=2))
            lines = ['# 当前项目血缘使用说明', '',
                     '这份文件解释本次下载时已保存的建模事实。project-lineage.json 是参考事实，不是需要手填的数据库连接配置。',
                     '模板中的 main 文件仍是连接与增删改查示例，不会自动执行下面所有映射；请按这些事实编写转换，或交给系统 AI 生成草稿。', '',
                     '## 第一步：确认来源表', '',
                     '发布脚本时 source_refs 填下列 scan_id，运行时调用 source_read 示例读取；每行数据在 rows[].data。',
                     '下一页传 next_row_index 和 next_row_key，不能将整表一次装入内存。', '']
            for s in sources:
                lines.append(f"- `{s['scan_id']}`：表 `{s.get('schema_name') or ''}.{s['table_name']}`；字段：{', '.join(s.get('fields') or [])}；估计行数：{s.get('row_count')}。")
            lines += ['', '## 第二步：按映射生成目标字段', '']
            for m in mappings:
                refs = ', '.join(f"{s.get('table_name')}.{s.get('field_name')}" for s in m.get('source_refs') or [])
                t = m.get('target_ref') or {}
                lines.append(f"- `{refs}` → `{t.get('entity_key')}.{t.get('attribute_key')}`；类型 `{m.get('mapping_type')}`；转换步骤见 JSON 中 execution_plan，不能只改字段名而忽略转换。")
            lines += ['', '## 第三步：生成稳定主键和处理关联', '']
            for c in classes:
                lines.append(f"- 对象 `{c.get('class_name')}`：身份规则 `{json.dumps(c.get('identity_rule'), ensure_ascii=False)}`。重复同步必须沿用该规则，不能用随机数或行号代替。")
            for rel in relations:
                lines.append(f"- 关系 `{rel.get('relationship_key')}`：`{rel.get('from_class')}` → `{rel.get('to_class')}`；关联规则 `{json.dumps(rel.get('relationship_rule'), ensure_ascii=False)}`。")
            lines += ['', '关联键为空或查不到时按规则留空/跳过关系，保留对象并记录未匹配数量；不能静默丢弃整行。', '',
                      '## 第四步：选择目标并试运行', '',
                      ('目标连接已填入：' + ', '.join(f"{t.get('name')}（ID {t['id']}）" for t in targets) + '；main 默认使用第一个目标，其他引用见 project-connections.json。' if targets else '尚未选择目标连接，ID 1 是占位值；请先选择真实目标后重新下载。'),
                      '来源类型和表范围见 project-connections.json；来源连接由主服务插件持有，脚本只使用短期授权查询，不直接保存来源密码。',
                      '先限定少量数据验证转换、主键和关联，再全量执行；用稳定主键 upsert 验证重复运行不增行。',
                      '在编辑器“来源表引用”中选择需要读取的表，发布时自动声明 source_refs。已有脚本编辑版本会保留原来源引用。',
                      '本包不包含业务数据或连接密码。建模事实变更后应重新下载并适配脚本。']
            if not sources:
                lines += ['', '当前还没有可用来源血缘：请先接入数据源、识别结构并完成字段映射，再进入数据同步刷新并下载。']
            archive.writestr('当前项目血缘说明.md', '\n'.join(lines))
    return output.getvalue()
