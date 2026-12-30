-- Adyen for Magento 2: refunds that Adyen refused, which the shop still shows as
-- completed. Issue Adyen/adyen-magento2 #3406.
-- This is find_refused_refunds.sql from adyen-magento-refunds with one change: the
-- status is compared as COMPLETED and completed. The plugin writes it in capitals
-- (Api/Data/CreditmemoInterface.php), and a database that tells capitals apart
-- would otherwise list nothing.
-- No names, no email addresses, no addresses are read.
-- Magento table prefix: if the shop uses a prefix, put it in front of every
-- table name below (adyen_creditmemo, adyen_notification, adyen_order_payment).
-- Example: prefix sales_ means sales_adyen_creditmemo.
-- Read-only. SELECT only. Run on a copy of the database or a read replica.
-- Schema and plugin code: Adyen/adyen-magento2 at
-- 501af516fff18c697f8aa1ed67a7a438803946a2
-- A listed refund is a candidate: a later second refund or a bank transfer
-- may have paid the customer.
-- A NULL success is printed as the word NULL and is not treated as failed.
-- success counts as paid only when it is 'true' or '1'
-- (Model/Notification.php isSuccessful).

SELECT
    COALESCE(/*! CONVERT( */ n.merchant_reference /*! USING utf8mb4) COLLATE utf8mb4_bin */, /*! CONVERT( */ p.merchant_reference /*! USING utf8mb4) COLLATE utf8mb4_bin */) AS order_number,
    c.pspreference AS refund_pspreference,
    c.creditmemo_id,
    c.amount,
    n.amount_currency AS currency,
    n.reason,
    n.created_at AS date,
    CASE WHEN n.success IS NULL THEN 'NULL' ELSE n.success END AS success
FROM adyen_creditmemo AS c
INNER JOIN adyen_order_payment AS p
    ON p.entity_id = c.adyen_order_payment_id
INNER JOIN adyen_notification AS n
    ON n.pspreference = /*! UNHEX(HEX( */ c.pspreference /*! )) */
WHERE c.status IN ('COMPLETED', 'completed')
  AND (
        (
            n.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
            AND n.success IS NOT NULL
            AND n.success <> 'true'
            AND n.success <> '1'
        )
        OR n.event_code = 'REFUND_FAILED'
      )
  AND n.entity_id = (
        SELECT n2.entity_id
        FROM adyen_notification AS n2
        WHERE n2.pspreference = /*! UNHEX(HEX( */ c.pspreference /*! )) */
          AND (
                (
                    n2.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
                    AND n2.success IS NOT NULL
                    AND n2.success <> 'true'
                    AND n2.success <> '1'
                )
                OR n2.event_code = 'REFUND_FAILED'
              )
        ORDER BY n2.created_at DESC, n2.entity_id DESC
        LIMIT 1
      )
ORDER BY n.created_at, c.pspreference;

-- Adds up the listed amounts per currency. Each refund is counted once even
-- if several notifications match. A listed refund is a candidate: a later
-- second refund or a bank transfer may have paid the customer.

SELECT
    listed.currency,
    COUNT(*) AS refund_count,
    SUM(listed.amount) AS total_amount
FROM (
    SELECT
        c.pspreference,
        c.amount,
        MAX(n.amount_currency) AS currency
    FROM adyen_creditmemo AS c
    INNER JOIN adyen_notification AS n
        ON n.pspreference = /*! UNHEX(HEX( */ c.pspreference /*! )) */
    WHERE c.status IN ('COMPLETED', 'completed')
      AND (
            (
                n.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
                AND n.success IS NOT NULL
                AND n.success <> 'true'
                AND n.success <> '1'
            )
            OR n.event_code = 'REFUND_FAILED'
          )
    GROUP BY c.pspreference, c.amount
) AS listed
GROUP BY listed.currency
ORDER BY listed.currency;
