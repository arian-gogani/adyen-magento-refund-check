#!/usr/bin/env python3
"""Turns the pasted output of story.sql into six sentences or fewer.

    python3 -I story.py output.txt        or paste into:  python3 -I story.py

It reads tabs (mysql --batch), the boxed table of the mysql client, or CSV.
It connects to nothing and writes no file. Every line of the output is held
against the fixed lists of story.sql; a line that does not fit is left out,
counted, and never printed back.

The story says what Adyen answered, what the shop shows, whether both agree,
and the one thing to look up in the Adyen Customer Area. It never says whether
a shopper got money or not: the tables can not show that.
"""
import csv
import re
import sys

CODES = (
    "AUTHORISATION", "CAPTURE", "CAPTURE_FAILED", "CANCELLATION", "REFUND", "REFUND_FAILED",
    "CANCEL_OR_REFUND", "REFUNDED_REVERSED", "CHARGEBACK", "CHARGEBACK_REVERSED", "SECOND_CHARGEBACK",
    "NOTIFICATION_OF_CHARGEBACK", "REQUEST_FOR_INFORMATION", "ORDER_CLOSED", "ORDER_OPENED",
    "OFFER_CLOSED", "PENDING", "MANUAL_REVIEW_ACCEPT", "MANUAL_REVIEW_REJECT", "EXPIRE", "OTHER_MESSAGE",
)
STATES = ("new", "pending_payment", "payment_review", "processing", "holded", "complete", "closed", "canceled")
ADYEN_REASONS = ("Insufficient in-process funds on account", "Refund Failed")
BOOKED = ("booked as done", "booked as failed", "still waiting for adyen")
REASONS = ("", "other reason") + ADYEN_REASONS + BOOKED + tuple("state " + s for s in STATES)
YES_NO = ("", "yes", "no", "unclear")
N = r"([1-9][0-9]{0,2})"
EVENTS = [
    ("not_found", re.compile(r"^order not found$")),
    ("several", re.compile(r"^several orders have this number$")),
    ("not_adyen", re.compile(r"^not an adyen order$")),
    ("placed", re.compile(r"^order placed$")),
    ("part", re.compile(r"^payment part " + N + "$")),
    ("invoice", re.compile(r"^invoice$")),
    ("memo", re.compile(r"^credit memo " + N + "$")),
    ("asked", re.compile(r"^refund " + N + r" asked memo ([1-9][0-9]{0,2}|-) part " + N + "$")),
    ("message", re.compile(r"^(?:refund " + N + r" )?adyen (" + "|".join(CODES) + ")$")),
    ("booked", re.compile(r"^refund " + N + " booked$")),
    ("plugin_total", re.compile(r"^plugin counts as refunded on part " + N + "$")),
    ("closed", re.compile(r"^order closed$")),
]
HEADER = ["step", "hours", "event", "yes_no", "reason", "share_pct"]
NUMBER = re.compile(r"^[0-9]{1,6}$")
SMALL = re.compile(r"^[0-9]{1,3}$")


def cells_of(line):
    """The cells of one pasted line, or None for a line that carries no row."""
    line = line.rstrip("\r\n")
    if not line.strip() or re.match(r"^\s*\+[-+]+\+\s*$", line):
        return None
    if "\t" in line:
        cells = line.split("\t")
    elif line.strip().startswith("|"):
        cells = line.strip().strip("|").split("|")
    else:
        mark = ";" if line.count(";") > line.count(",") else ","
        cells = next(csv.reader([line], delimiter=mark))
    cells = [c.strip().strip('"').strip() for c in cells]
    return ["" if c in ("NULL", "\\N") else c for c in cells]


def fits(cells):
    """(kind, match) when the six cells fit the fixed lists, else None."""
    if len(cells) != 6:
        return None
    step, hours, event, yes_no, reason, share = cells
    if not NUMBER.match(step) or int(step) < 1:
        return None
    if hours and not NUMBER.match(hours):
        return None
    if share and not SMALL.match(share):
        return None
    if yes_no not in YES_NO or reason not in REASONS:
        return None
    for kind, pattern in EVENTS:
        found = pattern.match(event)
        if found:
            return kind, found
    return None


def parse(text):
    """(rows, number of lines left out). A row is a dict; nothing else is kept."""
    rows, left_out = [], 0
    for line in text.splitlines():
        cells = cells_of(line)
        if cells is None or [c.lower() for c in cells] == HEADER:
            continue
        if re.match(r"^\(?\d+ rows?\b", line.strip()):
            continue
        hit = fits(cells)
        if hit is None:
            left_out += 1
            continue
        kind, found = hit
        rows.append({
            "step": int(cells[0]),
            "hours": int(cells[1]) if cells[1] else None,
            "kind": kind,
            "groups": found.groups(),
            "yes_no": cells[3],
            "reason": cells[4],
            "share": int(cells[5]) if cells[5] else None,
        })
    rows.sort(key=lambda r: r["step"])
    return rows, left_out


def pct(value):
    return "an unknown share" if value is None else "%d%%" % value


def listing(items, limit=4):
    items = list(items)
    if len(items) > limit:
        items = items[:limit] + ["%d more" % (len(items) - limit)]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def later(hours):
    if hours is None:
        return ""
    if hours <= 0:
        return " within the hour"
    return " about %d hour%s later" % (hours, "" if hours == 1 else "s")


def gap(a, b):
    return None if a is None or b is None else b - a


def analyse(rows, left_out=0):
    """Everything the story needs, as plain facts. Used by the tests too."""
    f = {"special": None, "refunds": {}, "memos": {}, "parts": {}, "loose": [], "messages": 0,
         "plugin_total": {}, "shop_total": None, "closed": None, "state": "", "missing": [], "placed": False}
    for r in rows:
        k, g = r["kind"], r["groups"]
        if k in ("not_found", "several", "not_adyen"):
            f["special"] = k
        elif k == "placed":
            f["placed"] = True
        elif k == "part":
            f["parts"][int(g[0])] = r["share"]
        elif k == "memo":
            f["memos"][int(g[0])] = {"linked": r["yes_no"] == "yes", "share": r["share"]}
        elif k == "asked":
            f["refunds"].setdefault(int(g[0]), {"messages": [], "booked": None}).update(
                share=r["share"], memo=None if g[1] == "-" else int(g[1]), part=int(g[2]), hours=r["hours"], asked=True)
        elif k == "message":
            f["messages"] += 1
            m = {"code": g[1], "yes_no": r["yes_no"], "reason": r["reason"], "hours": r["hours"], "share": r["share"]}
            if g[0]:
                f["refunds"].setdefault(int(g[0]), {"messages": [], "booked": None})["messages"].append(m)
            elif g[1] in ("REFUND", "REFUND_FAILED", "CANCEL_OR_REFUND", "REFUNDED_REVERSED"):
                f["loose"].append(m)
        elif k == "booked":
            f["refunds"].setdefault(int(g[0]), {"messages": [], "booked": None})["booked"] = r["reason"]
        elif k == "plugin_total":
            f["plugin_total"][int(g[0])] = r["share"]
        elif k == "closed":
            f["shop_total"] = r["share"]
            f["closed"] = r["yes_no"] == "yes"
            f["state"] = r["reason"]

    for num, r in f["refunds"].items():
        ms = [m for m in r["messages"] if m["code"] in ("REFUND", "REFUND_FAILED")]
        odd = [m for m in r["messages"] if m["code"] not in ("REFUND", "REFUND_FAILED")]
        refunds = [m for m in ms if m["code"] == "REFUND"]
        answers = {m["yes_no"] for m in refunds}
        if any(m["code"] == "REFUND_FAILED" for m in ms):
            adyen = "failed"
        elif not ms:
            adyen = "unclear" if odd else "none"
        elif answers == {"yes"}:
            adyen = "yes"
        elif answers == {"no"}:
            adyen = "no"
        else:
            adyen = "unclear"
        r["adyen"] = adyen
        booked = r["booked"]
        if not r.get("asked") or booked is None:
            r["verdict"] = "cut"
        elif adyen == "none":
            r["verdict"] = "no answer"
        elif adyen == "unclear" or booked == "other reason":
            r["verdict"] = "unclear"
        elif booked == "still waiting for adyen":
            r["verdict"] = "shop waits"
        elif (adyen, booked) in (("yes", "booked as done"), ("no", "booked as failed"), ("failed", "booked as failed")):
            r["verdict"] = "agree"
        else:
            r["verdict"] = "differ"

    steps = [r["step"] for r in rows]
    if not f["special"]:
        gaps = sorted(set(range(1, max(steps) + 1)) - set(steps)) if steps else []
        if not rows:
            f["missing"].append("no line of the output could be read")
        else:
            if gaps or len(steps) != len(set(steps)):
                f["missing"].append("the pasted text does not hold every step (%s missing or double)"
                                    % listing(["step %d" % s for s in gaps] or ["a step"]))
            if not f["placed"] or f["closed"] is None:
                f["missing"].append("the first or the last line of the output was not pasted")
    if left_out:
        f["missing"].append("%d pasted line%s did not fit the fixed lists and %s left out"
                            % (left_out, "" if left_out == 1 else "s", "was" if left_out == 1 else "were"))
    return f


def tell(rows, left_out=0):
    """The story: a list of at most six sentences."""
    f = analyse(rows, left_out)
    tail = [("Rows are missing: " + "; ".join(f["missing"]) + ".")] if f["missing"] else []
    if f["special"] == "not_found":
        return ["No order with this number is in the orders table.",
                "Check the number between the quotes and the table prefix, then run the query again."] + tail
    if f["special"] == "several":
        return ["More than one order has this number, so the query told nothing.",
                "That happens when several stores count their orders separately; this query can not tell them apart."] + tail
    if f["special"] == "not_adyen":
        return ["This order was not paid through the Adyen plugin.",
                "The query reads only Adyen's tables and has nothing to tell about it."] + tail
    if not rows:
        return tail

    refunds = sorted(f["refunds"].items())
    missing = list(f["missing"])
    out = []

    # 1. what was asked
    start = ""
    if len(f["parts"]) > 1:
        start = "The order was paid in %d parts (%s), and the shop " % (
            len(f["parts"]), listing(pct(v) for _, v in sorted(f["parts"].items())))
    else:
        start = "The shop "
    if refunds:
        many = len(f["parts"]) > 1
        # A repeated credit memo for the same amount on the same payment is named, so two refusals of one
        # return can be told from two returns.
        memo_count = {}
        for _, r in refunds:
            if r.get("asked") and r.get("memo") is not None:
                key = (r["memo"], r.get("share"), r.get("part"))
                memo_count[key] = memo_count.get(key, 0) + 1

        def asked_words(n, r):
            tail = (" on part %d" % r["part"]) if many and r.get("part") else ""
            if r.get("asked"):
                if r.get("memo") is None:
                    tail += " (without a credit memo)"
                elif memo_count.get((r["memo"], r.get("share"), r.get("part")), 0) > 1:
                    tail += " (credit memo %d)" % r["memo"]
            return "refund %d for %s of the order total%s" % (n, pct(r.get("share")), tail)

        out.append(start + "holds %d refund request%s to Adyen for this order: %s." % (
            len(refunds), "" if len(refunds) == 1 else "s",
            listing(asked_words(n, r) for n, r in refunds)))
    elif f["memos"]:
        out.append(start + "has %d credit memo%s on this order (%s of the order total) and no refund request "
                   "to Adyen is stored for %s, which is how an offline credit memo looks." % (
                       len(f["memos"]), "" if len(f["memos"]) == 1 else "s",
                       listing(pct(m["share"]) for _, m in sorted(f["memos"].items())),
                       "it" if len(f["memos"]) == 1 else "them"))
    else:
        out.append(start + "has no credit memo and no refund request to Adyen on this order.")

    # 2. what Adyen answered
    said = []
    for n, r in refunds:
        ms = [m for m in r["messages"] if m["code"] in ("REFUND", "REFUND_FAILED")]
        first = next((m for m in ms if m["code"] == "REFUND"), None)
        fail = next((m for m in ms if m["code"] == "REFUND_FAILED"), None)
        if r["adyen"] == "none":
            said.append("no answer is stored for refund %d" % n)
            continue
        if r["adyen"] == "unclear" and not first and not fail:
            said.append("the messages for refund %d are of a kind this story does not read" % n)
            continue
        text = ""
        if first:
            reason = first["reason"]
            text = "Adyen answered %s to refund %d%s%s" % (
                first["yes_no"], n, later(gap(r.get("hours"), first["hours"])),
                (" (reason: %s)" % ("not one of the known texts" if reason == "other reason" else reason)) if reason else "")
        if fail:
            wait = gap(first["hours"], fail["hours"]) if first else gap(r.get("hours"), fail["hours"])
            text += (" and" if text else "Adyen") + " reported refund %d as failed%s (REFUND_FAILED)" % (n, later(wait))
        if r["adyen"] == "unclear" and len({m["yes_no"] for m in ms}) > 1:
            text += ", with both yes and no under the same refund"
        said.append(text)
    if f["loose"]:
        said.append("%d more refund message%s (%s) belong%s to no refund request stored in the shop" % (
            len(f["loose"]), "" if len(f["loose"]) == 1 else "s",
            listing("%s %s" % (m["code"], m["yes_no"]) for m in f["loose"]), "s" if len(f["loose"]) == 1 else ""))
    if f["messages"] == 0:
        out.append("No Adyen message at all is stored for this order, so what Adyen answered can not be read here.")
        if refunds:
            missing.append("the Adyen messages (the plugin has a clean-up job that can delete handled messages)")
    elif said:
        text = "; ".join(said) + "."
        out.append(text[0].upper() + text[1:])
    else:
        out.append("Adyen sent no refund message for this order.")

    # 3. what the shop shows
    shows = []
    if refunds:
        words = {"booked as done": "as done", "booked as failed": "as failed",
                 "still waiting for adyen": "as still waiting for Adyen", "other reason": "with a status of its own", None: None}
        booked = ["refund %d %s" % (n, words[r["booked"]]) for n, r in refunds if r["booked"]]
        if booked:
            shows.append("the plugin booked " + listing(booked))
    if f["plugin_total"]:
        known = [v for v in f["plugin_total"].values() if v is not None]
        if len(known) == len(f["plugin_total"]):
            shows.append("the plugin counts %d%% of the order total as refunded" % sum(known))
    if f["shop_total"] is not None:
        shows.append("Magento counts %d%%" % f["shop_total"])
    if f["closed"] is not None:
        state = f["state"][6:] if f["state"].startswith("state ") else "a state of its own"
        shows.append("the order is %s (state %s)" % ("closed" if f["closed"] else "not closed", state)
                     if state != "closed" and state != "a state of its own"
                     else "the order is %s" % ("closed" if f["closed"] else "in a state of its own"))
    if shows:
        text = listing(shows, limit=9) + "."
        out.append("In the shop, " + text)

    # 4. do both agree
    differ = [(n, r) for n, r in refunds if r["verdict"] == "differ"]
    waits = [n for n, r in refunds if r["verdict"] == "shop waits"]
    blind = [n for n, r in refunds if r["verdict"] in ("no answer", "unclear", "cut")]
    how = {"no": "Adyen said no", "yes": "Adyen said yes", "failed": "Adyen reported it as failed"}
    if differ:
        out.append("Adyen and the shop do not agree on %s." % listing(
            "refund %d (%s, the shop booked it %s)" % (
                n, how[r["adyen"]], "as done" if r["booked"] == "booked as done" else "as failed")
            for n, r in differ))
    elif waits:
        out.append("Adyen has answered %s, but the shop still waits for it." % listing("refund %d" % n for n in waits))
    elif blind or f["loose"] or (not refunds and f["memos"]):
        out.append("Whether Adyen and the shop agree can not be read from these rows.")
    elif refunds:
        out.append("Adyen and the shop agree on %s." % ("this refund" if len(refunds) == 1 else "every refund"))
    else:
        out.append("There is no refund to compare.")

    # 5. the one thing to look up
    area = "The one thing to look up in the Adyen Customer Area: "
    failed = [n for n, r in differ if r["adyen"] == "failed"]
    refused = [n for n, r in differ if r["adyen"] == "no"]
    if failed:
        out.append(area + "refund %d of this payment, whether it still stands as failed or was sent again." % failed[0])
    elif refused:
        n = refused[0]
        share = f["refunds"][n].get("share")
        twin = [m for m, r in refunds if m > n and r["adyen"] == "yes" and r.get("memo") is None
                and r.get("asked") and r.get("share") == share and share is not None]
        if twin:
            out.append(area + "refund %d of this payment, whether it is refused there and whether refund %d, "
                       "which Adyen accepted for the same share and which has no credit memo, took its place." % (n, twin[0]))
        else:
            out.append(area + "refund %d of this payment, whether it is refused there and whether a later refund "
                       "or a bank transfer went out in its place." % n)
    elif differ:
        out.append(area + "refund %d of this payment, whether it went out, since the shop booked it as failed." % differ[0][0])
    elif waits:
        out.append(area + "the status of refund %d, and in Magento whether the Adyen messages are still being handled." % waits[0])
    elif blind or f["loose"]:
        out.append(area + "the refund list of this payment, and the status of each refund on it.")
    elif not refunds and f["memos"]:
        out.append(area + "whether any refund stands on this payment at all.")
    else:
        out.append("Nothing has to be looked up; the refund list of this payment in the Adyen Customer Area should show the same.")

    # 6. what is missing
    for n, m in sorted(f["memos"].items()):
        if refunds and not m["linked"] and not any(r.get("memo") is None for _, r in refunds):
            missing.append("a refund request for credit memo %d" % n)
    if not f["plugin_total"]:
        missing.append("the plugin's own row for the payment")
    if missing:
        out.append("Rows are missing: " + "; ".join(missing) + ".")
    return out[:6]


def main(argv):
    if len(argv) > 2 or (len(argv) == 2 and argv[1] in ("-h", "--help")):
        sys.stdout.write(__doc__)
        return 2
    if len(argv) == 2:
        with open(argv[1], encoding="utf-8-sig") as handle:
            text = handle.read()
    else:
        text = sys.stdin.read()
    rows, left_out = parse(text)
    for sentence in tell(rows, left_out):
        print(sentence)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
