-- Adyen for Magento 2: refunds that Adyen refused while the shop shows them as
-- completed, written as the file Adyen's Customer Area takes under
-- Payments > Batch modifications. One line is one refund to send again.
-- Issue Adyen/adyen-magento2 #3406.
--
-- Read-only. One SELECT, nothing else. Run it on a copy of the database or a
-- read replica. No names, no email addresses, no addresses are read.
--
-- TWO THINGS TO CHANGE BEFORE YOU RUN IT (search for CHANGE 1 and CHANGE 2):
--   CHANGE 1  YOUR_MERCHANT_ACCOUNT: the name of your Adyen merchant account,
--             as shown in the Customer Area. The plugin does not store it in
--             these tables, so it can not be read from them.
--   CHANGE 2  1970-01-01 00:00:00: refusals older than this moment are left
--             out. Leave it as it is to get all of them.
--
-- Each line: merchant account, PSP reference of the payment, the word refund,
-- amount in minor units, currency, reference. No header row. Field order and
-- format: https://docs.adyen.com/development-resources/batch-processing/submit-modifications
-- Minor units per currency: https://docs.adyen.com/development-resources/currency-codes
--
-- Which refunds: the same as 1_refused_refunds.sql of adyen-magento-old-orders
-- (plugin status COMPLETED or completed, latest failing notification), minus
--   - refunds that were sent again later: a later successful REFUND or
--     CANCEL_OR_REFUND on the same payment, same currency, same amount, that
--     did not fail afterwards. One later refund settles one refusal.
--   - rows where the amount in adyen_creditmemo and the amount Adyen named in
--     its refusal do not agree.
--   - all refusals of an order when the later successful refunds on that
--     order add up to exactly what was refused on it. That is a credit memo
--     made again for an order paid in parts (gift card plus card), where
--     the second split has other amounts per payment but the same total.
--     Later refunds that add up to another total change nothing.
-- Oldest refusal first.
--
-- The PSP reference is the payment the refund hangs on
-- (adyen_order_payment through adyen_creditmemo.adyen_order_payment_id). For
-- an order paid by gift card plus card, each part has its own line and only
-- the part whose refund was refused is printed.
-- The reference is resend-<order number>-<PSP reference of the refused refund>.
--
-- Needs MySQL 8.0 or newer, or MariaDB 10.2 or newer (WITH and OVER).
-- Magento table prefix: if the shop uses a prefix, put it in front of
-- adyen_creditmemo, adyen_order_payment and adyen_notification below.
-- The three tables may have different collations: every text comparison
-- that crosses tables is wrapped (UNHEX(HEX(...)) or CONVERT with COLLATE,
-- inside comments that MySQL and MariaDB both run), and references are then
-- compared byte by byte.
--
-- To get the file:
--   mysql --batch --raw --skip-column-names YOUR_COPY < resend_refused.sql > resend.csv

WITH refused AS (
    SELECT
        c.pspreference AS refund_psp,
        p.pspreference AS payment_psp,
        COALESCE(/*! CONVERT( */ n.merchant_reference /*! USING utf8mb4) COLLATE utf8mb4_bin */,
                 /*! CONVERT( */ p.merchant_reference /*! USING utf8mb4) COLLATE utf8mb4_bin */) AS order_number,
        UPPER(n.amount_currency) AS currency,
        ROUND(c.amount * CASE
            WHEN UPPER(n.amount_currency) IN ('CVE', 'DJF', 'GNF', 'IDR', 'JPY', 'KMF', 'KRW', 'PYG',
                                              'RWF', 'UGX', 'VND', 'VUV', 'XAF', 'XOF', 'XPF') THEN 1
            WHEN UPPER(n.amount_currency) IN ('BHD', 'IQD', 'JOD', 'KWD', 'LYD', 'OMR', 'TND') THEN 1000
            ELSE 100
        END) AS minor_amount,
        n.created_at AS refused_at,
        n.entity_id AS refusal_id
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
      AND p.pspreference IS NOT NULL
      AND p.pspreference <> ''
      AND n.amount_currency IS NOT NULL
      AND c.amount > 0
      AND ROUND(c.amount * CASE
            WHEN UPPER(n.amount_currency) IN ('CVE', 'DJF', 'GNF', 'IDR', 'JPY', 'KMF', 'KRW', 'PYG',
                                              'RWF', 'UGX', 'VND', 'VUV', 'XAF', 'XOF', 'XPF') THEN 1
            WHEN UPPER(n.amount_currency) IN ('BHD', 'IQD', 'JOD', 'KWD', 'LYD', 'OMR', 'TND') THEN 1000
            ELSE 100
          END) = CAST(n.amount_value AS DECIMAL(20, 0))
),
paid_later AS (
    SELECT
        g.entity_id,
        g.pspreference,
        g.original_reference,
        UPPER(g.amount_currency) AS currency,
        CAST(g.amount_value AS DECIMAL(20, 0)) AS minor_amount,
        g.created_at
    FROM adyen_notification AS g
    WHERE g.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
      AND g.success IN ('true', '1')
      AND /*! UNHEX(HEX( */ g.original_reference /*! )) */ IN (SELECT r0.payment_psp FROM refused AS r0)
      AND NOT EXISTS (
            SELECT 1
            FROM adyen_notification AS f
            WHERE f.pspreference = g.pspreference
              AND f.event_code = 'REFUND_FAILED'
          )
),
counted AS (
    SELECT
        r.refund_psp,
        r.payment_psp,
        r.order_number,
        r.currency,
        r.minor_amount,
        r.refused_at,
        ROW_NUMBER() OVER (
            PARTITION BY r.payment_psp, r.currency, r.minor_amount
            ORDER BY r.refused_at DESC, r.refusal_id DESC
        ) AS from_newest,
        (
            SELECT COUNT(*)
            FROM paid_later AS g
            WHERE /*! UNHEX(HEX( */ g.original_reference /*! )) */ = r.payment_psp
              AND g.currency = r.currency
              AND g.minor_amount = r.minor_amount
              AND g.pspreference <> /*! UNHEX(HEX( */ r.refund_psp /*! )) */
              AND (
                    g.created_at > r.refused_at
                    OR (g.created_at = r.refused_at AND g.entity_id > r.refusal_id)
                  )
        ) AS sent_again_after
    FROM refused AS r
),
still_open AS (
    SELECT
        k.refund_psp,
        k.payment_psp,
        k.order_number,
        k.currency,
        k.minor_amount,
        k.refused_at,
        k.from_newest,
        MAX(k.from_newest - k.sent_again_after) OVER (
            PARTITION BY k.payment_psp, k.currency, k.minor_amount
        ) AS open_count
    FROM counted AS k
),
per_order AS (
    SELECT
        s.refund_psp,
        s.payment_psp,
        s.order_number,
        s.currency,
        s.minor_amount,
        s.refused_at,
        s.from_newest,
        s.open_count,
        SUM(CASE WHEN s.from_newest <= s.open_count THEN s.minor_amount ELSE 0 END) OVER (
            PARTITION BY s.order_number, s.currency
        ) AS order_open,
        SUM(CASE WHEN s.from_newest <= s.open_count THEN 0 ELSE s.minor_amount END) OVER (
            PARTITION BY s.order_number, s.currency
        ) AS order_settled,
        MIN(s.refused_at) OVER (
            PARTITION BY s.order_number, s.currency
        ) AS order_first_refused
    FROM still_open AS s
)
SELECT
    CONCAT(
        'YOUR_MERCHANT_ACCOUNT',                                    -- CHANGE 1
        ',', /*! CONVERT( */ o.payment_psp /*! USING utf8mb4) COLLATE utf8mb4_bin */,
        ',', 'refund',
        ',', o.minor_amount,
        ',', /*! CONVERT( */ o.currency /*! USING utf8mb4) COLLATE utf8mb4_bin */,
        ',', CASE
                WHEN o.order_number LIKE '%,%' OR o.order_number LIKE '%"%'
                    THEN CONCAT('"resend-', REPLACE(/*! CONVERT( */ o.order_number /*! USING utf8mb4) COLLATE utf8mb4_bin */, '"', '""'),
                                '-', /*! CONVERT( */ o.refund_psp /*! USING utf8mb4) COLLATE utf8mb4_bin */, '"')
                ELSE CONCAT('resend-', /*! CONVERT( */ o.order_number /*! USING utf8mb4) COLLATE utf8mb4_bin */,
                            '-', /*! CONVERT( */ o.refund_psp /*! USING utf8mb4) COLLATE utf8mb4_bin */)
             END
    ) AS csv_line
FROM per_order AS o
WHERE o.from_newest <= o.open_count
  AND o.refused_at >= '1970-01-01 00:00:00'                         -- CHANGE 2
  AND o.order_open + o.order_settled <> (
        SELECT COALESCE(SUM(CAST(w.amount_value AS DECIMAL(20, 0))), 0)
        FROM adyen_notification AS w
        WHERE w.merchant_reference = /*! UNHEX(HEX( */ o.order_number /*! )) */
          AND w.event_code IN ('REFUND', 'CANCEL_OR_REFUND')
          AND w.success IN ('true', '1')
          AND UPPER(w.amount_currency) = o.currency
          AND w.created_at > o.order_first_refused
          AND NOT EXISTS (
                SELECT 1
                FROM adyen_notification AS x
                WHERE x.pspreference = w.pspreference
                  AND x.event_code = 'REFUND_FAILED'
              )
      )
ORDER BY o.refused_at, o.refund_psp;
