# Dry-run Adyen Magento refused-refund repair

For shops on the Adyen Magento 2 plugin where a refused refund was recorded as paid (https://github.com/Adyen/adyen-magento2/issues/3406). The kit reads four exported CSV files and writes a review list and a file of UPDATE statements. It never connects to a database, never calls Adyen or any API, and never touches Magento sales tables.

## Input

- orders: `order_number,state,currency`
- `adyen_creditmemo`: `entity_id,order_number,pspreference,original_reference,creditmemo_id,amount,adyen_order_payment_id,status` (`order_number` is the order's `increment_id`, joined in by you)
- `adyen_notification`: `entity_id,pspreference,original_reference,merchant_reference,event_code,success,amount_value,amount_currency,reason,created_at`
- `adyen_order_payment`: `entity_id,pspreference,merchant_reference,amount,total_refunded`
- `--plugin-version`: the version of the plugin on the shop. You name it, the kit never guesses. Checked against the plugin's own code: 10.10.4, 10.11.2, 10.11.3, 10.11.4, 11.3.2, 11.5.0 and 11.6.0. For any other version, or none, no line is written.

From 10.11.4 and 11.6.0 on, a REFUND_FAILED that arrives after a success is booked as failed. Credit memos from before the update still say COMPLETED, and old-orders/5_refund_failed_later.sql lists them.

## Output

`review.csv` gives every credit memo a verdict and a reason:

- `safe`: Adyen refused the refund (one REFUND notification, `success` exactly `false`; for plugin 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0 also one CANCEL_OR_REFUND, `success` exactly `false`), the memo is `COMPLETED`, the amount is in the same unit as `total_refunded`, and `total_refunded` of the payment equals what its completed memos explain, so the refused amount was added exactly once.
- `unclear`: the exports can not prove that. Examples: REFUND_FAILED after a success, the amount was added twice, a refund without a memo row, `success` spelled any other way than `true` or `false`, CANCEL_OR_REFUND on a version whose source was not read (10.11.4 and 11.6.0 are not released yet), an empty reference. No line is written.
- `leave alone`: the refund succeeded, the memo is already `FAILED`, or it still waits for its webhook.

`fix.sql` holds lines for safe rows only, each under a comment with the order number: the memo is set to `FAILED` and `total_refunded` is set to its exact new value. Each UPDATE matches only if the table still holds the exported values, so running it twice, or after the table changed, changes nothing. It is one transaction and ends in `ROLLBACK`.

### What "safe" means

"safe" means safe to correct in the tables. It does not mean the shopper is still owed money, because a later retry may have paid them. When a refused refund was tried again and paid, the first, refused attempt is still "safe": the books are wrong for it, the shopper is not short. Do not read the safe rows as a list of people to pay.

### The count at the end

Every run ends with the count and the sum per verdict and currency, for example `safe, EUR: 9 refunds, sum 247.0000`. These lines hold no order number and no reference.

### A list you can show to somebody else: `--share`

`review.csv` holds order numbers and Adyen references, so it stays with you. Add `--share share.csv` and the kit also writes a list without them:

```sh
python3 -I repair_refused.py --plugin-version 10.10.4 orders.csv creditmemos.csv notifications.csv order_payments.csv review.csv fix.sql --share share.csv
```

Without `--share` the command, `review.csv` and `fix.sql` are exactly as before. With it, `review.csv` and `fix.sql` are still the same, and `share.csv` has one line per line of `review.csv`, in the same order. `row` is the line number in `review.csv` as a spreadsheet counts it (the header is row 1, the first refund is row 2), so you can find a row again when somebody asks about it.

| Column | What stands there |
|---|---|
| `row` | line number in `review.csv` |
| `amount` | the amount of the credit memo, written anew as a number. Only when a notification of the same refund states the same amount. Otherwise `not confirmed`, or `unreadable` |
| `currency` | three letters, or `unknown`, or `other` |
| `order_state` | one of Magento's eight states, or `unknown`, or `other` |
| `memo_status` | `COMPLETED`, `FAILED`, `WAITING_FOR_WEBHOOK`, or `unknown`, or `other` |
| `verdict` | `safe`, `unclear` or `leave alone` |
| `reason_code` | a short word for why, from a fixed list in the program, for example `refused_added_once`. After a colon, Adyen's own reason if the list knows it (`insufficient_funds`, `refund_failed`), else `other` |
| `look_up` | what a person should look up for this row, from the same fixed list |

No order number, credit memo id, payment id, reference, date or time of day is written to `share.csv`. Nothing is copied from your exports as text: every word comes from a list inside `repair_refused.py`, and a word the list does not know becomes `other`. A state or status in another spelling is shown as the list word with `(other spelling)`. The file is small. Read it once before you show it.

### When a run stops with an error

The kit deletes nothing. If a run stops with an error and an older `review.csv`, `fix.sql` or `share.csv` lies at the output path, the last lines on the screen say so: `NOTE: 'review.csv' was not written by this run. It is from an earlier run`. Do not read such a file as the result of this run.

## Before anything is changed

A person compares every safe row with the Adyen Customer Area: the refund is refused, and no later refund or bank transfer paid the shopper. The tables can not show a payment made outside the plugin. Then run `fix.sql` on a copy of the database, check that every UPDATE reports 1 changed row, and only then edit `ROLLBACK` to `COMMIT`. The Magento credit memo and the order state stay as they are.

## Run

```sh
python3 -I repair_refused.py --plugin-version 10.10.4 sample_orders.csv sample_creditmemos.csv sample_notifications.csv sample_order_payments.csv review.csv fix.sql --share share.csv
python3 -I -m pytest
```

Sample files use invented orders and ids only. `share.csv` in this folder is what the command above writes from them. What was tested and what was not is in `CHECKED.md`; source references are in `MODULE_REFERENCES.md`. `fix.sql` was run on sqlite, not on MySQL. MIT licence. Disclosure: made by Latebind.
