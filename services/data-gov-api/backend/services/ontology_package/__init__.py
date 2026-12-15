"""本体迁移包（DataGov Ontology Package）。

把「本体模型 + 字段映射 + 数据映射 + 数据源配置（含文件型数据源原件）」打成一个
版本化、可校验、向上向下兼容的标准包，用于**内外网迁移与拷贝**。

包里**不含**知识资产、问数语义、业务问题、运行记录——只装本体。

模块划分：

- :mod:`.contract`   —— 格式标准（契约标识/版本/分区/兼容判定/清单构造），单一事实源
- :mod:`.refs`       —— 内部整数 id ↔ 包内稳定引用（``datasource_ref``）的双向改写
- :mod:`.credentials`—— 凭据归档（明文 / 脱敏）与按 JSON 路径回填
- :mod:`.crypto`     —— 包加密信封（PBKDF2 + AES-256-GCM，带自描述头部）
- :mod:`.exporter`   —— 导出
- :mod:`.importer`   —— 导入（只新建项目，原子事务）
"""

from services.ontology_package.contract import (
    CONTRACT_ID,
    CONTRACT_VERSION,
    CREDENTIALS_PLAINTEXT,
    CREDENTIALS_REDACTED,
    ENCRYPTED_PACKAGE_EXTENSION,
    FORMAT_VERSION,
    MIN_READER_VERSION,
    PACKAGE_EXTENSION,
    READER_VERSION,
    evaluate_compatibility,
)
from services.ontology_package.crypto import (
    PackageCryptoError,
    decrypt_package,
    encrypt_package,
    is_encrypted_package,
    probe_package,
)
from services.ontology_package.exporter import (
    ExportOptions,
    ExportResult,
    export_ontology_package,
)
from services.ontology_package.importer import (
    ImportOptions,
    ImportResult,
    PackageImportError,
    import_ontology_package,
    compile_imported_mapping_rules,
    inspect_ontology_package,
    open_package,
)

__all__ = [
    "CONTRACT_ID",
    "CONTRACT_VERSION",
    "FORMAT_VERSION",
    "MIN_READER_VERSION",
    "READER_VERSION",
    "PACKAGE_EXTENSION",
    "ENCRYPTED_PACKAGE_EXTENSION",
    "CREDENTIALS_PLAINTEXT",
    "CREDENTIALS_REDACTED",
    "evaluate_compatibility",
    "PackageCryptoError",
    "encrypt_package",
    "decrypt_package",
    "is_encrypted_package",
    "probe_package",
    "ExportOptions",
    "ExportResult",
    "export_ontology_package",
    "ImportOptions",
    "ImportResult",
    "PackageImportError",
    "import_ontology_package",
    "compile_imported_mapping_rules",
    "inspect_ontology_package",
    "open_package",
]
