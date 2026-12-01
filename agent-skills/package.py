#!/usr/bin/env python3
"""从同一版本与兼容声明生成企业版中英文 Skill 套件。"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

from compatibility import metadata, declaration

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT.parent.parent / "ontomato/agent-skills"
PUBLIC_AGENT_BUILDER = "packages/workbench-server/resources/runtime-skills/ontomato-agent-builder"


def assembly():
    """正文或脚本归公共仓的技能。base 是整目录取用的公共目录，files 是补入的文件（包内路径 → 来源）；
    语言目录里的企业文件最后覆盖。heading 为真时，企业 SKILL.md 只给 frontmatter 和标题，后接公共 SKILL.md 标题之后的全部正文。"""
    return {
        "ontomato-app-builder": {"base": PUBLIC / "ontomato-app-builder",
                                 "files": {"scripts/identity.mjs": ROOT / "app-builder-identity.mjs"}},
        "ontomato-analyst": {"base": PUBLIC / "ontomato-analyst",
                             "files": {"login.mjs": ROOT / "analyst-login.mjs"}, "heading": True},
        "ontomato-domain-config": {"files": {
            "scripts/domain-config.mjs": ROOT / "standalone/ontomato-domain-config/scripts/domain-config.mjs",
        }},
        "ontomato-ontomap-builder": {"files": {"client.mjs": PUBLIC / "ontomato-ontomap-builder/client.mjs"}},
        "ontology-query": {"base": PUBLIC / "ontology-query"},
        "data-retrieval": {"base": PUBLIC / "data-retrieval"},
        "ontomato-process-admin": {"files": {
            "references/praxis-helpers.md": PUBLIC / "ontomato-process-admin/references/praxis-helpers.md",
        }},
        # The page skill published by the workbench server: same script and references, language entry only.
        "ontomato-agent-builder": {"base": PUBLIC.parent / PUBLIC_AGENT_BUILDER},
    }


def tree(directory):
    if not directory.exists():
        return {}
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in directory.rglob('*') if p.is_file() and '__pycache__' not in p.parts}


def title_end(text):
    return text.index('\n', text.index('\n# ') + 1)


def skill_files(skill, *, release, commit, public):
    files = tree(skill)
    rule = assembly().get(skill.name)
    if not rule:
        return files
    assembled = {}
    if "base" in rule:
        # 直接读 SKILL.md：公共检出缺失时报错，而不是装出缺正文的包。
        public_skill = (rule["base"] / "SKILL.md").read_text()
        assembled = tree(rule["base"])
        if rule.get("heading") and "SKILL.md" in files:
            files["SKILL.md"] = (files["SKILL.md"].decode().rstrip('\n') + public_skill[title_end(public_skill):]).encode()
    assembled.update({name: source.read_bytes() for name, source in rule.get("files", {}).items()})
    assembled.update(files)
    if skill.name == "ontomato-app-builder":
        header, body = assembled["SKILL.md"].decode().split("\n---\n", 1)
        fields = {"version": release["version"], "public-revision": public, "enterprise-revision": commit}
        version_fields = "\n".join(f"  {name}: {json.dumps(value)}" for name, value in fields.items())
        assembled["SKILL.md"] = f"{header}\nmetadata:\n{version_fields}\n---\n{body}".encode()
    return assembled


def package(output, commit, public):
    release = metadata()
    output.mkdir(parents=True, exist_ok=False)
    for language in ("zh", "en"):
        with zipfile.ZipFile(output / f"ontomato-enterprise-skills-{release['version']}-{language}.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            names = {p.name for p in (ROOT / language).iterdir() if p.is_dir()}
            names.update(name for name, rule in assembly().items() if "base" in rule)
            for skill in sorted((ROOT / language) / name for name in names):
                files = skill_files(skill, release=release, commit=commit, public=public)
                files["COMPATIBILITY.md"] = declaration(release, skill.name, language).encode()
                text = files["SKILL.md"].decode()
                end = title_end(text)
                link = "版本与适用范围" if language == "zh" else "Version and compatibility"
                text = text[:end] + f"\n\n[{link}](COMPATIBILITY.md)" + text[end:]
                files["SKILL.md"] = text.encode()
                for name, content in sorted(files.items()):
                    info = zipfile.ZipInfo(f"{skill.name}/{name}")
                    info.external_attr = 0o100644 << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, content)
    files = {p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(output.iterdir())}
    (output / "release.json").write_text(json.dumps({"component": "skills", "version": release["version"],
        "commit": commit, "public": public, "application": release["application"], "files": files}, ensure_ascii=False, indent=2) + '\n')
    (output / "SHA256SUMS").write_text(''.join(f"{v['sha256']}  {k}\n" for k, v in files.items()))


def committed(repository, paths):
    """入包源码必须是已提交的内容，产物才能按记录的提交追溯；未跟踪文件也算未提交。"""
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all", "--", *paths], cwd=repository, text=True):
        raise SystemExit(f"{repository} 有未提交的 Skill 源码：{', '.join(paths)}")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    package(args.output.resolve(), committed(ROOT.parent, ("agent-skills",)),
            committed(PUBLIC.parent, ("agent-skills", PUBLIC_AGENT_BUILDER)))
