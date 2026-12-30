# Adyen Magento 2: find old refunds marked COMPLETED that never reached the shopper

Adyen Magento 2 refund failed but shows as completed, insufficient in-process funds.

[REFUSED_REFUNDS.md](REFUSED_REFUNDS.md) explains the refused refund problem and what to do; [resend/README.md](resend/README.md) turns refused refunds into one file for Adyen's batch upload.

This read-only query lists Adyen refunds Magento recorded as completed after a refused REFUND, CANCEL_OR_REFUND, or a later REFUND_FAILED.

## Refused refund booked as a refund (issue 3406)

Who it hits. Magento 2 shops that refund through the Adyen plugin. Issue [3406](https://github.com/Adyen/adyen-magento2/issues/3406) is still open. A live shop reported several hundred refused refunds, more than half recorded as successful, when the order was not complete or closed. Issue [3407](https://github.com/Adyen/adyen-magento2/issues/3407) closed 11 December 2026: REFUND_FAILED left the credit memo completed.

## REFUND_FAILED left the credit memo completed (issue 3407)

Versions seen on GitHub, 26 December 2026. Latest releases: v11.5.0, v10.11.3 and v9.20.18, all published 8 December 2026. v11.5.0 and v10.11.3 still have both problems: the refund handler never reads `isSuccessful()`, and `getByRefundWebhook()` omits REFUND_FAILED. v9.20.18 still has the 3406 handler. Its failed-refund lookup is different, so this note does not say v9 has both. Main at the commit below still has the 3406 handler. [PR 3459](https://github.com/Adyen/adyen-magento2/pull/3459), merged 11 December, added REFUND_FAILED on main. No newer release than v11.5.0 was listed.

How to run. The SQL only reads. Run it on a copy or a read replica. If Magento uses a table prefix, add it in front of `adyen_creditmemo`, `adyen_notification` and `adyen_order_payment`. Then run the second SELECT for totals per currency. Each refund is counted once.

```sh
mysql --database=SHOP_DB < find_refused_refunds.sql
python3 test_find_refused_refunds.py
```

What a hit means. The credit memo is completed, and a stored webhook says the refund failed. A listed refund is a candidate: a later second refund or a bank transfer may have paid the customer. Check Adyen before paying again.

## Old orders lists

Two more read-only lists in `old-orders` each hold one SELECT. `4_refunds_too_small.sql` is for report [3427](https://github.com/Adyen/adyen-magento2/issues/3427): refunds that add up to less than the online credit memos on orders with more than one Adyen payment. `5_refund_failed_later.sql` is for report [3407](https://github.com/Adyen/adyen-magento2/issues/3407): refunds Adyen reported as failed later, which the shop does not show as failed.
Both were tested on MariaDB and on MySQL 8.4.13 with invented rows, never by us on a live shop. A listed refund is something to look up at Adyen, not money owed.

The `old-orders` folder also holds read-only lists 1 to 5 and the one-refund story (`story.sql` and `story.py`), which turns one order's refund rows into six sentences or fewer.

What it can not see. Missing, deleted, or unmatched webhooks. Refunds already marked failed. Later payments. A NULL success is printed as NULL and is not treated as a refusal. It was run on SQLite, on MariaDB 13.1.2 and on MySQL 8.4.13 with invented rows, never by us on a live shop.

If `remove_processed_webhooks` is on, processed webhooks can be deleted after 90 days ([etc/config.xml lines 38 and 39](https://github.com/Adyen/adyen-magento2/blob/501af516fff18c697f8aa1ed67a7a438803946a2/etc/config.xml#L38-L39), default off). Those shops lose the webhook rows this query needs.

Code at commit 501af516fff18c697f8aa1ed67a7a438803946a2: [db_schema.xml](https://github.com/Adyen/adyen-magento2/blob/501af516fff18c697f8aa1ed67a7a438803946a2/etc/db_schema.xml), [RefundWebhookHandler.php 46 to 72](https://github.com/Adyen/adyen-magento2/blob/501af516fff18c697f8aa1ed67a7a438803946a2/Helper/Webhook/RefundWebhookHandler.php#L46-L72), [Order.php from 545](https://github.com/Adyen/adyen-magento2/blob/501af516fff18c697f8aa1ed67a7a438803946a2/Helper/Order.php#L545), [Notification.php 178 to 181](https://github.com/Adyen/adyen-magento2/blob/501af516fff18c697f8aa1ed67a7a438803946a2/Model/Notification.php#L178-L181).

Disclosure: made by Latebind.

## Found rows? The Old orders form

Found rows? Open the Old orders form: https://github.com/arian-gogani/adyen-magento-refund-check/issues/new?template=old-orders.md. A count is enough, no customer data. Want help with the rows? Tick the box "Yes, I would like you to go through these rows with me. Nothing leaves my shop until I say so." in the form, and we go through them with you in that issue.
