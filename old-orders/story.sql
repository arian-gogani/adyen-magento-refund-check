-- One refund as a short story. Magento 2 with the Adyen plugin.
-- Reads only. One SELECT, no SET, no temporary table, nothing is written.
--
-- 1. Put ONE order number between the quotes at the line marked  <<< HERE.
-- 2. If your tables have a prefix, put it before the seven table names.
--    Each table stands exactly once, at a line marked  -- table.
-- 3. Run it on a copy or a read replica if you have one.
--
-- What comes back: one row per event, in order of time.
--   step       1, 2, 3 ...
--   hours      whole hours since the first event. Empty = how it stands now.
--   event      a word from a fixed list in this file
--   yes_no     Adyen message: its success. credit memo: is a refund request
--              stored for it. booked: done or not. order closed: yes or no.
--   reason     a text from a fixed list in this file. Any other text of your
--              shop becomes 'other reason'. Nothing is copied.
--   share_pct  share of the order total, in whole percent. On the last row:
--              the share Magento itself counts as refunded.
-- A 'payment part' row appears only when the order was paid in several parts.
-- No order number, reference, name, date or amount is in the output.
-- Needs MySQL 8.0 or MariaDB 10.2 and later (WITH and ROW_NUMBER).

WITH o1 AS (
  SELECT so.entity_id, so.increment_id, UNIX_TIMESTAMP(so.created_at) AS t,
         LOWER(TRIM(so.state)) AS state,
         so.grand_total, so.base_grand_total, so.total_refunded,
         UPPER(TRIM(so.order_currency_code)) AS ocur,
         UPPER(TRIM(so.base_currency_code)) AS bcur,
         COUNT(*) OVER () AS n
  FROM sales_order so                                                -- table
  WHERE so.increment_id = '000000000'                                -- <<< HERE
),
pays AS (
  SELECT p.entity_id, p.parent_id, o1.n,
         CASE WHEN LEFT(LOWER(TRIM(p.method)), 6) = 'adyen_' THEN 1 ELSE 0 END AS is_adyen,
         MAX(CASE WHEN LEFT(LOWER(TRIM(p.method)), 6) = 'adyen_' THEN 1 ELSE 0 END) OVER () AS any_adyen
  FROM sales_order_payment p                                         -- table
  JOIN o1 ON p.parent_id = o1.entity_id
),
g AS (
  SELECT o1.* FROM o1
  WHERE o1.n = 1 AND EXISTS (SELECT 1 FROM pays WHERE pays.is_adyen = 1)
),
parts AS (
  SELECT a.entity_id, a.amount, a.total_refunded,
         TIMESTAMPDIFF(SECOND, '1970-01-01 00:00:00', a.created_at) AS t,
         ROW_NUMBER() OVER (ORDER BY a.created_at, a.entity_id) AS num
  FROM adyen_order_payment a                                         -- table
  JOIN pays ON a.payment_id = pays.entity_id
  WHERE pays.n = 1 AND pays.any_adyen = 1
),
invs AS (
  SELECT i.entity_id, i.grand_total, UNIX_TIMESTAMP(i.created_at) AS t
  FROM sales_invoice i                                               -- table
  JOIN g ON i.order_id = g.entity_id
),
memos AS (
  SELECT c.entity_id, c.grand_total, UNIX_TIMESTAMP(c.created_at) AS t,
         ROW_NUMBER() OVER (ORDER BY c.created_at, c.entity_id) AS num
  FROM sales_creditmemo c                                            -- table
  JOIN g ON c.order_id = g.entity_id
),
asks AS (
  SELECT r.entity_id, r.pspreference, r.creditmemo_id, r.amount,
         UPPER(TRIM(r.status)) AS status,
         UNIX_TIMESTAMP(r.created_at) AS t,
         parts.num AS part_num,
         ROW_NUMBER() OVER (ORDER BY r.created_at, r.entity_id) AS num
  FROM adyen_creditmemo r                                            -- table
  JOIN parts ON r.adyen_order_payment_id = parts.entity_id
),
msgs AS (
  SELECT n.entity_id, UNIX_TIMESTAMP(n.created_at) AS t,
         UPPER(TRIM(n.event_code)) AS code,
         LOWER(TRIM(n.success)) AS success,
         LOWER(TRIM(n.reason)) AS reason,
         CASE WHEN /*! CONVERT( */ UPPER(TRIM(n.amount_currency)) /*! USING utf8mb4) COLLATE utf8mb4_bin */ = /*! CONVERT( */ g.ocur /*! USING utf8mb4) COLLATE utf8mb4_bin */ THEN 1 ELSE 0 END AS mo,
         CASE WHEN /*! CONVERT( */ UPPER(TRIM(n.amount_currency)) /*! USING utf8mb4) COLLATE utf8mb4_bin */ = /*! CONVERT( */ g.bcur /*! USING utf8mb4) COLLATE utf8mb4_bin */ THEN 1 ELSE 0 END AS mb,
         CASE WHEN n.amount_value REGEXP '^[0-9]{1,15}$' THEN
           CAST(n.amount_value AS DECIMAL(20,4)) /
           CASE
             WHEN UPPER(TRIM(n.amount_currency)) IN ('JPY','IDR','KRW','BYR','VND','CVE','DJF','GNF','PYG',
                                                     'RWF','UGX','VUV','XAF','XOF','XPF','GHC','KMF') THEN 1
             WHEN UPPER(TRIM(n.amount_currency)) = 'MRO' THEN 10
             WHEN UPPER(TRIM(n.amount_currency)) IN ('BHD','JOD','KWD','OMR','LYD','TND') THEN 1000
             ELSE 100
           END
         END AS amount,
         al.num AS ask_num
  FROM adyen_notification n                                          -- table
  JOIN g ON n.merchant_reference = /*! UNHEX(HEX( */ g.increment_id /*! )) */
  LEFT JOIN (SELECT asks.pspreference AS ref, MIN(asks.num) AS num
             FROM asks WHERE asks.pspreference <> ''
             GROUP BY asks.pspreference) al
         ON /*! UNHEX(HEX( */ al.ref /*! )) */ = n.pspreference
),
-- One raw row per event. kind says what it is; the words are put together below.
-- wk: which total the share is taken from (0 given, 1 order total, 2 the total
-- Adyen charged, 3 by the currency of the message).
ev AS (
  SELECT CAST(NULL AS SIGNED) AS t, 0 AS rk, 0 AS id, 'special' AS kind,
         CAST(CASE WHEN c.n = 0 THEN 'order not found'
                   WHEN c.n > 1 THEN 'several orders have this number'
                   ELSE 'not an adyen order' END AS CHAR(40)) AS word,
         CAST(NULL AS SIGNED) AS num, CAST(NULL AS SIGNED) AS ask_num, CAST(NULL AS SIGNED) AS link_id,
         CAST(NULL AS SIGNED) AS part_num,
         CAST('' AS CHAR(10)) AS yn, CAST('' AS CHAR(60)) AS reason,
         CAST(NULL AS DECIMAL(30,8)) AS part_of, CAST(NULL AS DECIMAL(30,8)) AS whole,
         CAST(NULL AS DECIMAL(30,8)) AS base_whole, 0 AS same_cur, 0 AS wk, 0 AS mo, 0 AS mb
  FROM (SELECT COUNT(*) AS n FROM o1) c
  WHERE c.n <> 1 OR NOT EXISTS (SELECT 1 FROM pays WHERE pays.is_adyen = 1)
  UNION ALL
  SELECT CASE WHEN k.k = 1 THEN g.t END, CASE WHEN k.k = 1 THEN 1 ELSE 10 END, 0,
         CASE WHEN k.k = 1 THEN 'placed' ELSE 'closed' END, '', NULL, NULL, NULL, NULL,
         CASE WHEN k.k = 1 THEN '' WHEN g.state = 'closed' THEN 'yes' ELSE 'no' END,
         CASE WHEN k.k = 1 THEN '' ELSE
           COALESCE(ELT(FIELD(g.state,
             'new','pending_payment','payment_review','processing','holded','complete','closed','canceled'),
             'state new','state pending_payment','state payment_review','state processing','state holded',
             'state complete','state closed','state canceled'), 'other reason') END,
         CASE WHEN k.k = 1 THEN g.grand_total ELSE COALESCE(g.total_refunded, 0) END,
         g.grand_total, g.base_grand_total,
         CASE WHEN g.ocur = g.bcur THEN 1 ELSE 0 END, 0, 0, 0
  FROM g CROSS JOIN (SELECT 1 AS k UNION ALL SELECT 2) k
  UNION ALL
  SELECT CASE WHEN k.k = 1 THEN parts.t END, CASE WHEN k.k = 1 THEN 2 ELSE 8 END, parts.entity_id,
         CASE WHEN k.k = 1 THEN 'part' ELSE 'plugin' END, '', parts.num, NULL, NULL, NULL, '', '',
         CASE WHEN k.k = 1 THEN parts.amount ELSE parts.total_refunded END, NULL, NULL, 0, 2, 0, 0
  FROM parts CROSS JOIN (SELECT 1 AS k UNION ALL SELECT 2) k
  UNION ALL
  SELECT invs.t, 3, invs.entity_id, 'invoice', '', NULL, NULL, NULL, NULL, '', '',
         invs.grand_total, NULL, NULL, 0, 1, 0, 0
  FROM invs
  UNION ALL
  SELECT memos.t, 4, memos.entity_id, 'memo', '', memos.num, NULL, memos.entity_id, NULL, '', '',
         memos.grand_total, NULL, NULL, 0, 1, 0, 0
  FROM memos
  UNION ALL
  -- adyen_creditmemo keeps no time for its status, so the 'booked' row borrows
  -- the time of the last Adyen message of the same refund (done below).
  SELECT asks.t, CASE WHEN k.k = 1 THEN 5 ELSE 7 END, asks.entity_id,
         CASE WHEN k.k = 1 THEN 'asked' ELSE 'booked' END, '', asks.num,
         CASE WHEN k.k = 2 THEN asks.num END,
         CASE WHEN k.k = 1 THEN asks.creditmemo_id END, asks.part_num,
         CASE WHEN k.k = 1 THEN '' ELSE COALESCE(ELT(FIELD(asks.status, 'COMPLETED', 'FAILED'), 'yes', 'no'), '') END,
         CASE WHEN k.k = 1 THEN '' ELSE
           COALESCE(ELT(FIELD(asks.status, 'COMPLETED', 'FAILED', 'WAITING_FOR_WEBHOOK'),
                    'booked as done', 'booked as failed', 'still waiting for adyen'), 'other reason') END,
         CASE WHEN k.k = 1 THEN asks.amount END, NULL, NULL, 0, 2, 0, 0
  FROM asks CROSS JOIN (SELECT 1 AS k UNION ALL SELECT 2) k
  UNION ALL
  SELECT msgs.t, 6, msgs.entity_id, 'msg',
         COALESCE(ELT(FIELD(msgs.code,
           'AUTHORISATION','CAPTURE','CAPTURE_FAILED','CANCELLATION','REFUND','REFUND_FAILED',
           'CANCEL_OR_REFUND','REFUNDED_REVERSED','CHARGEBACK','CHARGEBACK_REVERSED','SECOND_CHARGEBACK',
           'NOTIFICATION_OF_CHARGEBACK','REQUEST_FOR_INFORMATION','ORDER_CLOSED','ORDER_OPENED',
           'OFFER_CLOSED','PENDING','MANUAL_REVIEW_ACCEPT','MANUAL_REVIEW_REJECT','EXPIRE'),
           'AUTHORISATION','CAPTURE','CAPTURE_FAILED','CANCELLATION','REFUND','REFUND_FAILED',
           'CANCEL_OR_REFUND','REFUNDED_REVERSED','CHARGEBACK','CHARGEBACK_REVERSED','SECOND_CHARGEBACK',
           'NOTIFICATION_OF_CHARGEBACK','REQUEST_FOR_INFORMATION','ORDER_CLOSED','ORDER_OPENED',
           'OFFER_CLOSED','PENDING','MANUAL_REVIEW_ACCEPT','MANUAL_REVIEW_REJECT','EXPIRE'),
           'OTHER_MESSAGE'),
         NULL, msgs.ask_num, NULL, NULL,
         COALESCE(ELT(FIELD(msgs.success, 'true', 'false'), 'yes', 'no'), 'unclear'),
         CASE WHEN msgs.reason IS NULL OR msgs.reason = '' THEN ''
              WHEN msgs.code = 'AUTHORISATION' AND msgs.success = 'true' THEN ''
              ELSE COALESCE(ELT(FIELD(msgs.reason,
                     'insufficient in-process funds on account', 'refund failed'),
                     'Insufficient in-process funds on account', 'Refund Failed'),
                     'other reason') END,
         msgs.amount, NULL, NULL, 0, 3, msgs.mo, msgs.mb
  FROM msgs
)
SELECT ROW_NUMBER() OVER (ORDER BY (y.t2 IS NULL), y.t2, y.rk, y.id) AS step,
       CASE WHEN y.t2 IS NULL THEN '' ELSE FLOOR((y.t2 - y.t0) / 3600) END AS hours,
       CASE y.kind
         WHEN 'special' THEN y.word
         WHEN 'placed'  THEN 'order placed'
         WHEN 'closed'  THEN 'order closed'
         WHEN 'part'    THEN CONCAT('payment part ', y.num)
         WHEN 'plugin'  THEN CONCAT('plugin counts as refunded on part ', y.num)
         WHEN 'invoice' THEN 'invoice'
         WHEN 'memo'    THEN CONCAT('credit memo ', y.num)
         WHEN 'asked'   THEN CONCAT('refund ', y.num, ' asked memo ',
                                    COALESCE(CASE WHEN y.link_id IS NOT NULL THEN y.memo_num END, '-'),
                                    ' part ', y.part_num)
         WHEN 'booked'  THEN CONCAT('refund ', y.num, ' booked')
         ELSE CONCAT(CASE WHEN y.ask_num IS NULL THEN '' ELSE CONCAT('refund ', y.ask_num, ' ') END,
                     'adyen ', y.word)
       END AS event,
       CASE WHEN y.kind = 'memo' THEN CASE WHEN y.n_asks > 0 THEN 'yes' ELSE 'no' END ELSE y.yn END AS yes_no,
       y.reason,
       CASE WHEN y.whole2 > 0 AND y.part_of >= 0 AND y.part_of / y.whole2 < 10
            THEN ROUND(100 * y.part_of / y.whole2) ELSE '' END AS share_pct
FROM (
  SELECT x.*,
         CASE WHEN x.kind = 'booked' THEN GREATEST(x.t, COALESCE(x.last_msg, x.t)) ELSE x.t END AS t2,
         CASE x.wk
           WHEN 0 THEN x.whole
           WHEN 1 THEN x.shop_total
           WHEN 2 THEN CASE WHEN x.one_cur = 1 THEN x.shop_total
                            WHEN x.n_o > 0 AND x.n_b = 0 THEN x.shop_total
                            WHEN x.n_b > 0 AND x.n_o = 0 THEN x.base_total END
           ELSE CASE WHEN x.mo = 1 THEN x.shop_total WHEN x.mb = 1 THEN x.base_total END
         END AS whole2
  FROM (
    SELECT ev.*,
           MIN(ev.t) OVER () AS t0,
           SUM(ev.mo) OVER () AS n_o,
           SUM(ev.mb) OVER () AS n_b,
           SUM(CASE WHEN ev.kind = 'part' THEN 1 ELSE 0 END) OVER () AS n_parts,
           MAX(CASE WHEN ev.kind = 'placed' THEN ev.whole END) OVER () AS shop_total,
           MAX(CASE WHEN ev.kind = 'placed' THEN ev.base_whole END) OVER () AS base_total,
           MAX(CASE WHEN ev.kind = 'placed' THEN ev.same_cur END) OVER () AS one_cur,
           MAX(CASE WHEN ev.kind = 'memo' THEN ev.num END) OVER (PARTITION BY ev.link_id) AS memo_num,
           SUM(CASE WHEN ev.kind = 'asked' THEN 1 ELSE 0 END) OVER (PARTITION BY ev.link_id) AS n_asks,
           MAX(CASE WHEN ev.kind = 'msg' THEN ev.t END) OVER (PARTITION BY ev.ask_num) AS last_msg
    FROM ev
  ) x
) y
WHERE NOT (y.kind = 'part' AND y.n_parts < 2)
ORDER BY step;
