"""Publish acceptance reports through the real S4b API.

The reports of S6 and S7 have no row links; the drill carriers get theirs
through the same API.
"""

from __future__ import annotations

import json
import os
from datetime import timedelta

import psycopg
from fastapi.testclient import TestClient
from pgutil import NAME_RE, require_postgres
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb
from sqlplus.app import create_app
from sqlplus.loop import loop_factory
from sqlplus.passwords import Passwords
from test_targets_s2c2 import _northwind_password

SALES = """SELECT date_trunc('month', o.order_date)::date AS month,
c.category_id AS category_id, c.category_name AS category_name,
SUM(od.quantity)::integer AS units,
SUM(od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS sales_amount,
COUNT(DISTINCT o.order_id)::integer AS order_count
FROM orders AS o JOIN order_details AS od ON od.order_id = o.order_id
JOIN products AS p ON p.product_id = od.product_id
JOIN categories AS c ON c.category_id = p.category_id
WHERE o.order_date >= :from_date AND o.order_date < :to_date GROUP BY 1, 2, 3"""
ORDERS = """SELECT o.order_id AS order_id, o.order_date AS order_date,
o.customer_id AS customer_id, o.ship_name AS ship_name,
o.ship_country AS ship_country, o.freight AS freight,
SUM(od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS order_sales
FROM orders AS o JOIN order_details AS od ON od.order_id = o.order_id
JOIN products AS p ON p.product_id = od.product_id
WHERE date_trunc('month', o.order_date)::date = :month AND p.category_id = :category_id
GROUP BY o.order_id, o.order_date, o.customer_id, o.ship_name, o.ship_country, o.freight"""
LINES = """SELECT od.order_id AS order_id, od.product_id AS product_id,
p.product_name AS product_name, c.category_name AS category_name,
od.unit_price AS unit_price, od.quantity AS quantity, od.discount AS discount,
(od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS line_amount
FROM order_details AS od JOIN products AS p ON p.product_id = od.product_id
JOIN categories AS c ON c.category_id = p.category_id
WHERE od.order_id = COALESCE(:order_id, od.order_id)"""
LINE_LABELS = {
    "order_id": "Заказ",
    "product_id": "Товар",
    "product_name": "Название",
    "category_name": "Категория",
    "unit_price": "Цена",
    "quantity": "Количество",
    "discount": "Скидка",
    "line_amount": "Сумма",
}
# Drill carriers. The LEFT JOIN leaves odd_id NULL for the even categories:
# a NULL trigger is not a link.
DRILL_CATEGORIES = """SELECT c.category_id AS category_id,
c.category_name AS category_name, odd.category_id AS odd_id
FROM categories AS c
LEFT JOIN (SELECT category_id FROM categories WHERE category_id % 2 = 1) AS odd
ON odd.category_id = c.category_id
WHERE c.category_id >= COALESCE(:from_id, c.category_id)"""
DRILL_PRODUCTS = """SELECT p.product_id AS product_id, p.product_name AS product_name,
p.category_id AS category_id, p.unit_price AS unit_price
FROM products AS p WHERE p.category_id = :category_id"""
DRILL_SUPPLIERS = """SELECT s.supplier_id AS supplier_id,
s.company_name AS company_name, s.country AS country,
COUNT(*)::integer AS products
FROM suppliers AS s JOIN products AS p ON p.supplier_id = s.supplier_id
WHERE p.category_id = :category_id
GROUP BY s.supplier_id, s.company_name, s.country"""


def parameter(name, pg_type, ui_type, default, position, required=True):
    return {
        "name": name,
        "pg_type": pg_type,
        "ui_type": ui_type,
        "required": required,
        "default_value": default,
        "allowed_values": None,
        "sensitivity": "none",
        "position": position,
    }


def seed_reports(url: str, target_url: str) -> None:
    admin = conninfo_to_dict(require_postgres())
    os.environ["SQLPLUS_TARGET_PASSWORD_E2E"] = _northwind_password()
    target_name = conninfo_to_dict(target_url)["dbname"]
    if not NAME_RE.fullmatch(target_name):
        raise RuntimeError("refusing target setup outside sqlplus_test_* guard")
    with psycopg.connect(target_url) as target:
        target.execute("CREATE TABLE s6b_drift (id integer PRIMARY KEY, value text)")
        target.execute("INSERT INTO s6b_drift VALUES (1, '1')")
        target.execute("GRANT SELECT ON s6b_drift TO northwind_ro")
        target.execute(
            "CREATE TABLE s7a2_sensitive (id integer, pii text, secret text)"
        )
        target.execute(
            "INSERT INTO s7a2_sensitive VALUES "
            "(1, 'S7A2_PII_SENTINEL', 'S7A2_SECRET_SENTINEL')"
        )
        target.execute("GRANT SELECT ON s7a2_sensitive TO northwind_ro")
    with psycopg.connect(url) as conn:
        acl_password = Passwords().hash("SQLplus-browser-fixture-2026")
        conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES ('acc_acl_manager', 'Управляющий ACL', 'author', %s)",
            (acl_password,),
        )
        conn.execute(
            "INSERT INTO app_user (login, display_name, role, password_hash, is_active) "
            "VALUES ('acc_acl_inactive', 'Неактивный пользователь', 'viewer', %s, false)",
            (acl_password,),
        )
        conn.cursor().executemany(
            "INSERT INTO app_user (login, display_name, role, password_hash) "
            "VALUES (%s, %s, 'viewer', %s)",
            [
                (f"zzz_acl_{number:03}", f"Кандидат {number:03}", acl_password)
                for number in range(101)
            ],
        )
        users = dict(conn.execute("SELECT login, id FROM app_user").fetchall())
        connections = {}
        for database in ("northwind", "northwind_100k", "northwind_1m"):
            row = conn.execute(
                "INSERT INTO connection (name, host, port, dbname, username, "
                "secret_provider, secret_payload) VALUES (%s, %s, %s, %s, "
                "'northwind_ro', 'env', %s) RETURNING id",
                (
                    database,
                    admin.get("host", "localhost"),
                    int(admin.get("port", "5432")),
                    database,
                    Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_E2E"}),
                ),
            ).fetchone()
            connections[database] = str(row[0])
            conn.execute(
                "INSERT INTO connection_acl (connection_id, user_id, can_use) "
                "VALUES (%s, %s, true)",
                (row[0], users["acc_author"]),
            )
        row = conn.execute(
            "INSERT INTO connection (name, host, port, dbname, username, "
            "secret_provider, secret_payload, max_concurrency) "
            "VALUES ('s6b_states', %s, %s, %s, 'northwind_ro', 'env', %s, 1) "
            "RETURNING id",
            (
                admin.get("host", "localhost"),
                int(admin.get("port", "5432")),
                target_name,
                Jsonb({"env_var": "SQLPLUS_TARGET_PASSWORD_E2E"}),
            ),
        ).fetchone()
        connections["s6b_states"] = str(row[0])
        conn.execute(
            "INSERT INTO connection_acl (connection_id, user_id, can_use) "
            "VALUES (%s, %s, true)",
            (row[0], users["acc_author"]),
        )

    with TestClient(
        create_app(),
        base_url="https://testserver",
        backend_options={"loop_factory": loop_factory},
    ) as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"login": "acc_author", "password": "SQLplus-browser-fixture-2026"},
        )
        assert login.status_code == 200, login.text
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}

        def link(trigger, target, mapping, label):
            """A link to the published contract of the target."""
            view = client.get(f"/api/v1/reports/{target}")
            assert view.status_code == 200, view.text
            return {
                "trigger_column": trigger,
                "target_report_id": view.json()["report"]["report_id"],
                "target_param_contract_hash": view.json()["revision"][
                    "param_contract_hash"
                ],
                "mapping": mapping,
                "label": label,
                "mode": "navigate",
            }

        def publish(
            slug,
            title,
            database,
            sql,
            parameters,
            keys,
            labels,
            budget=None,
            publish_revision=True,
            chart_config=None,
            visualization="table",
            formats=None,
            links=(),
        ):
            created = client.post(
                "/api/v1/reports",
                json={
                    "connection_id": connections[database],
                    "slug": slug,
                    "title": title,
                    "folder": "Продажи"
                    if slug == "sales_by_month_category"
                    else "Эталоны",
                    "description": f"Описание: {title}",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            path = f"/api/v1/reports/{slug}"
            draft = client.get(path + "/draft").json()
            body = {
                "version": draft["version"],
                "sql_text": sql,
                "visualization": "table",
                "chart_config": None,
                "sort_contract": None,
                "budget": budget or {},
                "export_budget": {},
                "export_allowed": False,
                "parameters": parameters,
                "columns": [],
                "links": [],
            }
            saved = client.put(path + "/draft", json=body, headers=headers)
            assert saved.status_code == 200, saved.text
            preview = client.post(
                path + "/preview",
                json={
                    "version": saved.json()["version"],
                    "parameters": {
                        item["name"]: item["default_value"] for item in parameters
                    },
                },
                headers=headers,
            )
            assert preview.status_code == 200, preview.text
            trailer = json.loads(preview.text.splitlines()[-1])
            assert trailer["error"] is None, trailer
            captured = client.get(path + "/draft").json()
            body["version"] = captured["version"]
            body["chart_config"] = chart_config
            body["visualization"] = visualization
            body["columns"] = [
                dict(
                    column,
                    label=labels.get(column["name"], column["name"]),
                    format=(
                        formats[column["name"]]
                        if formats and column["name"] in formats
                        else {"kind": "date"}
                        if chart_config is not None and column["name"] == "month"
                        else {"kind": "number", "decimals": 2}
                        if chart_config is not None and column["name"] == "sales_amount"
                        else column["format"]
                    ),
                    sortable=column["name"] != "ship_name",
                    is_key=column["name"] in keys,
                    is_link_trigger=column["name"] in {item[0] for item in links},
                    sensitivity="pii" if column["name"] == "ship_name" else "none",
                )
                for column in captured["columns"]
            ]
            body["links"] = [link(*item) for item in links]
            body["sort_contract"] = [
                {
                    "column": key,
                    "direction": "asc",
                    "nulls": "last",
                    "tie_breaker": True,
                }
                for key in keys
            ]
            saved = client.put(path + "/draft", json=body, headers=headers)
            assert saved.status_code == 200, saved.text
            sealed = client.post(
                path + "/seal",
                json={"version": saved.json()["version"]},
                headers=dict(headers, **{"Idempotency-Key": f"seal-{slug}"}),
            )
            assert sealed.status_code == 201, sealed.text
            if publish_revision:
                published = client.post(
                    path + "/publish",
                    json={"revision_id": sealed.json()["revision_id"]},
                    headers=dict(headers, **{"Idempotency-Key": f"publish-{slug}"}),
                )
                assert published.status_code == 200, published.text
            entries = client.get(path + "/acl").json()["entries"]
            entries.append(
                {
                    "role": None,
                    "user_id": str(users["acc_viewer"]),
                    "can_view": True,
                    "can_view_pii": False,
                    "can_export": False,
                    "can_edit": False,
                    "can_publish": False,
                    "can_manage_acl": False,
                }
            )
            granted = client.put(
                path + "/acl", json={"entries": entries}, headers=headers
            )
            assert granted.status_code == 200, granted.text
            return body

        def relink(slug, body, links):
            """The next published revision of a report, with these links.

            A link to the report itself is made here: it needs the contract
            the report has published.
            """
            path = f"/api/v1/reports/{slug}"
            triggers = {item[0] for item in links}
            body = dict(
                body,
                version=client.get(path + "/draft").json()["version"],
                columns=[
                    dict(column, is_link_trigger=column["name"] in triggers)
                    for column in body["columns"]
                ],
                links=[link(*item) for item in links],
            )
            saved = client.put(path + "/draft", json=body, headers=headers)
            assert saved.status_code == 200, saved.text
            sealed = client.post(
                path + "/seal",
                json={"version": saved.json()["version"]},
                headers=dict(headers, **{"Idempotency-Key": f"seal-{slug}-links"}),
            )
            assert sealed.status_code == 201, sealed.text
            published = client.post(
                path + "/publish",
                json={"revision_id": sealed.json()["revision_id"]},
                headers=dict(headers, **{"Idempotency-Key": f"publish-{slug}-links"}),
            )
            assert published.status_code == 200, published.text

        for database, suffix in (("northwind", ""), ("northwind_100k", "_100k")):
            to_date = "1998-06-01"
            if suffix:
                with psycopg.connect(
                    host=admin.get("host", "localhost"),
                    port=admin.get("port", "5432"),
                    user="northwind_ro",
                    dbname=database,
                    password=os.environ["SQLPLUS_TARGET_PASSWORD_E2E"],
                ) as target:
                    target.execute("SET TRANSACTION READ ONLY")
                    maximum = target.execute(
                        "SELECT max(order_date) FROM orders"
                    ).fetchone()[0]
                    to_date = (maximum + timedelta(days=1)).isoformat()
            publish(
                "sales_by_month_category" + suffix,
                "Агрегат · ×100k" if suffix else "Продажи по месяцам и категориям",
                database,
                SALES,
                [
                    parameter("from_date", "date", "date", "1996-07-01", 0),
                    parameter("to_date", "date", "date", to_date, 1),
                ],
                ["month", "category_id"],
                {
                    "month": "Месяц",
                    "category_id": "Код категории",
                    "category_name": "Категория",
                    "units": "Штук",
                    "sales_amount": "Сумма продаж",
                    "order_count": "Заказов",
                },
                chart_config={
                    "type": "bar",
                    "x": "month",
                    "y": "sales_amount",
                    "series": "category_name",
                    "stacked": False,
                },
            )
            publish(
                "orders_by_month_category" + suffix,
                "Заказы за месяц по категории" + (" · ×100k" if suffix else ""),
                database,
                ORDERS,
                [
                    parameter("month", "date", "date", "1997-07-01", 0),
                    parameter("category_id", "smallint", "number", 1, 1),
                ],
                ["order_id"],
                {
                    "order_id": "Заказ",
                    "order_date": "Дата",
                    "ship_name": "Грузополучатель",
                },
            )
            publish(
                "order_lines" + suffix,
                "Строки заказа" + (" · ×100k" if suffix else ""),
                database,
                LINES,
                [parameter("order_id", "integer", "number", None, 0, required=False)],
                ["order_id", "product_id"],
                LINE_LABELS,
            )
        # REF-3 on ×1M (ACCEPTANCE §4.5): the carrier of M-FIRST ×1M (S13).
        publish(
            "order_lines_1m",
            "Строки заказа · ×1M",
            "northwind_1m",
            LINES,
            [parameter("order_id", "integer", "number", None, 0, required=False)],
            ["order_id", "product_id"],
            LINE_LABELS,
        )
        publish(
            "byte_lines",
            "Короткие страницы",
            "northwind",
            LINES,
            [parameter("order_id", "integer", "number", None, 0, required=False)],
            ["order_id", "product_id"],
            {},
            {"byte_cap": 4096, "row_cap": 150},
        )
        publish(
            "cell_only",
            "Длинная ячейка",
            "northwind",
            "SELECT 1::integer AS id, repeat('x', 1000)::text AS note",
            [],
            ["id"],
            {},
            {"cell_cap": 128},
        )
        publish(
            "slow_query",
            "Таймаут запроса",
            "northwind",
            "SELECT 1::integer AS id FROM (SELECT pg_sleep(:delay)) AS delay",
            [parameter("delay", "numeric", "number", "0", 0)],
            ["id"],
            {},
            {"timeout_ms": 100},
        )
        publish(
            "parameter_types",
            "Типы параметров",
            "northwind",
            "SELECT 1::integer AS id, CAST(:text AS text) AS text_value, "
            "CAST(:enabled AS boolean) AS enabled, CAST(:amount AS numeric) AS amount, "
            "CAST(:large AS bigint) AS large, CAST(:at AS timestamptz) AS at, "
            "CAST(:identifier AS uuid) AS identifier, CAST(:choice AS text) AS choice",
            [
                parameter("text", "text", "text", "Продажи", 0, required=False),
                parameter("enabled", "boolean", "boolean", True, 1, required=False),
                parameter("amount", "numeric", "number", "1.25", 2, required=False),
                parameter("large", "bigint", "number", "9223372036854775807", 3),
                parameter("at", "timestamptz", "datetime", "2026-09-30T12:00:00Z", 4),
                parameter(
                    "identifier",
                    "uuid",
                    "text",
                    "abcdef00-0000-0000-0000-000000000000",
                    5,
                ),
                dict(
                    parameter("choice", "text", "text", "é", 6),
                    allowed_values=["é", "東京"],
                ),
            ],
            ["id"],
            {},
        )
        publish(
            "chart_values",
            "Точные значения графика",
            "northwind",
            "SELECT n::integer AS id, "
            "CASE WHEN :duplicate THEN 'A' ELSE n::text END AS bucket, "
            "CASE WHEN :gap AND n = 2 THEN NULL ELSE CAST(:amount AS numeric) END "
            "AS amount, CAST(:series_name AS text) AS series, "
            "9223372036854775807::bigint AS large, 0.12345::numeric AS ratio, "
            "true AS enabled, '2026-09-30 12:34:56'::timestamp AS at "
            "FROM generate_series(1, 2) AS n",
            [
                parameter("amount", "numeric", "number", "1.250000000000001", 0),
                parameter("duplicate", "boolean", "boolean", False, 1),
                parameter("gap", "boolean", "boolean", False, 2),
                parameter("series_name", "text", "text", "series", 3),
            ],
            ["id"],
            {"bucket": "Категория", "amount": "Значение"},
            visualization="chart",
            chart_config={
                "type": "line",
                "x": "bucket",
                "y": "amount",
                "series": "series",
                "stacked": True,
            },
            formats={
                "amount": {"kind": "number", "decimals": 2},
                "large": {"kind": "number", "decimals": 0},
                "ratio": {"kind": "percent", "decimals": 2},
                "enabled": {"kind": "boolean"},
                "at": {"kind": "datetime"},
            },
        )
        publish(
            "state_drift",
            "Изменение схемы",
            "s6b_states",
            "SELECT id, value FROM s6b_drift",
            [],
            ["id"],
            {},
        )
        publish(
            "state_queue",
            "Занятая очередь",
            "s6b_states",
            "SELECT 1::integer AS id FROM (SELECT pg_sleep(:delay)) AS delay",
            [parameter("delay", "numeric", "number", "0", 0)],
            ["id"],
            {},
        )
        publish(
            "state_acl",
            "Проверка доступа",
            "northwind",
            "SELECT 1::integer AS id",
            [],
            ["id"],
            {},
        )
        publish(
            "draft_control",
            "Контроль публикации",
            "northwind",
            "SELECT 1::integer AS id",
            [],
            ["id"],
            {},
            publish_revision=False,
        )
        category = [parameter("category_id", "smallint", "number", 1, 0)]
        publish(
            "drill_products",
            "Товары категории",
            "northwind",
            DRILL_PRODUCTS,
            category,
            ["product_id"],
            {
                "product_id": "Товар",
                "product_name": "Название",
                "category_id": "Код категории",
                "unit_price": "Цена",
            },
        )
        publish(
            "drill_suppliers",
            "Поставщики категории",
            "northwind",
            DRILL_SUPPLIERS,
            category,
            ["supplier_id"],
            {
                "supplier_id": "Поставщик",
                "company_name": "Компания",
                "country": "Страна",
                "products": "Товаров",
            },
        )
        # category_id carries two links and opens a menu, odd_id is NULL in
        # every second row, category_name leads to the report itself.
        links = [
            (
                "category_id",
                "drill_products",
                {"category_id": "category_id"},
                "Товары категории",
            ),
            (
                "category_id",
                "drill_suppliers",
                {"category_id": "category_id"},
                "Поставщики категории",
            ),
            (
                "odd_id",
                "drill_products",
                {"category_id": "odd_id"},
                "Товары нечётной категории",
            ),
        ]
        categories = publish(
            "drill_categories",
            "Категории: переходы",
            "northwind",
            DRILL_CATEGORIES,
            [parameter("from_id", "smallint", "number", None, 0, required=False)],
            ["category_id"],
            {
                "category_id": "Код",
                "category_name": "Категория",
                "odd_id": "Нечётный код",
            },
            links=links,
        )
        relink(
            "drill_categories",
            categories,
            [
                *links,
                (
                    "category_name",
                    "drill_categories",
                    {"from_id": "category_id"},
                    "Категории начиная с этой",
                ),
            ],
        )

    with psycopg.connect(url) as conn:
        conn.execute(
            "UPDATE connection SET default_budget = %s WHERE id = %s",
            (Jsonb({"queue_timeout_ms": 1500}), connections["s6b_states"]),
        )
