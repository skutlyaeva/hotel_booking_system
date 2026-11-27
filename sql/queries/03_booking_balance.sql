WITH booking_amounts AS (
    SELECT b.id AS booking_id,
           g.full_name AS booked_by,
           COALESCE((
               SELECT SUM(br.agreed_price)
               FROM booking_room AS br
               WHERE br.booking_id = b.id
           ), 0) AS rooms_total,
           COALESCE((
               SELECT SUM(so.quantity * so.unit_price)
               FROM service_order AS so
               WHERE so.booking_id = b.id
           ), 0) AS services_total,
           COALESCE((
               SELECT SUM(p.amount)
               FROM payment AS p
               WHERE p.booking_id = b.id
                 AND p.status = 'posted'
           ), 0) AS paid_amount
    FROM booking AS b
    JOIN guest AS g ON g.id = b.guest_id
    WHERE b.status IN ('confirmed', 'checked_in')
)
SELECT booking_id,
       booked_by,
       rooms_total,
       services_total,
       rooms_total + services_total AS total_amount,
       paid_amount,
       rooms_total + services_total - paid_amount AS amount_due
FROM booking_amounts
ORDER BY amount_due DESC, booking_id;