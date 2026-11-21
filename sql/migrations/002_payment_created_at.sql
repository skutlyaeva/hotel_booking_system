-- Время создания нужно и для платежей, которые ещё не проведены.
-- Историческую точную дату создания восстановить нельзя: берём известное
-- время оплаты, а при его отсутствии помечаем строку временем миграции.
ALTER TABLE payment ADD COLUMN created_at timestamptz;
UPDATE payment SET created_at = COALESCE(paid_at, now());
ALTER TABLE payment ALTER COLUMN created_at SET DEFAULT now();
ALTER TABLE payment ALTER COLUMN created_at SET NOT NULL;
