-- Adyen for Magento 2: orders that Magento cancelled although Adyen confirmed the
-- payment, with no cancel, refund or expiry stored. Issue Adyen/adyen-magento2 #3467.
--
-- Read-only. SELECT only. Run it on a copy of the database or a read replica.
-- Magento table prefix: if the shop uses one, put it in front of every table name
-- (sales_order, adyen_notification).
-- No names, no email addresses, no addresses are read.
--
-- A row is listed when all of this holds:
--   1. the order is cancelled (or on hold after a second return with Cancelled or
--      Refused, for shops whose setting "payment cancelled" is on hold),
--   2. a webhook of Adyen says the payment succeeded (AUTHORISATION, success true),
--   3. no successful CANCELLATION or CANCEL_OR_REFUND for that payment is stored,
--   4. successful refunds and expiries stored for it add up to less than the payment.
-- One row per payment, also when the confirmation was stored twice.
-- A listed row is a candidate. Look at the payment in Adyen before you act:
-- with later collection (manual capture) a confirmed payment is only a hold, and
-- an uncollected hold lapses by itself.
-- success counts as yes only when it is 'true' or '1' (Model/Notification.php isSuccessful).
-- Amounts: "amount" is the order total in normal units (54.9500). The two
-- "..._minor_units" columns are as Adyen sends them (5495 is 54.95 EUR, but 5495 JPY).

SELECT
    o.increment_id AS order_number,
    o.grand_total AS amount,
    o.order_currency_code AS currency,
    n.created_at AS date,
    n.pspreference AS payment_reference,
    CASE
        WHEN o.state = 'holded'
            THEN 'put on hold when the shopper came back a second time, although Adyen confirmed the payment'
        WHEN o.adyen_resulturl_event_code IN ('Cancelled', 'Refused')
            THEN 'cancelled when the shopper came back a second time, although Adyen confirmed the payment'
        ELSE 'cancelled order with a payment that Adyen confirmed, no cancel, refund or expiry is stored'
    END AS why_listed,
    n.payment_method AS payment_method,
    n.amount_value AS confirmed_minor_units,
    n.amount_currency AS confirmed_currency,
    (
        SELECT COALESCE(SUM(CAST(r.amount_value AS DECIMAL(20,0))), 0)
        FROM adyen_notification AS r
        WHERE r.event_code IN ('REFUND', 'EXPIRE')
          AND (r.success = 'true' OR r.success = '1')
          AND (
                r.original_reference = n.pspreference
                OR ((r.original_reference IS NULL OR r.original_reference = '')
                    AND r.merchant_reference = n.merchant_reference)
              )
          AND NOT EXISTS (
                SELECT 1 FROM adyen_notification AS f
                WHERE f.event_code = 'REFUND_FAILED' AND f.pspreference = r.pspreference
              )
    ) AS returned_minor_units,
    CASE
        WHEN EXISTS (
                SELECT 1 FROM adyen_notification AS c
                WHERE c.event_code = 'CAPTURE'
                  AND (c.success = 'true' OR c.success = '1')
                  AND c.original_reference = n.pspreference
             )
            THEN 'a collection is confirmed'
        ELSE 'payment confirmed, collected at once or only held, depending on the capture setting'
    END AS money
FROM sales_order AS o
INNER JOIN adyen_notification AS n
    ON n.merchant_reference = /*! UNHEX(HEX( */ o.increment_id /*! )) */
WHERE (
        o.state = 'canceled'
        OR (o.state = 'holded' AND o.adyen_resulturl_event_code IN ('Cancelled', 'Refused'))
      )
  AND n.event_code = 'AUTHORISATION'
  AND (n.success = 'true' OR n.success = '1')
  AND n.entity_id = (
        SELECT MIN(n2.entity_id)
        FROM adyen_notification AS n2
        WHERE n2.pspreference = n.pspreference
          AND n2.merchant_reference = n.merchant_reference
          AND n2.event_code = 'AUTHORISATION'
          AND (n2.success = 'true' OR n2.success = '1')
      )
  AND NOT EXISTS (
        SELECT 1
        FROM adyen_notification AS k
        WHERE k.event_code IN ('CANCELLATION', 'CANCEL_OR_REFUND')
          AND (k.success = 'true' OR k.success = '1')
          AND (
                k.original_reference = n.pspreference
                OR ((k.original_reference IS NULL OR k.original_reference = '')
                    AND k.merchant_reference = n.merchant_reference)
              )
      )
  AND CAST(n.amount_value AS DECIMAL(20,0)) > (
        SELECT COALESCE(SUM(CAST(r.amount_value AS DECIMAL(20,0))), 0)
        FROM adyen_notification AS r
        WHERE r.event_code IN ('REFUND', 'EXPIRE')
          AND (r.success = 'true' OR r.success = '1')
          AND (
                r.original_reference = n.pspreference
                OR ((r.original_reference IS NULL OR r.original_reference = '')
                    AND r.merchant_reference = n.merchant_reference)
              )
          AND NOT EXISTS (
                SELECT 1 FROM adyen_notification AS f
                WHERE f.event_code = 'REFUND_FAILED' AND f.pspreference = r.pspreference
              )
      )
ORDER BY n.created_at, n.pspreference;

-- The count and the sum per currency. This is all you need to share.
-- total_amount adds up the order totals; a part that was already refunded is not taken off.

SELECT
    listed.currency,
    COUNT(*) AS order_count,
    SUM(listed.amount) AS total_amount
FROM (
    SELECT
        n.pspreference,
        o.grand_total AS amount,
        o.order_currency_code AS currency
    FROM sales_order AS o
    INNER JOIN adyen_notification AS n
        ON n.merchant_reference = /*! UNHEX(HEX( */ o.increment_id /*! )) */
    WHERE (
            o.state = 'canceled'
            OR (o.state = 'holded' AND o.adyen_resulturl_event_code IN ('Cancelled', 'Refused'))
          )
      AND n.event_code = 'AUTHORISATION'
      AND (n.success = 'true' OR n.success = '1')
      AND n.entity_id = (
            SELECT MIN(n2.entity_id)
            FROM adyen_notification AS n2
            WHERE n2.pspreference = n.pspreference
              AND n2.merchant_reference = n.merchant_reference
              AND n2.event_code = 'AUTHORISATION'
              AND (n2.success = 'true' OR n2.success = '1')
          )
      AND NOT EXISTS (
            SELECT 1
            FROM adyen_notification AS k
            WHERE k.event_code IN ('CANCELLATION', 'CANCEL_OR_REFUND')
              AND (k.success = 'true' OR k.success = '1')
              AND (
                    k.original_reference = n.pspreference
                    OR ((k.original_reference IS NULL OR k.original_reference = '')
                        AND k.merchant_reference = n.merchant_reference)
                  )
          )
      AND CAST(n.amount_value AS DECIMAL(20,0)) > (
            SELECT COALESCE(SUM(CAST(r.amount_value AS DECIMAL(20,0))), 0)
            FROM adyen_notification AS r
            WHERE r.event_code IN ('REFUND', 'EXPIRE')
              AND (r.success = 'true' OR r.success = '1')
              AND (
                    r.original_reference = n.pspreference
                    OR ((r.original_reference IS NULL OR r.original_reference = '')
                        AND r.merchant_reference = n.merchant_reference)
                  )
              AND NOT EXISTS (
                    SELECT 1 FROM adyen_notification AS f
                    WHERE f.event_code = 'REFUND_FAILED' AND f.pspreference = r.pspreference
                  )
          )
) AS listed
GROUP BY listed.currency
ORDER BY listed.currency;

-- How blind the check is: cancelled Adyen orders for which no webhook at all is
-- stored any more (old webhooks deleted). These can not be judged from the
-- shop's database.

SELECT COUNT(*) AS cancelled_orders_that_can_not_be_judged
FROM sales_order AS o
WHERE o.state = 'canceled'
  AND o.adyen_resulturl_event_code IS NOT NULL
  AND NOT EXISTS (
        SELECT 1
        FROM adyen_notification AS n
        WHERE n.merchant_reference = /*! UNHEX(HEX( */ o.increment_id /*! )) */
      );
