# Adyen Magento refused refunds: resend them in one upload

For a Magento 2 shop with the Adyen plugin where Adyen refused refunds and Magento still shows them as done (issue Adyen/adyen-magento2 #3406). `resend_refused.sql` is one read-only SELECT. It prints the file that Adyen's Customer Area takes under Payments > Batch modifications, one line per refund to send again, up to 6,000 lines per file.

Each line: merchant account, PSP reference of the payment, `refund`, amount in minor units, currency, reference. Example:

    YourShopCOM,FAKE0001P0000001,refund,3400,EUR,resend-000900001-FAKE0001R0000001

The reference is `resend-<order number>-<PSP reference of the refused refund>`.

Which refunds are in it: those of `1_refused_refunds.sql` (plugin status COMPLETED, last answer from Adyen a refusal or a REFUND_FAILED), minus those that were sent again later, oldest first. "Sent again" means a later successful refund of the same amount and currency on the same payment that did not fail afterwards. One later refund settles one refusal.

Every fact about Adyen's file has its link in `SOURCES.md`.

## The five steps

### 1. Run it on a copy

Open `resend_refused.sql` and change two things, marked CHANGE 1 and CHANGE 2:

- `YOUR_MERCHANT_ACCOUNT`: your Adyen merchant account, as the Customer Area shows it. The plugin does not store it in its tables.
- `1970-01-01 00:00:00`: leave it to get every refusal, or put a date to leave out older ones.

Then, on a copy of the database or a read replica:

    mysql --batch --raw --skip-column-names YOUR_COPY < resend_refused.sql > resend.csv

It needs MySQL 8.0 or newer, or MariaDB 10.2 or newer. With a table prefix, put the prefix in front of the three table names in the file.

Make this file before you run any repair that sets these refunds to FAILED in Magento (for example `adyen-magento-refund-repair`). After such a repair they no longer show as done, and the file is empty.

### 2. Open each row in the Customer Area

Before anything is uploaded, search each PSP reference (second field) in the Customer Area and look at the payment:

- Read the refusal reason of each line first (`docs/outreach/research/adyen_refusal_reasons_2026-12-30.md`, Adyen's table of 11 reasons on https://docs.adyen.com/online-payments/refund). Only `Insufficient in-process funds on account` goes away when the balance is there: upload those in parts the balance covers, oldest first (https://docs.adyen.com/account/balances/reserve). For the other 10 reasons, follow section 8 of the research file.
- Was the money already given back another way: a refund of a different amount, a bank transfer, a chargeback? Then delete the line.
- Two lines with the same payment and the same amount: are these two returns, or one refund that somebody tried twice in Magento? If it was one, delete one line.
- Order paid with gift card plus card: was this credit memo made again later in Magento? Then the order shows two credit memos for one return. Add up what went through on each payment after the refusal, and lower or delete the lines by that.
- Is the amount what the buyer should get?

With several hundred lines, start with the ten oldest and the ten largest, then decide how many more you want to see. The query can not know about money that went back outside Adyen.

### 3. Upload under Payments > Batch modifications

Send one line first. Make a file with only the first line of `resend.csv` and upload that. It shows what your Magento does with the answer (step 5) before several hundred answers arrive.

- Roles needed: "Merchant submit batch modifications" and "Merchant manage payments".
- Log in, switch to the merchant account, go to Payments > Batch modifications, Upload File, choose the file, Submit.
- More than 6,000 lines: split the file.

### 4. Check count and total in Review Batch

Adyen shows the number of modifications and their total value before the batch runs. Compare both with your file: the count is the number of lines, the total is the sum of the fourth field, divided by 100 for euro. With more than one currency, look at how Adyen shows the total before you go on. If Adyen reports missing fields or errors, do not fill them in on that screen, because a value added there is set for all records. Fix the file and upload again.

After Submit the batch goes from QUEUED to PROCESSED to COMPLETED. A green line means the refund passed Adyen's first check. It can still be refused afterwards, and then the answer comes as a webhook. Adyen never refunds more than was captured: the sum of all refunds of a payment can not be higher than the captured amount.

### 5. What Magento books afterwards, and what to do about it

Short answer: no second Magento credit memo, no change of the order's refunded total, no change of the order state. Depending on one thing the docs do not settle, Magento books either nothing at all, or the plugin counts the refund a second time in its own table.

The thing that is not settled: whether the REFUND webhook for a line of the file carries our reference (`resend-...`) or the order number as `merchantReference`. Adyen's pages can be read both ways (`SOURCES.md`, part 5). The plugin finds the order by that field alone.

The code is the same in 10.11.2 and 11.3.2 unless a second line number is given. Paths are inside the plugin, Magento's own files are named as Magento.

**Case A: the webhook carries `resend-...`.** Magento books nothing.

- `Helper/Webhook.php` line 134 looks for an order with that number, finds none, and lines 135 to 147 mark the message as done with the error "Order w/merchant reference resend-... not found". No handler runs. No credit memo, no totals, no state, no comment on the order.
- Nothing to do. The refused refund keeps showing COMPLETED in Magento, which is now true.

**Case B: the webhook carries the order number.** The order is found and the refund handler runs.

- `Helper/Webhook/RefundWebhookHandler.php` line 54: the failure branch is taken only when the new state is `paid`. A successful REFUND never ends in `paid` (webhook module, `RefundProcessor.php` lines 34 to 38: processing stays, complete becomes refunded, closed stays). So processing, complete and closed all go on.
- Line 56: if "Ignore refund webhook" (`ignore_refund_notification`) is on, lines 57 to 65 write a log line and book nothing; the "Adyen partial REFUND webhook" order comment is still written (`bench/resend_webhook_effect/RESULT.md`, extra runs). Otherwise line 67 calls `refundOrder`.
- `Helper/Order.php` line 559 calls `refundAdyenOrderPayment` (`Helper/AdyenOrderPayment.php` lines 248 to 257 in 10.11.2, lines 256 to 265 in 11.3.2). It adds the amount to `adyen_order_payment.total_refunded`. The refused refund was already added there when the plugin booked it as done, so this payment now counts the same refund twice.
- `Helper/Order.php` line 576 looks for an `adyen_creditmemo` row with the new PSP reference and finds none (`Model/AdyenCreditmemoRepository.php` lines 122 to 125).
- Line 579 asks Magento whether a credit memo is possible.
  - **Closed order**, or nothing left to refund: no (Magento `Sales/Model/Order.php` lines 728 to 731 and 752 to 760). Lines 619 to 629 write a log line. No row of any kind is created, and line 646 is skipped.
  - **Processing or complete order with money left to refund:** lines 585 to 590 create a second `adyen_creditmemo` row for the new reference, without a Magento credit memo behind it, and lines 646 to 651 set it to COMPLETED. Line 599 calls Magento's `registerRefundNotification` (Magento `Sales/Model/Order/Payment.php` lines 778 to 850). Its lines 801 to 820: the first credit memo already lowered what is left, so the amount is not the full total, and Magento only writes the comment "Credit Memo has not been created. Please create offline Credit Memo." and returns. No second Magento credit memo, `sales_order.total_refunded` stays, and because no credit memo came back, lines 601 to 608 do not close the order.
- Lines 653 to 655 add the comment "REFUND Webhook successfully handled".

So in case B, for all three states: no second Magento credit memo, order total and state unchanged, `adyen_order_payment.total_refunded` too high by the resent amount, and for processing and complete orders one extra plugin row. Comments: three new ones on processing and complete orders ("Adyen partial REFUND webhook", the IPN line, "REFUND Webhook successfully handled"), two on closed orders ("Adyen REFUND webhook" and "REFUND Webhook successfully handled"). Tested on plugin 11.5.0 and 10.11.3, `bench/resend_webhook_effect/RESULT.md`.

What to do:

- Look at the order of your one test line after its REFUND webhook arrived. No new comment on the order means case A. The comment "REFUND Webhook successfully handled" means case B.
- In case B, do not create the offline credit memo the comment asks for. Magento already holds the credit memo for this refund, a second one would book it twice.
- In case B, for the rest of the file, switch on the plugin setting "Ignore refund webhook" (in the plugin's testing and performance settings, `etc/adminhtml/system/adyen_testing_performance.xml` line 20, config path `payment/adyen_abstract/ignore_refund_notification`) before the upload, and off again when the answers have arrived. While it is on, the plugin also skips the answers to refunds made from Magento in those hours, so pick a quiet time.
- Run the query again a day later. Refunds that went through are gone from the list. A line that is still there was refused again: look at the reason in the Customer Area.

The repair for issue 3406 (`bench/adyen_3406_fix`, line 54 with `|| !$notification->isSuccessful()`) does not change any of this, because a resent refund comes back successful. Pull request 3460 (REFUND_FAILED, merged 11 December 2026 for 10.11.4) matters only if a resent refund fails later.

## Limits

- The merchant account is typed by you. A shop with more than one merchant account must make one file per account and delete the lines of the others. The query can not tell them apart, and Adyen needs to switch on files that cover several accounts.
- Refunds the plugin already shows as FAILED are not in the file, even when the buyer is still owed. That is the case for a full refund that closed the order before Adyen refused it. `Helper/Order.php` lines 450 to 457 set FAILED there, and the shop got the notice "Refund for order ... has failed".
- A later refund of the same amount on the same payment counts as the resend, also when it was in truth a second return of the same amount. Such a refusal is missing from the file. It still stands in `1_refused_refunds.sql`.
- Money given back outside Adyen is invisible to the query. That is what step 2 is for.
- Orders paid in parts (gift card plus card): when a refused credit memo was made again in Magento, the second split has other amounts per payment. The file leaves the refusals of an order out only when the later successful refunds on that order add up to exactly the refused total. If the redo sent less (plugin before the repair of issue 3427, where a second credit memo sends too little), or one part of the redo was refused again, the file still lists the first refusals in full and the buyer would get too much. The tables can not tell a redo from a second return.
- The file resends what Adyen refused, not what the buyer should have got. Where the plugin sent too little on a second credit memo (issue 3427, repaired in PR 3432, old rows not repaired), the missing part is not in the file. `4_refunds_too_small.sql` lists those orders.
- Gift card lines are in the file like card lines. Adyen's batch page names no payment method and no gift card, and its partial payments page refunds a gift card part through its own PSP reference, but no page says that a batch file takes a gift card refund. Not tested. If the file has a gift card line, send that one first.
- `adyen_creditmemo.creditmemo_id` is not read, so refunds that were never linked to their credit memo (issue 3426) are listed the same as linked ones.
- A row is left out when the amount in the plugin's table and the amount in Adyen's refusal do not agree. This can happen with IQD and with the old currency codes BYR, GHC and MRO.
- A refund that is too old for its payment method is refused by Adyen again. The query does not know the time limits. Use CHANGE 2 if you know yours.
- Gives the same lines on mixed table collations, tested on MariaDB 13.1.2 and MySQL 8.4.13 (`bench/resend_mysql84/RESULT.md`).
- MySQL 5.7 and MariaDB before 10.2 stop with a syntax error and print nothing.
- Not settled from Adyen's pages: that the columns of the file must stand in the order of Adyen's field table (the page gives a table, no example line), and which reference the webhook carries. Step 3 with one line and step 4 show both before real money moves.
- With several invoices on one order, Magento can in one narrow case create a second credit memo in case B: when the invoice it picks has nothing refunded yet and its total equals the resent amount. Not tested.
- This tool was tested on invented rows and rows written by the plugin code, never on a live shop. No file was ever uploaded to Adyen. Tested on MariaDB 13.1.2 and MySQL 8.4.13 (`bench/resend_mysql84/RESULT.md`).

## Tests

    python3 -I -B tools/adyen_resend_file/tests/run_test.py
    python3 -I -B tools/adyen_resend_file/tests/run_test.py big

The first compares the output byte for byte with files written by hand, on rows the plugin code of 10.10.4, 10.11.2, 10.11.3, 11.3.2 and 11.5.0 wrote and on 15 planted cases: 9 of 9 pass. The second measures once on an invented shop with 300,000 orders: 2.46 seconds. Details in `SOURCES.md`, part 7. On real MySQL 8.4.13: 11 of 11 pass, and the 300,000-order shop took 3.31 s (`bench/resend_mysql84/RESULT.md`).
