"""发布内置 Skill 的 Markdown 修订到 API 与 Worker 共用的文件存储。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile

import yaml

from app.exceptions import BadRequestException, ConflictException, NotFoundException
from services.ai_runtime.workspace_paths import storage_root


MAX_MARKDOWN_BYTES = 256 * 1024
_VERSION = re.compile(r'[a-f0-9]{64}')
_PACKAGE_NAME = re.compile(r'[a-zA-Z0-9_-]+')
_FRONTMATTER = re.compile(r'\A---[ \t]*\n(.*?)^---[ \t]*(?:\n|$)(.*)\Z', re.M | re.S)


def _root() -> Path:
    return storage_root() / '.runtime' / 'builtin_skill_markdown'


def read_publications() -> tuple[tuple[str, str, str], ...]:
    """一次读取原子发布索引，供解析器缓存键和加载使用。"""
    try:
        data = json.loads((_root() / 'current.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return ()
    return tuple(sorted((name, item['base_revision'], item['version']) for name, item in data.items()))


def published_skill_file(name: str, version: str) -> Path:
    if not _PACKAGE_NAME.fullmatch(name) or not _VERSION.fullmatch(version):
        raise ValueError('内置 Skill 发布索引无效')
    return _root() / 'versions' / version / name / 'SKILL.md'


def _markdown_path(path: str) -> PurePosixPath:
    parts = path.split('/')
    if (
        not path or '\\' in path or ':' in path or '\x00' in path
        or any(not part or part.startswith('.') for part in parts)
        or PurePosixPath(path).suffix.lower() != '.md'
    ):
        raise BadRequestException('仅可访问 Skill 包内已有的 Markdown 文件')
    return PurePosixPath(path)


def _markdown_file(root: Path, path: str) -> Path:
    relative = _markdown_path(path)
    target = root
    for part in relative.parts:
        target = target / part
        if target.is_symlink():
            raise BadRequestException('Skill Markdown 不允许符号链接')
    if not target.is_file():
        raise NotFoundException('Skill Markdown', path)
    return target


def list_markdown(skill_md: Path) -> list[str]:
    from services.ai_runtime.skill_packages import _skill_revision_files

    root = skill_md.parent
    files = []
    for item in _skill_revision_files(root):
        relative = item.relative_to(root).as_posix()
        try:
            _markdown_path(relative)
        except BadRequestException:
            continue
        files.append(relative)
    return sorted(files, key=lambda path: (path != 'SKILL.md', path))


def read_markdown(skill_md: Path, path: str) -> dict[str, str]:
    target = _markdown_file(skill_md.parent, path)
    try:
        content = target.read_text(encoding='utf-8-sig')
    except UnicodeDecodeError as exc:
        raise BadRequestException('请使用 UTF-8 编码的 Markdown 文件') from exc
    return {'path': path, 'content': content, 'revision': _content_revision(content)}


def _content_revision(content: str) -> str:
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def _frontmatter(content: str) -> tuple[dict, str]:
    match = _FRONTMATTER.fullmatch(content)
    if not match:
        raise BadRequestException('SKILL.md 须保留开头的 YAML 元数据和正文')
    try:
        metadata = yaml.safe_load(match[1])
    except yaml.YAMLError as exc:
        raise BadRequestException('SKILL.md 的 YAML 元数据格式无效') from exc
    if not isinstance(metadata, dict):
        raise BadRequestException('SKILL.md 的 YAML 元数据须为键值映射')
    return metadata, match[2]


def _validate_content(path: str, previous: str, content: str) -> None:
    if '\x00' in content or len(content.encode('utf-8')) > MAX_MARKDOWN_BYTES:
        raise BadRequestException('Markdown 文件须为有效文本，大小不超过 256 KiB')
    if path == 'SKILL.md':
        old_meta, _ = _frontmatter(previous)
        meta, body = _frontmatter(content)
        description = meta.pop('description', None)
        old_meta.pop('description', None)
        if meta != old_meta:
            raise BadRequestException('SKILL.md 可编辑正文和 description，请保留其他 YAML 元数据')
        if not isinstance(description, str) or not description.strip() or not body.strip():
            raise BadRequestException('请保留非空的 description 和 Skill 正文')


def publish_markdown(base_skill_md: Path, path: str, content: str, expected_revision: str, user_id: int) -> dict[str, str]:
    from services.ai_runtime.asset_index import _atomic_write_json
    from services.ai_runtime.skill_assets import _file_lock
    from services.ai_runtime.skill_packages import skill_package_revision

    publication_root = _root()
    index_path = publication_root / 'current.json'
    name = base_skill_md.parent.name
    content = content.replace('\r\n', '\n').replace('\r', '\n')
    with _file_lock(publication_root / '.write.lock'):
        index = json.loads(index_path.read_text(encoding='utf-8')) if index_path.is_file() else {}
        base_revision = skill_package_revision(base_skill_md)
        publication = index.get(name)
        current = base_skill_md
        if publication and publication['base_revision'] == base_revision:
            current = published_skill_file(name, publication['version'])
        previous = read_markdown(current, path)
        if previous['revision'] != expected_revision:
            raise ConflictException('该 Markdown 已被修改，请重新打开文件后再保存')
        _validate_content(path, previous['content'], content)
        if content == previous['content']:
            return previous

        # 先完成完整的新包，再一次切换索引。仍在运行的快照可继续读取旧包。
        versions = publication_root / 'versions'
        versions.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=versions) as staging:
            staged_package = Path(staging) / name
            skill_package_revision(current)  # 拷贝前确认无符号链接
            shutil.copytree(current.parent, staged_package)
            _markdown_file(staged_package, path).write_bytes(content.encode('utf-8'))
            version = skill_package_revision(staged_package / 'SKILL.md').removeprefix('sha256:')
            target = published_skill_file(name, version).parent
            if not target.is_dir():
                target.parent.mkdir(exist_ok=True)
                os.replace(staged_package, target)
        index[name] = {'base_revision': base_revision, 'version': version, 'updated_by': user_id}
        _atomic_write_json(index_path, index)
        return read_markdown(published_skill_file(name, version), path)
