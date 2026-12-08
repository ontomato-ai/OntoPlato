"""本体迁移包契约（标准格式的单一事实源）。

本模块只放「格式标准」本身：契约标识、版本、分区键、兼容判定与清单（manifest）
的构造/校验。所有导出与导入代码都必须从这里取常量，不得各自硬编码字符串。

设计目标（用户 2026-09-29 拍板）：

- **只装本体**：本体模型 + 字段映射 + 数据映射 + 数据源配置（文件型数据源连原件），
  不含知识资产、问数语义、业务问题、运行记录。
- **本系统标准格式**：便于内外网迁移与拷贝，读写两侧都走同一份契约。
- **向上向下兼容、留足余量**：分区可增可减、未知键一律忽略不报错、
  每个分区带独立校验和可分区导入、保留 `extensions` 命名空间给未来扩展。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Sequence

# --------------------------------------------------------------------------- #
# 契约标识与版本
# --------------------------------------------------------------------------- #

#: 契约标识。出现在包内 manifest.json 与加密信封头部，读方据此判断是不是本系统的包。
CONTRACT_ID = "datagov.ontology-package"

#: 契约语义化版本（``major.minor``）。
#: - ``major`` 变化 = 破坏性变更，旧读方必须拒绝；
#: - ``minor`` 变化 = 只增不删（新增分区/新增可选字段），旧读方应能继续读。
CONTRACT_VERSION = "1.4"

#: ZIP 装载布局版本。与契约版本解耦：布局不变时即使新增分区也不动它。
FORMAT_VERSION = 1

#: 读方最低要求。包声明的 ``min_reader_version`` 高于读方版本时，读方必须拒绝并提示升级。
MIN_READER_VERSION = "1.4"  # 关系桥表绑定与实体分类必须保留；旧读方会静默丢失执行绑定，旧包仍兼容读取。

#: 本实现的读方版本（等于当前契约版本）。
READER_VERSION = CONTRACT_VERSION

#: 加密信封契约标识与版本。
ENCRYPTED_CONTRACT_ID = "datagov.ontology-package.encrypted"
ENCRYPTED_FORMAT_VERSION = 1

#: 加密包文件扩展名与未加密包扩展名。
PACKAGE_EXTENSION = ".dgpkg"
ENCRYPTED_PACKAGE_EXTENSION = ".dgpkg.enc"

#: 包内固定文件名。
MANIFEST_NAME = "manifest.json"
README_NAME = "README.md"

# --------------------------------------------------------------------------- #
# 分区（section）
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SectionSpec:
    """一个包分区的静态描述。

    ``key`` 是契约键（写进 manifest），``path`` 是包内相对路径。
    ``required`` 表示读方「拿到这个包就必须能处理」；非必需分区缺失时读方应跳过并记录，
    而不是报错——这是「向上向下兼容」的关键：新版本增加的分区，旧读方不认识也能读懂包。
    """

    key: str
    path: str
    required: bool
    description: str


#: 全部已知分区。新增分区只允许追加，不要改已有 key/path（会破坏旧包的兼容性）。
SECTION_SPECS: Sequence[SectionSpec] = (
    SectionSpec(
        key="ontology.meta",
        path="ontology/meta.json",
        required=True,
        description="本体元信息（命名空间、版本号、状态、显示名）",
    ),
    SectionSpec(
        key="ontology.model",
        path="ontology/model.json",
        required=True,
        description="本体结构（业务域、对象、属性、关系、动作、函数）",
    ),
    SectionSpec(
        key="ontology.layout",
        path="ontology/layout.json",
        required=False,
        description="本体图谱画布布局（可选，纯展示用）",
    ),
    SectionSpec(
        key="mappings.field",
        path="mappings/field-mappings.json",
        required=False,
        description="字段映射（源表/字段 → 对象/属性）",
    ),
    SectionSpec(
        key="mappings.bundles",
        path="mappings/bundles.json",
        required=False,
        description="数据映射包（mapping bundle 清单）",
    ),
    SectionSpec(
        key="mappings.rule_versions",
        path="mappings/rule-versions.json",
        required=False,
        description="编译后的映射规则版本（可执行 IR）",
    ),
    SectionSpec(
        key="datasources.definitions",
        path="datasources/datasources.json",
        required=False,
        description="数据源定义（名称、类型、连接配置；凭据按 credentials_mode 处理）",
    ),
    SectionSpec(
        key="datasources.schemas",
        path="datasources/schemas.json",
        required=False,
        description="数据源表结构快照（字段映射校验与重绑依赖它）",
    ),
    SectionSpec(
        key="datasources.assets",
        path="datasources/physical-assets.json",
        required=False,
        description="物理资产（库.表 级别的资产目录）",
    ),
    SectionSpec(
        key="datasources.files",
        path="datasources/files.json",
        required=False,
        description="文件型数据源原件清单（原件二进制在 files/ 目录下）",
    ),
    SectionSpec(
        key="datasources.rows",
        path="datasources/file-rows.json",
        required=False,
        description="文件型数据源已持久化的业务行（数据预览/分析/样本验证直接可用；关系型数据源不适用）",
    ),
    SectionSpec(
        key="datasources.credentials",
        path="datasources/credentials.json",
        required=False,
        description="数据源凭据归档（脱敏模式下记录待重填的字段路径）",
    ),
    SectionSpec(
        key="business.questions",
        path="business/questions.json",
        required=False,
        description="业务问题（问题集、问题、问题依据、与本体/规则/映射的支撑引用）",
    ),
    SectionSpec(
        key="business.question_validations",
        path="business/question-validations.json",
        required=False,
        description="业务问题可回答性验证结果（发布检查第 5 步据此判断是否已验证）",
    ),
    SectionSpec(
        key="analytics.semantics",
        path="analytics/semantics.json",
        required=False,
        description="问数语义资产（术语/规则/指标及其本体、问题、依据引用）",
    ),
    SectionSpec(
        key="datasources.api_resources",
        path="datasources/api-resources.json",
        required=False,
        description="API 资源定义（不含认证、授权或同步运行状态，导入后重新验证）",
    ),
)

SECTION_BY_KEY: Mapping[str, SectionSpec] = {spec.key: spec for spec in SECTION_SPECS}

#: 已知分区键集合，读方用来识别「未知扩展分区」。
KNOWN_SECTION_KEYS = frozenset(SECTION_BY_KEY)

#: 必填分区键集合。
REQUIRED_SECTION_KEYS = frozenset(spec.key for spec in SECTION_SPECS if spec.required)

#: **格式里保留、但本实现不导入**的分区键。
#:
#: 契约允许它们出现（未来版本可实现），所以读方不能因为「不认识」而拒绝整包；
#: 但也**绝不能静默丢弃**——出现在包里时必须如实报告给用户。
NOT_IMPORTED_SECTION_KEYS = frozenset({"mappings.rule_versions"})

#: 不导入的原因（用于导入报告，面向用户）。
NOT_IMPORTED_SECTION_REASONS: Mapping[str, str] = {
    "mappings.rule_versions": (
        "映射规则版本是绑定源实例 schema/数据指纹的派生产物，导入后由平台按字段映射重新编译；"
        "字段映射与映射包已完整导入，无需搬运编译产物"
    ),
}

# --------------------------------------------------------------------------- #
# 凭据模式
# --------------------------------------------------------------------------- #

#: 明文：凭据随包带出。包本身应加密。
CREDENTIALS_PLAINTEXT = "plaintext"

#: 脱敏：凭据替换为占位符，导入后需人工重填。
CREDENTIALS_REDACTED = "redacted"

CREDENTIALS_MODES = frozenset({CREDENTIALS_PLAINTEXT, CREDENTIALS_REDACTED})

#: 脱敏模式下写入的占位符。导入侧据此识别「这里本来有凭据，需要重填」。
CREDENTIAL_PLACEHOLDER = "__DATAGOV_CREDENTIAL_REQUIRED__"

# --------------------------------------------------------------------------- #
# 版本解析与兼容判定
# --------------------------------------------------------------------------- #


def parse_version(value: Any) -> tuple[int, int]:
    """把 ``"1.2"``/``"1.2.3"``/``1`` 这类写法解析成 ``(major, minor)``。

    解析不出来一律当 ``(0, 0)``——宁可判为「太旧」也不要误判为兼容。
    """
    text = str(value or "").strip()
    if not text:
        return (0, 0)
    parts = text.split(".")
    numbers: List[int] = []
    for part in parts[:2]:
        digits = "".join(ch for ch in part if ch.isdigit())
        numbers.append(int(digits) if digits else 0)
    while len(numbers) < 2:
        numbers.append(0)
    return (numbers[0], numbers[1])


@dataclass(frozen=True)
class CompatibilityVerdict:
    """读方对一个包清单的兼容结论。"""

    readable: bool
    reason: str
    #: 读方不认识、将被忽略的分区键（不阻断导入）。
    ignored_sections: tuple[str, ...] = ()
    #: 包要求但读方不具备的能力（不阻断导入，但要提示）。
    missing_capabilities: tuple[str, ...] = ()
    #: 包缺少的必需分区（阻断导入）。
    missing_required_sections: tuple[str, ...] = ()


def evaluate_compatibility(
    manifest: Mapping[str, Any],
    *,
    reader_version: str = READER_VERSION,
) -> CompatibilityVerdict:
    """判断当前读方能否处理这份清单，并算出需要忽略/提示的部分。

    规则（顺序即优先级）：

    1. ``contract`` 不匹配 → 不是本系统的包，拒绝。
    2. 包 ``min_reader_version`` 高于读方版本 → 拒绝（提示升级）。
    3. 包 ``contract_version`` 主版本高于读方 → 拒绝。
    4. 主版本相同、或包主版本更低（旧包）→ 可读。
    5. 必需分区缺失 → 拒绝；未知分区 → 忽略并记录。
    """
    contract = str(manifest.get("contract") or "").strip()
    if contract != CONTRACT_ID:
        return CompatibilityVerdict(
            readable=False,
            reason=f"不是本系统的迁移包（contract={contract or '<缺省>'}，期望 {CONTRACT_ID}）",
        )

    reader_major, reader_minor = parse_version(reader_version)
    package_major, package_minor = parse_version(manifest.get("contract_version"))

    min_reader_major, min_reader_minor = parse_version(manifest.get("min_reader_version"))
    if (min_reader_major, min_reader_minor) > (reader_major, reader_minor):
        return CompatibilityVerdict(
            readable=False,
            reason=(
                "迁移包由更新版本导出，当前系统版本过低无法读取"
                f"（包要求读方 ≥ {manifest.get('min_reader_version')}，当前 {reader_version}）"
            ),
        )

    if package_major > reader_major:
        return CompatibilityVerdict(
            readable=False,
            reason=(
                "迁移包契约主版本高于当前系统"
                f"（包 {manifest.get('contract_version')}，当前 {reader_version}），请先升级系统"
            ),
        )

    declared_sections: Dict[str, Any] = {}
    for item in manifest.get("sections") or []:
        if isinstance(item, Mapping) and item.get("key"):
            declared_sections[str(item["key"])] = item

    missing_required = tuple(sorted(REQUIRED_SECTION_KEYS - set(declared_sections)))
    if missing_required:
        return CompatibilityVerdict(
            readable=False,
            reason="迁移包缺少必需分区：" + "、".join(missing_required),
            missing_required_sections=missing_required,
        )

    ignored = tuple(sorted(set(declared_sections) - KNOWN_SECTION_KEYS))

    provided = manifest.get("capabilities") or []
    known_capabilities = {spec.key for spec in SECTION_SPECS}
    missing_caps = tuple(
        sorted(
            str(item)
            for item in provided
            if str(item) not in known_capabilities
        )
    )

    note = "可读取"
    if package_major == reader_major and package_minor > reader_minor:
        note = "可读取（包使用了更高的次版本，未知内容将被忽略）"
    elif package_major < reader_major:
        note = "可读取（旧版迁移包，按向后兼容路径处理）"

    return CompatibilityVerdict(
        readable=True,
        reason=note,
        ignored_sections=ignored,
        missing_capabilities=missing_caps,
    )


# --------------------------------------------------------------------------- #
# 清单（manifest）构造
# --------------------------------------------------------------------------- #


@dataclass
class SectionRecord:
    """写进 manifest 的分区记录。"""

    key: str
    path: str
    sha256: str
    bytes: int
    counts: Dict[str, int] = field(default_factory=dict)
    optional: bool = True


def build_manifest(
    *,
    source: Mapping[str, Any],
    producer: Mapping[str, Any],
    options: Mapping[str, Any],
    sections: Iterable[SectionRecord],
    extensions: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    """构造 manifest。

    ``extra`` 用于写入当前实现尚未标准化的顶层键——保留它可以让未来版本把新语义
    直接挂到顶层，而不必破坏已有键的语义。
    """
    records = list(sections)
    manifest: Dict[str, Any] = {
        "contract": CONTRACT_ID,
        "contract_version": CONTRACT_VERSION,
        "format_version": FORMAT_VERSION,
        "min_reader_version": MIN_READER_VERSION,
        "producer": dict(producer),
        "source": dict(source),
        "options": dict(options),
        # capabilities 与 sections 同源：读方即使不看 sections 也能知道包里有什么。
        "capabilities": [record.key for record in records],
        "sections": [
            {
                "key": record.key,
                "path": record.path,
                "sha256": record.sha256,
                "bytes": record.bytes,
                "optional": bool(record.optional),
                "counts": dict(record.counts or {}),
            }
            for record in records
        ],
        # 扩展命名空间：第三方/未来版本可在此挂自定义数据，读方必须忽略未知键。
        "extensions": dict(extensions or {}),
    }
    if extra:
        manifest.update(dict(extra))
    return manifest


def manifest_section_map(manifest: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """把 manifest 的 sections 整理成 ``{key: record}``。"""
    result: Dict[str, Dict[str, Any]] = {}
    for item in manifest.get("sections") or []:
        if isinstance(item, Mapping) and item.get("key"):
            result[str(item["key"])] = dict(item)
    return result


__all__ = [
    "CONTRACT_ID",
    "CONTRACT_VERSION",
    "FORMAT_VERSION",
    "MIN_READER_VERSION",
    "READER_VERSION",
    "ENCRYPTED_CONTRACT_ID",
    "ENCRYPTED_FORMAT_VERSION",
    "PACKAGE_EXTENSION",
    "ENCRYPTED_PACKAGE_EXTENSION",
    "MANIFEST_NAME",
    "README_NAME",
    "SectionSpec",
    "SECTION_SPECS",
    "SECTION_BY_KEY",
    "KNOWN_SECTION_KEYS",
    "REQUIRED_SECTION_KEYS",
    "NOT_IMPORTED_SECTION_KEYS",
    "NOT_IMPORTED_SECTION_REASONS",
    "CREDENTIALS_PLAINTEXT",
    "CREDENTIALS_REDACTED",
    "CREDENTIALS_MODES",
    "CREDENTIAL_PLACEHOLDER",
    "CompatibilityVerdict",
    "parse_version",
    "evaluate_compatibility",
    "SectionRecord",
    "build_manifest",
    "manifest_section_map",
]
