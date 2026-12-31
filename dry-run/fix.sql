-- Dry-run repair for refused Adyen Magento refunds.
-- Plugin version named by the user: 10.10.4.
-- A person checks every review.csv row against Adyen before any change.
-- Updates only adyen_creditmemo.status and adyen_order_payment.total_refunded.
-- Every UPDATE must report exactly 1 changed row. If one reports 0, the table
-- changed since the export: keep ROLLBACK and export again.
-- Run on a copy first. Edit ROLLBACK to COMMIT only after review.
START TRANSACTION;
-- order 900000101: mark refused credit memo 101 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 101 AND pspreference = 'INVREF101' AND amount = 34.0000 AND status = 'COMPLETED';
-- order 900000101: adyen_order_payment 4101 total_refunded 34.0000 minus refused 34.0000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4101 AND pspreference = 'INVPAY101' AND total_refunded = 34.0000;
-- order 900000102: mark refused credit memo 102 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 102 AND pspreference = 'INVREF102' AND amount = 20.0000 AND status = 'COMPLETED';
-- order 900000102: adyen_order_payment 4102 total_refunded 40.0000 minus refused 20.0000
UPDATE adyen_order_payment SET total_refunded = 20.0000 WHERE entity_id = 4102 AND pspreference = 'INVPAY102' AND total_refunded = 40.0000;
-- order 900000103: mark refused credit memo 103 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 103 AND pspreference = 'INVPART103' AND amount = 34.0000 AND status = 'COMPLETED';
-- order 900000103: adyen_order_payment 4103 total_refunded 34.0000 minus refused 34.0000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4103 AND pspreference = 'INVPAY103' AND total_refunded = 34.0000;
-- order 900000109: mark refused credit memo 109 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 109 AND pspreference = 'INVCANCEL109' AND amount = 18.5000 AND status = 'COMPLETED';
-- order 900000109: adyen_order_payment 4109 total_refunded 18.5000 minus refused 18.5000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4109 AND pspreference = 'INVPAY109' AND total_refunded = 18.5000;
-- order 900000114: mark refused credit memo 1141 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 1141 AND pspreference = 'INVPART114A' AND amount = 20.0000 AND status = 'COMPLETED';
-- order 900000114: mark refused credit memo 1142 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 1142 AND pspreference = 'INVPART114B' AND amount = 15.0000 AND status = 'COMPLETED';
-- order 900000114: adyen_order_payment 4114 total_refunded 35.0000 minus refused 35.0000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4114 AND pspreference = 'INVPAY114' AND total_refunded = 35.0000;
-- order 900000117: mark refused credit memo 117 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 117 AND pspreference = 'INVDND117' AND amount = 34.0000 AND status = 'COMPLETED';
-- order 900000117: adyen_order_payment 4117 total_refunded 34.0000 minus refused 34.0000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4117 AND pspreference = 'INVPAY117' AND total_refunded = 34.0000;
-- order 900000119: mark refused credit memo 119 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 119 AND pspreference = 'INVBATCH119' AND amount = 34.0000 AND status = 'COMPLETED';
-- order 900000119: adyen_order_payment 4119 total_refunded 34.0000 minus refused 34.0000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4119 AND pspreference = 'INVPAY119' AND total_refunded = 34.0000;
-- order 900000120: mark refused credit memo 120 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 120 AND pspreference = 'INVBATCH120' AND amount = 22.0000 AND status = 'COMPLETED';
-- order 900000120: adyen_order_payment 4120 total_refunded 22.0000 minus refused 22.0000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4120 AND pspreference = 'INVPAY120' AND total_refunded = 22.0000;
-- order 900000121: mark refused credit memo 121 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 121 AND pspreference = 'INVDND121' AND amount = 34.0000 AND status = 'COMPLETED';
-- order 900000121: adyen_order_payment 4121 total_refunded 68.0000 minus refused 34.0000
UPDATE adyen_order_payment SET total_refunded = 34.0000 WHERE entity_id = 4121 AND pspreference = 'INVPAY121' AND total_refunded = 68.0000;
-- order 900000123: mark refused credit memo 123 as FAILED
UPDATE adyen_creditmemo SET status = 'FAILED' WHERE entity_id = 123 AND pspreference = 'INVJPY123' AND amount = 3400.0000 AND status = 'COMPLETED';
-- order 900000123: adyen_order_payment 4123 total_refunded 3400.0000 minus refused 3400.0000
UPDATE adyen_order_payment SET total_refunded = 0.0000 WHERE entity_id = 4123 AND pspreference = 'INVPAY123' AND total_refunded = 3400.0000;
ROLLBACK;
