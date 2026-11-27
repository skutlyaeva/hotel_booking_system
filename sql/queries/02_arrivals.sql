SELECT br.planned_in,
       br.planned_out,
       h.name AS hotel_name,
       r.room_number,
       b.id AS booking_id,
       g.full_name AS booked_by
FROM booking_room AS br
JOIN booking AS b ON b.id = br.booking_id
JOIN hotel AS h ON h.id = b.hotel_id
JOIN room AS r ON r.id = br.room_id
JOIN guest AS g ON g.id = b.guest_id
WHERE b.status IN ('confirmed', 'checked_in')
  AND br.actual_in IS NULL
  AND br.planned_in >= DATE '2027-01-10'
  AND br.planned_in < DATE '2027-01-17'
ORDER BY br.planned_in, h.name, r.room_number;