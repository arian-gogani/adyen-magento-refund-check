# Adyen for Magento 2: find the old orders three plugin faults left wrong

Three read-only SQL files for a Magento 2 shop that uses Adyen's plugin (adyen/module-payment). Each lists orders that an old plugin fault left wrong. A repair of the plugin corrects new orders, not these.

| File | What it lists | Issue at Adyen/adyen-magento2 |
| --- | --- | --- |
| `1_refused_refunds.sql` | Refunds that Adyen refused, which the shop shows as completed | [3406](https://github.com/Adyen/adyen-magento2/issues/3406) |
| `2_refused_collections.sql` | Collections (captures) that Adyen refused, which the shop shows as collected, invoice Paid | [3408](https://github.com/Adyen/adyen-magento2/issues/3408), repair merged 28 Dec 2026 ([pull request 3417](https://github.com/Adyen/adyen-magento2/pull/3417)) |
| `3_paid_but_cancelled.sql` | Orders that Magento cancelled although Adyen confirmed the payment, with no cancel or refund stored | [3467](https://github.com/Adyen/adyen-magento2/issues/3467), open |
| `4_refunds_too_small.sql` | Orders paid with more than one Adyen payment where the refunds at Adyen add up to less than the online credit memos | [3427](https://github.com/Adyen/adyen-magento2/issues/3427), repair merged 28 Dec 2026 |
| `5_refund_failed_later.sql` | Refunds that Adyen reported as failed later, which the shop does not show as failed | [3407](https://github.com/Adyen/adyen-magento2/issues/3407), repair merged 11 Dec 2026 |

Each row gives the order number, amount, currency, date, Adyen's reference and why it is listed. No names, no email addresses, no addresses are read. Every row is a candidate: look at the payment in Adyen before you pay, collect or refund anything.

## One refund as a story

To look at one refund without sharing the order, run `story.sql` with one order number at the marked line. It is one SELECT that writes nothing. Optional: `python3 -I story.py output.txt` turns the lines into six sentences or fewer, and connects to nothing.

Limits: tested on MariaDB 13.1.2 and on MySQL 8.4.13 with invented rows for plugin versions 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0; never by us on a live shop. The output holds no order number, reference, name, date or amount, but still hours and percentages. Only two Adyen reasons are known.

## How to run

Run on a copy of the database or a read replica. The files contain only SELECT. If Magento uses a table prefix, put it in front of the table names.

```sh
mysql --database=SHOP_DB < 2_refused_collections.sql
```

## How to share only the count and the sum

The second SELECT in each file gives one line per currency: how many, and the total. That line holds no order number and no reference. If you want to tell anybody what you found, send that line and nothing else. The third SELECT in files 2 and 3 says how many orders the file could not judge.

## What it was tested on

- Rows written by the plugin's own, unchanged code in versions 10.10.4, 10.11.3 and 11.5.0, driven through 83 cases on 79 invented orders. Magento itself was a stand-in.
- Result, the same in all three versions:

| Fault | Cases to find | Found | Missed | Innocent look-alikes | Wrongly accused |
| --- | --- | --- | --- | --- | --- |
| 1 refused refunds | 5 | 5 | 0 | 17 | 0 |
| 2 refused collections | 11 | 10 | 1 | 19 | 0 |
| 3 paid but cancelled | 11 | 10 | 1 | 20 | 1 |

- The two missed cases are shops that deleted their old webhooks (plugin setting "remove processed webhooks", off by default). Then the shop's database no longer holds Adyen's answer.
- The one wrongly accused case: a card order with later collection that the shop cancelled, where no answer of Adyen to the cancel is stored. The money was only held, never taken. The tables can not show that, so file 3 lists it and says so in its last column.
- Run on SQLite, and once on MariaDB 13.1.2 without a server, with the same rows out. **Never run on MySQL, and never in a real shop.** Treat the first run as a test.

## What Adyen already shows for free

Adyen's report [Modifications not processed](https://docs.adyen.com/reporting/modifications-not-processed) lists every refund, collection and cancel that Adyen could not process, with the shop's order number, the amount and the reason.

- **Refused refunds:** the report lists them all. File 1 adds only which of them the shop shows as completed.
- **Refused collections:** the report lists them all. File 2 adds only which of them the shop shows as Paid, and it leaves out those that were collected on a second try. For most shops the report is enough.
- **Paid but cancelled:** the report does not show these, because nothing failed at Adyen. The payment succeeded and the shop cancelled its own order. File 3 finds them in one step. Without it you need Adyen's payment list and the shop's list of cancelled orders, matched by order number.
- The report still works when the shop has deleted its old webhooks. These files do not.

## Adyen Magento: CAPTURE failed, Transaction is expired, but the invoice is Paid

Adyen's free report [Modifications not processed](https://docs.adyen.com/reporting/modifications-not-processed) lists every refused collection. `2_refused_collections.sql` adds only which ones the shop still shows as Paid. It was tested on invented rows only, never on a live shop. Before collecting again, check in Adyen whether the money came another way: a buyer must not be charged twice. Leave out orders that were returned, cancelled or refunded, or where a refund was asked for, because there the buyer owes nothing. Look for a try to refund in the credit memos and the order history.

- **`Transaction is expired`**: the authorization expired before the capture. In the Adyen Customer Area you can try to re-authorise the payment, if the payment method is supported and you have the user role **Merchant re-authorise payments**. If you cannot, send another payment request or a payment link. Adyen does not guarantee the funds: the issuer can still refuse, and a chargeback is possible. You can not capture the expired authorization.

- **`Insufficient balance on payment`**: the capture amount is more than the balance left from the authorization, for example EUR 0 after an expiry or a full cancel. Try resubmitting a capture for the remaining balance, if any. Adyen's page does not say whether re-authorisation helps for this reason. You can not capture more than the remaining balance.

## What it can not see

Webhooks that never arrived or were deleted. Whether a confirmed card payment was collected or only held. Refunds paid outside Adyen, such as a bank transfer. Orders put on hold by hand.

## Two more files, added 29 Dec 2026

- `4_refunds_too_small.sql`: orders paid with more than one Adyen payment (gift card plus card) where the refunds at Adyen add up to less than the online credit memos, with both sums, the difference and the date of the last credit memo ([3427](https://github.com/Adyen/adyen-magento2/issues/3427), repair merged 28 Dec 2026, in no release yet). Adyen's report does not show these, because no refund failed.
- `5_refund_failed_later.sql`: refunds that Adyen reported as failed, often days after it had reported them as done, which the shop does not show as failed ([3407](https://github.com/Adyen/adyen-magento2/issues/3407), repair merged 11 Dec 2026, in no release yet). It says whether a later refund on the same payment succeeded.
- Each holds one SELECT and reads no names, no email addresses, no addresses. Every row is a candidate and says why it is listed: look up at Adyen before you refund anything.
- Tested on rows written by the plugin's own, unchanged code in 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0, on MariaDB 13.1.2 without a server, with and without regard to capitals: file 4 found 16 of 16 cases and listed none of 28 look-alikes, file 5 found 17 of 17 and listed none of 24 look-alikes, plus 3 on purpose with a note. Magento itself was a stand-in. **Never run on MySQL, and never in a real shop.**
- A second set of harder rows, written by hand from the plugin source of 10.11.2 and 11.3.2 (several credit memos in one minute, adjustment refund and fee, an order in another currency than the shop, three and five part payments, offline credit memos, webhooks stored twice or in the wrong order, old orders with empty columns, yen and dinar): file 4 found 16 of 17 cases and listed none of 10 look-alikes, file 5 found 19 of 19, each once, and listed none of 8 look-alikes. Run on MariaDB 13.1.2 with and without regard to capitals, with a table prefix, and with old Magento tables in utf8mb3.
- Time on 200,000 invented orders with 456,747 stored webhooks, MariaDB 13.1.2 on a laptop: file 4 about 0.4 seconds, file 5 about 0.6 seconds. Before 29 Dec 2026 both needed more than a minute.
- Not seen: file 5 misses a failure whose webhook the clean-up job has deleted (1 test case), and file 4 then shows too large a difference if a refund made by hand at Adyen was among the deleted webhooks.
- Not seen by file 4 (the one missed case of the second set): a short refund on an order that also got a refund by hand at Adyen which the shop booked with an offline credit memo. The refund by hand counts, the offline credit memo does not, so the order looks even.

Made by Latebind. MIT licence. Found rows and not sure what to do with them? Open an issue here, without customer data.
