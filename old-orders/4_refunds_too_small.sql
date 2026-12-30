-- Adyen for Magento 2: orders paid with more than one Adyen payment (gift card plus
-- card, for example) where the refunds at Adyen add up to less than the online
-- credit memos of the order. Issue Adyen/adyen-magento2 #3427: with the setting
-- "Refund based on ratio" every credit memo after the first one asked Adyen for too
-- little, while Magento booked the full amount as refunded. Repaired in pull request
-- 3432, merged 28 Dec 2026, in no release up to v11.5.0 and v10.11.3.
-- No refund fails at Adyen in this fault, so the Adyen report of modifications that
-- were not processed does not show it.
--
-- Read-only. SELECT only. Run it on a copy of the database or a read replica.
-- Magento table prefix: if the shop uses one, put it in front of every table name
-- (sales_order, sales_order_payment, sales_creditmemo, adyen_order_payment,
-- adyen_creditmemo, adyen_notification). Example: prefix m2_ means m2_sales_order.
-- No names, no email addresses, no addresses are read.
--
-- How it counts, per order and not per credit memo, because issue #3426 leaves
-- adyen_creditmemo.creditmemo_id empty for exactly these orders:
--   credit_memos_total    the online credit memos of the order (transaction_id filled).
--                         Offline credit memos are not counted.
--   adyen_refunds_total   every refund the shop asked Adyen for (adyen_creditmemo,
--                         whatever its status), plus refunds made by hand in the Adyen
--                         Customer Area that only the stored webhooks show.
--   difference            the first minus the second. Listed when it is more than one
--                         cent (one unit in currencies without cents) per credit memo,
--                         so that rounding of the split is not listed. With five or more
--                         Adyen payments on one order the split can lose more, so one
--                         cent is allowed for every two payments after the first.
--   last_credit_memo      date of the newest online credit memo of the order.
-- Amounts are in the currency Adyen charged: the base currency when the shop charges
-- in base currency (sales_order.adyen_charged_currency = 'base'), else the order's.
-- A refund that Adyen refused or that failed later still counts as asked here. Those
-- are listed by 1_refused_refunds.sql and 5_refund_failed_later.sql, and why_listed
-- says when such a refund is among them.
-- A listed row is a candidate. This file does not say that anybody is still to be
-- paid: look up the payments of the order at Adyen before you refund anything.
-- A refund by hand that the shop's clean-up job has deleted from adyen_notification
-- is not seen, and then the difference shown is too large.
-- Not seen: a short refund is hidden when the same order also got a refund by hand at
-- Adyen that the shop booked with an offline credit memo. The refund by hand counts,
-- the offline credit memo does not, so the order looks even.
-- A refund that stands twice in adyen_creditmemo with the same reference (the webhook
-- was handled before the answer was saved) is counted once.
-- Status is compared without regard to capitals (the plugin writes FAILED and
-- WAITING_FOR_WEBHOOK in capitals).

SELECT
    o.increment_id AS order_number,
    CASE WHEN o.adyen_charged_currency = 'base' THEN o.base_currency_code ELSE o.order_currency_code END AS currency,
    pay.payments AS adyen_payments,
    m.memos AS online_credit_memos,
    m.memo_total AS credit_memos_total,
    COALESCE(a.asked_total, 0) + COALESCE(h.by_hand_total, 0) AS adyen_refunds_total,
    m.memo_total - COALESCE(a.asked_total, 0) - COALESCE(h.by_hand_total, 0) AS difference,
    m.last_memo AS last_credit_memo,
    COALESCE(h.by_hand_total, 0) AS of_which_refunded_by_hand_at_adyen,
    COALESCE(a.not_linked, 0) AS adyen_refunds_without_credit_memo_id,
    CONCAT(
        'the online credit memos add up to more than the refunds at Adyen that the shop knows of, look up at Adyen',
        CASE WHEN COALESCE(h.by_hand_total, 0) > 0
            THEN ', refunds made by hand at Adyen are already counted' ELSE '' END,
        CASE WHEN COALESCE(a.failed, 0) > 0
            THEN ', and at least one of the refunds counted here is marked FAILED in the shop' ELSE '' END,
        CASE WHEN COALESCE(a.waiting, 0) > 0
            THEN ', and at least one of the refunds counted here still waits for the answer of Adyen' ELSE '' END
    ) AS why_listed
FROM sales_order AS o
INNER JOIN sales_order_payment AS sp
    ON sp.parent_id = o.entity_id
INNER JOIN (
        SELECT p.payment_id, COUNT(*) AS payments
        FROM adyen_order_payment AS p
        GROUP BY p.payment_id
        HAVING COUNT(*) > 1
    ) AS pay
    ON pay.payment_id = sp.entity_id
INNER JOIN (
        SELECT
            cm.order_id,
            COUNT(*) AS memos,
            SUM(CASE WHEN so.adyen_charged_currency = 'base' THEN cm.base_grand_total ELSE cm.grand_total END) AS memo_total,
            MAX(cm.created_at) AS last_memo
        FROM sales_creditmemo AS cm
        INNER JOIN sales_order AS so
            ON so.entity_id = cm.order_id
        WHERE cm.transaction_id IS NOT NULL
          AND cm.transaction_id <> ''
        GROUP BY cm.order_id
    ) AS m
    ON m.order_id = o.entity_id
LEFT JOIN (
        SELECT
            p.payment_id,
            SUM(c.amount) AS asked_total,
            SUM(CASE WHEN c.creditmemo_id IS NULL THEN 1 ELSE 0 END) AS not_linked,
            SUM(c.failed) AS failed,
            SUM(c.waiting) AS waiting
        FROM (
                SELECT
                    d.adyen_order_payment_id,
                    d.pspreference,
                    MAX(d.amount) AS amount,
                    MAX(d.creditmemo_id) AS creditmemo_id,
                    MAX(CASE WHEN UPPER(d.status) = 'FAILED' THEN 1 ELSE 0 END) AS failed,
                    MIN(CASE WHEN UPPER(d.status) = 'WAITING_FOR_WEBHOOK' THEN 1 ELSE 0 END) AS waiting
                FROM adyen_creditmemo AS d
                GROUP BY d.adyen_order_payment_id, d.pspreference
            ) AS c
        INNER JOIN adyen_order_payment AS p
            ON p.entity_id = c.adyen_order_payment_id
        GROUP BY p.payment_id
    ) AS a
    ON a.payment_id = sp.entity_id
LEFT JOIN (
        SELECT x.payment_id, SUM(x.amount) AS by_hand_total
        FROM (
                SELECT
                    p.payment_id,
                    p.entity_id,
                    n.pspreference,
                    MAX(
                        CAST(n.amount_value AS DECIMAL(20,0)) /
                        CASE
                            WHEN n.amount_currency IN ('JPY', 'IDR', 'KRW', 'BYR', 'VND', 'CVE', 'DJF', 'GNF', 'PYG',
                                                       'RWF', 'UGX', 'VUV', 'XAF', 'XOF', 'XPF', 'GHC', 'KMF') THEN 1
                            WHEN n.amount_currency = 'MRO' THEN 10
                            WHEN n.amount_currency IN ('BHD', 'JOD', 'KWD', 'OMR', 'LYD', 'TND') THEN 1000
                            ELSE 100
                        END
                    ) AS amount
                FROM adyen_notification AS n
                INNER JOIN adyen_order_payment AS p
                    ON p.pspreference = /*! UNHEX(HEX( */ n.original_reference /*! )) */
                WHERE n.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
                  AND (n.success = 'true' OR n.success = '1')
                  AND NOT EXISTS (
                        SELECT 1
                        FROM adyen_order_payment AS kp
                        INNER JOIN adyen_creditmemo AS known
                            ON known.adyen_order_payment_id = kp.entity_id
                        WHERE kp.payment_id = p.payment_id
                          AND /*! UNHEX(HEX( */ known.pspreference /*! )) */ = n.pspreference
                      )
                  AND NOT EXISTS (
                        SELECT 1 FROM adyen_notification AS f
                        WHERE f.event_code = 'REFUND_FAILED' AND f.pspreference = n.pspreference
                      )
                GROUP BY p.payment_id, p.entity_id, n.pspreference
            ) AS x
        GROUP BY x.payment_id
    ) AS h
    ON h.payment_id = sp.entity_id
WHERE m.memo_total - COALESCE(a.asked_total, 0) - COALESCE(h.by_hand_total, 0) >
      m.memos * GREATEST(1, FLOOR((pay.payments - 1) / 2)) *
      CASE
          WHEN (CASE WHEN o.adyen_charged_currency = 'base' THEN o.base_currency_code ELSE o.order_currency_code END)
               IN ('JPY', 'IDR', 'KRW', 'BYR', 'VND', 'CVE', 'DJF', 'GNF', 'PYG',
                   'RWF', 'UGX', 'VUV', 'XAF', 'XOF', 'XPF', 'GHC', 'KMF') THEN 1
          WHEN (CASE WHEN o.adyen_charged_currency = 'base' THEN o.base_currency_code ELSE o.order_currency_code END)
               = 'MRO' THEN 0.1
          WHEN (CASE WHEN o.adyen_charged_currency = 'base' THEN o.base_currency_code ELSE o.order_currency_code END)
               IN ('BHD', 'JOD', 'KWD', 'OMR', 'LYD', 'TND') THEN 0.001
          ELSE 0.01
      END
ORDER BY m.last_memo, o.increment_id;
