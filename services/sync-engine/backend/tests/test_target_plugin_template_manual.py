"""目标插件公共模板 ZIP 必须带上《插件开发培训手册》。

正本在 ``docs/training/``，由 ``scripts/sync-plugin-template-manual.py`` 同步到
``plugin_templates/target_sink_basic/``（本服务的镜像构建上下文只有
``data-sync-service/backend``，手册必须随模板目录进镜像）。
"""
import io
import zipfile
from pathlib import Path

from app.targets.package_service import TargetPluginPackageService


MANUAL_NAME = "插件开发培训手册.md"
TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "plugin_templates" / "target_sink_basic"


def test_target_template_dir_contains_manual_copy():
    copy_path = TEMPLATE_DIR / MANUAL_NAME
    assert copy_path.is_file(), (
        f"模板目录缺少手册副本：{copy_path}\n"
        "请运行：python scripts/sync-plugin-template-manual.py"
    )


def test_target_template_zip_contains_manual():
    archive_bytes = TargetPluginPackageService(
        Path(__file__).resolve().parents[1] / "storage" / "target_plugins"
    ).build_public_template_archive()
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        names = archive.namelist()

    assert MANUAL_NAME in names, f"目标插件模板 ZIP 缺少手册：{names}"
    # 手册放在 ZIP 根目录，不塞进插件目录 —— 避免被学员误打进自己交付的插件包。
    assert f"custom_target/{MANUAL_NAME}" not in names
    assert "custom_target/plugin.json" in names
