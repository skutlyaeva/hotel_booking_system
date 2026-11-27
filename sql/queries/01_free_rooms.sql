SELECT h.name AS hotel_name,
       r.room_number,
       c.name AS category_name,
       c.capacity
FROM room AS r
JOIN room_category AS c ON c.id = r.category_id
JOIN hotel AS h ON h.id = c.hotel_id
WHERE h.city = 'Казань'
  AND c.capacity >= 2
  AND NOT EXISTS (
      SELECT 1
      FROM booking_room AS br
      JOIN booking AS b ON b.id = br.booking_id
      WHERE br.room_id = r.id
        AND b.status IN ('confirmed', 'checked_in')
        AND br.planned_in < DATE '2027-01-12'
        AND br.planned_out > DATE '2027-01-10'
  )
ORDER BY h.name, r.room_number;