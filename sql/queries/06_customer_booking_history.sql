SELECT g.id AS guest_id,
       g.full_name,
       b.id AS booking_id,
       h.name AS hotel_name,
       b.created_at,
       b.status,
       ROW_NUMBER() OVER (
           PARTITION BY b.guest_id
           ORDER BY b.created_at, b.id
       ) AS booking_sequence,
       LAG(b.created_at) OVER (
           PARTITION BY b.guest_id
           ORDER BY b.created_at, b.id
       ) AS previous_booked_at
FROM booking AS b
JOIN guest AS g ON g.id = b.guest_id
JOIN hotel AS h ON h.id = b.hotel_id
ORDER BY b.guest_id, b.created_at, b.id;