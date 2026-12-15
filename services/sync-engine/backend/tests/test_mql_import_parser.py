"""MQL 导入 parser 单元测试。"""
from app.mql_import.parser import (
    classify_statement,
    extract_statements,
    is_readonly_statement,
    sort_statements,
    stage_summary,
)


def test_extract_statements_splits_on_semicolon_and_drops_comments():
    text = (
        "create class if not exists /sales() with autosearch=true;\n"
        "-- 这是注释行\n"
        "create class if not exists /sales/customer(f1 varchar \"f1\") with core='memory';\n"
        "\n"
        "insert into /sales/customer(id, f1) values('sales_customer:1','a');\n"
    )
    statements = extract_statements(text)
    assert len(statements) == 3
    assert "create class if not exists /sales()" in statements[0]
    assert "create class if not exists /sales/customer" in statements[1]
    assert "insert into /sales/customer" in statements[2]


def test_classify_statement_recognizes_each_stage():
    cases = [
        ("create class if not exists /sales() with autosearch=true", "namespace"),
        ("create class if not exists /sales/customer(f1 varchar \"f1\") with core='memory'", "class"),
        ("alter class /sales/customer add column level int", "alter"),
        ("create edge type sales.belongsto 'desc'", "edge"),
        ("insert into /sales/customer(id, f1) values('sales_customer:1','a')", "object"),
        ("create ('sales_customer:1')-[:belongsto]->('sales_region:1')", "relation"),
        ("drop class if exists /sales/customer", "other"),
        ("delete from /sales/customer with version", "other"),
    ]
    for statement, expected in cases:
        assert classify_statement(statement) == expected, statement


def test_sort_statements_orders_structure_before_data():
    # 乱序输入：数据语句在前，结构语句在后
    statements = [
        "insert into /sales/customer(id, f1) values('sales_customer:1','a')",
        "create ('sales_customer:1')-[:belongsto]->('sales_region:1')",
        "create class if not exists /sales() with autosearch=true",
        "create class if not exists /sales/customer(f1 varchar \"f1\") with core='memory'",
        "create edge type sales.belongsto 'desc'",
        "alter class /sales/customer add column level int",
    ]
    sorted_statements = sort_statements(statements)
    stages = [item.stage for item in sorted_statements]
    assert stages == ["namespace", "class", "alter", "edge", "object", "relation"]


def test_sort_statements_keeps_relative_order_within_stage():
    statements = [
        "insert into /sales/customer(id) values('sales_customer:2')",
        "insert into /sales/customer(id) values('sales_customer:1')",
    ]
    sorted_statements = sort_statements(statements)
    assert [item.text for item in sorted_statements] == statements


def test_stage_summary_counts_each_stage():
    from app.mql_import.parser import MQLStatement
    items = [
        MQLStatement("namespace", "n", 0),
        MQLStatement("class", "c1", 1),
        MQLStatement("class", "c2", 2),
        MQLStatement("object", "o1", 3),
    ]
    summary = stage_summary(items)
    assert summary == {"namespace": 1, "class": 2, "object": 1}


def test_extract_statements_handles_empty_text():
    assert extract_statements("") == []
    assert extract_statements("   -- 只有注释\n") == []


def test_is_readonly_statement_recognizes_select_and_match():
    assert is_readonly_statement("select * from /sales/customer")
    assert is_readonly_statement('match("a")-[*1]->() with attr=(id,name)')
    assert not is_readonly_statement("insert into /sales/customer(id) values('1')")
    assert not is_readonly_statement("create class if not exists /sales()")


def test_extract_statements_strips_utf8_bom():
    # 导出文件可能带 UTF-8 BOM，BOM 会破坏首条语句的阶段识别（namespace → other）。
    text = (
        "\ufeffcreate class if not exists /sales() with autosearch=true;\n"
        "create class if not exists /sales/customer(f1 varchar) with core='memory';\n"
    )
    statements = extract_statements(text)
    assert len(statements) == 2
    assert classify_statement(statements[0]) == "namespace"
    assert classify_statement(statements[1]) == "class"
