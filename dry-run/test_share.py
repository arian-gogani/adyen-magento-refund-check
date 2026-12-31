#!/usr/bin/env python3
"""Tests for --share, the closing count and the earlier-run note.

Four groups:
1. Markers: every id, number, reference and time of the inputs carries a
   marker, and no marker and no input value may be in share.csv. Also for
   broken inputs and odd reasons.
2. The old command: review.csv and fix.sql are the same bytes with and without
   --share, on the sample files and on every saved run of
   bench/dnd_nap_dryrun_harder (the 50 invented refunds). The bench folder is
   only read, the kit runs in a temporary folder.
3. The count and sum per verdict and currency.
4. The note about files of an earlier run.
"""

from __future__ import annotations

import contextlib
import csv
import io
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal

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
SAMPLE_SHARE = os.path.join(HERE, "share.csv")
HARDER = os.path.normpath(os.path.join(HERE, "..", "..", "..", "bench", "dnd_nap_dryrun_harder"))

MEMO_COLS = [
    "entity_id", "order_number", "pspreference", "original_reference", "creditmemo_id",
    "amount", "adyen_order_payment_id", "status",
]
NOTE_COLS = [
    "entity_id", "pspreference", "original_reference", "merchant_reference", "event_code",
    "success", "amount_value", "amount_currency", "reason", "created_at",
]
PAY_COLS = ["entity_id", "pspreference", "merchant_reference", "amount", "total_refunded"]
ORDER_COLS = ["order_number", "state", "currency"]

# The marker. Every id, number, reference and time of the marked inputs holds
# one of these, so one search of share.csv finds any of them.
MARK = "7731"
WORD = "ZQXJ"
TIME_MARK = "23:57:4"

# Columns of the exports that hold ids, numbers and references.
ID_COLUMNS = (
    "entity_id", "order_number", "increment_id", "order_increment_id", "pspreference",
    "original_reference", "merchant_reference", "creditmemo_id", "adyen_order_payment_id",
    "order_id", "parent_id", "payment_id", "last_trans_id",
)

ALLOWED_AMOUNT =re.compile(r"^(-?\d+\.\d{4}|unreadable|not confirmed)$")
ALLOWED_CURRENCY = re.compile(r"^([A-Z]{3}|unknown|other)$")
ALLOWED_STATES = {"unknown", "other"}
for _word in repair_refused.SHARE_ORDER_STATES:
    ALLOWED_STATES |= {_word, _word + repair_refused.OTHER_SPELLING}
ALLOWED_STATUSES = {"unknown", "other"}
for _word in repair_refused.SHARE_MEMO_STATUSES:
    ALLOWED_STATUSES |= {_word, _word + repair_refused.OTHER_SPELLING}
ALLOWED_CODES = set(repair_refused.SHARE_REASONS)
ALLOWED_ADYEN = set(repair_refused.SHARE_ADYEN_REASONS.values()) | {"other"}
ALLOWED_LOOK_UP = set(repair_refused.SHARE_REASONS.values())


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def read_text(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, cols, rows, **kwargs):
    with open(path, "w", newline="", encoding=kwargs.pop("encoding", "utf-8")) as handle:
        writer = csv.writer(handle, **kwargs)
        writer.writerow(cols)
        for row in rows:
            writer.writerow([row.get(col, "") for col in cols])


def call_main(args, cwd=None):
    """Runs the command line. Returns exit code, screen text and error text."""
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    if cwd:
        os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = repair_refused.main(["repair_refused.py"] + args)
            except SystemExit as stop:
                code = stop.code
    finally:
        os.chdir(old)
    return code, out.getvalue(), err.getvalue()


def check_only_fixed_words(test, rows, review_len):
    """Every cell of share.csv is a line number, a number written anew, three
    letters, or a word of the lists inside the program."""
    test.assertEqual(len(rows), review_len)
    for position, row in enumerate(rows):
        test.assertEqual(list(row), repair_refused.SHARE_HEADER)
        test.assertEqual(row["row"], str(position + 2))
        test.assertRegex(row["amount"], ALLOWED_AMOUNT)
        test.assertRegex(row["currency"], ALLOWED_CURRENCY)
        test.assertIn(row["order_state"], ALLOWED_STATES)
        test.assertIn(row["memo_status"], ALLOWED_STATUSES)
        test.assertIn(row["verdict"], ("safe", "unclear", "leave alone", "other"))
        code, _, adyen = row["reason_code"].partition(":")
        test.assertIn(code, ALLOWED_CODES)
        if adyen:
            test.assertIn(adyen, ALLOWED_ADYEN)
        test.assertIn(row["look_up"], ALLOWED_LOOK_UP)
        test.assertEqual(row["look_up"], repair_refused.SHARE_REASONS[code])


def check_no_secret(test, text, rows, secrets, label=""):
    """For inputs whose ids are short (the sample files and the bench sets use
    ids such as 45 and 101, which also occur as line numbers and in amounts):
    a value of six characters or more may be nowhere in the text, and no cell
    other than the line number may be equal to any value at all."""
    cells = {value for row in rows for key, value in row.items() if key != "row"}
    for secret in secrets:
        if len(secret) >= 6:
            test.assertNotIn(secret, text, (label, secret))
        test.assertNotIn(secret, cells, (label, secret))


def secrets_of(tables):
    """Every value of the inputs that must not be in share.csv: all cells of
    the id, number and reference columns, every time, every reason text."""
    found = set()
    for cols, rows in tables:
        for row in rows:
            for col in cols:
                value = (row.get(col) or "").strip()
                if not value:
                    continue
                if col.lower() in ID_COLUMNS or col in ("created_at", "reason"):
                    found.add(value)
                    if col == "created_at":
                        found.update(value.split())
    return found


# ---------------------------------------------------------------------------
# Marked inputs. Each story is one order with its own payment.
# ---------------------------------------------------------------------------

class Marked:
    def __init__(self):
        self.orders, self.memos, self.notes, self.pays = [], [], [], []
        self.n = 0

    def story(self, memo_amount="34.0000", status="COMPLETED", success="false", event="REFUND",
              value="3400", currency="EUR", reason="Insufficient in-process funds on account",
              total="34.0000", state="processing", note=True, memo=None, extra_notes=(),
              pay=True, order_currency=None):
        self.n += 1
        n = self.n
        order = f"9{MARK}{n:05d}"
        psp = f"{WORD}REF{MARK}{n:05d}"
        orig = f"{WORD}PAY{MARK}{n:05d}"
        pay_id = f"4{MARK}{n:04d}"
        self.orders.append({"order_number": order, "state": state,
                            "currency": currency if order_currency is None else order_currency})
        row = {
            "entity_id": f"1{MARK}{n:04d}", "order_number": order, "pspreference": psp,
            "original_reference": orig, "creditmemo_id": f"5{MARK}{n:04d}", "amount": memo_amount,
            "adyen_order_payment_id": pay_id, "status": status,
        }
        row.update(memo or {})
        self.memos.append(row)
        if note:
            self.notes.append({
                "entity_id": f"8{MARK}{n:04d}", "pspreference": row["pspreference"],
                "original_reference": orig, "merchant_reference": order, "event_code": event,
                "success": success, "amount_value": value, "amount_currency": currency,
                "reason": reason, "created_at": f"2026-11-0{n % 9 + 1} {TIME_MARK}{n % 10}",
            })
        for index, more in enumerate(extra_notes):
            base = {
                "entity_id": f"8{MARK}{n:03d}{index}", "pspreference": row["pspreference"],
                "original_reference": orig, "merchant_reference": order, "event_code": "REFUND",
                "success": "true", "amount_value": value, "amount_currency": currency,
                "reason": "", "created_at": f"2026-11-1{index} {TIME_MARK}{n % 10}",
            }
            base.update(more)
            self.notes.append(base)
        if pay:
            self.pays.append({"entity_id": pay_id, "pspreference": orig, "merchant_reference": order,
                              "amount": "68.0000", "total_refunded": total})
        return row

    def tables(self):
        return [(ORDER_COLS, self.orders), (MEMO_COLS, self.memos),
                (NOTE_COLS, self.notes), (PAY_COLS, self.pays)]

    def write(self, folder):
        paths = {}
        for name, (cols, rows) in zip(("orders", "memos", "notes", "pays"), self.tables()):
            paths[name] = os.path.join(folder, name + ".csv")
            write_csv(paths[name], cols, rows)
        return paths


def build_marked():
    """One story for every place where the kit decides, plus odd reasons."""
    m = Marked()
    want = []

    def add(code, **kwargs):
        m.story(**kwargs)
        want.append(code)

    add("refused_added_once:insufficient_funds")
    add("refused_added_once:other", reason=f"Declined by {WORD}REF{MARK}99999 for order 9{MARK}00001")
    add("refused_added_once:other", reason=f'weird, "quoted" {WORD}\nsecond line at {TIME_MARK}9')
    add("refused_added_once:insufficient_funds", reason="  insufficient   IN-PROCESS funds on account ")
    add("refused_added_once", reason="")
    add("memo_already_failed", status="FAILED")
    add("memo_reference_empty", memo={"pspreference": ""}, note=False)
    add("refused_but_memo_waiting", status="WAITING_FOR_WEBHOOK")
    add("waiting_for_webhook", status="WAITING_FOR_WEBHOOK", note=False)
    add("memo_status_unknown", status=f"DONE{WORD}{MARK}")
    add("no_notification", note=False, total="0.0000")
    add("refund_failed_event:refund_failed", event="REFUND_FAILED", reason="Refund Failed")
    add("untested_event", event=f"CANCEL_{WORD}", reason="")
    add("several_notifications", extra_notes=({},))
    add("success_empty:other", success="NULL", reason=f"{WORD} unknown")
    add("refund_succeeded", success="true", reason="")
    add("success_odd_spelling:insufficient_funds", success="FALSE")
    add("memo_original_reference_empty:insufficient_funds", memo={"original_reference": ""})
    add("original_reference_differs:insufficient_funds",
        memo={"original_reference": f"{WORD}ELSE{MARK}00001"})
    add("memo_amount_not_positive:insufficient_funds", memo_amount=f"abc{WORD}{MARK}")
    add("notification_amount_unusable:insufficient_funds", value=f"x{MARK}99")
    add("amount_or_unit_differs:insufficient_funds", value="340000")
    add("payment_id_missing:insufficient_funds", memo={"adyen_order_payment_id": ""}, pay=False)
    add("memo_id_missing:insufficient_funds", memo={"entity_id": ""})
    add("order_number_missing:insufficient_funds", memo={"order_number": ""})
    m.notes[-1]["merchant_reference"] = ""
    add("payment_not_in_export:insufficient_funds", pay=False)
    add("payment_total_unreadable:insufficient_funds", total=f"NULL{WORD}")
    add("total_not_explained:insufficient_funds", total="68.0000")
    add("refused_added_once:insufficient_funds", currency="JPY", value="3400", memo_amount="3400.0000",
        total="3400.0000")
    # The order of story 1 gets an ORDER_CLOSED of its own further down, in a
    # separate run, so that story 1 stays safe here.
    # notification_original_reference_empty
    m.story()
    m.notes[-1]["original_reference"] = ""
    want.append("notification_original_reference_empty:insufficient_funds")
    # payment_reference_differs
    m.story()
    m.pays[-1]["pspreference"] = f"{WORD}OTHER{MARK}00002"
    want.append("payment_reference_differs:insufficient_funds")
    # other_memo_unexplained: a second completed memo on the same payment, no notification
    first = m.story(total="54.0000")
    want.append("other_memo_unexplained:insufficient_funds")
    m.memos.append(dict(first, entity_id=f"1{MARK}8888", pspreference=f"{WORD}LONE{MARK}00003",
                        creditmemo_id=f"5{MARK}8888", amount="20.0000"))
    want.append("no_notification")
    # Odd words in the state, status and currency columns.
    add("refused_added_once:insufficient_funds", state="Processing")
    add("refused_added_once:insufficient_funds", state=f"custom_{WORD}_{MARK}")
    add("refused_added_once:insufficient_funds", status="completed")
    add("notification_amount_unusable:insufficient_funds", currency="", order_currency=f"{WORD}{MARK}")
    # An order number in the amount column, as a shifted column would put it.
    m.story(memo_amount=f"9{MARK}00001")
    want.append("amount_or_unit_differs:insufficient_funds")
    return m, want


class MarkedShareTest(unittest.TestCase):
    """Group 1: no id, number, reference or time of the inputs is in share.csv."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.marked, cls.want = build_marked()
        cls.paths = cls.marked.write(cls.tmp.name)
        cls.review_path = os.path.join(cls.tmp.name, "review.csv")
        cls.sql_path = os.path.join(cls.tmp.name, "fix.sql")
        cls.share_path = os.path.join(cls.tmp.name, "share.csv")
        cls.results = repair_refused.run(
            cls.paths["orders"], cls.paths["memos"], cls.paths["notes"], cls.paths["pays"],
            cls.review_path, cls.sql_path, "10.10.4", cls.share_path,
        )
        cls.text = read_text(cls.share_path)
        cls.rows = read_csv(cls.share_path)
        cls.review = read_csv(cls.review_path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_markers_do_reach_the_review_list(self):
        # Proof that the search below can find something: review.csv is full of them.
        review_text = read_text(self.review_path)
        for needle in (MARK, WORD, TIME_MARK):
            self.assertIn(needle, review_text)
        self.assertGreater(review_text.count(MARK), 100)

    def test_no_marker_in_share(self):
        for needle in (MARK, WORD, TIME_MARK, WORD.lower()):
            self.assertNotIn(needle, self.text)

    def test_no_input_value_in_share(self):
        secrets = secrets_of(self.marked.tables())
        self.assertGreater(len(secrets), 150)
        for secret in secrets:
            if secret.lower() in ("refund failed",):
                continue
            self.assertNotIn(secret, self.text, secret)

    def test_no_time_of_day_and_no_date_in_share(self):
        self.assertIsNone(re.search(r"\d{1,2}:\d{2}", self.text))
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}", self.text))

    def test_only_fixed_words(self):
        check_only_fixed_words(self, self.rows, len(self.review))

    def test_same_order_and_same_verdict_as_review(self):
        self.assertEqual(len(self.rows), len(self.marked.memos))
        for share, review in zip(self.rows, self.review):
            self.assertEqual(share["verdict"], review["verdict"])

    def test_row_is_the_line_number_in_both_files(self):
        # Rows are counted as a spreadsheet counts them, header is row 1.
        with open(self.review_path, newline="", encoding="utf-8") as handle:
            review_lines = list(csv.reader(handle))
        with open(self.share_path, newline="", encoding="utf-8") as handle:
            share_lines = list(csv.reader(handle))
        for share in self.rows:
            number = int(share["row"])
            self.assertEqual(share_lines[number - 1][0], share["row"])
            self.assertEqual(review_lines[number - 1][-2], share["verdict"])

    def test_every_reason_code(self):
        self.assertEqual([row["reason_code"] for row in self.rows], self.want)

    def test_odd_reasons_become_other(self):
        self.assertEqual(self.rows[1]["reason_code"], "refused_added_once:other")
        self.assertEqual(self.rows[2]["reason_code"], "refused_added_once:other")
        self.assertEqual(self.rows[1]["verdict"], "safe")

    def test_odd_words_become_other_or_a_list_word(self):
        by_code = self.rows[-5:]
        self.assertEqual(by_code[0]["order_state"], "processing (other spelling)")
        self.assertEqual(by_code[1]["order_state"], "other")
        self.assertEqual(by_code[2]["memo_status"], "COMPLETED (other spelling)")
        self.assertEqual(by_code[3]["currency"], "other")
        self.assertEqual(self.rows[9]["memo_status"], "other")

    def test_amounts(self):
        self.assertEqual(self.rows[0]["amount"], "34.0000")
        self.assertEqual(self.rows[19]["amount"], "unreadable")
        # An order number that stands in the amount column is not written.
        self.assertEqual(self.rows[-1]["amount"], "not confirmed")
        # No notification, so nothing confirms the amount.
        self.assertEqual(self.rows[10]["amount"], "not confirmed")

    def test_review_and_sql_do_not_change_with_share(self):
        with tempfile.TemporaryDirectory() as tmp:
            review, sql = os.path.join(tmp, "r.csv"), os.path.join(tmp, "f.sql")
            repair_refused.run(
                self.paths["orders"], self.paths["memos"], self.paths["notes"], self.paths["pays"],
                review, sql, "10.10.4",
            )
            self.assertEqual(sorted(os.listdir(tmp)), ["f.sql", "r.csv"])
            self.assertEqual(read_bytes(review), read_bytes(self.review_path))
            self.assertEqual(read_bytes(sql), read_bytes(self.sql_path))

    def test_codes_of_the_second_pass(self):
        m = Marked()
        m.story()
        cases = [
            ("", True, [], "version_not_named:insufficient_funds"),
            ("9.6.0", True, [], "version_not_checked:insufficient_funds"),
            ("10.10.4", False, [], "payment_export_missing:insufficient_funds"),
            ("10.10.4", True, [{"event_code": "ORDER_CLOSED", "pspreference": f"{WORD}CLOSE{MARK}"}],
             "order_closed_event:insufficient_funds"),
        ]
        for version, with_pay, more, want in cases:
            with self.subTest(want=want), tempfile.TemporaryDirectory() as tmp:
                paths = m.write(tmp)
                if more:
                    closed = dict(m.notes[0], **more[0])
                    write_csv(paths["notes"], NOTE_COLS, m.notes + [closed])
                share = os.path.join(tmp, "share.csv")
                repair_refused.run(
                    paths["orders"], paths["memos"], paths["notes"],
                    paths["pays"] if with_pay else None,
                    os.path.join(tmp, "review.csv"), os.path.join(tmp, "fix.sql"), version, share,
                )
                rows = read_csv(share)
                self.assertEqual(rows[0]["reason_code"], want)
                self.assertEqual(rows[0]["verdict"], "unclear")
                for needle in (MARK, WORD, TIME_MARK):
                    self.assertNotIn(needle, read_text(share))

    def test_total_would_go_negative_has_a_code(self):
        self.assertIn("total_would_go_negative", repair_refused.SHARE_REASONS)

    def test_a_row_without_a_code_becomes_other(self):
        row = repair_refused.share_row(2, {"verdict": f"{WORD}", "amount": "1", "currency": "EUR"})
        self.assertEqual(row["reason_code"], "other")
        self.assertEqual(row["verdict"], "other")
        odd = repair_refused.Row({"verdict": "unclear"})
        odd.code = f"{WORD}{MARK}"
        odd.adyen_reason = f"{WORD}{MARK}"
        row = repair_refused.share_row(3, odd)
        self.assertEqual(row["reason_code"], "other:other")
        self.assertNotIn(WORD, ",".join(row.values()))


class BrokenInputsShareTest(unittest.TestCase):
    """Group 1, broken exports: whatever the kit can still read, share.csv
    holds only fixed words."""

    def run_variant(self, change):
        marked, _ = build_marked()
        with tempfile.TemporaryDirectory() as tmp:
            paths = marked.write(tmp)
            change(marked, paths, tmp)
            share = os.path.join(tmp, "share.csv")
            review = os.path.join(tmp, "review.csv")
            repair_refused.run(
                paths["orders"], paths["memos"], paths["notes"], paths.get("pays"),
                review, os.path.join(tmp, "fix.sql"), "10.10.4", share,
            )
            text = read_text(share)
            rows = read_csv(share)
            review_rows = read_csv(review)
        for needle in (MARK, WORD, TIME_MARK, WORD.lower()):
            self.assertNotIn(needle, text)
        self.assertIsNone(re.search(r"\d{1,2}:\d{2}", text))
        check_only_fixed_words(self, rows, len(review_rows))
        for share_row, review_row in zip(rows, review_rows):
            self.assertEqual(share_row["verdict"], review_row["verdict"])
        return rows

    def test_broken_exports(self):
        def shifted(cols, by):
            return cols[by:] + cols[:by]

        def rewrite(name, cols_for_header, table, **kwargs):
            def change(marked, paths, tmp):
                cols, rows = marked.tables()[table]
                # Header in one order, cells in another: every value sits under a wrong name.
                with open(paths[name], "w", newline="", encoding=kwargs.get("encoding", "utf-8")) as handle:
                    writer = csv.writer(handle, delimiter=kwargs.get("delimiter", ","))
                    writer.writerow(cols_for_header(cols))
                    for row in rows:
                        writer.writerow([row.get(col, "") for col in cols])
            return change

        def drop_payments(marked, paths, tmp):
            paths.pop("pays")

        def empty_payments(marked, paths, tmp):
            open(paths["pays"], "w").close()

        def orders_as_payments(marked, paths, tmp):
            paths["pays"] = paths["orders"]

        def memos_as_notes(marked, paths, tmp):
            paths["notes"] = paths["memos"]

        def notes_as_memos(marked, paths, tmp):
            paths["memos"] = paths["notes"]

        def extra_cells(marked, paths, tmp):
            with open(paths["memos"], "a", encoding="utf-8") as handle:
                handle.write(f"1{MARK}7777,9{MARK}00001,{WORD}X{MARK},{WORD}Y{MARK},5,34.0000,4,COMPLETED,"
                             f"{WORD}extra,{MARK}\n")
                handle.write(f"{WORD}short{MARK}\n")

        variants = {
            "memo columns shifted by one": rewrite("memos", lambda c: shifted(c, 1), 1),
            "memo columns shifted by three": rewrite("memos", lambda c: shifted(c, 3), 1),
            "memo columns shifted by five": rewrite("memos", lambda c: shifted(c, 5), 1),
            "notification columns shifted by one": rewrite("notes", lambda c: shifted(c, 1), 2),
            "notification columns shifted by four": rewrite("notes", lambda c: shifted(c, 4), 2),
            "order columns shifted": rewrite("orders", lambda c: shifted(c, 1), 0),
            "payment columns shifted": rewrite("pays", lambda c: shifted(c, 2), 3),
            "memo headers amount and creditmemo_id swapped": rewrite(
                "memos", lambda c: [{"amount": "creditmemo_id", "creditmemo_id": "amount"}.get(x, x) for x in c], 1),
            "memo headers amount and entity_id swapped": rewrite(
                "memos", lambda c: [{"amount": "entity_id", "entity_id": "amount"}.get(x, x) for x in c], 1),
            "memo headers amount and order_number swapped": rewrite(
                "memos", lambda c: [{"amount": "order_number", "order_number": "amount"}.get(x, x) for x in c], 1),
            "notification headers amount_value and entity_id swapped": rewrite(
                "notes", lambda c: [{"amount_value": "entity_id", "entity_id": "amount_value"}.get(x, x) for x in c], 2),
            "notification headers reason and success swapped": rewrite(
                "notes", lambda c: [{"reason": "success", "success": "reason"}.get(x, x) for x in c], 2),
            "notification headers reason and event_code swapped": rewrite(
                "notes", lambda c: [{"reason": "event_code", "event_code": "reason"}.get(x, x) for x in c], 2),
            "notification headers amount_currency and pspreference swapped": rewrite(
                "notes", lambda c: [{"amount_currency": "merchant_reference", "merchant_reference": "amount_currency"}.get(x, x) for x in c], 2),
            "order headers state and order_number swapped": rewrite(
                "orders", lambda c: [c[1], c[0], c[2]], 0),
            "memo headers in capitals":rewrite("memos", lambda c: [x.upper() for x in c], 1),
            "memos with semicolons": rewrite("memos", lambda c: c, 1, delimiter=";"),
            "notifications with semicolons": rewrite("notes", lambda c: c, 2, delimiter=";"),
            "memos with a mark from Excel": rewrite("memos", lambda c: c, 1, encoding="utf-8-sig"),
            "orders with a mark from Excel": rewrite("orders", lambda c: c, 0, encoding="utf-8-sig"),
            "no payment export": drop_payments,
            "empty payment export": empty_payments,
            "orders file as payment export": orders_as_payments,
            "memo file as notification export": memos_as_notes,
            "notification file as memo export": notes_as_memos,
            "lines with too many and too few cells": extra_cells,
        }
        for name, change in variants.items():
            with self.subTest(name):
                self.run_variant(change)

    def test_id_under_the_amount_header_is_not_written(self):
        # Shift by five puts adyen_order_payment_id... under other names; shift by
        # one puts the order number under entity_id. Here the order number is
        # put under "amount" on purpose, with zeros in front as Magento writes it.
        m = Marked()
        row = m.story()
        m.orders[0]["order_number"] = row["order_number"] = "000" + row["order_number"]
        m.notes[0]["merchant_reference"] = row["order_number"]
        row["amount"] = row["order_number"]
        with tempfile.TemporaryDirectory() as tmp:
            paths = m.write(tmp)
            share = os.path.join(tmp, "share.csv")
            repair_refused.run(paths["orders"], paths["memos"], paths["notes"], paths["pays"],
                               os.path.join(tmp, "review.csv"), os.path.join(tmp, "fix.sql"),
                               "10.10.4", share)
            self.assertEqual(read_csv(share)[0]["amount"], "not confirmed")
            self.assertNotIn(MARK, read_text(share))


class SampleShareTest(unittest.TestCase):
    """Group 2 on the sample files, and the sample share.csv in this folder."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.code, cls.screen, cls.errors = call_main(
            ["--plugin-version", "10.10.4", ORDERS, CREDITMEMOS, NOTIFICATIONS, PAYMENTS,
             "review.csv", "fix.sql", "--share", "share.csv"],
            cwd=cls.tmp.name,
        )
        cls.share_path = os.path.join(cls.tmp.name, "share.csv")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_review_and_sql_are_the_published_bytes(self):
        self.assertEqual(self.code, 0)
        self.assertEqual(read_bytes(os.path.join(self.tmp.name, "review.csv")), read_bytes(SAMPLE_REVIEW))
        self.assertEqual(read_bytes(os.path.join(self.tmp.name, "fix.sql")), read_bytes(SAMPLE_SQL))

    def test_without_share_only_two_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, screen, _ = call_main(
                ["--plugin-version", "10.10.4", ORDERS, CREDITMEMOS, NOTIFICATIONS, PAYMENTS], cwd=tmp
            )
            self.assertEqual(code, 0)
            self.assertEqual(sorted(os.listdir(tmp)), ["fix.sql", "review.csv"])
            self.assertEqual(read_bytes(os.path.join(tmp, "review.csv")), read_bytes(SAMPLE_REVIEW))
            self.assertEqual(read_bytes(os.path.join(tmp, "fix.sql")), read_bytes(SAMPLE_SQL))
            self.assertEqual(screen.splitlines()[0], "leave alone: 7, safe: 11, unclear: 9")

    def test_sample_share_in_folder_is_what_the_kit_writes(self):
        self.assertEqual(read_bytes(SAMPLE_SHARE), read_bytes(self.share_path))

    def test_sample_share_holds_no_id_number_or_reference(self):
        text = read_text(SAMPLE_SHARE)
        tables = [(ORDER_COLS, read_csv(ORDERS)), (MEMO_COLS, read_csv(CREDITMEMOS)),
                  (NOTE_COLS, read_csv(NOTIFICATIONS)), (PAY_COLS, read_csv(PAYMENTS))]
        secrets = secrets_of(tables)
        self.assertGreater(len(secrets), 100)
        rows = read_csv(SAMPLE_SHARE)
        check_no_secret(self, text, rows, secrets)
        self.assertNotIn("INV", text)
        self.assertIsNone(re.search(r"\d{1,2}:\d{2}", text))
        check_only_fixed_words(self, rows, len(read_csv(SAMPLE_REVIEW)))
        for share, review in zip(rows, read_csv(SAMPLE_REVIEW)):
            self.assertEqual(share["verdict"], review["verdict"])
            if share["amount"] in repair_refused.NO_AMOUNT:
                self.assertNotEqual(share["verdict"], "safe")
            else:
                self.assertEqual(Decimal(share["amount"]), Decimal(review["amount"]))

    def test_count_and_sum_on_the_screen(self):
        lines = self.screen.splitlines()
        self.assertEqual(lines[0], "leave alone: 7, safe: 11, unclear: 9")
        self.assertEqual(lines[1], "Count and sum per verdict and currency:")
        review = read_csv(SAMPLE_REVIEW)
        want = {}
        for row in review:
            key = (row["verdict"], row["currency"])
            count, total = want.get(key, (0, Decimal(0)))
            want[key] = (count + 1, total + Decimal(row["amount"]))
        got = {}
        for line in lines[2:]:
            found = re.match(
                r"^  (safe|unclear|leave alone), ([A-Z]{3}): (\d+) refunds?, sum (-?\d+\.\d{4})"
                r"( \((\d+) of them without a confirmed amount, not in the sum\))?$", line)
            if found:
                got[(found[1], found[2])] = (int(found[3]), Decimal(found[4]), int(found[6] or 0))
        # Every count is the count of review.csv. Every safe sum is the sum of review.csv.
        self.assertEqual({key: value[0] for key, value in got.items()},
                         {key: value[0] for key, value in want.items()})
        for key, (count, total, missing) in got.items():
            if key[0] == "safe":
                self.assertEqual((total, missing), (want[key][1], 0))
            elif missing == 0:
                self.assertEqual(total, want[key][1])
            else:
                self.assertLess(total, want[key][1])
        self.assertEqual(got[("safe", "EUR")], (9, Decimal("247.0000"), 0))
        self.assertEqual(got[("safe", "GBP")], (1, Decimal("18.5000"), 0))
        self.assertEqual(got[("safe", "JPY")], (1, Decimal("3400.0000"), 0))
        self.assertIn("It does not mean the shopper is still owed money", self.screen)
        self.assertIn("share.csv: 27 lines", self.screen)
        self.assertNotIn("INV", self.screen)

    def test_share_may_not_take_the_name_of_another_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = os.path.join(tmp, "orders.csv")
            shutil.copy(ORDERS, copy)
            for clash in (copy, "review.csv", "fix.sql"):
                code, _, errors = call_main(
                    ["--plugin-version", "10.10.4", copy, CREDITMEMOS, NOTIFICATIONS, PAYMENTS,
                     "review.csv", "fix.sql", "--share", clash], cwd=tmp,
                )
                self.assertEqual(code, 2)
                self.assertIn("Nothing was written", errors)
                self.assertEqual(os.listdir(tmp), ["orders.csv"])
                self.assertEqual(read_bytes(copy), read_bytes(ORDERS))


class SummaryTest(unittest.TestCase):
    """Group 3."""

    def test_two_currencies_and_an_unusable_amount(self):
        m = Marked()
        m.story()
        m.story(memo_amount="20.0000", value="2000", total="20.0000")
        m.story(currency="JPY", value="3400", memo_amount="3400.0000", total="3400.0000")
        m.story(success="true", reason="")
        m.story(memo_amount="abc")
        m.story(memo_amount="12.5", value="1250", total="99.0000")
        with tempfile.TemporaryDirectory() as tmp:
            paths = m.write(tmp)
            code, screen, _ = call_main(
                ["--plugin-version", "10.11.2", paths["orders"], paths["memos"], paths["notes"],
                 paths["pays"], "--share", "share.csv"], cwd=tmp,
            )
        self.assertEqual(code, 0)
        self.assertEqual(screen.splitlines()[:7], [
            "leave alone: 1, safe: 3, unclear: 2",
            "Count and sum per verdict and currency:",
            "  safe, EUR: 2 refunds, sum 54.0000",
            "  safe, JPY: 1 refund, sum 3400.0000",
            "  unclear, EUR: 2 refunds, sum 12.5000 (1 of them without a confirmed amount, not in the sum)",
            "  leave alone, EUR: 1 refund, sum 34.0000",
            "'safe' means safe to correct in the tables. It does not mean the shopper is still "
            "owed money, because a later retry may have paid them.",
        ])
        for needle in (MARK, WORD, TIME_MARK):
            self.assertNotIn(needle, screen)

    def test_no_refunds(self):
        m = Marked()
        with tempfile.TemporaryDirectory() as tmp:
            paths = m.write(tmp)
            code, screen, _ = call_main(
                ["--plugin-version", "10.11.2", paths["orders"], paths["memos"], paths["notes"],
                 paths["pays"], "--share", "share.csv"], cwd=tmp,
            )
            self.assertEqual(code, 0)
            self.assertIn("no refunds in the export", screen)
            self.assertEqual(read_text(os.path.join(tmp, "share.csv")).strip(),
                             ",".join(repair_refused.SHARE_HEADER))


class EarlierRunNoteTest(unittest.TestCase):
    """Group 4."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name
        self.good = ["--plugin-version", "10.10.4", ORDERS, CREDITMEMOS, NOTIFICATIONS, PAYMENTS,
                     "review.csv", "fix.sql", "--share", "share.csv"]
        code, _, errors = call_main(self.good, cwd=self.folder)
        self.assertEqual(code, 0)
        self.assertEqual(errors, "")
        self.old = {name: read_bytes(os.path.join(self.folder, name))
                    for name in ("review.csv", "fix.sql", "share.csv")}

    def tearDown(self):
        self.tmp.cleanup()

    def unchanged(self):
        return {name: read_bytes(os.path.join(self.folder, name)) for name in self.old} == self.old

    def test_error_names_every_old_file_and_deletes_nothing(self):
        bad = list(self.good)
        bad[5] = os.path.join(self.folder, "adyen_order_payment.csv")
        code, _, errors = call_main(bad, cwd=self.folder)
        self.assertEqual(code, 1)
        self.assertIn("No such file or directory", errors)
        notes = [line for line in errors.splitlines() if line.startswith("NOTE: ")]
        self.assertEqual(len(notes), 3)
        for name, note in zip(("review.csv", "fix.sql", "share.csv"), notes):
            self.assertIn(f"'{name}' was not written by this run. It is from an earlier run", note)
        self.assertEqual(errors.splitlines()[-1], notes[-1])
        self.assertTrue(self.unchanged())

    def test_error_without_share_names_two_files(self):
        bad = list(self.good[:-2])
        bad[2] = os.path.join(self.folder, "orders_missing.csv")
        code, _, errors = call_main(bad, cwd=self.folder)
        self.assertEqual(code, 1)
        notes = [line for line in errors.splitlines() if line.startswith("NOTE: ")]
        self.assertEqual(len(notes), 2)
        self.assertTrue(self.unchanged())

    def test_error_in_a_fresh_folder_gives_no_note(self):
        with tempfile.TemporaryDirectory() as fresh:
            bad = list(self.good)
            bad[5] = os.path.join(fresh, "adyen_order_payment.csv")
            code, _, errors = call_main(bad, cwd=fresh)
            self.assertEqual(code, 1)
            self.assertNotIn("NOTE:", errors)
            self.assertEqual(os.listdir(fresh), [])

    def test_too_few_files_names_the_old_files(self):
        code, _, errors = call_main(
            ["--plugin-version", "10.10.4", ORDERS, CREDITMEMOS, NOTIFICATIONS], cwd=self.folder
        )
        self.assertEqual(code, 2)
        self.assertIn("order_payments_csv", errors)
        notes = [line for line in errors.splitlines() if line.startswith("NOTE: ")]
        self.assertEqual(len(notes), 2)
        self.assertTrue(self.unchanged())

    def test_good_run_gives_no_note(self):
        code, _, errors = call_main(self.good, cwd=self.folder)
        self.assertEqual(code, 0)
        self.assertEqual(errors, "")

    def test_error_half_way_names_only_what_is_old(self):
        # fix.sql can not be written (its name is a folder): review.csv is new, share.csv is old.
        os.remove(os.path.join(self.folder, "fix.sql"))
        os.mkdir(os.path.join(self.folder, "fix.sql"))
        short_memos = os.path.join(self.folder, "memos.csv")
        write_csv(short_memos, MEMO_COLS, read_csv(CREDITMEMOS)[:3])
        args = list(self.good)
        args[3] = short_memos
        code, _, errors = call_main(args, cwd=self.folder)
        self.assertEqual(code, 1)
        notes = [line for line in errors.splitlines() if line.startswith("NOTE: ")]
        self.assertEqual(len(notes), 2)
        self.assertIn("'fix.sql'", notes[0])
        self.assertIn("'share.csv'", notes[1])
        self.assertEqual(len(read_csv(os.path.join(self.folder, "review.csv"))), 3)

    def test_old_review_given_as_payment_export(self):
        # Three exports, then the two output names: the old review.csv slides
        # into the place of the payment export.
        code, screen, errors = call_main(
            ["--plugin-version", "10.10.4", ORDERS, CREDITMEMOS, NOTIFICATIONS, "review.csv", "fix.sql"],
            cwd=self.folder,
        )
        self.assertEqual(code, 0)
        self.assertEqual(screen.splitlines()[0], "leave alone: 7, unclear: 20")
        self.assertIn("NOTE: 'review.csv' was read as the adyen_order_payment export", errors)
        self.assertEqual(read_bytes(os.path.join(self.folder, "review.csv")), self.old["review.csv"])


@unittest.skipUnless(os.path.isdir(os.path.join(HARDER, "runs")), "bench/dnd_nap_dryrun_harder is not here")
class FiftyInventedRefundsTest(unittest.TestCase):
    """Group 2 on the saved runs of bench/dnd_nap_dryrun_harder. Every run is
    done again from its own saved command line, in a temporary copy, once as it
    was and once with --share. review.csv and fix.sql must be the saved bytes."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = cls.tmp.name
        shutil.copytree(os.path.join(HARDER, "sets"), os.path.join(cls.root, "sets"))
        cls.names = sorted(os.listdir(os.path.join(HARDER, "runs")))
        cls.secrets = set()
        for folder in os.listdir(os.path.join(HARDER, "sets")):
            for name in os.listdir(os.path.join(HARDER, "sets", folder)):
                if name == "expected.csv":
                    continue
                try:
                    rows = read_csv(os.path.join(HARDER, "sets", folder, name))
                except UnicodeDecodeError:
                    continue
                for row in rows:
                    for key, value in row.items():
                        if isinstance(key, str) and isinstance(value, str) and value.strip() and (
                            key.lower() in ID_COLUMNS or key == "created_at"
                        ):
                            cls.secrets.add(value.strip())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def saved(self, name):
        with open(os.path.join(HARDER, "runs", name, "stdout.txt"), encoding="utf-8") as handle:
            text = handle.read()
        first, rest = text.split("\n", 1)
        args = shlex.split(first)[4:]
        code = int(rest.split("\n", 1)[0].replace("exit code ", ""))
        screen = rest.split("--- stdout\n", 1)[1].split("--- stderr\n", 1)[0]
        return args, code, screen

    def replay(self, name, kind, extra):
        folder = os.path.join(self.root, kind, name)
        os.makedirs(folder)
        if "with_old_output" in name:
            good = os.path.join(HARDER, "runs", "4_missing_order_payment_file__00_good_file_for_comparison")
            for old in ("review.csv", "fix.sql"):
                shutil.copy(os.path.join(good, old), os.path.join(folder, old))
        args, code, screen = self.saved(name)
        # Saved paths are ../../sets/..., as seen from runs/<name>. Same here from <kind>/<name>.
        got_code, got_screen, errors = call_main(args + extra, cwd=folder)
        return folder, code, screen, got_code, got_screen, errors

    def compare(self, name, folder):
        saved = os.path.join(HARDER, "runs", name)
        for output in ("review.csv", "fix.sql"):
            old, new = os.path.join(saved, output), os.path.join(folder, output)
            self.assertEqual(os.path.exists(old), os.path.exists(new), (name, output))
            if os.path.exists(old):
                self.assertEqual(read_bytes(old), read_bytes(new), (name, output))

    def test_all_saved_runs_as_they_were(self):
        self.assertEqual(len(self.names), 41)
        rows = 0
        for name in self.names:
            with self.subTest(name):
                folder, code, screen, got_code, got_screen, _ = self.replay(name, "plain", [])
                self.assertEqual(got_code, code)
                self.compare(name, folder)
                # The old line on the screen is still the first line.
                self.assertEqual(got_screen.splitlines()[:1], screen.splitlines()[:1])
                self.assertNotIn("share.csv", os.listdir(folder))
                if name == "5_plugin_version_10_11_2__v10.11.2":
                    rows = len(read_csv(os.path.join(folder, "review.csv")))
        self.assertEqual(rows, 50)

    def test_all_saved_runs_with_share(self):
        self.assertGreater(len(self.secrets), 150)
        for name in self.names:
            with self.subTest(name):
                folder, code, screen, got_code, got_screen, errors = self.replay(
                    name, "shared", ["--share", "share.csv"]
                )
                self.assertEqual(got_code, code)
                self.compare(name, folder)
                share = os.path.join(folder, "share.csv")
                if code != 0:
                    self.assertFalse(os.path.exists(share))
                    continue
                if not os.path.exists(os.path.join(HARDER, "runs", name, "review.csv")):
                    continue
                text = read_text(share)
                rows = read_csv(share)
                # In run 03 the review list went into the file named fix.sql and
                # was overwritten there, so the number of lines comes from the screen.
                first = got_screen.splitlines()[0]
                total = sum(int(n) for n in re.findall(r": (\d+)", first))
                check_only_fixed_words(self, rows, total)
                check_no_secret(self, text, rows, self.secrets, name)
                self.assertIsNone(re.search(r"\d{1,2}:\d{2}", text))
                self.assertNotIn("INV", text)

    def test_fifty_refunds_count_and_sum(self):
        name = "5_plugin_version_10_11_2__v10.11.2"
        folder, _, _, code, screen, _ = self.replay(name, "sums", ["--share", "share.csv"])
        self.assertEqual(code, 0)
        review = read_csv(os.path.join(folder, "review.csv"))
        share = read_csv(os.path.join(folder, "share.csv"))
        self.assertEqual(len(share), 50)
        self.assertEqual([r["verdict"] for r in share], [r["verdict"] for r in review])
        for share_row, review_row in zip(share, review):
            if share_row["amount"] in repair_refused.NO_AMOUNT:
                self.assertNotEqual(share_row["verdict"], "safe")
            else:
                self.assertEqual(Decimal(share_row["amount"]), Decimal(review_row["amount"]))
        self.assertEqual(sum(1 for r in share if r["verdict"] == "safe"), 13)
        safe_sum = sum(Decimal(r["amount"]) for r in review if r["verdict"] == "safe")
        self.assertIn(f"  safe, EUR: 13 refunds, sum {safe_sum:.4f}", screen.splitlines())


if __name__ == "__main__":
    unittest.main()
