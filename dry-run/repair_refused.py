#!/usr/bin/env python3
"""Dry-run repair kit for refused Adyen Magento 2 refunds.

Reads four exported CSV files (orders, adyen_creditmemo, adyen_notification,
adyen_order_payment) and writes review.csv and a separate fix.sql of UPDATE
statements. It never connects to a database and never calls Adyen or any API.

A line reaches fix.sql only when the exports prove three things:
1. Adyen refused this refund (one REFUND notification, success exactly false;
   for plugin 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0 also one
   CANCEL_OR_REFUND, success exactly false).
2. The plugin added the amount to total_refunded exactly once (the total on
   the payment equals what the completed memos explain).
3. The amount is in the same unit as total_refunded (the plugin's own
   conversion of amount_value gives the memo amount).
Everything else is "unclear" or "leave alone" and writes no line.

With --share a third file is written: one line per line of review.csv, in the
same order, with no order number, id, reference or time of day in it. Its words
come from fixed lists in this file, never from the exports.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import os
import sys
import traceback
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

# Versions whose refund code was run against this kit (bench/adyen_real_rows,
# bench/adyen_dnd_nap_versions and bench/kit_next_versions).
CHECKED_VERSIONS = ("10.10.4", "10.11.2", "10.11.3", "10.11.4", "11.3.2", "11.5.0", "11.6.0")

# Source of CancelOrRefundWebhookHandler.php and Helper/Order.php refundOrder()
# was read for these five. A failed CANCEL_OR_REFUND there books like a refused
# REFUND. The two newer heads are not released; CANCEL_OR_REFUND stays unclear.
CANCEL_OR_REFUND_READ = ("10.10.4", "10.11.2", "10.11.3", "11.3.2", "11.5.0")
UNRELEASED_VERSIONS = ("10.11.4", "11.6.0")

# Helper/Data.php originalAmount(), identical in all checked versions.
# The plugin divides amount_value by this before it stores or adds it.
DIVISOR_1 = {
    "JPY", "IDR", "KRW", "BYR", "VND", "CVE", "DJF", "GNF", "PYG", "RWF",
    "UGX", "VUV", "XAF", "XOF", "XPF", "GHC", "KMF",
}
DIVISOR_10 = {"MRO"}
DIVISOR_1000 = {"BHD", "JOD", "KWD", "OMR", "LYD", "TND"}

FOUR_PLACES = Decimal("0.0001")

# ---------------------------------------------------------------------------
# share.csv: a list a shop can show to somebody else. Every word in it comes
# from the fixed lists below. Nothing is copied from the exports. The amount
# is parsed as a number and written anew, the currency must be three letters.
# ---------------------------------------------------------------------------

SHARE_HEADER = [
    "row",
    "amount",
    "currency",
    "order_state",
    "memo_status",
    "verdict",
    "reason_code",
    "look_up",
]

SHARE_VERDICTS = ("safe", "unclear", "leave alone")
VERDICT_ORDER = SHARE_VERDICTS + ("other",)

# Magento's own order states (the STATE_ constants of Magento\Sales\Model\Order).
SHARE_ORDER_STATES = (
    "new", "pending_payment", "payment_review", "processing", "holded",
    "complete", "closed", "canceled",
)

# The three statuses the plugin writes into adyen_creditmemo.status.
SHARE_MEMO_STATUSES = ("COMPLETED", "FAILED", "WAITING_FOR_WEBHOOK")
OTHER_SPELLING = " (other spelling)"

IN_ADYEN = "Adyen Customer Area, this refund: "
LOOK_NOTHING = "nothing"

# reason_code -> look_up. One entry for every place where the kit decides.
SHARE_REASONS = {
    "refused_added_once": (
        IN_ADYEN + "is it refused, and did a later refund or a bank transfer pay the shopper?"
    ),
    "memo_already_failed": LOOK_NOTHING,
    "waiting_for_webhook": LOOK_NOTHING,
    "no_notification": LOOK_NOTHING,
    "refund_succeeded": LOOK_NOTHING,
    "memo_reference_empty": (
        "Compare the order with Adyen by hand: the credit memo has no refund reference."
    ),
    "refused_but_memo_waiting": (
        IN_ADYEN + "it is refused, but the memo still waits. Check the ignore-refund setting "
        "and whether the order is on hold."
    ),
    "memo_status_unknown": (
        "The status of the credit memo is not one the plugin writes. Read the row by hand."
    ),
    "refund_failed_event": "Ask Adyen whether the shopper was paid before changing anything.",
    "untested_event": IN_ADYEN + "what happened to it? The event in the export is not a plain REFUND.",
    "several_notifications": (
        IN_ADYEN + "how often was it booked? Several notifications share its reference."
    ),
    "success_empty": IN_ADYEN + "refused or paid? The export leaves success empty.",
    "success_odd_spelling": (
        "Export adyen_notification again without a spreadsheet: success must read true or false."
    ),
    "notification_original_reference_empty": IN_ADYEN + "which payment does it belong to?",
    "memo_original_reference_empty": IN_ADYEN + "which payment does it belong to?",
    "original_reference_differs": (
        IN_ADYEN + "which payment does it belong to? Memo and notification disagree."
    ),
    "memo_amount_not_positive": "Check the amount of the credit memo in the export.",
    "notification_amount_unusable": (
        "Check amount_value and amount_currency in the notification export."
    ),
    "amount_or_unit_differs": (
        "Compare the amount of the credit memo with the amount of the notification."
    ),
    "payment_id_missing": "Check adyen_order_payment_id in the credit memo export.",
    "memo_id_missing": "Check entity_id in the credit memo export.",
    "order_number_missing": "Check that the order number was joined into the credit memo export.",
    "version_not_named": "Name the plugin version of the shop with --plugin-version.",
    "version_not_checked": "This plugin version was not checked. Nothing is written for it.",
    "payment_export_missing": "Give the adyen_order_payment export as the fourth file.",
    "payment_not_in_export": (
        "Export adyen_order_payment again: the payment of this refund is not in it."
    ),
    "payment_total_unreadable": "Check total_refunded in the adyen_order_payment export.",
    "payment_reference_differs": "Check that the payment row belongs to this refund.",
    "order_closed_event": (
        IN_ADYEN + "what was refunded in total? ORDER_CLOSED can overwrite the total."
    ),
    "other_memo_unexplained": (
        "Another refund on the same payment can not be explained. Compare that payment with Adyen."
    ),
    "total_not_explained": (
        "Adyen Customer Area, this payment: what was refunded in total? The total in the table "
        "does not fit the credit memos (added twice, refund without memo, dispute, or exports "
        "of different days)."
    ),
    "total_would_go_negative": "Adyen Customer Area, this payment: what was refunded in total?",
    "other": "Read this row in review.csv by hand.",
}

# Adyen's own reason on the notification, as seen in this work. Compared in
# small letters. Any other text becomes "other".
SHARE_ADYEN_REASONS = {
    "insufficient in-process funds on account": "insufficient_funds",
    "refund failed": "refund_failed",
}

# An amount is written to share.csv only when two exports agree on it: the
# credit memo and a notification of the same refund. A shifted or swapped
# column can put an order number or an id under "amount"; such a number has no
# notification that says the same, and is not written.
AMOUNT_LIMIT = Decimal(10) ** 12
AMOUNT_UNREADABLE = "unreadable"
AMOUNT_NOT_CONFIRMED = "not confirmed"
NO_AMOUNT = (AMOUNT_UNREADABLE, AMOUNT_NOT_CONFIRMED)
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class Row(dict):
    """A review.csv row. Equal to a plain dict. code, adyen_reason and
    amount_confirmed are only for share.csv and never reach review.csv or
    fix.sql."""

    code = "other"
    amount_confirmed = False
    adyen_reason = ""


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


def adyen_reason_code(note: dict | None) -> str:
    """Adyen's reason on a notification as a word from the fixed list. Empty
    when there is no reason, "other" when the list does not know it."""
    if not note:
        return ""
    raw = " ".join(text(note, "reason").lower().split())
    if not raw:
        return ""
    return SHARE_ADYEN_REASONS.get(raw, "other")


def share_word(value: str, allowed: tuple[str, ...]) -> str:
    """A word of the fixed list, or "unknown" (empty) or "other"."""
    value = (value or "").strip()
    if not value:
        return "unknown"
    if value in allowed:
        return value
    for word in allowed:
        if value.lower() == word.lower():
            return word + OTHER_SPELLING
    return "other"


def share_currency(value: str) -> str:
    value = (value or "").strip().upper()
    if not value:
        return "unknown"
    if len(value) == 3 and all(letter in LETTERS for letter in value):
        return value
    return "other"


def amount_is_confirmed(cm: dict, matching: list[dict]) -> bool:
    """True when a notification of the same refund states the memo's amount."""
    amount = parse_amount(text(cm, "amount"))
    if amount is None:
        return False
    return any(plugin_amount(row) == amount for row in matching)


def share_amount(raw: str, confirmed: bool) -> str:
    """The amount written anew as a number. "unreadable" when it is no number,
    "not confirmed" when no notification of the same refund states it."""
    amount = parse_amount((raw or "").strip())
    if amount is None or abs(amount) >= AMOUNT_LIMIT:
        return AMOUNT_UNREADABLE
    if not confirmed:
        return AMOUNT_NOT_CONFIRMED
    return money(amount)


def share_row(number: int, result: dict) -> dict:
    """One line of share.csv. Takes nothing from the exports as text."""
    verdict = result.get("verdict", "")
    code = getattr(result, "code", "other")
    if code not in SHARE_REASONS:
        code = "other"
    adyen = getattr(result, "adyen_reason", "")
    if adyen and adyen != "other" and adyen not in SHARE_ADYEN_REASONS.values():
        adyen = "other"
    return {
        "row": str(number),
        "amount": share_amount(
            result.get("amount", ""), getattr(result, "amount_confirmed", False) is True
        ),
        "currency": share_currency(result.get("currency", "")),
        "order_state": share_word(result.get("order_state", ""), SHARE_ORDER_STATES),
        "memo_status": share_word(result.get("memo_status", ""), SHARE_MEMO_STATUSES),
        "verdict": verdict if verdict in SHARE_VERDICTS else "other",
        "reason_code": code + (":" + adyen if adyen else ""),
        "look_up": SHARE_REASONS[code],
    }


def summary_lines(share_rows: list[dict]) -> list[str]:
    """Count and sum per verdict and currency, from the share rows only."""
    groups: dict[tuple[int, str], list] = {}
    for row in share_rows:
        key = (VERDICT_ORDER.index(row["verdict"]), row["currency"])
        group = groups.setdefault(key, [0, Decimal(0), 0])
        group[0] += 1
        if row["amount"] in NO_AMOUNT:
            group[2] += 1
        else:
            group[1] += Decimal(row["amount"])
    lines = ["Count and sum per verdict and currency:"]
    for (order, currency), (count, total, missing) in sorted(groups.items()):
        line = f"  {VERDICT_ORDER[order]}, {currency}: {count} refund{'' if count == 1 else 's'}, sum {money(total)}"
        if missing:
            line += f" ({missing} of them without a confirmed amount, not in the sum)"
        lines.append(line)
    if len(lines) == 1:
        lines.append("  no refunds in the export")
    lines.append(
        "'safe' means safe to correct in the tables. It does not mean the shopper is still "
        "owed money, because a later retry may have paid them."
    )
    return lines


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
    return Row({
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
    })


def refusal_event_codes(version: str) -> tuple[str, ...]:
    """Events the kit treats as a refund webhook. CANCEL_OR_REFUND only when
    that version's source was read."""
    if version in CANCEL_OR_REFUND_READ:
        return ("REFUND", "CANCEL_OR_REFUND")
    return ("REFUND",)


def classify(
    cm: dict, notifications: list[dict], orders: dict[str, dict], version: str = ""
) -> tuple[dict, Decimal | None]:
    """First pass, one memo alone. Returns the review row and, for a memo that
    may be repaired, the amount the plugin added. Verdict "candidate" is not
    final: the payment's total is checked afterwards."""
    psp = text(cm, "pspreference")
    matching = [row for row in notifications if psp and text(row, "pspreference") == psp]
    matching.sort(key=sort_key)
    result = base_result(cm, matching, orders)
    result.amount_confirmed = amount_is_confirmed(cm, matching)
    allowed = refusal_event_codes(version)

    def done(verdict: str, reason: str, code: str, note: dict | None = None) -> tuple[dict, None]:
        result["verdict"] = verdict
        result["reason"] = reason
        result.code = code
        result.adyen_reason = adyen_reason_code(note)
        return result, None

    status = text(cm, "status")
    status_upper = status.upper()
    refusal_seen = any(
        event_code(row) in allowed and (success_value(row) or "").lower() == "false"
        for row in matching
    )

    if status_upper == "FAILED":
        return done("leave alone", "credit memo already FAILED", "memo_already_failed")
    if not psp:
        return done(
            "unclear",
            f"credit memo has an empty pspreference (status {status}); no notification can "
            "be matched to it, compare the order with Adyen by hand",
            "memo_reference_empty",
        )
    if status_upper == "WAITING_FOR_WEBHOOK":
        if refusal_seen:
            return done(
                "unclear",
                "Adyen refused this refund but the memo is still WAITING_FOR_WEBHOOK "
                "(ignore-refund setting, order on hold or missing original reference); "
                "this kit does not change waiting memos",
                "refused_but_memo_waiting",
            )
        return done(
            "leave alone", "credit memo WAITING_FOR_WEBHOOK, still processing", "waiting_for_webhook"
        )
    if status_upper != "COMPLETED":
        return done("unclear", f"unrecognized credit memo status {status!r}", "memo_status_unknown")

    if not matching:
        return done("leave alone", "no matching Adyen notification in the export", "no_notification")

    other_events = [row for row in matching if event_code(row) not in allowed]
    for row in other_events:
        code = event_code(row)
        if code == "REFUND_FAILED":
            return done(
                "unclear",
                describe(row)
                + "; Adyen often repairs a failed refund later, ask Adyen whether the "
                "shopper was paid before changing anything",
                "refund_failed_event",
                row,
            )
        if code == "CANCEL_OR_REFUND":
            if version in UNRELEASED_VERSIONS:
                why = (
                    "this plugin version is not released yet, so CANCEL_OR_REFUND "
                    "was not checked for it"
                )
            else:
                why = "the source of this plugin version was not read for CANCEL_OR_REFUND"
            return done(
                "unclear",
                describe(row) + "; " + why,
                "untested_event",
                row,
            )
        return done(
            "unclear",
            describe(row) + f"; {code or 'this event'} was not tested against the plugin's own rows",
            "untested_event",
            row,
        )

    if len(matching) > 1:
        kinds = {event_code(row) for row in matching}
        label = "REFUND notifications" if kinds == {"REFUND"} else "notifications"
        return done(
            "unclear",
            f"{len(matching)} {label} share pspreference {psp}; "
            "the export cannot show how often the amount was added",
            "several_notifications",
        )

    note = matching[0]
    success = success_value(note)
    if success is None:
        return done(
            "unclear", describe(note) + "; success is NULL, refusal not proven", "success_empty", note
        )
    if success == "true":
        return done("leave alone", describe(note) + "; refund succeeded", "refund_succeeded", note)
    if success != "false":
        return done(
            "unclear",
            describe(note) + f"; success {success!r} is neither true nor false, as Adyen sends it",
            "success_odd_spelling",
            note,
        )

    note_ref = text(note, "original_reference")
    cm_ref = text(cm, "original_reference")
    if not note_ref:
        return done(
            "unclear",
            "refused notification has no original_reference",
            "notification_original_reference_empty",
            note,
        )
    if not cm_ref:
        return done(
            "unclear", "credit memo has no original_reference", "memo_original_reference_empty", note
        )
    if note_ref != cm_ref:
        return done(
            "unclear",
            f"notification original_reference {note_ref} differs from credit memo {cm_ref}",
            "original_reference_differs",
            note,
        )

    memo_amount = parse_amount(text(cm, "amount"))
    if memo_amount is None or memo_amount <= 0:
        return done(
            "unclear",
            f"credit memo amount {text(cm, 'amount')!r} is not a positive number",
            "memo_amount_not_positive",
            note,
        )
    added = plugin_amount(note)
    if added is None:
        return done(
            "unclear",
            "notification has no usable amount_value and amount_currency; "
            "the amount the plugin added is unknown",
            "notification_amount_unusable",
            note,
        )
    if added != memo_amount:
        return done(
            "unclear",
            f"plugin added {money(added)} ({text(note, 'amount_value')} {text(note, 'amount_currency')} "
            f"in minor units) but the credit memo says {money(memo_amount)}; unit or amount differs",
            "amount_or_unit_differs",
            note,
        )
    if parse_int(text(cm, "adyen_order_payment_id")) is None:
        return done("unclear", "missing adyen_order_payment_id", "payment_id_missing", note)
    if parse_int(text(cm, "entity_id")) is None:
        return done("unclear", "missing credit memo entity_id", "memo_id_missing", note)
    if not result["order"]:
        return done("unclear", "missing order number", "order_number_missing", note)

    result["verdict"] = "candidate"
    result["reason"] = describe(note)
    result.code = "refused_added_once"
    result.adyen_reason = adyen_reason_code(note)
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

        def refuse(reason: str, code: str) -> None:
            for index in indexes:
                results[index]["verdict"] = "unclear"
                results[index]["reason"] += "; " + reason
                results[index].code = code

        if not version:
            refuse(
                "plugin version not named (--plugin-version), no line written", "version_not_named"
            )
            continue
        if version not in CHECKED_VERSIONS:
            refuse(
                f"plugin version {version} was not checked against the plugin's code "
                f"(checked: {', '.join(CHECKED_VERSIONS)})",
                "version_not_checked",
            )
            continue
        if payments is None:
            refuse(
                "no adyen_order_payment export given; whether the amount was added to "
                "total_refunded, and how often, is unknown",
                "payment_export_missing",
            )
            continue
        payment = payments.get(payment_id)
        if payment is None:
            refuse(f"adyen_order_payment {payment_id} is not in the export", "payment_not_in_export")
            continue
        total = parse_amount(text(payment, "total_refunded"))
        if total is None:
            refuse(
                f"adyen_order_payment {payment_id} has no readable total_refunded",
                "payment_total_unreadable",
            )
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
                "which is not the refund's original_reference",
                "payment_reference_differs",
            )
            continue

        order_numbers = {results[index]["order"] for index in indexes}
        closed = [
            row
            for row in notifications
            if event_code(row) == "ORDER_CLOSED" and text(row, "merchant_reference") in order_numbers
        ]
        if closed:
            refuse(
                "an ORDER_CLOSED notification exists; it can overwrite total_refunded",
                "order_closed_event",
            )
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
                "notification, so total_refunded cannot be explained",
                "other_memo_unexplained",
            )
            continue
        if total != explained:
            refuse(
                f"total_refunded is {money(total)} but the completed credit memos explain "
                f"{money(explained)}; an amount was added twice, or something else changed "
                "the total (reprocessed webhook, refund without memo, dispute)",
                "total_not_explained",
            )
            continue

        subtract = sum((added[index] for index in indexes), Decimal(0))
        after = total - subtract
        if after < 0:
            refuse("subtraction would make total_refunded negative", "total_would_go_negative")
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
    share_path: str | None = None,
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
        result, amount = classify(cm, notifications, orders, version)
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
        handle.write("-- Run on a copy first. Edit ROLLBACK to COMMIT only after review.\n")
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

    # Line 1 of review.csv is the header, so the first refund is row 2.
    for index, row in enumerate(results):
        row.share = share_row(index + 2, row)
    if share_path:
        with open(share_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=SHARE_HEADER)
            writer.writeheader()
            for row in results:
                writer.writerow(row.share)

    return results


def fingerprint(path: str) -> tuple[int, int] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def earlier_run_notes(paths: list[str], before: dict) -> None:
    """After an error: says which output files this run did not write."""
    for path in dict.fromkeys(paths):
        now = fingerprint(path)
        if now is None or now != before.get(path):
            continue
        day = datetime.date.fromtimestamp(now[0] / 1_000_000_000).isoformat()
        print(
            f"NOTE: '{path}' was not written by this run. It is from an earlier run "
            f"(last changed {day}). Do not read it as the result of this run.",
            file=sys.stderr,
        )


def looks_like_review(path: str) -> bool:
    try:
        with open(path, newline="", encoding="utf-8") as handle:
            header = next(csv.reader(handle), [])
    except (OSError, ValueError, csv.Error):
        return False
    return "verdict" in header and "refund_pspreference" in header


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
    parser.add_argument(
        "--share",
        default="",
        metavar="share.csv",
        help="also write a list that is safe to show to somebody else: one line per line "
        "of review.csv, without order numbers, ids, references or times.",
    )
    defaults = ["review.csv", "fix.sql"]
    before = {path: fingerprint(path) for path in defaults}
    try:
        args = parser.parse_args(argv[1:])
    except SystemExit as stop:
        if stop.code not in (0, None):
            earlier_run_notes(defaults, before)
        raise

    outputs = [args.review_csv, args.sql_file]
    if args.share:
        outputs.append(args.share)
        others = [
            args.orders_csv, args.creditmemos_csv, args.notifications_csv,
            args.order_payments_csv, args.review_csv, args.sql_file,
        ]
        if os.path.abspath(args.share) in {os.path.abspath(path) for path in others if path}:
            before = {path: fingerprint(path) for path in outputs[:2]}
            print(
                f"error: --share {args.share} is also named as another file of this run. "
                "Give the share list a name of its own. Nothing was written.",
                file=sys.stderr,
            )
            earlier_run_notes(outputs[:2], before)
            return 2
    before = {path: fingerprint(path) for path in outputs}
    try:
        results = run(
            args.orders_csv,
            args.creditmemos_csv,
            args.notifications_csv,
            args.order_payments_csv,
            args.review_csv,
            args.sql_file,
            args.plugin_version,
            args.share or None,
        )
    except Exception:
        traceback.print_exc()
        print("error: the run stopped before it was finished.", file=sys.stderr)
        earlier_run_notes(outputs, before)
        return 1
    counts: dict[str, int] = {}
    for row in results:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    print(", ".join(f"{name}: {count}" for name, count in sorted(counts.items())))
    for line in summary_lines([row.share for row in results]):
        print(line)
    if args.share:
        print(
            f"{args.share}: {len(results)} lines, without order numbers, ids, references or "
            "times. Row N is line N of the review list. Read it once before you show it."
        )
    if args.order_payments_csv and looks_like_review(args.order_payments_csv):
        print(
            f"NOTE: '{args.order_payments_csv}' was read as the adyen_order_payment export, but "
            "it is a review list from an earlier run, and this run did not write it anew. "
            "Give the four exports first, then the output names.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
