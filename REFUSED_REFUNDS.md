# Adyen refund refused (Insufficient in-process funds on account), but Magento shows it as refunded

**Who this is for.** Magento 2 shops that use the Adyen plugin (`adyen/module-payment`), versions 10.10.4 to 11.5.0 or 10.11.3, where an order is still processing ([releases](https://github.com/Adyen/adyen-magento2/releases)).

**What happens.** Adyen refuses a refund with `Insufficient in-process funds on account`, while Magento records the credit memo as completed and shows the order as refunded ([issue 3406](https://github.com/Adyen/adyen-magento2/issues/3406), still open). The reason is listed on [Adyen's refund page](https://docs.adyen.com/online-payments/refund).

**Who it costs.** The buyer is not refunded, although the shop shows the refund as done. On cards, the buyer can raise a dispute until about 120 days after the refund confirmation ([card dispute timeline](https://docs.stripe.com/disputes/how-disputes-work), [Visa reason 13.6](https://www.chargeflow.io/chargeback-reason-codes/visa-13-6-credit-not-processed)).

## Step 1: Adyen's own report

In the Adyen Customer Area, get the [Modifications not processed report](https://docs.adyen.com/reporting/modifications-not-processed). Keep the rows marked `RefundNotProcessed`; they carry the shop's order number (`Merchant Reference`), the amount and the reason.

## Step 2: find which orders Magento still shows as refunded

Run the read-only lists in this repository, on a copy or read replica of the database. They contain only `SELECT` statements and were tested on invented rows on MariaDB and MySQL 8.4, never on a live shop. Each row is a candidate: check the payment in Adyen before refunding again.

## Step 3: resubmit what the balance covers

Read the reason first, because only this one is cured by a top-up ([Adyen's refund page](https://docs.adyen.com/online-payments/refund)). Adyen defines it as: "There is not enough balance on your merchant account to process the refund" ([Adyen's refund page](https://docs.adyen.com/online-payments/refund)). "Adyen does not automatically retry refund requests that failed due to insufficient funds" ([Adyen balances](https://docs.adyen.com/account/balances/reserve)). The batch upload checks the balance per line, so split the file into parts whose total the balance covers, oldest first, and hold the Review Batch total against Balances overview before Submit ([Adyen batch processing](https://docs.adyen.com/development-resources/batch-processing/submit-modifications)).

Questions: open an issue in this repository.
