#!/usr/bin/env python3
"""Failed CANCEL_OR_REFUND, invented rows, the five released plugin versions.

Read in the source of v10.10.4, v10.11.2, v10.11.3, v11.3.2 and v11.5.0:
the handler never checks success before refundOrder(), and refundOrder() adds
the amount and sets the linked credit memo to COMPLETED. So one failed
CANCEL_OR_REFUND on a COMPLETED memo is the same fault as a refused REFUND.
10.11.4 and 11.6.0 are not released; there CANCEL_OR_REFUND stays unclear.

All rows here are invented.
"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import repair_refused
from test_repair_refused import run_rows, statements

VERSIONS = ("10.10.4", "10.11.2", "10.11.3", "11.3.2", "11.5.0")
UNRELEASED = ("10.11.4", "11.6.0")
OTHER = "9.6.0"

MEMO = "1,1001,C1,P1,701,34.0000,1,COMPLETED\n"
PAY = "1,P1,1001,68.0000,34.0000\n"
FAILED = "9,C1,P1,1001,CANCEL_OR_REFUND,false,3400,EUR,Cancel or refund failed,2026-11-08 09:00:00\n"
OK = "9,C1,P1,1001,CANCEL_OR_REFUND,true,3400,EUR,,2026-11-08 09:00:00\n"
REFUSED = "9,R1,P1,1001,REFUND,false,3400,EUR,Insufficient in-process funds on account,2026-11-08 09:00:00\n"


class CancelOrRefundTest(unittest.TestCase):
    def assert_no_line(self, results, sql, word):
        self.assertEqual([s for s in statements(sql) if s.startswith("UPDATE")], [])
        self.assertEqual(results[0]["verdict"], "unclear")
        self.assertIn(word, results[0]["reason"])

    def test_failed_cancel_or_refund_is_safe_on_all_five_versions(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, FAILED, PAY, version=version)
                self.assertEqual(results[0]["verdict"], "safe", results[0]["reason"])
                self.assertIn("success=false", results[0]["reason"])
                self.assertIn("added once", results[0]["reason"])
                self.assertIn("SET status = 'FAILED'", sql)
                self.assertIn("SET total_refunded = 0.0000", sql)
                self.assertTrue(sql.rstrip().endswith("ROLLBACK;"))

    def test_unreleased_versions_stay_unclear_not_released(self):
        for version in UNRELEASED:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, FAILED, PAY, version=version)
                self.assert_no_line(results, sql, "not released")
                self.assertIn("CANCEL_OR_REFUND", results[0]["reason"])

    def test_other_version_stays_unclear_source_not_read(self):
        results, sql = run_rows(MEMO, FAILED, PAY, version=OTHER)
        self.assert_no_line(results, sql, "source of this plugin version was not read")
        self.assertIn("CANCEL_OR_REFUND", results[0]["reason"])

    def test_unreleased_versions_are_still_checked_for_refund(self):
        for version in UNRELEASED:
            with self.subTest(version=version):
                self.assertIn(version, repair_refused.CHECKED_VERSIONS)
                results, sql = run_rows(
                    "1,1001,R1,P1,701,34.0000,1,COMPLETED\n",
                    REFUSED,
                    "1,P1,1001,68.0000,34.0000\n",
                    version=version,
                )
                self.assertEqual(results[0]["verdict"], "safe", results[0]["reason"])
                self.assertIn("SET status = 'FAILED'", sql)

    def test_refund_failed_stays_unclear_on_all_five_versions(self):
        notes = FAILED + "10,C1,P1,1001,REFUND_FAILED,true,3400,EUR,Refund Failed,2026-11-10 09:00:00\n"
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, notes, PAY, version=version)
                self.assert_no_line(results, sql, "ask Adyen")

    def test_two_notifications_on_one_pspreference_stay_unclear(self):
        notes = FAILED + "10,C1,P1,1001,CANCEL_OR_REFUND,false,3400,EUR,Cancel or refund failed,2026-11-08 10:00:00\n"
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, notes, PAY, version=version)
                self.assert_no_line(results, sql, "2 notifications share pspreference")

    def test_refund_and_cancel_or_refund_together_stay_unclear(self):
        notes = (
            "9,C1,P1,1001,REFUND,false,3400,EUR,Insufficient in-process funds on account,2026-11-08 09:00:00\n"
            + FAILED.replace("9,C1,", "10,C1,")
        )
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, notes, PAY, version=version)
                self.assert_no_line(results, sql, "notifications share pspreference")

    def test_empty_success_stays_unclear_on_all_five_versions(self):
        note = "9,C1,P1,1001,CANCEL_OR_REFUND,NULL,3400,EUR,Cancel or refund failed,2026-11-08 09:00:00\n"
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, note, PAY, version=version)
                self.assert_no_line(results, sql, "success is NULL")

    def test_memo_still_waiting_stays_unclear_on_all_five_versions(self):
        memo = "1,1001,C1,P1,701,34.0000,1,WAITING_FOR_WEBHOOK\n"
        pay = "1,P1,1001,68.0000,0.0000\n"
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(memo, FAILED, pay, version=version)
                self.assert_no_line(results, sql, "WAITING_FOR_WEBHOOK")

    def test_successful_cancel_or_refund_is_left_alone_on_all_five_versions(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, OK, PAY, version=version)
                self.assertEqual([s for s in statements(sql) if s.startswith("UPDATE")], [])
                self.assertEqual(results[0]["verdict"], "leave alone")
                self.assertIn("refund succeeded", results[0]["reason"])

    def test_total_refunded_must_still_match_completed_memos(self):
        pay = "1,P1,1001,68.0000,68.0000\n"
        for version in VERSIONS:
            with self.subTest(version=version):
                results, sql = run_rows(MEMO, FAILED, pay, version=version)
                self.assert_no_line(results, sql, "added twice")


if __name__ == "__main__":
    unittest.main()
