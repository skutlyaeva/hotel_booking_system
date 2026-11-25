-- История гостя с фильтрацией по guest_id и сортировкой по дате.
CREATE INDEX booking_guest_created_idx ON booking (guest_id, created_at DESC, id DESC);

-- Проверка занятости конкретного номера в полуоткрытом интервале.
CREATE INDEX booking_room_dates_idx ON booking_room (room_id, planned_in, planned_out);

-- Сумма проведённых платежей конкретной брони.
CREATE INDEX payment_booking_status_idx ON payment (booking_id, status);
