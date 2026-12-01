"""Skill 版本的支持范围；包内留快照，发布页声明可单独更新。"""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent


def metadata(version=None):
    version = version or json.loads((ROOT / "release.json").read_text())["version"]
    application = json.loads((ROOT / "compatibility.json").read_text())[version]
    for value in (version, application["min"], application["max"]):
        if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value):
            raise ValueError("Skill 版本及已确认支持范围必须明确到 x.y.z")
    if tuple(map(int, application["max"].split('.'))) < tuple(map(int, application["min"].split('.'))):
        raise ValueError("支持上限低于下限")
    return {"version": version, "application": application}


def declaration(release, skill, language, *, snapshot=True):
    minimum, maximum = release["application"]["min"], release["application"]["max"]
    if language == "zh":
        subject = "应用源码工作区" if skill == "ontomato-adapter-builder" else "应用"
        note = "本文件是发布时快照，最新支持范围见对应版本的发布页 `COMPATIBILITY.md`。" if snapshot else "适配器开发 Skill 的范围指应用源码版本；其他 Skill 指应用版本。"
        return (f"# 版本与适用范围\n\nSkill 套件：{release['version']}。支持{subject}：{minimum} 至 {maximum}（含）。\n\n"
                f"{note}范围外尚未确认；仅更新支持范围不改变 Skill 版本。\n")
    subject = "application source workspace" if skill == "ontomato-adapter-builder" else "application"
    note = "This is a release-time snapshot; see `COMPATIBILITY.md` on the release page for the current range." if snapshot else "For adapter-builder this range refers to application source versions; for other Skills it refers to application versions."
    return (f"# Version and compatibility\n\nSkill suite: {release['version']}. Supported {subject}: {minimum} through {maximum} (inclusive).\n\n"
            f"{note} Versions outside this range are unconfirmed. Updating the range alone does not change the Skill version.\n")
