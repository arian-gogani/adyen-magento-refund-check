-- Adyen for Magento 2: collections (captures) that Adyen refused, which the shop
-- still shows as collected. Issue Adyen/adyen-magento2 #3408.
--
-- Read-only. SELECT only. Run it on a copy of the database or a read replica.
-- Magento table prefix: if the shop uses one, put it in front of every table name
-- (adyen_invoice, adyen_order_payment, adyen_notification, sales_invoice).
-- No names, no email addresses, no addresses are read.
--
-- A row is listed when all of this holds:
--   1. the plugin's own row for the collection says Successful (adyen_invoice.status),
--   2. the last stored word of Adyen about that collection is a refusal
--      (CAPTURE with success false) or a later failure (CAPTURE_FAILED),
--   3. no later, separate collection of at least the same amount on the same
--      payment is stored (a second try by hand in the Adyen Customer Area).
-- A listed row is a candidate. Look at the payment in Adyen before you act.
-- success counts as yes only when it is 'true' or '1' (Model/Notification.php isSuccessful).
-- Amounts: "amount" is in normal units (37.2000). "collected_later_minor_units" is in
-- minor units as Adyen sends them (3720 is 37.20 EUR, but 3720 JPY).

SELECT
    p.merchant_reference AS order_number,
    i.amount AS amount,
    n.amount_currency AS currency,
    n.created_at AS date,
    i.pspreference AS collection_reference,
    p.pspreference AS payment_reference,
    CASE
        WHEN n.event_code = 'CAPTURE_FAILED'
            THEN 'Adyen confirmed the collection first and reported it failed later, the shop still shows it as collected'
        ELSE 'Adyen refused the collection, the shop still shows it as collected'
    END AS why_listed,
    n.reason AS adyen_reason,
    CASE
        WHEN si.state = 2 THEN 'Paid'
        WHEN si.state = 1 THEN 'Open'
        WHEN si.state = 3 THEN 'Canceled'
        ELSE 'not found'
    END AS magento_invoice,
    (
        SELECT COALESCE(SUM(CAST(n4.amount_value AS DECIMAL(20,0))), 0)
        FROM adyen_notification AS n4
        WHERE n4.event_code = 'CAPTURE'
          AND (n4.success = 'true' OR n4.success = '1')
          AND /*! UNHEX(HEX( */ n4.original_reference /*! )) */ = p.pspreference
          AND n4.entity_id > n.entity_id
          AND NOT EXISTS (SELECT 1 FROM adyen_invoice AS i4 WHERE /*! UNHEX(HEX( */ i4.pspreference /*! )) */ = n4.pspreference)
    ) AS collected_later_minor_units
FROM adyen_invoice AS i
INNER JOIN adyen_order_payment AS p
    ON p.entity_id = i.adyen_order_payment_id
INNER JOIN adyen_notification AS n
    ON n.pspreference = /*! UNHEX(HEX( */ i.pspreference /*! )) */
LEFT JOIN sales_invoice AS si
    ON si.entity_id = i.invoice_id
WHERE i.status = 'Successful'
  AND n.event_code IN ('CAPTURE', 'CAPTURE_FAILED')
  AND n.entity_id = (
        SELECT MAX(n2.entity_id)
        FROM adyen_notification AS n2
        WHERE n2.pspreference = /*! UNHEX(HEX( */ i.pspreference /*! )) */
          AND n2.event_code IN ('CAPTURE', 'CAPTURE_FAILED')
      )
  AND (
        n.event_code = 'CAPTURE_FAILED'
        OR (n.success IS NOT NULL AND n.success <> 'true' AND n.success <> '1')
      )
  AND NOT EXISTS (
        SELECT 1
        FROM adyen_notification AS n3
        WHERE n3.event_code = 'CAPTURE'
          AND (n3.success = 'true' OR n3.success = '1')
          AND /*! UNHEX(HEX( */ n3.original_reference /*! )) */ = p.pspreference
          AND n3.entity_id > n.entity_id
          AND CAST(n3.amount_value AS DECIMAL(20,0)) >= CAST(n.amount_value AS DECIMAL(20,0))
          AND NOT EXISTS (SELECT 1 FROM adyen_invoice AS i3 WHERE /*! UNHEX(HEX( */ i3.pspreference /*! )) */ = n3.pspreference)
          AND NOT EXISTS (
                SELECT 1 FROM adyen_notification AS n5
                WHERE n5.pspreference = n3.pspreference AND n5.event_code = 'CAPTURE_FAILED'
              )
      )
ORDER BY n.created_at, i.pspreference;

-- The count and the sum per currency. This is all you need to share.

SELECT
    listed.currency,
    COUNT(*) AS collection_count,
    SUM(listed.amount) AS total_amount
FROM (
    SELECT
        i.pspreference,
        i.amount AS amount,
        n.amount_currency AS currency
    FROM adyen_invoice AS i
    INNER JOIN adyen_order_payment AS p
        ON p.entity_id = i.adyen_order_payment_id
    INNER JOIN adyen_notification AS n
        ON n.pspreference = /*! UNHEX(HEX( */ i.pspreference /*! )) */
    WHERE i.status = 'Successful'
      AND n.event_code IN ('CAPTURE', 'CAPTURE_FAILED')
      AND n.entity_id = (
            SELECT MAX(n2.entity_id)
            FROM adyen_notification AS n2
            WHERE n2.pspreference = /*! UNHEX(HEX( */ i.pspreference /*! )) */
              AND n2.event_code IN ('CAPTURE', 'CAPTURE_FAILED')
          )
      AND (
            n.event_code = 'CAPTURE_FAILED'
            OR (n.success IS NOT NULL AND n.success <> 'true' AND n.success <> '1')
          )
      AND NOT EXISTS (
            SELECT 1
            FROM adyen_notification AS n3
            WHERE n3.event_code = 'CAPTURE'
              AND (n3.success = 'true' OR n3.success = '1')
              AND /*! UNHEX(HEX( */ n3.original_reference /*! )) */ = p.pspreference
              AND n3.entity_id > n.entity_id
              AND CAST(n3.amount_value AS DECIMAL(20,0)) >= CAST(n.amount_value AS DECIMAL(20,0))
              AND NOT EXISTS (SELECT 1 FROM adyen_invoice AS i3 WHERE /*! UNHEX(HEX( */ i3.pspreference /*! )) */ = n3.pspreference)
              AND NOT EXISTS (
                    SELECT 1 FROM adyen_notification AS n5
                    WHERE n5.pspreference = n3.pspreference AND n5.event_code = 'CAPTURE_FAILED'
                  )
          )
) AS listed
GROUP BY listed.currency
ORDER BY listed.currency;

-- How blind the check is: collections the shop shows as collected for which no
-- answer of Adyen is stored any more (old webhooks deleted). These can not be
-- judged from the shop's database. If this number is large, use Adyen's own
-- report "Modifications not processed" for the old months instead.

SELECT COUNT(*) AS collections_that_can_not_be_judged
FROM adyen_invoice AS i
WHERE i.status = 'Successful'
  AND NOT EXISTS (
        SELECT 1
        FROM adyen_notification AS n
        WHERE n.pspreference = /*! UNHEX(HEX( */ i.pspreference /*! )) */
          AND n.event_code IN ('CAPTURE', 'CAPTURE_FAILED')
      );
