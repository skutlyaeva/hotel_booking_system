WITH posted_payments AS (
    SELECT b.hotel_id,
           (p.paid_at AT TIME ZONE 'Europe/Moscow')::date AS receipt_day,
           p.amount
    FROM payment AS p
    JOIN booking AS b ON b.id = p.booking_id
    WHERE p.status = 'posted'
),
daily_receipts AS (
    SELECT hotel_id,
           receipt_day,
           COUNT(*) AS payment_count,
           SUM(amount) AS receipts
    FROM posted_payments
    GROUP BY hotel_id, receipt_day
)
SELECT h.name AS hotel_name,
       d.receipt_day,
       d.payment_count,
       d.receipts,
       SUM(d.receipts) OVER (
           PARTITION BY d.hotel_id
           ORDER BY d.receipt_day
           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
       ) AS cumulative_receipts,
       RANK() OVER (
           PARTITION BY d.receipt_day
           ORDER BY d.receipts DESC
       ) AS hotel_rank
FROM daily_receipts AS d
JOIN hotel AS h ON h.id = d.hotel_id
ORDER BY d.receipt_day, hotel_rank, h.id;
