SELECT g.id AS guest_id,
       g.full_name,
       COUNT(*) AS booking_count
FROM booking AS b
JOIN guest AS g ON g.id = b.guest_id
WHERE b.status <> 'cancelled'
GROUP BY g.id, g.full_name
HAVING COUNT(*) >= 2
ORDER BY booking_count DESC, g.id;