-- Run against the three tables loaded by SCRUM-19, before trusting sales joins.
-- Duplicate counts are key groups, not excess rows; null keys are checked separately.
-- Orphan counts are item rows with non-null references missing from the parent table.
SELECT 'orders_null_order_id' AS check_name, COUNT(*) AS violation_count
FROM orders WHERE order_id IS NULL
UNION ALL
SELECT 'orders_duplicate_order_id_groups', COUNT(*)
FROM (
    SELECT order_id FROM orders
    WHERE order_id IS NOT NULL
    GROUP BY order_id HAVING COUNT(*) > 1
)
UNION ALL
SELECT 'orders_null_purchase_timestamp', COUNT(*)
FROM orders WHERE order_purchase_timestamp IS NULL
UNION ALL
SELECT 'items_null_order_id', COUNT(*)
FROM order_items WHERE order_id IS NULL
UNION ALL
SELECT 'items_null_order_item_id', COUNT(*)
FROM order_items WHERE order_item_id IS NULL
UNION ALL
SELECT 'items_duplicate_key_groups', COUNT(*)
FROM (
    SELECT order_id, order_item_id FROM order_items
    WHERE order_id IS NOT NULL AND order_item_id IS NOT NULL
    GROUP BY order_id, order_item_id HAVING COUNT(*) > 1
)
UNION ALL
SELECT 'items_null_product_id', COUNT(*)
FROM order_items WHERE product_id IS NULL
UNION ALL
SELECT 'items_null_price', COUNT(*)
FROM order_items WHERE price IS NULL
UNION ALL
SELECT 'products_null_product_id', COUNT(*)
FROM products WHERE product_id IS NULL
UNION ALL
SELECT 'products_duplicate_product_id_groups', COUNT(*)
FROM (
    SELECT product_id FROM products
    WHERE product_id IS NOT NULL
    GROUP BY product_id HAVING COUNT(*) > 1
)
UNION ALL
SELECT 'items_orphan_order_rows', COUNT(*)
FROM order_items
WHERE order_id IS NOT NULL
    AND NOT EXISTS (
        SELECT 1 FROM orders WHERE orders.order_id = order_items.order_id
    )
UNION ALL
SELECT 'items_orphan_product_rows', COUNT(*)
FROM order_items
WHERE product_id IS NOT NULL
    AND NOT EXISTS (
        SELECT 1 FROM products WHERE products.product_id = order_items.product_id
    )
ORDER BY check_name;
