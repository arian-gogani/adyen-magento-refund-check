# Sources for the Adyen resend file

Read on 30 December 2026 (task t456). Adyen pages were read through a page reader, so quotes are short pieces of the page text. Nothing was sent, posted or committed.

## 1. The file Adyen takes

Page: https://docs.adyen.com/development-resources/batch-processing/submit-modifications

| Fact from the task | Result | What the page says |
| --- | --- | --- |
| Six fields: Merchant account, PSP reference, Modification, Amount, Currency, Reference | Confirmed as the six rows of the field table, in this order | The page gives the fields as a table. It does not say in words that the order of the columns in the file must follow the table. Review Batch in step 4 of the README is where a wrong order would show. |
| PSP reference is the only required field | Confirmed | Only PSP reference carries the required mark. "The PSP reference of the payment you want to modify." |
| Modification is `refund` | Confirmed | Allowed values: authoriseReferral, capture, cancel, refund, cancelOrRefund. |
| Amount in minor units | Confirmed | "Transaction amount of the modification, in minor units." Example on the page: to refund GBP 10, give 1000. |
| Currency | Confirmed | "Three-letter currency code." |
| Reference | Confirmed | "Your unique reference for the modification." |
| No header row | Confirmed | "The file does not contain a header row." |
| Comma | Confirmed by the format name only | "CSV (Comma Separated Values) file as per RFC 4180 (with some exceptions), saved in UTF-8 format." No other sentence about the separator. |
| UTF-8 | Confirmed | Same sentence. |
| Up to 6,000 records | Confirmed | "The file does not contain more than 6000 records." |
| Roles | Confirmed | "Merchant submit batch modifications" and "Merchant manage payments role". |
| Path | Confirmed | Payments > Batch modifications, then Upload File, choose the file, Submit. |
| Review Batch shows count and total value | Confirmed | With no errors there is "an overview of the batch, with the number of modifications and their total value." |

More from the same page that the tool depends on:

- "Each modification is a separate record, on a separate line." "All records contain the same fields." "The records do not contain empty fields (null values)." So the file always carries all six fields.
- Merchant account: "If you do not provide a Merchant account, we use the name of the account you are uploading the input file from." And: "If you need to process modifications for multiple merchant accounts, contact our Support Team to enable this for you."
- After Submit: "The batch file is QUEUED, and then PROCESSED." Then COMPLETED. "If a modification passes the validation, we mark the modification as successful and try to process it." "If the modification then fails, we inform you asynchronously through a webhook."
- The page shows no example line of a file.

Page: https://docs.adyen.com/online-payments/refund

- "If you make multiple partial refunds, the sum of the refund amounts cannot be more than the captured amount." This is the ceiling for a refund sent twice by mistake.
- Refusal reasons listed there include "Insufficient in-process funds on account" and "The refund was requested past the expiration date permitted by the payment method to process the request." So a refund that is too old is refused by Adyen again. The page gives no general number of days.
- "It can take up to 40 business days before the funds are returned to the shopper's account".
- REFUND webhook: `success` false means "the refund validations failed", with a `reason`. REFUND_FAILED: "Although rare, a refund can fail after you received a" successful REFUND, because "the card scheme can still reject the refund."
- `reference` of a refund request: "Your reference for the refund, for example to tag a partial refund for future reconciliation."
- "You can also refund payments in your Customer Area." The page does not mention the batch file.

## 2. Minor units per currency

Page: https://docs.adyen.com/development-resources/currency-codes (138 currency codes)

- No decimals: CVE, DJF, GNF, IDR, JPY, KMF, KRW, PYG, RWF, UGX, VND, VUV, XAF, XOF, XPF.
- Three decimals: BHD, IQD, JOD, KWD, LYD, OMR, TND.
- Everything else on the page: two decimals. That includes CLP and ISK.
- "For CLP, CVE, IDR, and ISK the ISO 4217 standard has a different number of decimals than shown in our currency codes table." "the decimals in the table on this page are leading."

The plugin uses the same list when it sends an amount: `Helper/Data.php` `decimalNumbers()`, lines 146 to 179 in v10.11.2. When it reads an amount from a webhook, `originalAmount()` (lines 202 to 242) divides IQD by 100, not 1000, and knows the old codes BYR, GHC and MRO. For those four currencies the amount in `adyen_creditmemo` and the amount Adyen named can differ, and the query then leaves the row out.

## 3. The simplest free way: Adyen's own report

Page: https://docs.adyen.com/reporting/modifications-not-processed

"Modifications not processed" lists every capture, cancel and refund that could not be processed. Columns in order:

1. Company Account
2. Merchant Account
3. Psp Reference (of the original payment)
4. Merchant Reference
5. Currency
6. Amount (of the original payment)
7. Creation Date
8. Modification Reference (PSP reference of the refused modification)
9. Modification Merchant Reference
10. Modification Currency
11. Modification Amount
12. Modification Date
13. Modificationevent: RefundNotProcessed, CaptureNotProcessed or CancelNotProcessed
14. Eventdescription: why it was not processed

Held against the stop rule of the task:

- For every refused refund, the original payment PSP reference, the amount and the currency: yes, columns 3, 10 and 11.
- Which ones were sent again later: no. No column says so, and the page does not mention it.

So the report alone is not enough, and no FINDING.md was written. What the query adds to it:

- Only refunds that Magento shows as done. The report holds every refused refund of the account, also those the plugin already marked FAILED and those never made in this shop.
- Minus those already sent again: a later successful refund of the same amount on the same payment.
- Oldest first, already in the six fields of the batch file, with a reference that names the order and the refused refund.

Not settled from the page: how the report is switched on, how often it is made, and whether it costs anything. The page says none of it. Other Adyen pages use the newer names RefundNotCleared and RefundFailed for records in the Settlement details report and the Payment accounting report (search result, pages not opened in this task).

## 4. Where the merchant account comes from

The task named `adyen_notification.merchant_account_code`. That column does not exist. `adyen_notification` has no merchant account column in `etc/db_schema.xml` of v10.11.2, v11.3.2 or v11.5.0 (searched for `merchant_account` in all three files: 0 hits). The plugin keeps the account in the configuration, path `payment/adyen_abstract/merchant_account` (`etc/adminhtml/system/adyen_initial_setup.xml` lines 85 to 104 in v11.3.2), which can differ per store view and can sit in a file instead of the database.

Decided: the shop types its merchant account once into the query (CHANGE 1). An unchanged file says YOUR_MERCHANT_ACCOUNT on every line.

## 5. What the webhook of a resent refund carries

This decides what Magento books (README, step 5). The docs do not settle it:

- https://docs.adyen.com/api-explorer/Webhooks/1/post/REFUND says of `merchantReference`: "Your reference to uniquely identify the payment." And of `originalReference`: "For modifications, this field corresponds to the payment request assigned to the original payment."
- https://docs.adyen.com/online-payments/refund shows, in its only example (REFUND_WITH_DATA), `"merchantReference": "YOUR_MODIFICATION_REFERENCE"`.
- https://docs.adyen.com/development-resources/webhooks/webhook-types: "`originalReference`: The `pspReference` of the original payment."
- The plugin itself sends the order number as `reference` with every refund (`Gateway/Request/RefundDataBuilder.php` lines 155 and 169 in v10.11.2) and finds the order by `merchantReference` (`Helper/Webhook.php` line 134). That fits the second reading.

Not tested against Adyen. The README tells the shop how to see it with one line.

## 6. Plugin and Magento code read

- Adyen plugin v10.11.2 (commit c83222803c) and v11.3.2 (commit 8c8d5acec6), trees in `bench/adyen_dnd_nap_versions/source`. Identical in both versions: `Helper/Webhook/RefundWebhookHandler.php`, `Helper/Order.php`, `Helper/Webhook.php`, `Helper/Creditmemo.php`, `Model/AdyenCreditmemoRepository.php`. `Helper/AdyenOrderPayment.php` differs, `refundAdyenOrderPayment()` has the same body at lines 248 to 257 (v10.11.2) and 256 to 265 (v11.3.2).
- `bench/adyen_3406_fix/original` and `fixed`: the repair changes line 54 of `RefundWebhookHandler.php` to `if ($transitionState === PaymentStates::STATE_PAID || !$notification->isSuccessful())`. A resent refund comes back successful, so it takes the same path before and after that repair.
- Pull request 3460, "Fix REFUND_FAILED webhook processing", https://github.com/Adyen/adyen-magento2/pull/3460: by shubhamk67, merged 11 December 2026 into `main-10` (commit bbe3180), named in release pull request 3466 (v10.11.4). Description, whole: "This PR fixes REFUND_FAILED webhook processing." Comments: a review by gemini-code-assist[bot] on 9 December that describes the change (the linked credit memo is looked up at the start of `addRefundFailedNotice`, REFUND_FAILED is added to the allowed events in `AdyenCreditmemoRepository`, unit tests) and asks for the `EventCodes` constant; one resolved review thread on `Model/AdyenCreditmemoRepository.php` whose text the page did not show; approvals by candemiralp and amihajlovski on 11 December without text; a SonarQube pass. The list of changed files did not load. It touches REFUND_FAILED only. It matters here in one case: if a resent refund fails later, 10.11.4 can handle that REFUND_FAILED, and for a refund made outside Magento it finds no `adyen_creditmemo` row to mark.
- `adyen/php-webhook-module` 1.1.0, `src/Processor/RefundProcessor.php` lines 34 to 38: a successful REFUND turns `paid` into `refunded` and leaves every other state alone. It never ends in `paid`.
- Magento Open Source 2.4.9: `app/code/Magento/Sales/Model/Order.php` `canCreditmemo()` lines 722 to 744 and 752 to 763, `app/code/Magento/Sales/Model/Order/Payment.php` `registerRefundNotification()` lines 778 to 850. Read in the checkout at `~/tmp/t-adyen-pr/.devenv/magento`.

## 7. Tests

`python3 -I -B tools/adyen_resend_file/tests/run_test.py`, MariaDB 13.1.2 in bootstrap mode, `SET time_zone = '+00:00'` before any row. The expected files were written by hand before the first run. First run, 30 December 2026: 9 of 9 comparisons byte for byte.

| Rows | Database | Expected file | Lines |
| --- | --- | --- | --- |
| Eight cases written by the plugin code, each of 10.10.4, 10.11.2, 10.11.3, 11.3.2, 11.5.0 | ignores capitals | `expected_real_rows.csv` | 6 |
| 11.5.0 rows plus 15 planted cases | ignores capitals | `expected.csv` | 15 |
| the same | tells capitals apart (`utf8mb4_bin`) | `expected.csv` | 15 |
| the same, strict SQL mode | ignores capitals | `expected.csv` | 15 |
| the same, file not changed at all | ignores capitals | `expected_unchanged_file.csv` | 16 |

Planted: JPY (5000), KWD (12.500 becomes 12500), sent again with the same amount (left out), later refund of another amount (kept), gift card plus card (only the card line), NULL success (not listed), refused in March 2024 (left out when the oldest date is set to 2026, listed first by the unchanged file), the same amount refused twice and sent again once (one line stays), sent again and failed afterwards (kept), status in small letters (kept), plugin already shows FAILED (not listed), amounts that do not agree (left out), an earlier successful refund of the same amount (does not count as a resend), an order number with a comma (reference in quotes), a refund still waiting (not listed).

Speed, `python3 -I -B tools/adyen_resend_file/tests/run_test.py big`: the invented shop of `bench/kit_speed` (300,000 orders, 1,200,000 notifications, 30,000 credit memo rows, every index of the schema files), all tables in one collation.

- Unchanged file, whole history: 2.46 seconds, 106 lines. `1_refused_refunds.sql` lists 166 rows on the same shop. The 60 missing are the 20 with a later successful refund of the same amount and the 40 whose amounts do not agree, both planted that way in that shop.
- With the oldest date set to 1 January 2026: 2.62 seconds, 50 lines. This run came first, because the test script still carried the date of the small tests. Both numbers are given so that nothing is picked.
- Before those, the script stopped twice on its own mistakes (a file path, a semicolon) after the shop was built and before any time was read.
- Same shop with tables in mixed collations: gives the same lines, tested on MariaDB 13.1.2 at 2.65 s and on MySQL 8.4.13 at 3.40 s (`bench/resend_mysql84/RESULT.md`). `1_refused_refunds.sql` is unchanged and has the same limit as before.

Not done: a live shop, a real upload to Adyen. Real MySQL 8.4.13 passed 11 of 11 cases byte for byte and took 3.31 s on the same big shop (`bench/resend_mysql84/RESULT.md`).

Task t481, 30 December 2026: the repaired file (split payments, gift card plus card), SHA-256 `7185e7074044cd3ee0998b9473e1cbe5232c5104e3c0fba530f5bbebfa469a34`, ran on real MySQL 8.4.13 as the SELECT-only user `reader`, `SET time_zone = '+00:00'` before any row. Old 9 cases 9 of 9 pass byte for byte; the 3 mixed collations pass with no error; the 18 split-payment comparisons pass 14 of 18, with exactly (e1) and (e2) failing on `utf8mb4_general_ci` and `utf8mb4_bin`, as on MariaDB. The 300,000-order shop took 3.38 s on the big shop (106 lines) and 3.46 s on the mixed collation shop, both the same bytes as t468. Details in `bench/resend_partial/MYSQL84.md`.
