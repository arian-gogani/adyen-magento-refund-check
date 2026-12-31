#!/usr/bin/env python3
"""Tests for repair_refused.py.

Three groups:
1. Sample files in this folder (invented orders).
2. The rows Adyen's own plugin code wrote for eight refund stories in versions
   10.10.4, 10.11.3 and 11.5.0 (bench/adyen_real_rows), compared with TRUTH.md.
   Versions 10.11.2 and 11.3.2 wrote the same rows in bench/adyen_dnd_nap_versions
   and are named in CHECKED_VERSIONS; this file still loops the original three.
   The two newer heads (10.11.4 and 11.6.0) are in bench/kit_next_versions and
   are looped in NextVersionRowsTest.
   after fix.sql ran on a small sqlite copy of the tables.
3. Rows built by hand from what the plugin was seen to write in side runs
   (bench/adyen_real_rows/observed/*/probes.txt).
"""

from __future__ import annotations

import csv
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import repair_refused

ORDERS = os.path.join(HERE, "sample_orders.csv")
CREDITMEMOS = os.path.join(HERE, "sample_creditmemos.csv")
NOTIFICATIONS = os.path.join(HERE, "sample_notifications.csv")
PAYMENTS = os.path.join(HERE, "sample_order_payments.csv")
SAMPLE_REVIEW = os.path.join(HERE, "review.csv")
SAMPLE_SQL = os.path.join(HERE, "fix.sql")

BENCH = os.path.normpath(os.path.join(HERE, "..", "..", "..", "bench", "adyen_real_rows"))
NEXT_BENCH = os.path.normpath(os.path.join(HERE, "..", "..", "..", "bench", "kit_next_versions"))
VERSIONS = ("v10.10.4", "v10.11.3", "v11.5.0")
NEXT_VERSIONS = ("v10.11.4", "v11.6.0")

SAFE = {
    "INVREF101", "INVREF102", "INVPART103", "INVPART114A", "INVPART114B",
    "INVCANCEL109", "INVDND117", "INVBATCH119", "INVBATCH120", "INVDND121",
    "INVJPY123",
}
UNCLEAR = {
    "INVNULL107", "INVRF108", "INVMULTI111", "INVNOORIG112",
    "INVMISMATCH113", "INVZERO115", "INVNOMEMO116", "INVTWICE122", "INVUNIT124",
}
LEAVE = {
    "INVRETRY102", "INVWAIT104", "INVOK105", "INVFAILED106", "INVNONOTIF110",
    "INVBATCH118", "INVRETRY121",
}

MEMO_HEADER = (
    "entity_id,order_number,pspreference,original_reference,creditmemo_id,amount,"
    "adyen_order_payment_id,status\n"
)
NOTE_HEADER = (
    "entity_id,pspreference,original_reference,merchant_reference,event_code,success,"
    "amount_value,amount_currency,reason,created_at\n"
)
PAY_HEADER = "entity_id,pspreference,merchant_reference,amount,total_refunded\n"
ORDER_HEADER = "order_number,state,currency\n"


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def make_db(memos, payments):
    """A small sqlite copy of the two tables fix.sql changes, plus sales_order
    to prove it is never touched."""
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE adyen_creditmemo (entity_id INTEGER PRIMARY KEY, pspreference TEXT NOT NULL, "
        "original_reference TEXT, creditmemo_id INTEGER, amount DECIMAL(12,4), "
        "adyen_order_payment_id INTEGER, status TEXT)"
    )
    db.execute(
        "CREATE TABLE adyen_order_payment (entity_id INTEGER PRIMARY KEY, pspreference TEXT, "
        "merchant_reference TEXT, amount DECIMAL(12,4), total_refunded DECIMAL(12,4))"
    )
    db.execute("CREATE TABLE sales_order (increment_id TEXT PRIMARY KEY, state TEXT)")
    for row in memos:
        db.execute(
            "INSERT INTO adyen_creditmemo VALUES (?,?,?,?,?,?,?)",
            (
                int(row["entity_id"]), row["pspreference"], row["original_reference"],
                row["creditmemo_id"] or None, row["amount"],
                int(row["adyen_order_payment_id"]), row["status"],
            ),
        )
    for row in payments:
        db.execute(
            "INSERT INTO adyen_order_payment VALUES (?,?,?,?,?)",
            (
                int(row["entity_id"]), row["pspreference"], row["merchant_reference"],
                row["amount"], row["total_refunded"],
            ),
        )
    db.commit()
    return db


def apply_sql(db, sql, commit=True):
    """sqlite says BEGIN where MySQL says START TRANSACTION. COMMIT is the edit
    a person makes after review."""
    text = sql.replace("START TRANSACTION;", "BEGIN;")
    if commit:
        text = text.replace("ROLLBACK;", "COMMIT;")
    db.executescript(text)


def snapshot(db):
    memos = {
        row[0]: row[1]
        for row in db.execute("SELECT entity_id, status FROM adyen_creditmemo")
    }
    totals = {
        row[0]: float(row[1])
        for row in db.execute("SELECT entity_id, total_refunded FROM adyen_order_payment")
    }
    return memos, totals


def statements(sql):
    return [
        line.strip()
        for line in sql.splitlines()
        if line.strip() and not line.strip().startswith("--")
    ]


def run_rows(memos, notes, payments, orders="", version="10.10.4"):
    """Runs the kit on CSV bodies given as text. payments None means no file."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = {}
        bodies = {
            "orders": ORDER_HEADER + orders,
            "memos": MEMO_HEADER + memos,
            "notes": NOTE_HEADER + notes,
        }
        if payments is not None:
            bodies["payments"] = PAY_HEADER + payments
        for name, body in bodies.items():
            paths[name] = os.path.join(tmp, name + ".csv")
            with open(paths[name], "w", encoding="utf-8") as handle:
                handle.write(body)
        sql_path = os.path.join(tmp, "fix.sql")
        results = repair_refused.run(
            paths["orders"], paths["memos"], paths["notes"], paths.get("payments"),
            os.path.join(tmp, "review.csv"), sql_path, version,
        )
        with open(sql_path, encoding="utf-8") as handle:
            sql = handle.read()
    return results, sql


class SampleFilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.review_path = os.path.join(cls.tmp.name, "review.csv")
        cls.sql_path = os.path.join(cls.tmp.name, "fix.sql")
        cls.results = repair_refused.run(
            ORDERS, CREDITMEMOS, NOTIFICATIONS, PAYMENTS, cls.review_path, cls.sql_path, "10.10.4"
        )
        cls.review = read_csv(cls.review_path)
        with open(cls.sql_path, encoding="utf-8") as handle:
            cls.sql = handle.read()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def by_psp(self):
        return {row["refund_pspreference"]: row for row in self.review}

    def test_every_bucket_is_present(self):
        self.assertEqual(len(self.review), 27)
        self.assertEqual({row["verdict"] for row in self.review}, {"safe", "unclear", "leave alone"})

    def test_buckets(self):
        got = self.by_psp()
        self.assertEqual({p for p, r in got.items() if r["verdict"] == "safe"}, SAFE)
        self.assertEqual({p for p, r in got.items() if r["verdict"] == "unclear"}, UNCLEAR)
        self.assertEqual({p for p, r in got.items() if r["verdict"] == "leave alone"}, LEAVE)

    def test_every_row_has_reason(self):
        for row in self.review:
            self.assertTrue(row["reason"], row)
            self.assertTrue(row["order"], row)
            self.assertTrue(row["memo_entity_id"], row)

    def test_reasons(self):
        got = self.by_psp()
        self.assertIn("success=false", got["INVREF101"]["reason"])
        self.assertIn("added once", got["INVREF101"]["reason"])
        self.assertIn("still processing", got["INVWAIT104"]["reason"])
        self.assertIn("refund succeeded", got["INVOK105"]["reason"])
        self.assertIn("already FAILED", got["INVFAILED106"]["reason"])
        self.assertIn("NULL", got["INVNULL107"]["reason"])
        self.assertIn("REFUND_FAILED", got["INVRF108"]["reason"])
        self.assertIn("ask Adyen", got["INVRF108"]["reason"])
        self.assertIn("CANCEL_OR_REFUND", got["INVCANCEL109"]["reason"])
        self.assertIn("2 REFUND notifications", got["INVMULTI111"]["reason"])
        self.assertIn("no original_reference", got["INVNOORIG112"]["reason"])
        self.assertIn("differs from credit memo", got["INVMISMATCH113"]["reason"])
        self.assertIn("not a positive number", got["INVZERO115"]["reason"])
        self.assertIn("total_refunded is 22.0000", got["INVNOMEMO116"]["reason"])
        self.assertIn("total_refunded is 68.0000", got["INVTWICE122"]["reason"])
        self.assertIn("unit or amount differs", got["INVUNIT124"]["reason"])

    def test_before_and_after_shown_for_safe_rows(self):
        got = self.by_psp()
        self.assertEqual(got["INVDND121"]["total_refunded_now"], "68.0000")
        self.assertEqual(got["INVDND121"]["total_refunded_after"], "34.0000")
        self.assertEqual(got["INVPART114A"]["total_refunded_after"], "0.0000")
        self.assertEqual(got["INVPART114B"]["total_refunded_after"], "0.0000")
        self.assertEqual(got["INVJPY123"]["total_refunded_after"], "0.0000")
        self.assertEqual(got["INVTWICE122"]["total_refunded_after"], "")

    def test_sql_is_update_only_one_transaction_and_ends_rollback(self):
        found = statements(self.sql)
        self.assertEqual(found[0], "START TRANSACTION;")
        self.assertEqual(found[-1], "ROLLBACK;")
        updates = found[1:-1]
        self.assertEqual(len(updates), 21)  # 11 memos, 10 payments
        for statement in updates:
            self.assertTrue(statement.startswith("UPDATE "), statement)
        lowered = " ".join(" ".join(found).lower().split())
        for banned in (" insert ", " delete ", " drop ", " alter ", " create ", " truncate ", " select "):
            self.assertNotIn(banned, f" {lowered} ")
        for table in ("sales_order", "sales_creditmemo", "sales_invoice"):
            self.assertNotIn(table, lowered)

    def test_sql_only_safe_rows_each_with_order_comment(self):
        for psp in SAFE:
            self.assertIn(repair_refused.sql_quote(psp), self.sql)
        for psp in UNCLEAR | LEAVE:
            self.assertNotIn(repair_refused.sql_quote(psp), self.sql)
        lines = self.sql.splitlines()
        for index, line in enumerate(lines):
            if line.startswith("UPDATE "):
                self.assertTrue(lines[index - 1].startswith("-- order "), lines[index - 1])

    def test_sql_names_exact_values(self):
        self.assertIn(
            "UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 101 "
            "AND pspreference = 'INVREF101' AND amount = 34.0000 AND status = 'COMPLETED';",
            self.sql,
        )
        self.assertIn(
            "UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4101 "
            "AND pspreference = 'INVPAY101' AND total_refunded = 34.0000;",
            self.sql,
        )
        self.assertIn(
            "UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4114 "
            "AND pspreference = 'INVPAY114' AND total_refunded = 35.0000;",
            self.sql,
        )
        self.assertNotIn("total_refunded - ", self.sql.replace("-- ", ""))

    def test_sample_files_match_generated_outputs(self):
        self.assertEqual(read_csv(SAMPLE_REVIEW), self.review)
        with open(SAMPLE_SQL, encoding="utf-8") as handle:
            sample_sql = handle.read()
        self.assertEqual(sample_sql, self.sql)
        self.assertTrue(sample_sql.rstrip().endswith("ROLLBACK;"))

    def test_sqlite_copy_after_fix(self):
        db = make_db(read_csv(CREDITMEMOS), read_csv(PAYMENTS))
        before_memos, before_totals = snapshot(db)
        apply_sql(db, self.sql)
        memos, totals = snapshot(db)
        got = self.by_psp()
        safe_ids = {int(got[p]["memo_entity_id"]) for p in SAFE}
        for entity_id, status in memos.items():
            if entity_id in safe_ids:
                self.assertEqual(status, "FAILED")
            else:
                self.assertEqual(status, before_memos[entity_id])
        expected = dict(before_totals)
        expected.update({4101: 0, 4102: 20, 4103: 0, 4109: 0, 4114: 0, 4117: 0, 4119: 0, 4120: 0, 4121: 34, 4123: 0})
        self.assertEqual(totals, expected)

    def test_no_database_or_network_in_script(self):
        with open(os.path.join(HERE, "repair_refused.py"), encoding="utf-8") as handle:
            source = handle.read()
        for banned in ("sqlite3", "mysql", "requests", "urllib", "http", "socket", "subprocess"):
            self.assertNotIn(banned, source)


# What TRUTH.md says the tables should hold, per case.
TRUTH_MEMOS = {
    1: "FAILED", 2: "FAILED", 3: "COMPLETED", 4: "FAILED", 5: "FAILED", 6: "COMPLETED",
    7: "FAILED", 8: "FAILED", 9: "FAILED", 10: "FAILED", 11: "FAILED",
}
TRUTH_TOTALS = {1: 0, 2: 34, 3: 0, 4: 14, 5: 0, 6: 0, 7: 0, 8: 0}
# Where the kit says "unclear", writes no line, and so stays short of TRUTH.md:
# memo 7 (REFUND_FAILED after a success; Adyen may still have paid) and
# memo 10 (empty pspreference, artificial).
LEFT_FOR_A_PERSON_MEMOS = {7: "COMPLETED", 10: "WAITING_FOR_WEBHOOK"}
LEFT_FOR_A_PERSON_TOTALS = {5: 72.5}
EXPECTED_VERDICTS = {
    1: "safe", 2: "safe", 3: "leave alone", 4: "safe", 5: "safe", 6: "leave alone",
    7: "unclear", 8: "safe", 9: "leave alone", 10: "unclear", 11: "safe",
}


@unittest.skipUnless(os.path.isdir(BENCH), "bench/adyen_real_rows is not here")
class PluginRowsTest(unittest.TestCase):
    """Rows written by the plugin's own code, all three versions."""

    def run_version(self, version, tmp, named=None, with_payments=True):
        src = os.path.join(BENCH, version)
        payments = os.path.join(BENCH, "observed", version, "order_payments.csv")
        review_path = os.path.join(tmp, "review.csv")
        sql_path = os.path.join(tmp, "fix.sql")
        results = repair_refused.run(
            os.path.join(src, "orders.csv"),
            os.path.join(src, "creditmemos.csv"),
            os.path.join(src, "notifications.csv"),
            payments if with_payments else None,
            review_path,
            sql_path,
            version if named is None else named,
        )
        with open(sql_path, encoding="utf-8") as handle:
            return results, handle.read()

    def fresh_db(self, version):
        return make_db(
            read_csv(os.path.join(BENCH, version, "creditmemos.csv")),
            read_csv(os.path.join(BENCH, "observed", version, "order_payments.csv")),
        )

    def test_verdicts_match_truth(self):
        for version in VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                results, _ = self.run_version(version, tmp)
                got = {int(row["memo_entity_id"]): row["verdict"] for row in results}
                self.assertEqual(got, EXPECTED_VERDICTS)
                for row in results:
                    entity_id = int(row["memo_entity_id"])
                    if row["verdict"] == "safe":
                        self.assertEqual(TRUTH_MEMOS[entity_id], "FAILED")
                    if row["verdict"] == "leave alone":
                        self.assertEqual(TRUTH_MEMOS[entity_id], row["memo_status"])

    def test_every_sql_line_matches_truth(self):
        for version in VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                _, sql = self.run_version(version, tmp)
                updates = [s for s in statements(sql) if s.startswith("UPDATE ")]
                self.assertEqual(len(updates), 6 + 6)
                for statement in updates:
                    if statement.startswith("UPDATE adyen_creditmemo"):
                        entity_id = int(statement.split("WHERE entity_id = ")[1].split(" ")[0])
                        self.assertEqual(TRUTH_MEMOS[entity_id], "FAILED", statement)
                    else:
                        entity_id = int(statement.split("WHERE entity_id = ")[1].split(" ")[0])
                        new_total = float(statement.split("SET total_refunded = ")[1].split(" ")[0])
                        self.assertEqual(new_total, TRUTH_TOTALS[entity_id], statement)

    def test_tables_after_fix_match_truth(self):
        for version in VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                _, sql = self.run_version(version, tmp)
                db = self.fresh_db(version)
                apply_sql(db, sql)
                memos, totals = snapshot(db)
                expected_memos = dict(TRUTH_MEMOS)
                expected_memos.update(LEFT_FOR_A_PERSON_MEMOS)
                expected_totals = dict(TRUTH_TOTALS)
                expected_totals.update(LEFT_FOR_A_PERSON_TOTALS)
                self.assertEqual(memos, expected_memos)
                self.assertEqual(totals, expected_totals)

    def test_running_fix_twice_changes_nothing_more(self):
        for version in VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                _, sql = self.run_version(version, tmp)
                db = self.fresh_db(version)
                apply_sql(db, sql)
                once = snapshot(db)
                apply_sql(db, sql)
                self.assertEqual(snapshot(db), once)

    def test_rollback_as_written_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, sql = self.run_version("v10.10.4", tmp)
            db = self.fresh_db("v10.10.4")
            before = snapshot(db)
            apply_sql(db, sql, commit=False)
            self.assertEqual(snapshot(db), before)

    def test_table_changed_since_export_is_not_touched(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, sql = self.run_version("v10.10.4", tmp)
            db = self.fresh_db("v10.10.4")
            db.execute("UPDATE adyen_order_payment SET total_refunded = 68 WHERE entity_id = 1")
            db.commit()
            apply_sql(db, sql)
            _, totals = snapshot(db)
            self.assertEqual(totals[1], 68)

    def test_version_not_named_writes_no_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            results, sql = self.run_version("v10.10.4", tmp, named="")
            self.assertEqual([s for s in statements(sql) if s.startswith("UPDATE")], [])
            self.assertNotIn("safe", {row["verdict"] for row in results})
            self.assertIn("plugin version not named", results[0]["reason"])

    def test_unchecked_version_writes_no_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            results, sql = self.run_version("v10.10.4", tmp, named="9.6.0")
            self.assertEqual([s for s in statements(sql) if s.startswith("UPDATE")], [])
            self.assertIn("was not checked", results[0]["reason"])

    def test_without_payment_export_writes_no_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            results, sql = self.run_version("v10.10.4", tmp, with_payments=False)
            self.assertEqual([s for s in statements(sql) if s.startswith("UPDATE")], [])
            self.assertIn("no adyen_order_payment export", results[0]["reason"])

    def test_bench_rows_are_the_same_in_all_versions(self):
        for name in ("orders.csv", "creditmemos.csv", "notifications.csv"):
            first = read_csv(os.path.join(BENCH, VERSIONS[0], name))
            for version in VERSIONS[1:]:
                self.assertEqual(read_csv(os.path.join(BENCH, version, name)), first)


@unittest.skipUnless(os.path.isdir(NEXT_BENCH), "bench/kit_next_versions is not here")
class NextVersionRowsTest(unittest.TestCase):
    """Rows written by the plugin's own code in 10.11.4 and 11.6.0."""

    def run_version(self, version, tmp):
        src = os.path.join(NEXT_BENCH, version)
        observed = os.path.join(NEXT_BENCH, "observed", version)
        review_path = os.path.join(tmp, "review.csv")
        sql_path = os.path.join(tmp, "fix.sql")
        results = repair_refused.run(
            os.path.join(src, "orders.csv"),
            os.path.join(src, "creditmemos.csv"),
            os.path.join(src, "notifications.csv"),
            os.path.join(observed, "order_payments.csv"),
            review_path,
            sql_path,
            version,
        )
        with open(sql_path, encoding="utf-8") as handle:
            return results, handle.read()

    def run_reference(self, tmp):
        src = os.path.join(BENCH, "v10.10.4")
        observed = os.path.join(BENCH, "observed", "v10.10.4")
        sql_path = os.path.join(tmp, "ref_fix.sql")
        repair_refused.run(
            os.path.join(src, "orders.csv"),
            os.path.join(src, "creditmemos.csv"),
            os.path.join(src, "notifications.csv"),
            os.path.join(observed, "order_payments.csv"),
            os.path.join(tmp, "ref_review.csv"),
            sql_path,
            "10.10.4",
        )
        with open(sql_path, encoding="utf-8") as handle:
            return handle.read()

    def fresh_db(self, version):
        return make_db(
            read_csv(os.path.join(NEXT_BENCH, version, "creditmemos.csv")),
            read_csv(os.path.join(NEXT_BENCH, "observed", version, "order_payments.csv")),
        )

    def test_all_eight_stories_are_present(self):
        for version in NEXT_VERSIONS:
            with self.subTest(version=version):
                memos = read_csv(os.path.join(NEXT_BENCH, version, "creditmemos.csv"))
                orders = {row["order_number"] for row in memos}
                self.assertEqual(orders, {"00090000%d" % i for i in range(1, 9)})
                self.assertEqual(len(memos), 11)

    def test_verdicts_match_truth(self):
        expected = dict(EXPECTED_VERDICTS)
        expected[7] = "leave alone"
        for version in NEXT_VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                results, _ = self.run_version(version, tmp)
                got = {int(row["memo_entity_id"]): row["verdict"] for row in results}
                self.assertEqual(got, expected)
                for row in results:
                    entity_id = int(row["memo_entity_id"])
                    if row["verdict"] == "safe":
                        self.assertEqual(TRUTH_MEMOS[entity_id], "FAILED")
                    if row["verdict"] == "leave alone":
                        self.assertEqual(TRUTH_MEMOS[entity_id], row["memo_status"])
                memo7 = next(row for row in results if int(row["memo_entity_id"]) == 7)
                self.assertEqual(memo7["memo_status"], "FAILED")
                self.assertIn("already FAILED", memo7["reason"])

    def test_story_5_is_already_right_and_writes_no_fix_line(self):
        for version in NEXT_VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                results, sql = self.run_version(version, tmp)
                memo7 = next(row for row in results if int(row["memo_entity_id"]) == 7)
                self.assertEqual(memo7["verdict"], "leave alone")
                self.assertIn("already FAILED", memo7["reason"])
                self.assertNotIn("000900005", sql)
                for statement in statements(sql):
                    if statement.startswith("UPDATE adyen_creditmemo"):
                        entity_id = int(statement.split("WHERE entity_id = ")[1].split(" ")[0])
                        self.assertNotEqual(entity_id, 7, statement)
                    elif statement.startswith("UPDATE adyen_order_payment"):
                        entity_id = int(statement.split("WHERE entity_id = ")[1].split(" ")[0])
                        self.assertNotEqual(entity_id, 5, statement)

    def test_other_seven_stories_match_10_10_4_fix_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            reference = self.run_reference(tmp)
            before = [s for s in statements(reference) if s.startswith("UPDATE ")]
            for version in NEXT_VERSIONS:
                with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp2:
                    _, sql = self.run_version(version, tmp2)
                    got = [s for s in statements(sql) if s.startswith("UPDATE ")]
                    self.assertEqual(got, before)

    def test_tables_after_fix_match_truth(self):
        for version in NEXT_VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                _, sql = self.run_version(version, tmp)
                db = self.fresh_db(version)
                apply_sql(db, sql)
                memos, totals = snapshot(db)
                expected_memos = dict(TRUTH_MEMOS)
                expected_memos[10] = "WAITING_FOR_WEBHOOK"
                expected_totals = dict(TRUTH_TOTALS)
                expected_totals[5] = 72.5
                self.assertEqual(memos, expected_memos)
                self.assertEqual(totals, expected_totals)

    def test_running_fix_twice_changes_nothing_more(self):
        for version in NEXT_VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                _, sql = self.run_version(version, tmp)
                db = self.fresh_db(version)
                apply_sql(db, sql)
                once = snapshot(db)
                apply_sql(db, sql)
                self.assertEqual(snapshot(db), once)



REFUSED = "9,R1,P1,1001,REFUND,false,3400,EUR,Insufficient in-process funds on account,2026-11-02 09:00:05\n"


class ProbeRowsTest(unittest.TestCase):
    """Rows built by hand from what the plugin wrote in the side runs."""

    def assert_no_line(self, results, sql, word):
        self.assertEqual([s for s in statements(sql) if s.startswith("UPDATE")], [])
        self.assertEqual(results[0]["verdict"], "unclear")
        self.assertIn(word, results[0]["reason"])

    def test_same_row_reprocessed_by_hand_added_twice(self):
        # probes.txt: "refused, same row reprocessed by hand": 68.0000, one notification
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", REFUSED, "1,P1,1001,68.0000,68.0000\n"
        )
        self.assert_no_line(results, sql, "added twice")

    def test_ignore_setting_or_on_hold_leaves_memo_waiting(self):
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,WAITING_FOR_WEBHOOK\n", REFUSED, "1,P1,1001,68.0000,0.0000\n"
        )
        self.assert_no_line(results, sql, "still WAITING_FOR_WEBHOOK")

    def test_order_complete_at_the_time_is_already_failed(self):
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,FAILED\n", REFUSED, "1,P1,1001,68.0000,0.0000\n"
        )
        self.assertEqual([s for s in statements(sql) if s.startswith("UPDATE")], [])
        self.assertEqual(results[0]["verdict"], "leave alone")

    def test_odd_success_spellings_write_no_line(self):
        # probes.txt: success '1', '0' and 'TRUE' on a processing order all ended COMPLETED
        for spelling in ("1", "0", "TRUE", "False", "no"):
            with self.subTest(success=spelling):
                note = f"9,R1,P1,1001,REFUND,{spelling},3400,EUR,,2026-11-02 09:00:05\n"
                results, sql = run_rows(
                    "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", note, "1,P1,1001,68.0000,34.0000\n"
                )
                self.assert_no_line(results, sql, "neither true nor false")

    def test_refused_then_success_same_reference(self):
        # probes.txt: "refused then later success, same reference, processing": 68.0000
        notes = REFUSED + "10,R1,P1,1001,REFUND,true,3400,EUR,,2026-11-02 12:00:00\n"
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", notes, "1,P1,1001,68.0000,68.0000\n"
        )
        self.assert_no_line(results, sql, "2 REFUND notifications")

    def test_retry_on_closed_order_leaves_no_memo(self):
        # probes.txt: "refused then retry, processing" on an order closed later:
        # the retry is added to the total and has no memo row
        notes = REFUSED + "10,R2,P1,1001,REFUND,true,3400,EUR,,2026-11-02 12:00:00\n"
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", notes, "1,P1,1001,68.0000,68.0000\n"
        )
        self.assert_no_line(results, sql, "explain 34.0000")

    def test_refund_failed_without_the_first_notification(self):
        # the REFUND row can be gone after the plugin's 90-day cleanup
        note = "9,R1,P1,1001,REFUND_FAILED,true,3400,EUR,Refund Failed,2026-11-04 09:00:00\n"
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", note, "1,P1,1001,68.0000,34.0000\n"
        )
        self.assert_no_line(results, sql, "ask Adyen")

    def test_other_completed_memo_without_notification_blocks_the_payment(self):
        memos = (
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n"
            "2,1001,R0,P1,700,10.0000,1,COMPLETED\n"
        )
        results, sql = run_rows(memos, REFUSED, "1,P1,1001,68.0000,44.0000\n")
        self.assert_no_line(results, sql, "credit memo 2")

    def test_order_closed_notification_blocks_the_payment(self):
        notes = REFUSED + "10,X9,,1001,ORDER_CLOSED,false,6800,EUR,,2026-11-02 12:00:00\n"
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", notes, "1,P1,1001,68.0000,34.0000\n"
        )
        self.assert_no_line(results, sql, "ORDER_CLOSED")

    def test_payment_row_of_another_payment(self):
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", REFUSED, "1,P7,1001,68.0000,34.0000\n"
        )
        self.assert_no_line(results, sql, "not the refund's original_reference")

    def test_payment_row_missing(self):
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", REFUSED, "2,P1,1001,68.0000,34.0000\n"
        )
        self.assert_no_line(results, sql, "not in the export")

    def test_currency_units_follow_the_plugin(self):
        # probes.txt: JPY 3400 -> 3400, KWD 3400 -> 3.4, IQD 3400 -> 34 (the plugin's own oddity)
        for currency, amount in (("JPY", "3400.0000"), ("KWD", "3.4000"), ("IQD", "34.0000"), ("EUR", "34.0000")):
            with self.subTest(currency=currency):
                note = f"9,R1,P1,1001,REFUND,false,3400,{currency},refused,2026-11-02 09:00:05\n"
                results, sql = run_rows(
                    f"1,1001,R1,P1,701,{amount},1,COMPLETED\n", note, f"1,P1,1001,9999.0000,{amount}\n"
                )
                self.assertEqual(results[0]["verdict"], "safe", results[0]["reason"])
                self.assertIn("SET total_refunded = 0.0000", sql)
                self.assertIn(f"AND total_refunded = {amount};", sql)

    def test_wrong_unit_writes_no_line(self):
        note = "9,R1,P1,1001,REFUND,false,3400,JPY,refused,2026-11-02 09:00:05\n"
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", note, "1,P1,1001,6800.0000,34.0000\n"
        )
        self.assert_no_line(results, sql, "unit or amount differs")

    def test_version_may_be_written_with_v(self):
        results, sql = run_rows(
            "1,1001,R1,P1,701,34.0000,1,COMPLETED\n", REFUSED, "1,P1,1001,68.0000,34.0000\n",
            version="v11.5.0",
        )
        self.assertEqual(results[0]["verdict"], "safe")
        self.assertIn("Plugin version named by the user: 11.5.0", sql)

    def test_quote_in_reference_is_escaped(self):
        note = "9,R'1,P1,1001,REFUND,false,3400,EUR,refused,2026-11-02 09:00:05\n"
        results, sql = run_rows(
            "1,1001,R'1,P1,701,34.0000,1,COMPLETED\n", note, "1,P1,1001,68.0000,34.0000\n"
        )
        self.assertEqual(results[0]["verdict"], "safe")
        self.assertIn("pspreference = 'R''1'", sql)

    def test_command_line_needs_four_exports(self):
        with self.assertRaises(SystemExit):
            repair_refused.main(["repair_refused.py", ORDERS, CREDITMEMOS, NOTIFICATIONS])


if __name__ == "__main__":
    unittest.main()
