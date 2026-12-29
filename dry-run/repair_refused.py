#!/usr/bin/env python3
"""Dry-run repair kit for refused Adyen Magento 2 refunds.

Reads four exported CSV files (orders, adyen_creditmemo, adyen_notification,
adyen_order_payment) and writes review.csv and a separate fix.sql of UPDATE
statements. It never connects to a database and never calls Adyen or any API.

A line reaches fix.sql only when the exports prove three things:
1. Adyen refused this refund (one REFUND notification, success exactly false).
2. The plugin added the amount to total_refunded exactly once (the total on
   the payment equals what the completed memos explain).
3. The amount is in the same unit as total_refunded (the plugin's own
   conversion of amount_value gives the memo amount).
Everything else is "unclear" or "leave alone" and writes no line.
"""

from __future__ import annotations

import argparse
import csv
import sys
from decimal import Decimal, InvalidOperation

REVIEW_HEADER = [
    "order",
    "creditmemo_id",
    "memo_entity_id",
    "refund_pspreference",
    "amount",
    "currency",
    "memo_status",
    "order_state",
    "adyen_order_payment_id",
    "total_refunded_now",
    "total_refunded_after",
    "verdict",
    "reason",
]

# Versions whose refund code was run against this kit, in a test stand.
CHECKED_VERSIONS = ("10.10.4", "10.11.2", "10.11.3", "11.3.2", "11.5.0")

# Helper/Data.php originalAmount(), identical in all five checked versions.
# The plugin divides amount_value by this before it stores or adds it.
DIVISOR_1 = {
    "JPY", "IDR", "KRW", "BYR", "VND", "CVE", "DJF", "GNF", "PYG", "RWF",
    "UGX", "VUV", "XAF", "XOF", "XPF", "GHC", "KMF",
}
DIVISOR_10 = {"MRO"}
DIVISOR_1000 = {"BHD", "JOD", "KWD", "OMR", "LYD", "TND"}

FOUR_PLACES = Decimal("0.0001")


def load_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def text(row: dict, key: str) -> str:
    return (row.get(key) or "").strip()


def first_text(row: dict, *keys: str) -> str:
    for key in keys:
        value = text(row, key)
        if value:
            return value
    return ""


def success_value(row: dict) -> str | None:
    raw = text(row, "success")
    if raw.upper() in ("", "NULL", "\\N"):
        return None
    return raw


def event_code(row: dict) -> str:
    return first_text(row, "event_code", "eventCode").upper()


def sort_key(row: dict) -> tuple[str, int]:
    raw_id = text(row, "entity_id")
    try:
        entity_id = int(raw_id)
    except ValueError:
        entity_id = 0
    return (text(row, "created_at"), entity_id)


def parse_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_amount(value: str) -> Decimal | None:
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        return None
    return amount if amount.is_finite() else None


def money(amount: Decimal) -> str:
    return format(amount.quantize(FOUR_PLACES), "f")


def sql_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def normalize_version(raw: str | None) -> str:
    value = (raw or "").strip()
    if value[:1] in ("v", "V"):
        value = value[1:]
    return value


def plugin_amount(row: dict) -> Decimal | None:
    """What the plugin adds to total_refunded for this notification."""
    currency = text(row, "amount_currency")
    value = parse_int(text(row, "amount_value"))
    if not currency or value is None:
        return None
    if currency in DIVISOR_1:
        divisor = 1
    elif currency in DIVISOR_10:
        divisor = 10
    elif currency in DIVISOR_1000:
        divisor = 1000
    else:
        divisor = 100
    return Decimal(value) / Decimal(divisor)


def describe(row: dict) -> str:
    code = event_code(row) or "notification"
    success = success_value(row)
    shown = "NULL" if success is None else success
    reason = text(row, "reason")
    reason_part = f" reason={reason}" if reason else ""
    at = text(row, "created_at") or "unknown time"
    return f"{code} success={shown}{reason_part} at {at} psp={text(row, 'pspreference')}"


def base_result(cm: dict, matching: list[dict], orders: dict[str, dict]) -> dict:
    order_number = first_text(cm, "order_number", "increment_id", "order_increment_id")
    if not order_number and matching:
        order_number = first_text(matching[0], "merchant_reference")
    order = orders.get(order_number, {})
    currency = next(
        (text(row, "amount_currency") for row in matching if text(row, "amount_currency")),
        "",
    )
    if not currency:
        currency = first_text(order, "currency", "order_currency_code", "base_currency_code")
    return {
        "order": order_number,
        "creditmemo_id": text(cm, "creditmemo_id"),
        "memo_entity_id": text(cm, "entity_id"),
        "refund_pspreference": text(cm, "pspreference"),
        "amount": text(cm, "amount"),
        "currency": currency,
        "memo_status": text(cm, "status"),
        "order_state": first_text(order, "state", "status"),
        "adyen_order_payment_id": text(cm, "adyen_order_payment_id"),
        "total_refunded_now": "",
        "total_refunded_after": "",
        "verdict": "",
        "reason": "",
    }


def classify(cm: dict, notifications: list[dict], orders: dict[str, dict]) -> tuple[dict, Decimal | None]:
    """First pass, one memo alone. Returns the review row and, for a memo that
    may be repaired, the amount the plugin added. Verdict "candidate" is not
    final: the payment's total is checked afterwards."""
    psp = text(cm, "pspreference")
    matching = [row for row in notifications if psp and text(row, "pspreference") == psp]
    matching.sort(key=sort_key)
    result = base_result(cm, matching, orders)

    def done(verdict: str, reason: str) -> tuple[dict, None]:
        result["verdict"] = verdict
        result["reason"] = reason
        return result, None

    status = text(cm, "status")
    status_upper = status.upper()
    refusal_seen = any(
        event_code(row) == "REFUND" and (success_value(row) or "").lower() == "false"
        for row in matching
    )

    if status_upper == "FAILED":
        return done("leave alone", "credit memo already FAILED")
    if not psp:
        return done(
            "unclear",
            f"credit memo has an empty pspreference (status {status}); no notification can "
            "be matched to it, compare the order with Adyen by hand",
        )
    if status_upper == "WAITING_FOR_WEBHOOK":
        if refusal_seen:
            return done(
                "unclear",
                "Adyen refused this refund but the memo is still WAITING_FOR_WEBHOOK "
                "(ignore-refund setting, order on hold or missing original reference); "
                "this kit does not change waiting memos",
            )
        return done("leave alone", "credit memo WAITING_FOR_WEBHOOK, still processing")
    if status_upper != "COMPLETED":
        return done("unclear", f"unrecognized credit memo status {status!r}")

    if not matching:
        return done("leave alone", "no matching Adyen notification in the export")

    other_events = [row for row in matching if event_code(row) != "REFUND"]
    for row in other_events:
        code = event_code(row)
        if code == "REFUND_FAILED":
            return done(
                "unclear",
                describe(row)
                + "; Adyen often repairs a failed refund later, ask Adyen whether the "
                "shopper was paid before changing anything",
            )
        return done(
            "unclear",
            describe(row) + f"; {code or 'this event'} was not tested against the plugin's own rows",
        )

    if len(matching) > 1:
        return done(
            "unclear",
            f"{len(matching)} REFUND notifications share pspreference {psp}; "
            "the export cannot show how often the amount was added",
        )

    note = matching[0]
    success = success_value(note)
    if success is None:
        return done("unclear", describe(note) + "; success is NULL, refusal not proven")
    if success == "true":
        return done("leave alone", describe(note) + "; refund succeeded")
    if success != "false":
        return done(
            "unclear",
            describe(note) + f"; success {success!r} is neither true nor false, as Adyen sends it",
        )

    note_ref = text(note, "original_reference")
    cm_ref = text(cm, "original_reference")
    if not note_ref:
        return done("unclear", "refused notification has no original_reference")
    if not cm_ref:
        return done("unclear", "credit memo has no original_reference")
    if note_ref != cm_ref:
        return done(
            "unclear",
            f"notification original_reference {note_ref} differs from credit memo {cm_ref}",
        )

    memo_amount = parse_amount(text(cm, "amount"))
    if memo_amount is None or memo_amount <= 0:
        return done("unclear", f"credit memo amount {text(cm, 'amount')!r} is not a positive number")
    added = plugin_amount(note)
    if added is None:
        return done(
            "unclear",
            "notification has no usable amount_value and amount_currency; "
            "the amount the plugin added is unknown",
        )
    if added != memo_amount:
        return done(
            "unclear",
            f"plugin added {money(added)} ({text(note, 'amount_value')} {text(note, 'amount_currency')} "
            f"in minor units) but the credit memo says {money(memo_amount)}; unit or amount differs",
        )
    if parse_int(text(cm, "adyen_order_payment_id")) is None:
        return done("unclear", "missing adyen_order_payment_id")
    if parse_int(text(cm, "entity_id")) is None:
        return done("unclear", "missing credit memo entity_id")
    if not result["order"]:
        return done("unclear", "missing order number")

    result["verdict"] = "candidate"
    result["reason"] = describe(note)
    return result, added


def explained_amount(cm: dict, notifications: list[dict]) -> Decimal | None:
    """What one COMPLETED memo explains of its payment's total_refunded: the
    plugin sets COMPLETED only at the end of refundOrder(), after adding the
    notification amount. None when the export cannot say."""
    psp = text(cm, "pspreference")
    if not psp:
        return None
    refunds = [
        row
        for row in notifications
        if text(row, "pspreference") == psp and event_code(row) in ("REFUND", "CANCEL_OR_REFUND")
    ]
    if len(refunds) != 1:
        return None
    return plugin_amount(refunds[0])


def settle_payments(
    creditmemos: list[dict],
    notifications: list[dict],
    payments: dict[str, dict] | None,
    version: str,
    results: list[dict],
    added: list[Decimal | None],
) -> list[dict]:
    """Second pass. Turns candidates into safe or unclear, payment by payment,
    and returns the payment updates for fix.sql."""
    by_payment: dict[str, list[int]] = {}
    for index, result in enumerate(results):
        if result["verdict"] == "candidate":
            by_payment.setdefault(result["adyen_order_payment_id"], []).append(index)

    updates = []
    for payment_id, indexes in by_payment.items():

        def refuse(reason: str) -> None:
            for index in indexes:
                results[index]["verdict"] = "unclear"
                results[index]["reason"] += "; " + reason

        if not version:
            refuse("plugin version not named (--plugin-version), no line written")
            continue
        if version not in CHECKED_VERSIONS:
            refuse(
                f"plugin version {version} was not checked against the plugin's code "
                f"(checked: {', '.join(CHECKED_VERSIONS)})"
            )
            continue
        if payments is None:
            refuse(
                "no adyen_order_payment export given; whether the amount was added to "
                "total_refunded, and how often, is unknown"
            )
            continue
        payment = payments.get(payment_id)
        if payment is None:
            refuse(f"adyen_order_payment {payment_id} is not in the export")
            continue
        total = parse_amount(text(payment, "total_refunded"))
        if total is None:
            refuse(f"adyen_order_payment {payment_id} has no readable total_refunded")
            continue
        for index in indexes:
            results[index]["total_refunded_now"] = money(total)

        payment_psp = text(payment, "pspreference")
        wrong_ref = [
            index
            for index in indexes
            if text(creditmemos[index], "original_reference") not in ("", payment_psp)
            or not payment_psp
        ]
        if wrong_ref:
            refuse(
                f"adyen_order_payment {payment_id} has pspreference {payment_psp or 'empty'}, "
                "which is not the refund's original_reference"
            )
            continue

        order_numbers = {results[index]["order"] for index in indexes}
        closed = [
            row
            for row in notifications
            if event_code(row) == "ORDER_CLOSED" and text(row, "merchant_reference") in order_numbers
        ]
        if closed:
            refuse("an ORDER_CLOSED notification exists; it can overwrite total_refunded")
            continue

        explained = Decimal(0)
        unknown = ""
        for cm in creditmemos:
            if text(cm, "adyen_order_payment_id") != payment_id:
                continue
            if text(cm, "status").upper() != "COMPLETED":
                continue
            part = explained_amount(cm, notifications)
            if part is None:
                unknown = text(cm, "entity_id")
                break
            explained += part
        if unknown:
            refuse(
                f"completed credit memo {unknown} on the same payment has no single REFUND "
                "notification, so total_refunded cannot be explained"
            )
            continue
        if total != explained:
            refuse(
                f"total_refunded is {money(total)} but the completed credit memos explain "
                f"{money(explained)}; an amount was added twice, or something else changed "
                "the total (reprocessed webhook, refund without memo, dispute)"
            )
            continue

        subtract = sum((added[index] for index in indexes), Decimal(0))
        after = total - subtract
        if after < 0:
            refuse("subtraction would make total_refunded negative")
            continue
        for index in indexes:
            results[index]["verdict"] = "safe"
            results[index]["total_refunded_after"] = money(after)
            results[index]["reason"] += (
                f"; total_refunded {money(total)} equals the completed memos, "
                f"so {money(added[index])} was added once"
            )
        updates.append(
            {
                "payment_id": int(payment_id),
                "pspreference": payment_psp,
                "before": total,
                "after": after,
                "orders": sorted(order_numbers),
                "memos": indexes,
            }
        )
    return updates


def build_memo_update(cm: dict, order_number: str, amount: Decimal) -> list[str]:
    entity_id = int(text(cm, "entity_id"))
    return [
        f"-- order {order_number}: mark refused credit memo {entity_id} as FAILED",
        (
            "UPDATE adyen_creditmemo SET status = 'FAILED' "
            f"WHERE entity_id = {entity_id} "
            f"AND pspreference = {sql_quote(text(cm, 'pspreference'))} "
            f"AND amount = {money(amount)} "
            "AND status = 'COMPLETED';"
        ),
    ]


def build_payment_update(update: dict) -> list[str]:
    orders = ", ".join(update["orders"])
    return [
        (
            f"-- order {orders}: adyen_order_payment {update['payment_id']} total_refunded "
            f"{money(update['before'])} minus refused {money(update['before'] - update['after'])}"
        ),
        (
            "UPDATE adyen_order_payment "
            f"SET total_refunded = {money(update['after'])} "
            f"WHERE entity_id = {update['payment_id']} "
            f"AND pspreference = {sql_quote(update['pspreference'])} "
            f"AND total_refunded = {money(update['before'])};"
        ),
    ]


def run(
    orders_path: str,
    creditmemos_path: str,
    notifications_path: str,
    payments_path: str | None = None,
    review_path: str = "review.csv",
    sql_path: str = "fix.sql",
    plugin_version: str | None = None,
) -> list[dict]:
    orders = {
        first_text(row, "order_number", "increment_id"): row for row in load_csv(orders_path)
    }
    creditmemos = load_csv(creditmemos_path)
    notifications = load_csv(notifications_path)
    payments = None
    if payments_path:
        payments = {text(row, "entity_id"): row for row in load_csv(payments_path)}
    version = normalize_version(plugin_version)

    results = []
    added: list[Decimal | None] = []
    for cm in creditmemos:
        result, amount = classify(cm, notifications, orders)
        results.append(result)
        added.append(amount)

    updates = settle_payments(creditmemos, notifications, payments, version, results, added)

    with open(review_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_HEADER)
        writer.writeheader()
        for row in results:
            writer.writerow(row)

    with open(sql_path, "w", encoding="utf-8") as handle:
        handle.write("-- Dry-run repair for refused Adyen Magento refunds.\n")
        handle.write(f"-- Plugin version named by the user: {version or 'none'}.\n")
        handle.write("-- A person checks every review.csv row against Adyen before any change.\n")
        handle.write("-- Updates only adyen_creditmemo.status and adyen_order_payment.total_refunded.\n")
        handle.write("-- Every UPDATE must report exactly 1 changed row. If one reports 0, the table\n")
        handle.write("-- changed since the export: keep ROLLBACK and export again.\n")
        handle.write("-- Dry run only: run on a copy of the database, keep ROLLBACK, never use on a live shop.\n")
        handle.write("START TRANSACTION;\n")
        if not updates:
            handle.write("-- No safe rows.\n")
        for update in updates:
            for index in update["memos"]:
                for line in build_memo_update(creditmemos[index], results[index]["order"], added[index]):
                    handle.write(line + "\n")
            for line in build_payment_update(update):
                handle.write(line + "\n")
        handle.write("ROLLBACK;\n")

    return results


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="repair_refused.py",
        description="Dry run: reads four CSV exports, writes review.csv and fix.sql.",
    )
    parser.add_argument(
        "--plugin-version",
        default="",
        help="version of adyen/module-payment the shop runs, for example 10.10.4. "
        "Without it no line is written to fix.sql.",
    )
    parser.add_argument("orders_csv")
    parser.add_argument("creditmemos_csv")
    parser.add_argument("notifications_csv")
    parser.add_argument("order_payments_csv")
    parser.add_argument("review_csv", nargs="?", default="review.csv")
    parser.add_argument("sql_file", nargs="?", default="fix.sql")
    args = parser.parse_args(argv[1:])
    results = run(
        args.orders_csv,
        args.creditmemos_csv,
        args.notifications_csv,
        args.order_payments_csv,
        args.review_csv,
        args.sql_file,
        args.plugin_version,
    )
    counts: dict[str, int] = {}
    for row in results:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    print(", ".join(f"{name}: {count}" for name, count in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
