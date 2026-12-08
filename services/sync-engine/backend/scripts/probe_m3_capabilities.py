#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M3/ONN 目标「结构增删改」能力矩阵探测脚本（自包含，仅依赖 httpx）。

固化 2026-09-07 对 `dataagent-demo-test001.uino.cn:8080` 的实测结论，
防止后续重复手测 M3 的 rename / drop column / 类型变更 / drop class 等边界。

结论事实源见 `docs/integration/m3-capability-matrix.md`。
本脚本逐条断言矩阵，任何结论变化会显式 FAIL，最后清理测试命名空间。

用法：
    python probe_m3_capabilities.py
    M3_ENDPOINT=https://host:port M3_COMPANY=wecise M3_USER=admin M3_PASSWORD=admin \
        python probe_m3_capabilities.py
"""
from __future__ import annotations

import base64
import os
import sys

import httpx

ENDPOINT = os.environ.get("M3_ENDPOINT", "https://dataagent-demo-test001.uino.cn:8080").rstrip("/")
COMPANY = os.environ.get("M3_COMPANY", "wecise")
USER = os.environ.get("M3_USER", "admin")
PASSWORD = os.environ.get("M3_PASSWORD", "admin")
NS = os.environ.get("M3_PROBE_NS", "dshprobe")

AUTH = "Basic " + base64.b64encode(f"{COMPANY}.{USER}:{PASSWORD}".encode("utf-8")).decode("ascii")

client = httpx.Client(verify=False, timeout=40.0)


def mql(stmt: str):
    r = client.post(
        f"{ENDPOINT}/mxobject/mql",
        headers={"Authorization": AUTH},
        data={"mql": stmt, "meta": "true"},
    )
    try:
        j = r.json()
    except Exception:
        j = {"_raw": r.text[:300]}
    return r.status_code, j.get("status"), j.get("message")


def mql_ok(stmt: str) -> bool:
    code, status, _msg = mql(stmt)
    return code == 200 and status == "ok"


def readback(ns: str) -> dict[str, list[str]]:
    r = client.get(
        f"{ENDPOINT}/mxobject/schema/class/list",
        headers={"Authorization": AUTH},
        params={"id": f"/{ns}"},
    )
    j = r.json()
    rows = j.get("message") or []
    out: dict[str, list[str]] = {}
    for row in rows:
        if isinstance(row, dict):
            out[str(row.get("name") or "")] = [
                str(f.get("name") or "")
                for f in (row.get("fieldsObj") or row.get("fields") or [])
                if isinstance(f, dict) and f.get("name")
            ]
    return out


def select(cls: str) -> dict:
    r = client.post(
        f"{ENDPOINT}/mxobject/mql",
        headers={"Authorization": AUTH},
        data={"mql": f"select * from {cls}", "meta": "true"},
    )
    return r.json()


results: list[tuple[str, bool, str]] = []


def expect(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def field_names(ns: str, cls: str) -> list[str]:
    return readback(ns).get(f"/{ns}/{cls}", [])


def cleanup() -> None:
    for cls in ["c1", "zk1", "zk3", "zk4", "c2", "c3"]:
        try:
            mql(f"delete from /{NS}/{cls} with version")
            mql(f"drop class if exists /{NS}/{cls}")
        except Exception:
            pass
    for edge in ["e1"]:
        try:
            mql(f"drop edge type {NS}.{edge}")
        except Exception:
            pass
    try:
        mql(f"drop class if exists /{NS}")
    except Exception:
        pass


def main() -> int:
    print(f"M3 能力矩阵探测：{ENDPOINT}  namespace={NS}\n")
    try:
        # 1. 建命名空间 + 建类（display != name，避免命名歧义）
        expect("create namespace", mql_ok(
            f"create class if not exists /{NS}() with autosearch=true, version=false, "
            f"key=manu, alias='{NS}', nickname='{NS}', namespace='{NS}'"
        ))
        expect("create class", mql_ok(
            f"create class if not exists /{NS}/zk1(fielda varchar \"字段A\", fieldb int \"字段B\") "
            f"with core='memory', autosearch=true, version=false, key=manu, alias='zk1', "
            f"nickname='{NS}_zk1', namespace='{NS}'"
        ))
        zk1_fields = field_names(NS, "zk1")
        expect("create 字段名原样保留", "fielda" in zk1_fields and "fieldb" in zk1_fields, f"{zk1_fields}")

        # 2. 对象数据 upsert
        expect("insert object (upsert)", mql_ok(
            f"insert into /{NS}/zk1(id, fielda, fieldb) values('{NS}_zk1:1','a',2)"
        ))

        # 3. add column
        expect("add column", mql_ok(f"alter class /{NS}/zk1 add column f3 varchar \"f3\""))
        expect("add column 回读", "f3" in field_names(NS, "zk1"))

        # 4. rename column —— 支持且数据保留（关键纠偏点）
        expect("rename column", mql_ok(f"alter class /{NS}/zk1 rename fielda fielda2"))
        zk1_fields = field_names(NS, "zk1")
        expect("rename 后字段名", "fielda2" in zk1_fields and "fielda" not in zk1_fields, f"{zk1_fields}")
        rows = select(f"/{NS}/zk1").get("message") or []
        renamed_value = rows[0].get("fielda2") if rows else None
        expect("rename 后数据保留", renamed_value == "a", f"fielda2={renamed_value!r}")

        # 5. drop column —— 支持（丢该列数据）
        expect("drop column", mql_ok(f"alter class /{NS}/zk1 drop column fieldb"))
        expect("drop 后字段消失", "fieldb" not in field_names(NS, "zk1"))

        # 6. 类型变更 —— 不支持（modify/change 语法未开放）
        code, status, _ = mql(f"alter class /{NS}/zk1 modify column f3 int")
        expect("modify column 类型变更不支持", not (code == 200 and status == "ok"))

        # 7. 删类：空类直接删；有数据类需先清空
        expect("create 空类", mql_ok(
            f"create class if not exists /{NS}/c2(f1 varchar \"f1\") with core='memory', "
            f"autosearch=true, version=false, key=manu, alias='c2', nickname='{NS}_c2', namespace='{NS}'"
        ))
        expect("drop 空类", mql_ok(f"drop class if exists /{NS}/c2"))
        expect("create 有数据类", mql_ok(
            f"create class if not exists /{NS}/c3(f1 varchar \"f1\") with core='memory', "
            f"autosearch=true, version=false, key=manu, alias='c3', nickname='{NS}_c3', namespace='{NS}'"
        ))
        mql(f"insert into /{NS}/c3(id, f1) values('{NS}_c3:1','x')")
        code, status, _ = mql(f"drop class if exists /{NS}/c3")
        expect("drop 有数据类直接删被拒", not (code == 200 and status == "ok"))
        expect("清空后 drop 类", mql_ok(f"delete from /{NS}/c3 with version") and mql_ok(f"drop class if exists /{NS}/c3"))

        # 8. 关系类型 + 关系数据
        expect("create edge type", mql_ok(f"create edge type {NS}.e1 'desc'"))
        expect("create edge data", mql_ok(f"create ('{NS}_zk1:1')-[:e1]->('{NS}_zk1:1')"))
        expect("drop edge type", mql_ok(f"drop edge type {NS}.e1"))

        # 9. 类重命名 —— 不支持（rename 只接受字段）
        code, status, _ = mql(f"alter class /{NS}/zk1 rename /{NS}/zk1x")
        expect("rename class 不支持", not (code == 200 and status == "ok"))

        # 10. 对象删除
        expect("delete object", mql_ok(f"delete from /{NS}/zk1 where id='{NS}_zk1:1'"))
    finally:
        cleanup()

    failed = [r for r in results if not r[1]]
    print(f"\n汇总：{len(results)} 项，通过 {len(results) - len(failed)}，失败 {len(failed)}")
    for name, _ok, detail in failed:
        print(f"  FAIL: {name} {detail}")
    client.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
