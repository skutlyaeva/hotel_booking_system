WITH RECURSIVE days(night) AS (
    SELECT DATE '2027-01-10'
    UNION ALL
    SELECT night + 1
    FROM days
    WHERE night + 1 < DATE '2027-01-17'
),
room_nights AS (
    SELECT c.hotel_id, r.id AS room_id, d.night
    FROM room AS r
    JOIN room_category AS c ON c.id = r.category_id
    CROSS JOIN days AS d
),
booked_nights AS (
    SELECT rn.room_id, rn.night
    FROM room_nights AS rn
    WHERE EXISTS (
        SELECT 1
        FROM booking_room AS br
        JOIN booking AS b ON b.id = br.booking_id
        WHERE br.room_id = rn.room_id
          AND b.status <> 'cancelled'
          AND br.planned_in <= rn.night
          AND rn.night < br.planned_out
    )
)
SELECT h.name AS hotel_name,
       COUNT(*) AS total_room_nights,
       COUNT(bn.room_id) AS booked_room_nights,
       ROUND(100.0 * COUNT(bn.room_id) / COUNT(*), 2) AS occupancy_percent
FROM room_nights AS rn
JOIN hotel AS h ON h.id = rn.hotel_id
LEFT JOIN booked_nights AS bn
    ON bn.room_id = rn.room_id AND bn.night = rn.night
GROUP BY h.id, h.name
ORDER BY occupancy_percent DESC, h.id;