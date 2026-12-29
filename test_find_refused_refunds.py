#!/usr/bin/env python3
"""SQLite tests for find_refused_refunds.sql with invented rows only.

Expected results, written before the first run:

List query (one row per refund):
- refused_and_completed: SHOW once
  order 000000101, psp REFUSED34COMPLETE, creditmemo_id 11, amount 34.00,
  currency EUR, reason Insufficient in-process funds on account,
  date 2026-11-03 14:00:00, success false
- refused_and_failed: MUST NOT show (credit memo already failed)
- paid_and_completed: MUST NOT show (REFUND success true, completed)
- refund_true_then_refund_failed: SHOW once
  order 000000104, psp PAYPAL7250LATER, creditmemo_id 14, amount 72.50,
  currency EUR, reason Refund Failed, date 2026-11-13 10:00:00
  (the later REFUND_FAILED, not the earlier REFUND true)
- two_notifications_for_one_refund: SHOW once, not twice
  order 000000105, psp TWONOTIF10GBP, creditmemo_id 15, amount 10.00,
  currency GBP, reason Insufficient in-process funds on account,
  date 2026-11-04 13:00:00 (later matching notification)
- null_success: MUST NOT show as failed
  The stored success is printed as the word NULL by the helper query
  in this test, and is not treated as a refusal.

Sum query, each refund once even if several notifications match:
- EUR: refund_count 2, total_amount 106.50  (34.00 + 72.50)
- GBP: refund_count 1, total_amount 10.00

Never run on a real shop. Standard library sqlite3 only.
"""

from __future__ import annotations

import os
import sqlite3
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SQL_PATH = os.path.join(HERE, "find_refused_refunds.sql")

# Expected results (written first).
EXPECTED_LIST = [
    {
        "order_number": "000000101",
        "refund_pspreference": "REFUSED34COMPLETE",
        "creditmemo_id": 11,
        "amount": 34.0,
        "currency": "EUR",
        "reason": "Insufficient in-process funds on account",
        "date": "2026-11-03 14:00:00",
        "success": "false",
    },
    {
        "order_number": "000000105",
        "refund_pspreference": "TWONOTIF10GBP",
        "creditmemo_id": 15,
        "amount": 10.0,
        "currency": "GBP",
        "reason": "Insufficient in-process funds on account",
        "date": "2026-11-04 13:00:00",
        "success": "false",
    },
    {
        "order_number": "000000104",
        "refund_pspreference": "PAYPAL7250LATER",
        "creditmemo_id": 14,
        "amount": 72.5,
        "currency": "EUR",
        "reason": "Refund Failed",
        "date": "2026-11-13 10:00:00",
        "success": "true",
    },
]
EXPECTED_SUM = [
    {"currency": "EUR", "refund_count": 2, "total_amount": 106.5},
    {"currency": "GBP", "refund_count": 1, "total_amount": 10.0},
]
MUST_NOT_SHOW = {
    "REFUSED20FAILED",
    "PAID50COMPLETE",
    "NULLSUCCESS40",
}


def load_statements() -> list[str]:
    with open(SQL_PATH, encoding="utf-8") as handle:
        raw = handle.read()
    statements: list[str] = []
    buf: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("--") or stripped == "":
            continue
        buf.append(line)
        if stripped.endswith(";"):
            statements.append("\n".join(buf).rstrip().rstrip(";"))
            buf = []
    if buf:
        statements.append("\n".join(buf))
    return statements


def sql_is_select_only(sql: str) -> bool:
    lowered = " ".join(sql.lower().split())
    banned = (
        " insert ",
        " update ",
        " delete ",
        " drop ",
        " alter ",
        " create ",
        " replace ",
        " truncate ",
        " attach ",
        " pragma ",
    )
    padded = f" {lowered} "
    return lowered.startswith("select") and not any(word in padded for word in banned)


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE adyen_order_payment (
            entity_id INTEGER PRIMARY KEY,
            pspreference TEXT NOT NULL UNIQUE,
            merchant_reference TEXT NOT NULL,
            payment_id INTEGER NOT NULL,
            payment_method TEXT,
            amount NUMERIC NOT NULL,
            total_refunded NUMERIC NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            capture_status TEXT,
            total_captured NUMERIC,
            order_sort INTEGER
        );
        CREATE TABLE adyen_notification (
            entity_id INTEGER PRIMARY KEY,
            pspreference TEXT,
            original_reference TEXT,
            merchant_reference TEXT,
            event_code TEXT,
            success TEXT,
            payment_method TEXT,
            amount_value TEXT,
            amount_currency TEXT,
            reason TEXT,
            live TEXT,
            additional_data TEXT,
            done INTEGER NOT NULL DEFAULT 0,
            processing INTEGER DEFAULT 0,
            error_count INTEGER DEFAULT 0,
            error_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE adyen_creditmemo (
            entity_id INTEGER PRIMARY KEY,
            pspreference TEXT NOT NULL,
            original_reference TEXT,
            creditmemo_id INTEGER,
            amount NUMERIC NOT NULL,
            adyen_order_payment_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )


def insert_invented_rows(conn: sqlite3.Connection) -> None:
    payments = [
        (1, "PAY101", "000000101", 101, "ideal", 68.0, 34.0),
        (2, "PAY102", "000000102", 102, "ideal", 20.0, 0.0),
        (3, "PAY103", "000000103", 103, "visa", 50.0, 50.0),
        (4, "PAY104", "000000104", 104, "paypal", 72.5, 72.5),
        (5, "PAY105", "000000105", 105, "mc", 10.0, 10.0),
        (6, "PAY106", "000000106", 106, "ideal", 40.0, 40.0),
    ]
    conn.executemany(
        """
        INSERT INTO adyen_order_payment (
            entity_id, pspreference, merchant_reference, payment_id,
            payment_method, amount, total_refunded, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, '2026-11-01 09:00:00', '2026-11-01 09:00:00')
        """,
        payments,
    )
    creditmemos = [
        (1, "REFUSED34COMPLETE", "PAY101", 11, 34.0, 1, "completed"),
        (2, "REFUSED20FAILED", "PAY102", 12, 20.0, 2, "failed"),
        (3, "PAID50COMPLETE", "PAY103", 13, 50.0, 3, "completed"),
        (4, "PAYPAL7250LATER", "PAY104", 14, 72.5, 4, "completed"),
        (5, "TWONOTIF10GBP", "PAY105", 15, 10.0, 5, "completed"),
        (6, "NULLSUCCESS40", "PAY106", 16, 40.0, 6, "completed"),
    ]
    conn.executemany(
        """
        INSERT INTO adyen_creditmemo (
            entity_id, pspreference, original_reference, creditmemo_id,
            amount, adyen_order_payment_id, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, '2026-11-03 12:00:00', '2026-11-03 12:00:00')
        """,
        creditmemos,
    )
    notifications = [
        # 1 refused and completed
        (
            1,
            "REFUSED34COMPLETE",
            "PAY101",
            "000000101",
            "REFUND",
            "false",
            "3400",
            "EUR",
            "Insufficient in-process funds on account",
            "2026-11-03 14:00:00",
        ),
        # 2 refused and failed: must not show
        (
            2,
            "REFUSED20FAILED",
            "PAY102",
            "000000102",
            "REFUND",
            "false",
            "2000",
            "EUR",
            "Insufficient in-process funds on account",
            "2026-11-03 15:00:00",
        ),
        # 3 paid and completed: must not show
        (
            3,
            "PAID50COMPLETE",
            "PAY103",
            "000000103",
            "REFUND",
            "true",
            "5000",
            "EUR",
            "",
            "2026-11-03 16:00:00",
        ),
        # 4 REFUND true then REFUND_FAILED later
        (
            4,
            "PAYPAL7250LATER",
            "PAY104",
            "000000104",
            "REFUND",
            "true",
            "7250",
            "EUR",
            "",
            "2026-11-03 17:00:00",
        ),
        (
            5,
            "PAYPAL7250LATER",
            "PAY104",
            "000000104",
            "REFUND_FAILED",
            "true",
            "7250",
            "EUR",
            "Refund Failed",
            "2026-11-13 10:00:00",
        ),
        # 5 two notifications for one refund
        (
            6,
            "TWONOTIF10GBP",
            "PAY105",
            "000000105",
            "REFUND",
            "false",
            "1000",
            "GBP",
            "Insufficient balance",
            "2026-11-04 12:00:00",
        ),
        (
            7,
            "TWONOTIF10GBP",
            "PAY105",
            "000000105",
            "REFUND",
            "false",
            "1000",
            "GBP",
            "Insufficient in-process funds on account",
            "2026-11-04 13:00:00",
        ),
        # 6 NULL success: not failed
        (
            8,
            "NULLSUCCESS40",
            "PAY106",
            "000000106",
            "REFUND",
            None,
            "4000",
            "EUR",
            "Insufficient in-process funds on account",
            "2026-11-05 09:00:00",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO adyen_notification (
            entity_id, pspreference, original_reference, merchant_reference,
            event_code, success, amount_value, amount_currency, reason,
            created_at, updated_at, done
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        """,
        [row + (row[-1],) for row in notifications],
    )
    conn.commit()


def rows_as_dicts(cursor: sqlite3.Cursor) -> list[dict]:
    names = [item[0] for item in cursor.description]
    out = []
    for row in cursor.fetchall():
        item = dict(zip(names, row))
        if "amount" in item and item["amount"] is not None:
            item["amount"] = float(item["amount"])
        if "total_amount" in item and item["total_amount"] is not None:
            item["total_amount"] = float(item["total_amount"])
        out.append(item)
    return out


class FindRefusedRefundsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.statements = load_statements()
        cls.conn = sqlite3.connect(":memory:")
        cls.conn.row_factory = sqlite3.Row
        create_schema(cls.conn)
        insert_invented_rows(cls.conn)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_sql_file_has_two_selects(self) -> None:
        self.assertEqual(len(self.statements), 2)
        for statement in self.statements:
            self.assertTrue(sql_is_select_only(statement), statement)
            self.assertNotIn("\u2014", statement)

    def test_refused_and_completed_must_show(self) -> None:
        rows = rows_as_dicts(self.conn.execute(self.statements[0]))
        match = [row for row in rows if row["refund_pspreference"] == "REFUSED34COMPLETE"]
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]["order_number"], "000000101")
        self.assertEqual(match[0]["creditmemo_id"], 11)
        self.assertEqual(match[0]["amount"], 34.0)
        self.assertEqual(match[0]["currency"], "EUR")
        self.assertEqual(
            match[0]["reason"], "Insufficient in-process funds on account"
        )

    def test_refused_and_failed_must_not_show(self) -> None:
        rows = rows_as_dicts(self.conn.execute(self.statements[0]))
        psps = {row["refund_pspreference"] for row in rows}
        self.assertNotIn("REFUSED20FAILED", psps)

    def test_paid_and_completed_must_not_show(self) -> None:
        rows = rows_as_dicts(self.conn.execute(self.statements[0]))
        psps = {row["refund_pspreference"] for row in rows}
        self.assertNotIn("PAID50COMPLETE", psps)

    def test_refund_true_then_refund_failed_must_show_once(self) -> None:
        rows = rows_as_dicts(self.conn.execute(self.statements[0]))
        match = [row for row in rows if row["refund_pspreference"] == "PAYPAL7250LATER"]
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]["amount"], 72.5)
        self.assertEqual(match[0]["reason"], "Refund Failed")
        self.assertEqual(match[0]["date"], "2026-11-13 10:00:00")

    def test_two_notifications_for_one_refund_count_once(self) -> None:
        rows = rows_as_dicts(self.conn.execute(self.statements[0]))
        match = [row for row in rows if row["refund_pspreference"] == "TWONOTIF10GBP"]
        self.assertEqual(len(match), 1)
        summed = rows_as_dicts(self.conn.execute(self.statements[1]))
        gbp = [row for row in summed if row["currency"] == "GBP"]
        self.assertEqual(len(gbp), 1)
        self.assertEqual(gbp[0]["refund_count"], 1)
        self.assertEqual(gbp[0]["total_amount"], 10.0)

    def test_null_success_is_printed_null_and_not_failed(self) -> None:
        printed = self.conn.execute(
            """
            SELECT CASE WHEN success IS NULL THEN 'NULL' ELSE success END AS success
            FROM adyen_notification
            WHERE pspreference = 'NULLSUCCESS40'
            """
        ).fetchone()
        self.assertEqual(printed["success"], "NULL")
        rows = rows_as_dicts(self.conn.execute(self.statements[0]))
        psps = {row["refund_pspreference"] for row in rows}
        self.assertNotIn("NULLSUCCESS40", psps)

    def test_list_matches_expected_rows(self) -> None:
        rows = rows_as_dicts(self.conn.execute(self.statements[0]))
        slim = [
            {
                "order_number": row["order_number"],
                "refund_pspreference": row["refund_pspreference"],
                "creditmemo_id": row["creditmemo_id"],
                "amount": row["amount"],
                "currency": row["currency"],
                "reason": row["reason"],
                "date": row["date"],
                "success": row["success"],
            }
            for row in rows
        ]
        self.assertEqual(slim, EXPECTED_LIST)
        self.assertTrue(MUST_NOT_SHOW.isdisjoint({row["refund_pspreference"] for row in rows}))

    def test_sum_matches_expected_totals(self) -> None:
        rows = rows_as_dicts(self.conn.execute(self.statements[1]))
        self.assertEqual(rows, EXPECTED_SUM)


class BothSpellingsOfCompletedTests(unittest.TestCase):
    """The plugin writes COMPLETED, the rows above use completed. SQLite tells
    capitals apart, so each spelling has to give the same list and totals."""

    def fresh(self) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:")
        create_schema(conn)
        insert_invented_rows(conn)
        self.addCleanup(conn.close)
        return conn

    def assert_expected(self, conn: sqlite3.Connection) -> None:
        list_sql, sum_sql = load_statements()
        slim = [{key: row[key] for key in EXPECTED_LIST[0]} for row in rows_as_dicts(conn.execute(list_sql))]
        self.assertEqual(slim, EXPECTED_LIST)
        self.assertEqual(rows_as_dicts(conn.execute(sum_sql)), EXPECTED_SUM)

    def test_database_tells_capitals_apart(self) -> None:
        conn = self.fresh()
        count = conn.execute("SELECT COUNT(*) FROM adyen_creditmemo WHERE status = 'COMPLETED'").fetchone()[0]
        self.assertEqual(count, 0)

    def test_all_capitals(self) -> None:
        conn = self.fresh()
        conn.execute("UPDATE adyen_creditmemo SET status = UPPER(status)")
        self.assert_expected(conn)

    def test_all_small_letters(self) -> None:
        self.assert_expected(self.fresh())

    def test_mixed_in_one_table(self) -> None:
        for entity_id in (1, 4, 5):
            with self.subTest(entity_id=entity_id):
                conn = self.fresh()
                conn.execute("UPDATE adyen_creditmemo SET status = UPPER(status) WHERE entity_id = ?", (entity_id,))
                self.assert_expected(conn)


if __name__ == "__main__":
    unittest.main()
