SELECT h.name AS hotel_name,
       s.name AS service_name,
       COALESCE(stats.total_quantity, 0) AS total_quantity,
       COALESCE(stats.charged_amount, 0) AS charged_amount
FROM service AS s
JOIN hotel AS h ON h.id = s.hotel_id
LEFT JOIN (
    SELECT so.service_id,
           SUM(so.quantity) AS total_quantity,
           SUM(so.quantity * so.unit_price) AS charged_amount
    FROM service_order AS so
    JOIN booking AS b ON b.id = so.booking_id
    WHERE b.status <> 'cancelled'
    GROUP BY so.service_id
) AS stats ON stats.service_id = s.id
ORDER BY total_quantity DESC, h.name, s.name;