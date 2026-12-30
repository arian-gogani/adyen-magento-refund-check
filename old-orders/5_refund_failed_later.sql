-- Adyen for Magento 2: refunds that Adyen reported as failed (REFUND_FAILED), often
-- days after it had reported them as done, which the shop does not show as failed.
-- Issue Adyen/adyen-magento2 #3407: the plugin could not process REFUND_FAILED at all,
-- so the refund kept the status it had (COMPLETED or WAITING_FOR_WEBHOOK). Repaired in
-- pull request 3459, merged 11 Dec 2026, in no release up to v11.5.0 and v10.11.3.
--
-- Read-only. SELECT only. Run it on a copy of the database or a read replica.
-- Magento table prefix: if the shop uses one, put it in front of every table name
-- (adyen_creditmemo, adyen_order_payment, adyen_notification).
-- Example: prefix m2_ means m2_adyen_creditmemo.
-- No names, no email addresses, no addresses are read.
--
-- A row is listed when a REFUND_FAILED webhook is stored for the same reference as an
-- adyen_creditmemo row whose status is not FAILED. One row per refund, also when the
-- failure was stored twice or the refund stands twice in adyen_creditmemo (the webhook
-- was handled before the answer was saved). If one of two such rows is FAILED, the shop
-- shows the failure and nothing is listed. Status is compared without regard to capitals: the plugin
-- writes COMPLETED and FAILED in capitals, older rows or repairs may hold completed
-- and failed.
--   adyen_said_done      first stored success (REFUND or CANCEL_OR_REFUND) for this
--                        refund before the failure, empty if none is stored
--   adyen_said_failed    first stored REFUND_FAILED for this refund
--   days_between         days from the one to the other
--   later_refund_on_same_payment
--                        yes when, after the failure, another refund on the same Adyen
--                        payment succeeded and did not fail later itself. It may be the
--                        retry, or it may belong to another credit memo.
--   later_refund_amount  what those later refunds add up to, in normal units
-- 1_refused_refunds.sql lists some of these refunds too (those the shop shows as
-- completed). This file adds the ones still waiting, both dates and the later refund.
-- A listed row is a candidate. This file does not say that anybody is still to be
-- paid: look up the payment at Adyen before you refund anything.
-- Not seen: failures whose webhook the shop's clean-up job has deleted, and failed
-- refunds made by hand at Adyen for which the shop holds no adyen_creditmemo row.
-- The Adyen report of modifications that were not processed shows those.

SELECT
    t.order_number,
    t.refund_reference,
    t.payment_reference,
    t.amount,
    t.currency,
    t.status_in_shop,
    t.adyen_said_done,
    t.adyen_said_failed,
    DATEDIFF(t.adyen_said_failed, t.adyen_said_done) AS days_between,
    t.reason,
    CASE WHEN COUNT(lr.first_id) > 0 THEN 'yes' ELSE 'no' END AS later_refund_on_same_payment,
    SUM(lr.amount) AS later_refund_amount,
    CONCAT(
        CASE
            WHEN t.done_again > 0
                THEN 'Adyen reported this refund as failed and afterwards as done again, the shop does not show the failure, look up at Adyen'
            WHEN t.adyen_said_done IS NULL
                THEN 'Adyen reported this refund as failed and no success before it is stored, the shop does not show it as failed, look up at Adyen'
            ELSE 'Adyen reported this refund as done and later as failed, the shop does not show it as failed, look up at Adyen'
        END,
        CASE WHEN COUNT(lr.first_id) > 0
            THEN ', a later refund on the same payment succeeded: it may be the retry or belong to another credit memo'
            ELSE '' END
    ) AS why_listed
FROM (
    SELECT
        c.entity_id AS row_id,
        f.entity_id AS failed_id,
        COALESCE(/*! CONVERT( */ f.merchant_reference /*! USING utf8mb4) COLLATE utf8mb4_bin */, /*! CONVERT( */ p.merchant_reference /*! USING utf8mb4) COLLATE utf8mb4_bin */) AS order_number,
        c.pspreference AS refund_reference,
        p.pspreference AS payment_reference,
        c.amount AS amount,
        f.amount_currency AS currency,
        c.status AS status_in_shop,
        (
            SELECT MIN(s.created_at)
            FROM adyen_notification AS s
            WHERE s.pspreference = /*! UNHEX(HEX( */ c.pspreference /*! )) */
              AND s.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
              AND (s.success = 'true' OR s.success = '1')
              AND s.entity_id < f.entity_id
        ) AS adyen_said_done,
        f.created_at AS adyen_said_failed,
        f.reason AS reason,
        (
            SELECT COUNT(*)
            FROM adyen_notification AS s
            WHERE s.pspreference = /*! UNHEX(HEX( */ c.pspreference /*! )) */
              AND s.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
              AND (s.success = 'true' OR s.success = '1')
              AND s.entity_id > f.entity_id
        ) AS done_again
    FROM adyen_creditmemo AS c
    INNER JOIN adyen_order_payment AS p
        ON p.entity_id = c.adyen_order_payment_id
    INNER JOIN adyen_notification AS f
        ON f.pspreference = /*! UNHEX(HEX( */ c.pspreference /*! )) */
    WHERE f.event_code = 'REFUND_FAILED'
      AND f.entity_id = (
            SELECT MIN(f2.entity_id)
            FROM adyen_notification AS f2
            WHERE f2.pspreference = /*! UNHEX(HEX( */ c.pspreference /*! )) */
              AND f2.event_code = 'REFUND_FAILED'
          )
      AND c.entity_id = (
            SELECT MIN(c2.entity_id)
            FROM adyen_creditmemo AS c2
            WHERE c2.adyen_order_payment_id = c.adyen_order_payment_id
              AND c2.pspreference = c.pspreference
          )
      AND NOT EXISTS (
            SELECT 1
            FROM adyen_creditmemo AS c3
            WHERE c3.adyen_order_payment_id = c.adyen_order_payment_id
              AND c3.pspreference = c.pspreference
              AND UPPER(c3.status) = 'FAILED'
          )
) AS t
LEFT JOIN (
        SELECT
            l.pspreference,
            MAX(l.original_reference) AS original_reference,
            MIN(l.entity_id) AS first_id,
            MAX(
                CAST(l.amount_value AS DECIMAL(20,0)) /
                CASE
                    WHEN l.amount_currency IN ('JPY', 'IDR', 'KRW', 'BYR', 'VND', 'CVE', 'DJF', 'GNF', 'PYG',
                                               'RWF', 'UGX', 'VUV', 'XAF', 'XOF', 'XPF', 'GHC', 'KMF') THEN 1
                    WHEN l.amount_currency = 'MRO' THEN 10
                    WHEN l.amount_currency IN ('BHD', 'JOD', 'KWD', 'OMR', 'LYD', 'TND') THEN 1000
                    ELSE 100
                END
            ) AS amount
        FROM adyen_notification AS l
        WHERE l.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
          AND (l.success = 'true' OR l.success = '1')
          AND NOT EXISTS (
                SELECT 1 FROM adyen_notification AS lf
                WHERE lf.event_code = 'REFUND_FAILED' AND lf.pspreference = l.pspreference
              )
        GROUP BY l.pspreference
    ) AS lr
    ON lr.original_reference = /*! UNHEX(HEX( */ t.payment_reference /*! )) */
   AND lr.pspreference <> /*! UNHEX(HEX( */ t.refund_reference /*! )) */
   AND lr.first_id > t.failed_id
GROUP BY
    t.row_id, t.failed_id, t.order_number, t.refund_reference, t.payment_reference, t.amount, t.currency,
    t.status_in_shop, t.adyen_said_done, t.adyen_said_failed, t.reason, t.done_again
ORDER BY t.adyen_said_failed, t.refund_reference;
