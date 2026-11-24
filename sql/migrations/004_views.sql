CREATE VIEW v_booking_details AS
SELECT b.id AS booking_id, b.hotel_id, h.name AS hotel_name, b.guest_id,
       g.full_name AS booked_by, b.created_at, b.status,
       br.id AS booking_room_id, br.room_id, r.room_number,
       c.name AS category_name, c.capacity, br.planned_in, br.planned_out,
       br.actual_in, br.actual_out, br.agreed_price
FROM booking AS b
JOIN hotel AS h ON h.id = b.hotel_id
JOIN guest AS g ON g.id = b.guest_id
JOIN booking_room AS br ON br.booking_id = b.id
JOIN room AS r ON r.id = br.room_id
JOIN room_category AS c ON c.id = r.category_id;

CREATE VIEW v_booking_balance AS
WITH amounts AS (
    SELECT b.id AS booking_id, b.hotel_id, b.guest_id, b.status,
           COALESCE((SELECT SUM(agreed_price) FROM booking_room WHERE booking_id = b.id), 0) AS rooms_total,
           COALESCE((SELECT SUM(quantity * unit_price) FROM service_order WHERE booking_id = b.id), 0) AS services_total,
           COALESCE((SELECT SUM(amount) FROM payment WHERE booking_id = b.id AND status = 'posted'), 0) AS paid_amount
    FROM booking AS b
)
SELECT booking_id, hotel_id, guest_id, status, rooms_total, services_total, paid_amount,
       rooms_total + services_total AS total_amount,
       rooms_total + services_total - paid_amount AS amount_due
FROM amounts;

-- Снимок для быстрого чтения отчёта. День оплаты определяется по Москве.
CREATE MATERIALIZED VIEW mv_daily_receipts AS
SELECT b.hotel_id, (p.paid_at AT TIME ZONE 'Europe/Moscow')::date AS receipt_day,
       COUNT(*) AS payment_count, SUM(p.amount) AS receipts
FROM payment AS p JOIN booking AS b ON b.id = p.booking_id
WHERE p.status = 'posted'
GROUP BY b.hotel_id, (p.paid_at AT TIME ZONE 'Europe/Moscow')::date;

CREATE FUNCTION refresh_receipts() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    REFRESH MATERIALIZED VIEW public.mv_daily_receipts;
END;
$$;
