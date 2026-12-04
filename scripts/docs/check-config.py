#!/usr/bin/env python3
"""Report documented deployment keys and source settings that have drifted apart."""

from collections import defaultdict
from pathlib import Path
import os
import re

from markdown_it import MarkdownIt
import yaml

REFERENCE = Path("docs/zh/deployment/configuration.md")
ENV_NAME = r"[A-Z_][A-Z0-9_]*"
ENV_ASSIGNMENT = re.compile(rf"^\s*(?:#\s*)?(?:export\s+)?({ENV_NAME})\s*=", re.MULTILINE)
INTERPOLATION = re.compile(rf"(?<!\$)\$\{{({ENV_NAME})(?=[:+?\-}}])")
COMPOSE_VARIABLE = re.compile(rf"(?<!\$)\$({ENV_NAME})\b")
DOC_KEY = re.compile(rf"({ENV_NAME}|[A-Za-z][\w-]*(?:\.[\w-]+)+)(?:=.*)?")
APP_ENV_READ = re.compile(rf"""\b(?:(?:process\.)?env\.({ENV_NAME})|(?:read|jsonSetting)\(["']({ENV_NAME})["']\))""", re.ASCII)
JAVA_ENV_READ = re.compile(rf'\bSystem\.getenv\("({ENV_NAME})"\)')
JAVA_ENV_DECLARATION = re.compile(
    rf'\bString (?:ENV_[A-Z0-9_]+|[A-Z0-9_]+_ENV)\s*=\s*"({ENV_NAME})"'
)
APP_ENV_DECLARATION = re.compile(rf"^\s+({ENV_NAME}): ", re.MULTILINE)
MARKDOWN = MarkdownIt("commonmark").enable("table")


def leaves(value, prefix=""):
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            yield from leaves(child, path)
    elif isinstance(value, list):
        for child in value:
            yield from leaves(child, prefix)
    else:
        yield prefix, value


def compose_keys(path):
    compose = yaml.safe_load(path.read_text(encoding="utf-8"))
    for _, value in leaves(compose):
        if isinstance(value, str):
            yield from INTERPOLATION.findall(value)
            yield from COMPOSE_VARIABLE.findall(value)

    # Compose forwards bare variables from the calling environment.
    for service in compose["services"].values():
        environment = service.get("environment", {})
        if isinstance(environment, list):
            yield from (entry for entry in environment if re.fullmatch(ENV_NAME, entry))
        else:
            yield from (key for key, value in environment.items() if value is None)


def application_yaml_keys(path):
    with path.open(encoding="utf-8") as source:
        for config in yaml.safe_load_all(source):
            for key, value in leaves(config):
                if key:
                    yield key
                if isinstance(value, str):
                    yield from INTERPOLATION.findall(value)


def application_env_keys(path):
    text = path.read_text(encoding="utf-8")
    yield from (member or argument for member, argument in APP_ENV_READ.findall(text))
    yield from APP_ENV_DECLARATION.findall(text)


def source_keys():
    sources = defaultdict(set)

    def add(path, keys):
        for key in keys:
            sources[key].add(str(path))

    for path in (Path("deploy/.env.example"), *Path("apps").glob("*/.env.example")):
        add(path, ENV_ASSIGNMENT.findall(path.read_text(encoding="utf-8")))

    for path in Path("deploy").rglob("*compose*.y*ml"):
        add(path, compose_keys(path))

    for directory in (Path("apps"), Path("packages")):
        for config_dir in ("conf-defaults", "src/main/resources"):
            for path in directory.glob(f"*/{config_dir}/application*.y*ml"):
                add(path, application_yaml_keys(path))

    app_env_files = [
        Path("apps/praxis/src/config.ts"),
        Path("apps/agent-runtime/src/application.ts"),
        Path("apps/agent-runtime/src/database.ts"),
        *Path("packages/workbench-server/src/config").glob("*.ts"),
    ]
    for path in app_env_files:
        add(path, application_env_keys(path))

    java = Path("packages/data-engine-core/src/main/java")
    for path in java.rglob("*.java"):
        text = path.read_text(encoding="utf-8")
        add(path, JAVA_ENV_READ.findall(text))
        add(path, JAVA_ENV_DECLARATION.findall(text))

    return sources


def documented_keys():
    for token in MARKDOWN.parse(REFERENCE.read_text(encoding="utf-8")):
        for child in token.children or []:
            if child.type == "code_inline":
                match = DOC_KEY.fullmatch(child.content)
                if match:
                    yield match[1]


def main():
    sources = source_keys()
    documented = set(documented_keys())
    missing = sorted(sources.keys() - documented)
    extra = sorted(documented - sources.keys())
    lines = ["### Configuration reference drift", "",
             f"Reference: `{REFERENCE}`", "",
             f"**Missing from the reference ({len(missing)})**", ""]
    lines.extend(f"- `{key}` ({', '.join(sorted(sources[key]))})" for key in missing)
    lines.extend(["", f"**In the reference but absent from the scanned sources ({len(extra)})**", ""])
    lines.extend(f"- `{key}`" for key in extra)
    report = "\n".join(lines) + "\n"
    print(report, end="")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        if missing or extra:
            print(f"::notice title=Configuration reference drift::"
                  f"{len(missing)} missing, {len(extra)} extra. See the job summary for keys and sources.")
        with open(summary, "a", encoding="utf-8") as output:
            output.write(report)


if __name__ == "__main__":
    main()
