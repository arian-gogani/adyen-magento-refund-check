**Dry run only. Checked against rows written by Adyen Magento 2 plugin versions 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0 in a test stand, not on a live shop. Never run on a real shop and never on MySQL. For every other plugin version, or when no version is named, the script writes no line.**

# Dry run for refused Adyen refunds recorded as completed

For Magento 2 shops on the Adyen plugin where a refused refund was recorded as paid ([issue 3406](https://github.com/Adyen/adyen-magento2/issues/3406)).

`repair_refused.py` reads four CSV exports and writes two files: `review.csv`, a verdict for each refund, and `fix.sql`, UPDATE statements in one transaction that ends in `ROLLBACK`. It uses only the Python standard library. It never connects to a database, never calls Adyen or any other service, and never touches Magento sales tables. Run it on your own computer. No file has to leave the shop.

Use `fix.sql` only as a dry run on a copy of the database, and leave `ROLLBACK` in place. It is not meant to be applied to a live shop.

## The four exports

Each export is a comma-separated CSV file in UTF-8 (without a byte order mark) with these column names in the first line.

1. **Orders**: `order_number,state,currency`. `order_number` is `sales_order.increment_id`. `currency` is the currency Adyen charged.
2. **`adyen_creditmemo`**: `entity_id,order_number,pspreference,original_reference,creditmemo_id,amount,adyen_order_payment_id,status`. This table has no order number of its own, so join it in.
3. **`adyen_notification`**: `entity_id,pspreference,original_reference,merchant_reference,event_code,success,amount_value,amount_currency,reason,created_at`. Keep `amount_value` in minor units, as stored (3400 for 34.00 EUR). Keep `success` exactly as stored.
4. **`adyen_order_payment`**: `entity_id,pspreference,total_refunded`. The sample files also carry `merchant_reference` and `amount`, which the script ignores.

These read-only queries produce the four exports. Run them on a copy of the database or a read replica, and add your Magento table prefix if you use one. They follow the plugin's `etc/db_schema.xml` and were tried on SQLite only.

```sql
-- orders.csv
SELECT o.increment_id AS order_number, o.state,
       CASE WHEN o.adyen_charged_currency = 'base' THEN o.global_currency_code
            ELSE o.order_currency_code END AS currency
FROM sales_order AS o
WHERE o.entity_id IN (
    SELECT sp.parent_id
    FROM sales_order_payment AS sp
    JOIN adyen_order_payment AS p ON p.payment_id = sp.entity_id
    JOIN adyen_creditmemo AS c ON c.adyen_order_payment_id = p.entity_id
);

-- creditmemos.csv
SELECT c.entity_id, COALESCE(o.increment_id, p.merchant_reference) AS order_number,
       c.pspreference, c.original_reference, c.creditmemo_id, c.amount,
       c.adyen_order_payment_id, c.status
FROM adyen_creditmemo AS c
LEFT JOIN adyen_order_payment AS p ON p.entity_id = c.adyen_order_payment_id
LEFT JOIN sales_order_payment AS sp ON sp.entity_id = p.payment_id
LEFT JOIN sales_order AS o ON o.entity_id = sp.parent_id;

-- notifications.csv
SELECT n.entity_id, n.pspreference, n.original_reference, n.merchant_reference,
       n.event_code, n.success, n.amount_value, n.amount_currency, n.reason, n.created_at
FROM adyen_notification AS n
WHERE n.pspreference IN (SELECT pspreference FROM adyen_creditmemo)
   OR UPPER(n.event_code) = 'ORDER_CLOSED';

-- order_payments.csv
SELECT p.entity_id, p.pspreference, p.total_refunded
FROM adyen_order_payment AS p
WHERE p.entity_id IN (SELECT adyen_order_payment_id FROM adyen_creditmemo);
```

If you narrow the exports, do it by whole payments. For each payment you include, keep **all** of its `adyen_creditmemo` rows, **all** notifications that carry one of those rows' `pspreference` whatever the event code, and the `ORDER_CLOSED` notifications. Do not filter credit memos or notifications by date or by `success`. A partial history makes refunds unclear, and a missing later event such as `REFUND_FAILED` can hide a problem.

Do not open and resave the exports in a spreadsheet before running the script. Spreadsheets turn `false` into `FALSE` and strip leading zeros from order numbers. `mysql --batch` writes tab-separated output, which has to be converted to CSV.

## Leaving out customer data

- Select only the columns above. Never use `SELECT *` or a full Magento order export.
- From `sales_order`, take only `increment_id`, `state` and the currency. This leaves out names, email addresses and every other customer column.
- Leave out `adyen_notification.additional_data`, which stores the extra fields of the webhook and can contain shopper details. Leave out `error_message` too.
- You can blank `reason` with `'' AS reason`. The script only copies it into the explanation in `review.csv`, and no verdict depends on it.
- `merchant_reference` has to stay in the notifications export, because the script finds `ORDER_CLOSED` events through it. The plugin uses the order's `increment_id` there.
- The exports and both output files still hold order numbers, PSP references and amounts. Keep those files inside the shop. If you discuss the result elsewhere, share only counts and totals.

## How to run

You need Python 3.9 or newer.

First find the installed plugin version on the live shop:

```sh
composer show adyen/module-payment
```

If the refunds you are checking were processed under an earlier plugin version outside the five checked ones, this script was not checked for them.

Try it on the invented sample files:

```sh
python3 -I repair_refused.py --plugin-version 10.10.4 sample_orders.csv sample_creditmemos.csv sample_notifications.csv sample_order_payments.csv review.csv fix.sql
```

Then run it on your own exports, naming your own version:

```sh
python3 -I repair_refused.py --plugin-version YOUR_VERSION orders.csv creditmemos.csv notifications.csv order_payments.csv review.csv fix.sql
```

Use your real version. Naming a checked version that you do not run switches off the only version check the script has.

To count the `safe` rows and add them up per currency:

```sh
python3 -I -c '
import csv
from decimal import Decimal
totals = {}
for row in csv.DictReader(open("review.csv", newline="", encoding="utf-8")):
    if row["verdict"] == "safe":
        n, s = totals.get(row["currency"], (0, Decimal(0)))
        totals[row["currency"]] = (n + 1, s + Decimal(row["amount"]))
for currency, (n, s) in sorted(totals.items()):
    print(n, "safe,", s, currency)
if not totals:
    print("0 safe")
'
```

This sum is the value of the refused refunds that the script would correct in the plugin's tables. It is not the money still owed, because a later refund or a bank transfer may already have paid the shopper.

To run the tests (standard library only):

```sh
python3 -I test_repair_refused.py
```

## Output

`review.csv` gives every credit memo row a verdict and a reason:

- `safe`: there is exactly one REFUND notification with `success` exactly `false`, the memo is `COMPLETED`, the plugin's own conversion of `amount_value` equals the memo amount, and `total_refunded` of the payment equals what its completed memos explain, so the refused amount was added exactly once. `safe` describes only what these tables show.
- `unclear`: the exports cannot prove that, and no line is written. Examples: `REFUND_FAILED` after a success (Adyen may still have paid), `CANCEL_OR_REFUND`, an amount added twice, a refund without a memo row, a dispute, an `ORDER_CLOSED` event, `success` spelled any other way than `true` or `false`, an empty reference, an unchecked plugin version.
- `leave alone`: the refund succeeded, the memo is already `FAILED`, it still waits for its webhook, or the export has no notification for it.

A missing notification also ends as `leave alone`. If `remove_processed_webhooks` is on, the plugin can delete processed webhooks (after 90 days by default), and those refunds will not show up here.

`fix.sql` holds lines for `safe` rows only. They set the memo to `FAILED` and `total_refunded` to its exact new value. Each UPDATE matches only if the table still holds the exported values. In the SQLite tests, running it twice or after that value had changed changed nothing there. The file is one transaction and ends in `ROLLBACK`. It has no table prefix.

## What a person still has to compare with Adyen

1. Every `safe` row: open the refund reference in the Adyen Customer Area and confirm that it is refused and that no later refund, and no bank transfer, paid the shopper. The tables can never prove that a shopper went unpaid.
2. Every `unclear` row, by hand. Start with `REFUND_FAILED` rows: ask Adyen whether the refund was repaired.
3. The plugin version on the live shop, before the script runs.
4. Run `fix.sql` only on a copy of the MySQL database, with `ROLLBACK` kept. Each UPDATE must report 1 changed row. If one reports 0, stop and look into it. The other UPDATE for the same payment can still match, so the two are not guaranteed to move together.
5. This script does not change the Magento credit memo or the order state. Whether the shopper still has to be refunded is decided there and in Adyen. Do not refund anyone on the strength of `review.csv` alone.

## What was checked and what was not

Checked on 28 and 29 December 2026:

- The plugin's own refund code for 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0 processed eight invented refund stories in a test stand. Magento's database, config, orders and payments were stand-ins, and the Adyen client was fake. Settings were the defaults, with one payment per order, order currency equal to base currency, and auto capture. The rows it wrote are in `plugin_rows/`. All five versions wrote the same rows. These are rows written by the plugin code, not from a live shop.
- All 11 memos per version were run through the script. Applying `fix.sql` to a SQLite copy with `COMMIT` (inside the tests only) brought 9 of 11 memo statuses and 7 of 8 totals to the expected result, with 0 wrong changes. The rest stayed untouched and were marked `unclear`: a `REFUND_FAILED` after a success, and an artificial row with an empty reference.
- Side runs in the same test stand covered a notification reprocessed by hand, unusual `success` spellings, a retry without a memo row, and the currencies JPY, KWD and IQD. Further tests use rows built from those observations.
- Source checks: units (`Helper/Data.php` lines 202 to 242 and `Helper/AdyenOrderPayment.php` 250 to 254), when a refusal is added (`Helper/Webhook/RefundWebhookHandler.php` 54 to 67 and `Helper/Order.php` 542 to 559), and repeated webhooks (`Controller/Webhook/Index.php` 94 and `Model/ResourceModel/Notification.php` 38 to 55). Line numbers are from 10.10.4 and were compared with the other four versions. The refund path is the same in all five, apart from a null guard at `Helper/Order.php` 646 added in 10.11.3.

Read in the source only, never run: `COMPLETED` is set in one place, after the amount was added (`Helper/Order.php` 646 to 648 in 10.10.4). `CANCEL_OR_REFUND`, disputes and `ORDER_CLOSED` also change `total_refunded`, and the script treats their effects as `unclear`.

Not checked at all:

- Any plugin version other than 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0.
- A real Magento installation or a real shop.
- MySQL. `fix.sql` has only run on SQLite.
- Setups outside the test stand, such as orders with several payments, changed settings, or a charged currency different from the order currency.

`sample_review.csv` and `sample_fix.sql` are the expected output for the sample files. All orders and ids in this folder are invented.

MIT licence. Disclosure: made by Latebind.
