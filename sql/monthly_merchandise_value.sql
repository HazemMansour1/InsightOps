-- January 2018 purchases, delivered orders only, using purchase timestamps.
-- Prerequisite: check_olist_joins.sql reports zero violations for every check.
-- Item-price merchandise value excludes freight/payments; it is not recognized revenue.
-- The inner joins count only orders with matching items and products.
SELECT
    COUNT(DISTINCT orders.order_id) AS order_count,
    COUNT(*) AS item_count,
    COALESCE(
        SUM(CAST(order_items.price AS DECIMAL(18, 2))), 0
    ) AS item_price_merchandise_value
FROM orders
JOIN order_items ON orders.order_id = order_items.order_id
JOIN products ON order_items.product_id = products.product_id
WHERE orders.order_status = 'delivered'
    AND orders.order_purchase_timestamp >= TIMESTAMP '2018-01-01 00:00:00'
    AND orders.order_purchase_timestamp < TIMESTAMP '2018-02-01 00:00:00';
