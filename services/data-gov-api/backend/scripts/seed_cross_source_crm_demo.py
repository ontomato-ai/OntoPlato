"""Seed a PostgreSQL downstream CRM domain from the read-only MySQL demo."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import aiomysql
import asyncpg


TARGET_DATABASE = "crm_demo_pg"
TARGET_SCHEMA = "crm_ext"
BATCH_ID = "crm-demo-pg-v1"
MONEY_QUANTUM = Decimal("0.01")

REGION_CODES = {
    "北京": "110000",
    "上海": "310000",
    "江苏": "320000",
    "浙江": "330000",
    "福建": "350000",
    "山东": "370000",
    "广东": "440000",
    "四川": "510000",
    "山西": "140000",
}

DDL = """
CREATE SCHEMA IF NOT EXISTS crm_ext;

CREATE TABLE IF NOT EXISTS crm_ext.synthetic_batch (
    batch_id text PRIMARY KEY,
    source_system text NOT NULL,
    source_database text NOT NULL,
    source_snapshot_sha256 char(64) NOT NULL,
    generated_at timestamptz NOT NULL,
    description text NOT NULL,
    source_row_counts jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS crm_ext.customer_external_profile (
    profile_code text PRIMARY KEY,
    batch_id text NOT NULL REFERENCES crm_ext.synthetic_batch(batch_id),
    customer_code text NOT NULL UNIQUE,
    customer_name text NOT NULL,
    customer_type text NOT NULL,
    registration_no text NOT NULL UNIQUE,
    province text,
    city text,
    region_code char(6),
    risk_level text NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH')),
    credit_limit numeric(14, 2) NOT NULL CHECK (credit_limit >= 0),
    profile_updated_at date NOT NULL,
    is_synthetic boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS crm_ext.ar_invoice (
    invoice_code text PRIMARY KEY,
    batch_id text NOT NULL REFERENCES crm_ext.synthetic_batch(batch_id),
    customer_code text NOT NULL,
    order_code text NOT NULL UNIQUE,
    contract_code text UNIQUE,
    product_code text NOT NULL,
    invoice_amount numeric(14, 2) NOT NULL CHECK (invoice_amount > 0),
    net_amount numeric(14, 2) NOT NULL CHECK (net_amount > 0),
    tax_amount numeric(14, 2) NOT NULL CHECK (tax_amount >= 0),
    tax_rate numeric(5, 4) NOT NULL CHECK (tax_rate >= 0 AND tax_rate <= 1),
    invoice_date date NOT NULL,
    due_date date NOT NULL CHECK (due_date >= invoice_date),
    invoice_status text NOT NULL CHECK (invoice_status IN ('PAID', 'PARTIALLY_PAID', 'OPEN')),
    outstanding_amount numeric(14, 2) NOT NULL CHECK (outstanding_amount >= 0),
    CHECK (net_amount + tax_amount = invoice_amount),
    CHECK (outstanding_amount <= invoice_amount)
);

CREATE TABLE IF NOT EXISTS crm_ext.payment_receipt (
    receipt_code text PRIMARY KEY,
    batch_id text NOT NULL REFERENCES crm_ext.synthetic_batch(batch_id),
    invoice_code text NOT NULL REFERENCES crm_ext.ar_invoice(invoice_code),
    customer_code text NOT NULL,
    order_code text NOT NULL,
    amount numeric(14, 2) NOT NULL CHECK (amount > 0),
    payment_date date NOT NULL,
    payment_method text NOT NULL CHECK (payment_method IN ('BANK_TRANSFER', 'CORPORATE_BANKING', 'CHECK')),
    transaction_ref text NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS crm_ext.fulfillment_record (
    fulfillment_code text PRIMARY KEY,
    batch_id text NOT NULL REFERENCES crm_ext.synthetic_batch(batch_id),
    customer_code text NOT NULL,
    order_code text NOT NULL UNIQUE,
    product_code text NOT NULL,
    fulfillment_type text NOT NULL CHECK (fulfillment_type IN ('SOFTWARE_DELIVERY', 'SERVICE_ACTIVATION', 'HARDWARE_SHIPMENT', 'CONSULTING_ENGAGEMENT')),
    quantity integer NOT NULL CHECK (quantity > 0),
    planned_delivery_date date NOT NULL,
    actual_completed_date date,
    fulfillment_status text NOT NULL CHECK (fulfillment_status IN ('COMPLETED', 'IN_PROGRESS', 'PLANNED')),
    CHECK (
        (fulfillment_status = 'COMPLETED' AND actual_completed_date IS NOT NULL)
        OR (fulfillment_status <> 'COMPLETED' AND actual_completed_date IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS crm_ext.service_ticket (
    ticket_code text PRIMARY KEY,
    batch_id text NOT NULL REFERENCES crm_ext.synthetic_batch(batch_id),
    fulfillment_code text NOT NULL REFERENCES crm_ext.fulfillment_record(fulfillment_code),
    customer_code text NOT NULL,
    order_code text NOT NULL,
    product_code text NOT NULL,
    issue_category text NOT NULL,
    priority text NOT NULL CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH')),
    ticket_status text NOT NULL CHECK (ticket_status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED')),
    opened_at timestamptz NOT NULL,
    resolved_at timestamptz,
    satisfaction_score smallint CHECK (satisfaction_score BETWEEN 1 AND 5),
    CHECK (
        (ticket_status = 'RESOLVED' AND resolved_at IS NOT NULL AND satisfaction_score IS NOT NULL)
        OR (ticket_status <> 'RESOLVED' AND resolved_at IS NULL AND satisfaction_score IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS ix_customer_external_profile_batch ON crm_ext.customer_external_profile(batch_id);
CREATE INDEX IF NOT EXISTS ix_ar_invoice_customer ON crm_ext.ar_invoice(customer_code);
CREATE INDEX IF NOT EXISTS ix_ar_invoice_contract ON crm_ext.ar_invoice(contract_code);
CREATE INDEX IF NOT EXISTS ix_payment_receipt_order ON crm_ext.payment_receipt(order_code);
CREATE INDEX IF NOT EXISTS ix_fulfillment_customer_product ON crm_ext.fulfillment_record(customer_code, product_code);
CREATE INDEX IF NOT EXISTS ix_service_ticket_order ON crm_ext.service_ticket(order_code);

COMMENT ON SCHEMA crm_ext IS 'Synthetic PostgreSQL downstream domain linked to the MySQL crm_demo source by business keys';
COMMENT ON TABLE crm_ext.customer_external_profile IS 'Synthetic external customer and credit profiles';
COMMENT ON TABLE crm_ext.ar_invoice IS 'Accounts receivable invoices linked to MySQL CRM orders and contracts';
COMMENT ON TABLE crm_ext.payment_receipt IS 'Payment receipts that close MySQL CRM order payment states';
COMMENT ON TABLE crm_ext.fulfillment_record IS 'Delivery and fulfillment records linked to MySQL CRM orders and products';
COMMENT ON TABLE crm_ext.service_ticket IS 'After-sales tickets linked to PostgreSQL fulfillment records and MySQL CRM business keys';
COMMENT ON COLUMN crm_ext.ar_invoice.customer_code IS 'External key to MySQL crm_customer.customer_code';
COMMENT ON COLUMN crm_ext.ar_invoice.order_code IS 'External key to MySQL crm_order.order_code';
COMMENT ON COLUMN crm_ext.ar_invoice.contract_code IS 'External key to MySQL crm_contract.contract_code when a contract exists';
COMMENT ON COLUMN crm_ext.fulfillment_record.product_code IS 'External key to MySQL crm_product.product_code';
"""


def _money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _row_map(rows: list[dict[str, Any]], key: str, label: str) -> dict[Any, dict[str, Any]]:
    result: dict[Any, dict[str, Any]] = {}
    for row in rows:
        value = row[key]
        if value in result:
            raise ValueError(f"duplicate {label}: {value}")
        result[value] = row
    return result


def validate_source(source: dict[str, list[dict[str, object]]]) -> None:
    required = {"customer_types", "customers", "products", "orders", "contracts"}
    missing = required.difference(source)
    if missing:
        raise ValueError(f"missing source collections: {sorted(missing)}")

    customer_types = _row_map(source["customer_types"], "id", "customer type id")
    customers = _row_map(source["customers"], "id", "customer id")
    products = _row_map(source["products"], "id", "product id")
    orders = _row_map(source["orders"], "id", "order id")
    contracts_by_order: dict[Any, dict[str, Any]] = {}

    _row_map(source["customers"], "customer_code", "customer code")
    _row_map(source["products"], "product_code", "product code")
    _row_map(source["orders"], "order_code", "order code")
    _row_map(source["contracts"], "contract_code", "contract code")

    for customer in customers.values():
        if customer["customer_type_id"] not in customer_types:
            raise ValueError(f"customer {customer['customer_code']} references unknown customer type")

    for order in orders.values():
        if order["customer_id"] not in customers:
            raise ValueError(f"order {order['order_code']} references unknown customer")
        if order["product_id"] not in products:
            raise ValueError(f"order {order['order_code']} references unknown product")
        if int(order["quantity"] or 0) <= 0:
            raise ValueError(f"order {order['order_code']} has invalid quantity")
        if _money(order["order_amount"]) <= 0:
            raise ValueError(f"order {order['order_code']} has invalid amount")
        if order["payment_status"] not in {"PAID", "DEPOSIT", "UNPAID"}:
            raise ValueError(f"order {order['order_code']} has unsupported payment status")
        if order["order_status"] not in {"COMPLETED", "ACTIVE", "PENDING"}:
            raise ValueError(f"order {order['order_code']} has unsupported order status")

    for contract in source["contracts"]:
        order_id = contract["order_id"]
        if order_id not in orders:
            raise ValueError(f"contract {contract['contract_code']} references unknown order")
        if order_id in contracts_by_order:
            raise ValueError(f"order {orders[order_id]['order_code']} has multiple contracts")
        order = orders[order_id]
        if contract["customer_id"] != order["customer_id"]:
            raise ValueError(f"contract {contract['contract_code']} customer does not match order")
        if _money(contract["contract_amount"]) != _money(order["order_amount"]):
            raise ValueError(f"contract amount does not match order {order['order_code']}")
        contracts_by_order[order_id] = contract


def _invoice_code(order_code: str) -> str:
    return f"INV{order_code[3:]}" if order_code.startswith("ORD") else f"INV-{order_code}"


def _derived_code(prefix: str, order_code: str) -> str:
    suffix = order_code[3:] if order_code.startswith("ORD") else f"-{order_code}"
    return f"{prefix}{suffix}"


def _tax_rate(category: str) -> Decimal:
    return Decimal("0.13") if category == "HARDWARE" else Decimal("0.06")


def _fulfillment_type(category: str) -> str:
    return {
        "SOFTWARE": "SOFTWARE_DELIVERY",
        "SERVICE": "SERVICE_ACTIVATION",
        "HARDWARE": "HARDWARE_SHIPMENT",
        "CONSULTING": "CONSULTING_ENGAGEMENT",
    }.get(category, "SERVICE_ACTIVATION")


def build_seed_rows(source: dict[str, list[dict[str, object]]]) -> dict[str, list[dict[str, object]]]:
    """Validate MySQL facts and return deterministic PostgreSQL rows."""
    validate_source(source)
    customer_types = _row_map(source["customer_types"], "id", "customer type id")
    customers = _row_map(source["customers"], "id", "customer id")
    products = _row_map(source["products"], "id", "product id")
    contracts_by_order = {row["order_id"]: row for row in source["contracts"]}

    profiles: list[dict[str, object]] = []
    invoices: list[dict[str, object]] = []
    payments: list[dict[str, object]] = []
    fulfillments: list[dict[str, object]] = []
    tickets: list[dict[str, object]] = []

    for customer in sorted(source["customers"], key=lambda row: int(row["id"])):
        customer_type = customer_types[customer["customer_type_id"]]
        type_code = str(customer_type["type_code"]).upper()
        type_name = str(customer_type["type_name"])
        if type_code in {"INDIVIDUAL", "PERSONAL"} or "个人" in type_name:
            continue
        annual_revenue = _money(customer.get("annual_revenue") or 0)
        credit_limit = min(max(_money(annual_revenue * Decimal("0.08")), Decimal("50000.00")), Decimal("2000000.00"))
        created_at = customer.get("created_at") or datetime(2024, 1, 1)
        created_date = created_at.date() if isinstance(created_at, datetime) else created_at
        credit_level = str(customer.get("credit_level") or "C").upper()
        profiles.append(
            {
                "profile_code": f"PROFILE-{int(customer['id']):04d}",
                "batch_id": BATCH_ID,
                "customer_code": customer["customer_code"],
                "customer_name": customer["company_name"],
                "customer_type": type_code,
                "registration_no": f"TEST{int(customer['id']):014d}",
                "province": customer.get("province"),
                "city": customer.get("city"),
                "region_code": REGION_CODES.get(str(customer.get("province") or "")),
                "risk_level": {"A": "LOW", "B": "MEDIUM"}.get(credit_level, "HIGH"),
                "credit_limit": credit_limit,
                "profile_updated_at": created_date + timedelta(days=90),
                "is_synthetic": True,
            }
        )

    payment_methods = ("BANK_TRANSFER", "CORPORATE_BANKING", "CHECK")
    for order in sorted(source["orders"], key=lambda row: int(row["id"])):
        customer = customers[order["customer_id"]]
        product = products[order["product_id"]]
        contract = contracts_by_order.get(order["id"])
        order_amount = _money(order["order_amount"])
        created_at = order["created_at"]
        order_date = created_at.date() if isinstance(created_at, datetime) else created_at
        invoice_date = order_date + timedelta(days=1)
        tax_rate = _tax_rate(str(product["category"]))
        net_amount = _money(order_amount / (Decimal("1") + tax_rate))
        tax_amount = order_amount - net_amount
        payment_status = str(order["payment_status"])
        paid_amount = Decimal("0.00")
        invoice_code = _invoice_code(str(order["order_code"]))

        payment_parts: list[Decimal] = []
        if payment_status == "PAID":
            if order_amount >= Decimal("200000.00"):
                first = _money(order_amount * Decimal("0.30"))
                payment_parts = [first, order_amount - first]
            else:
                payment_parts = [order_amount]
        elif payment_status == "DEPOSIT":
            payment_parts = [_money(order_amount * Decimal("0.30"))]

        for sequence, amount in enumerate(payment_parts, start=1):
            paid_amount += amount
            payment_date = invoice_date + timedelta(days=7 if sequence == 1 else 30)
            payments.append(
                {
                    "receipt_code": f"{_derived_code('RCPT', str(order['order_code']))}-{sequence:02d}",
                    "batch_id": BATCH_ID,
                    "invoice_code": invoice_code,
                    "customer_code": customer["customer_code"],
                    "order_code": order["order_code"],
                    "amount": amount,
                    "payment_date": payment_date,
                    "payment_method": payment_methods[(int(order["id"]) + sequence - 1) % len(payment_methods)],
                    "transaction_ref": f"SYN-{int(order['id']):06d}-{sequence:02d}",
                }
            )

        invoices.append(
            {
                "invoice_code": invoice_code,
                "batch_id": BATCH_ID,
                "customer_code": customer["customer_code"],
                "order_code": order["order_code"],
                "contract_code": contract["contract_code"] if contract else None,
                "product_code": product["product_code"],
                "invoice_amount": order_amount,
                "net_amount": net_amount,
                "tax_amount": tax_amount,
                "tax_rate": tax_rate,
                "invoice_date": invoice_date,
                "due_date": invoice_date + timedelta(days=30),
                "invoice_status": {"PAID": "PAID", "DEPOSIT": "PARTIALLY_PAID", "UNPAID": "OPEN"}[payment_status],
                "outstanding_amount": order_amount - paid_amount,
            }
        )

        order_status = str(order["order_status"])
        if order_status == "COMPLETED" or (order_status == "ACTIVE" and payment_status == "PAID"):
            fulfillment_status = "COMPLETED"
        elif order_status == "PENDING":
            fulfillment_status = "PLANNED"
        else:
            fulfillment_status = "IN_PROGRESS"
        planned_date = order.get("delivery_date") or (order_date + timedelta(days=30))
        fulfillment_code = _derived_code("FUL", str(order["order_code"]))
        actual_date = planned_date if fulfillment_status == "COMPLETED" else None
        fulfillments.append(
            {
                "fulfillment_code": fulfillment_code,
                "batch_id": BATCH_ID,
                "customer_code": customer["customer_code"],
                "order_code": order["order_code"],
                "product_code": product["product_code"],
                "fulfillment_type": _fulfillment_type(str(product["category"])),
                "quantity": int(order["quantity"]),
                "planned_delivery_date": planned_date,
                "actual_completed_date": actual_date,
                "fulfillment_status": fulfillment_status,
            }
        )

        if fulfillment_status != "PLANNED":
            status = {0: "OPEN", 1: "RESOLVED", 2: "IN_PROGRESS"}[int(order["id"]) % 3]
            opened_date = (actual_date or planned_date) + timedelta(days=7)
            opened_at = datetime.combine(opened_date, time(9, 30), tzinfo=timezone.utc)
            resolved_at = opened_at + timedelta(days=2) if status == "RESOLVED" else None
            tickets.append(
                {
                    "ticket_code": _derived_code("TKT", str(order["order_code"])),
                    "batch_id": BATCH_ID,
                    "fulfillment_code": fulfillment_code,
                    "customer_code": customer["customer_code"],
                    "order_code": order["order_code"],
                    "product_code": product["product_code"],
                    "issue_category": {
                        "SOFTWARE": "CONFIGURATION",
                        "SERVICE": "SERVICE_REQUEST",
                        "HARDWARE": "DEVICE_SUPPORT",
                        "CONSULTING": "DELIVERABLE_REVIEW",
                    }.get(str(product["category"]), "GENERAL_SUPPORT"),
                    "priority": ("LOW", "MEDIUM", "HIGH")[int(order["id"]) % 3],
                    "ticket_status": status,
                    "opened_at": opened_at,
                    "resolved_at": resolved_at,
                    "satisfaction_score": 3 + (int(order["id"]) % 3) if status == "RESOLVED" else None,
                }
            )

    return {
        "customer_external_profile": profiles,
        "ar_invoice": invoices,
        "payment_receipt": payments,
        "fulfillment_record": fulfillments,
        "service_ticket": tickets,
    }


MYSQL_QUERIES = {
    "customer_types": "SELECT id, type_code, type_name FROM crm_customer_type ORDER BY id",
    "customers": """
        SELECT id, customer_code, company_name, short_name, customer_type_id,
               credit_level, annual_revenue, province, city, level, status, created_at
        FROM crm_customer ORDER BY id
    """,
    "products": """
        SELECT id, product_code, product_name, category, product_line, list_price, status
        FROM crm_product ORDER BY id
    """,
    "orders": """
        SELECT id, order_code, customer_id, product_id, quantity, order_amount,
               order_status, payment_status, delivery_date, created_at
        FROM crm_order ORDER BY id
    """,
    "contracts": """
        SELECT id, contract_code, order_id, customer_id, contract_amount,
               start_date, end_date, signed_at, contract_status
        FROM crm_contract ORDER BY id
    """,
}


async def fetch_mysql_source() -> dict[str, list[dict[str, object]]]:
    connection = await aiomysql.connect(
        host=os.getenv("CRM_MYSQL_HOST", "localhost"),
        port=int(os.getenv("CRM_MYSQL_PORT", "3306")),
        user=os.getenv("CRM_MYSQL_USER", "root"),
        password=os.environ["CRM_MYSQL_PASSWORD"],
        db=os.getenv("CRM_MYSQL_DATABASE", "crm_demo"),
        charset="utf8mb4",
        autocommit=False,
        cursorclass=aiomysql.DictCursor,
    )
    try:
        async with connection.cursor() as cursor:
            await cursor.execute("SET SESSION TRANSACTION READ ONLY")
            await connection.begin()
            source: dict[str, list[dict[str, object]]] = {}
            for name, query in MYSQL_QUERIES.items():
                await cursor.execute(query)
                source[name] = [dict(row) for row in await cursor.fetchall()]
            await connection.rollback()
            return source
    finally:
        connection.close()
        await connection.ensure_closed()


def _target_dsn(admin_dsn: str) -> str:
    parts = urlsplit(admin_dsn)
    if parts.scheme not in {"postgres", "postgresql"}:
        raise ValueError("CRM_PG_ADMIN_DSN must be a PostgreSQL DSN")
    return urlunsplit(parts._replace(path=f"/{TARGET_DATABASE}", query="", fragment=""))


async def ensure_target_database(admin_dsn: str) -> None:
    connection = await asyncpg.connect(admin_dsn)
    try:
        exists = await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TARGET_DATABASE)
        if not exists:
            await connection.execute(f'CREATE DATABASE "{TARGET_DATABASE}" ENCODING \'UTF8\'')
    finally:
        await connection.close()


def _snapshot(source: dict[str, list[dict[str, object]]]) -> str:
    normalized = json.dumps(source, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


async def _insert_rows(connection: asyncpg.Connection, rows: dict[str, list[dict[str, object]]]) -> None:
    await connection.executemany(
        """INSERT INTO crm_ext.customer_external_profile
           (profile_code, batch_id, customer_code, customer_name, customer_type, registration_no,
            province, city, region_code, risk_level, credit_limit, profile_updated_at, is_synthetic)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)""",
        [tuple(row.values()) for row in rows["customer_external_profile"]],
    )
    await connection.executemany(
        """INSERT INTO crm_ext.ar_invoice
           (invoice_code, batch_id, customer_code, order_code, contract_code, product_code,
            invoice_amount, net_amount, tax_amount, tax_rate, invoice_date, due_date,
            invoice_status, outstanding_amount)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)""",
        [tuple(row.values()) for row in rows["ar_invoice"]],
    )
    await connection.executemany(
        """INSERT INTO crm_ext.payment_receipt
           (receipt_code, batch_id, invoice_code, customer_code, order_code, amount,
            payment_date, payment_method, transaction_ref)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
        [tuple(row.values()) for row in rows["payment_receipt"]],
    )
    await connection.executemany(
        """INSERT INTO crm_ext.fulfillment_record
           (fulfillment_code, batch_id, customer_code, order_code, product_code,
            fulfillment_type, quantity, planned_delivery_date, actual_completed_date,
            fulfillment_status)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
        [tuple(row.values()) for row in rows["fulfillment_record"]],
    )
    await connection.executemany(
        """INSERT INTO crm_ext.service_ticket
           (ticket_code, batch_id, fulfillment_code, customer_code, order_code, product_code,
            issue_category, priority, ticket_status, opened_at, resolved_at, satisfaction_score)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
        [tuple(row.values()) for row in rows["service_ticket"]],
    )


async def seed_postgres(
    admin_dsn: str,
    source: dict[str, list[dict[str, object]]],
    rows: dict[str, list[dict[str, object]]],
) -> dict[str, Any]:
    await ensure_target_database(admin_dsn)
    connection = await asyncpg.connect(_target_dsn(admin_dsn))
    try:
        await connection.execute(DDL)
        async with connection.transaction():
            await connection.execute("DELETE FROM crm_ext.service_ticket WHERE batch_id = $1", BATCH_ID)
            await connection.execute("DELETE FROM crm_ext.fulfillment_record WHERE batch_id = $1", BATCH_ID)
            await connection.execute("DELETE FROM crm_ext.payment_receipt WHERE batch_id = $1", BATCH_ID)
            await connection.execute("DELETE FROM crm_ext.ar_invoice WHERE batch_id = $1", BATCH_ID)
            await connection.execute("DELETE FROM crm_ext.customer_external_profile WHERE batch_id = $1", BATCH_ID)
            await connection.execute(
                """INSERT INTO crm_ext.synthetic_batch
                   (batch_id, source_system, source_database, source_snapshot_sha256,
                    generated_at, description, source_row_counts)
                   VALUES ($1,$2,$3,$4,$5,$6,$7)
                   ON CONFLICT (batch_id) DO UPDATE SET
                     source_snapshot_sha256 = EXCLUDED.source_snapshot_sha256,
                     generated_at = EXCLUDED.generated_at,
                     source_row_counts = EXCLUDED.source_row_counts""",
                BATCH_ID,
                "mysql",
                os.getenv("CRM_MYSQL_DATABASE", "crm_demo"),
                _snapshot(source),
                datetime.now(timezone.utc),
                "Synthetic downstream finance, fulfillment, and service data for governance testing",
                json.dumps({key: len(value) for key, value in source.items()}),
            )
            await _insert_rows(connection, rows)
        return await validate_written_data(connection, rows)
    finally:
        await connection.close()


async def validate_written_data(
    connection: asyncpg.Connection,
    expected: dict[str, list[dict[str, object]]],
) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for table, expected_rows in expected.items():
        actual = await connection.fetchval(f"SELECT count(*) FROM crm_ext.{table} WHERE batch_id = $1", BATCH_ID)
        counts[table] = int(actual)
        if actual != len(expected_rows):
            raise RuntimeError(f"row count mismatch for {table}: expected {len(expected_rows)}, got {actual}")

    payment_errors = await connection.fetchval(
        """
        WITH totals AS (
            SELECT i.invoice_code, i.invoice_amount, i.invoice_status,
                   coalesce(sum(p.amount), 0)::numeric(14,2) AS paid_amount
            FROM crm_ext.ar_invoice i
            LEFT JOIN crm_ext.payment_receipt p ON p.invoice_code = i.invoice_code
            WHERE i.batch_id = $1
            GROUP BY i.invoice_code, i.invoice_amount, i.invoice_status
        )
        SELECT count(*) FROM totals
        WHERE (invoice_status = 'PAID' AND paid_amount <> invoice_amount)
           OR (invoice_status = 'PARTIALLY_PAID' AND NOT (paid_amount > 0 AND paid_amount < invoice_amount))
           OR (invoice_status = 'OPEN' AND paid_amount <> 0)
        """,
        BATCH_ID,
    )
    if payment_errors:
        raise RuntimeError(f"payment closure validation failed for {payment_errors} invoices")

    distributions: dict[str, dict[str, int]] = {}
    for table, status_column in (
        ("ar_invoice", "invoice_status"),
        ("fulfillment_record", "fulfillment_status"),
        ("service_ticket", "ticket_status"),
    ):
        records = await connection.fetch(
            f"SELECT {status_column} AS status, count(*) AS count FROM crm_ext.{table} "
            "WHERE batch_id = $1 GROUP BY 1 ORDER BY 1",
            BATCH_ID,
        )
        distributions[table] = {record["status"]: int(record["count"]) for record in records}
        if len(distributions[table]) < 2:
            raise RuntimeError(f"{table} does not contain multiple governance states")

    return {"counts": counts, "distributions": distributions, "validation": "passed"}


async def async_main() -> None:
    admin_dsn = os.environ["CRM_PG_ADMIN_DSN"]
    source = await fetch_mysql_source()
    rows = build_seed_rows(source)
    report = await seed_postgres(admin_dsn, source, rows)
    print(json.dumps({"source_counts": {key: len(value) for key, value in source.items()}, **report}, ensure_ascii=False, sort_keys=True))


def main() -> None:
    try:
        asyncio.run(async_main())
    except KeyError as exc:
        raise SystemExit(f"missing required environment variable: {exc.args[0]}") from exc


if __name__ == "__main__":
    main()
