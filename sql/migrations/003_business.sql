-- Записывающие операции захватывают строку гостиницы до проверки данных.
-- При READ COMMITTED следующая команда видит изменения победившей транзакции.
CREATE FUNCTION lock_hotel(p_hotel_id bigint) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Для изменения данных используйте READ COMMITTED'
            USING ERRCODE = '25001';
    END IF;

    PERFORM id FROM hotel WHERE id = p_hotel_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Гостиница с ID % не найдена', p_hotel_id USING ERRCODE = 'P0002';
    END IF;
END;
$$;

CREATE FUNCTION lock_booking_hotel(p_booking_id bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    hotel_id_found bigint;
BEGIN
    SELECT hotel_id INTO hotel_id_found FROM booking WHERE id = p_booking_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Бронь с ID % не найдена', p_booking_id USING ERRCODE = 'P0002';
    END IF;

    PERFORM lock_hotel(hotel_id_found);
    PERFORM id FROM booking WHERE id = p_booking_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Бронь с ID % не найдена', p_booking_id USING ERRCODE = 'P0002';
    END IF;
END;
$$;

CREATE FUNCTION room_price(p_room_id bigint, p_start date, p_end date) RETURNS numeric
LANGUAGE plpgsql STABLE AS $$
DECLARE
    category_found bigint;
    night date;
    nightly_price numeric;
    matching_tariffs bigint;
    total numeric := 0;
BEGIN
    IF p_start IS NULL OR p_end IS NULL OR p_end <= p_start OR p_end - p_start > 365 THEN
        RAISE EXCEPTION 'Период проживания должен составлять от 1 до 365 ночей'
            USING ERRCODE = '22023';
    END IF;

    SELECT category_id INTO category_found FROM room WHERE id = p_room_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Номер с ID % не найден', p_room_id USING ERRCODE = 'P0002';
    END IF;

    night := p_start;
    WHILE night < p_end LOOP
        -- Счётчик защищает и от неоднозначных данных, внесённых до миграции.
        SELECT COUNT(*), SUM(price_per_night) INTO matching_tariffs, nightly_price
        FROM tariff
        WHERE category_id = category_found AND valid_from <= night AND night < valid_to;
        IF matching_tariffs = 0 THEN
            RAISE EXCEPTION 'У номера % нет тарифа на %', p_room_id, night;
        ELSIF matching_tariffs > 1 THEN
            RAISE EXCEPTION 'У номера % несколько тарифов на %', p_room_id, night;
        END IF;
        total := total + nightly_price;
        night := night + 1;
    END LOOP;
    RETURN total;
END;
$$;

CREATE FUNCTION booking_total(p_booking_id bigint) RETURNS numeric
LANGUAGE sql STABLE AS $$
    SELECT COALESCE((SELECT SUM(agreed_price) FROM booking_room WHERE booking_id = p_booking_id), 0)
         + COALESCE((SELECT SUM(quantity * unit_price) FROM service_order WHERE booking_id = p_booking_id), 0);
$$;

CREATE FUNCTION booking_paid(p_booking_id bigint) RETURNS numeric
LANGUAGE sql STABLE AS $$
    SELECT COALESCE(SUM(amount), 0)
    FROM payment
    WHERE booking_id = p_booking_id AND status = 'posted';
$$;

CREATE FUNCTION guard_category() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.hotel_id <> OLD.hotel_id THEN
        RAISE EXCEPTION 'Категорию нельзя перенести в другую гостиницу';
    END IF;

    IF NEW.capacity < OLD.capacity THEN
        PERFORM lock_hotel(NEW.hotel_id);
        IF EXISTS (
            SELECT br.id FROM booking_room AS br
            JOIN room AS r ON r.id = br.room_id
            JOIN room_guest AS rg ON rg.booking_room_id = br.id
            WHERE r.category_id = NEW.id
            GROUP BY br.id HAVING COUNT(*) > NEW.capacity
        ) THEN
            RAISE EXCEPTION 'Новая вместимость меньше числа гостей в сохранённой брони';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER room_category_guard BEFORE UPDATE ON room_category
FOR EACH ROW EXECUTE FUNCTION guard_category();

CREATE FUNCTION guard_room() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    room_hotel_id bigint;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.category_id <> OLD.category_id THEN
        RAISE EXCEPTION 'Категория существующего номера закреплена';
    END IF;

    SELECT hotel_id INTO room_hotel_id FROM room_category WHERE id = NEW.category_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Категория номера не найдена' USING ERRCODE = '23503';
    END IF;

    PERFORM lock_hotel(room_hotel_id);
    IF EXISTS (
        SELECT 1 FROM room AS r JOIN room_category AS c ON c.id = r.category_id
        WHERE c.hotel_id = room_hotel_id AND r.room_number = NEW.room_number AND r.id <> NEW.id
    ) THEN
        RAISE EXCEPTION 'В этой гостинице уже есть номер %', NEW.room_number USING ERRCODE = '23505';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER room_guard BEFORE INSERT OR UPDATE ON room
FOR EACH ROW EXECUTE FUNCTION guard_room();

CREATE FUNCTION guard_tariff() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    tariff_hotel_id bigint;
    category_found bigint;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.category_id <> OLD.category_id THEN
        RAISE EXCEPTION 'Тариф нельзя перенести в другую категорию';
    END IF;

    category_found := CASE WHEN TG_OP = 'DELETE' THEN OLD.category_id ELSE NEW.category_id END;
    SELECT hotel_id INTO tariff_hotel_id FROM room_category WHERE id = category_found;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Категория тарифа не найдена' USING ERRCODE = '23503';
    END IF;

    PERFORM lock_hotel(tariff_hotel_id);
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;

    IF EXISTS (
        SELECT 1 FROM tariff AS t
        WHERE t.category_id = NEW.category_id AND t.id <> NEW.id
          AND t.valid_from < NEW.valid_to AND NEW.valid_from < t.valid_to
    ) THEN
        RAISE EXCEPTION 'Период тарифа пересекается с другим тарифом категории';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER tariff_guard BEFORE INSERT OR UPDATE OR DELETE ON tariff
FOR EACH ROW EXECUTE FUNCTION guard_tariff();

CREATE FUNCTION guard_booking() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM lock_hotel(OLD.hotel_id);
        IF OLD.status <> 'cancelled' THEN
            RAISE EXCEPTION 'Удалить можно только отменённую бронь';
        END IF;
        RETURN OLD;
    END IF;

    PERFORM lock_hotel(NEW.hotel_id);
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'confirmed' THEN
            RAISE EXCEPTION 'Новая бронь должна иметь статус confirmed';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.hotel_id <> OLD.hotel_id OR NEW.guest_id <> OLD.guest_id THEN
        RAISE EXCEPTION 'У существующей брони закреплены гостиница и заказчик';
    END IF;
    IF NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;

    IF OLD.status = 'confirmed' AND NEW.status = 'checked_in' THEN
        IF NOT EXISTS (SELECT 1 FROM booking_room WHERE booking_id = OLD.id)
           OR EXISTS (SELECT 1 FROM booking_room WHERE booking_id = OLD.id AND actual_in IS NULL) THEN
            RAISE EXCEPTION 'Для заселения нужны отметки заезда во всех номерах';
        END IF;
    ELSIF OLD.status = 'checked_in' AND NEW.status = 'completed' THEN
        IF EXISTS (SELECT 1 FROM booking_room WHERE booking_id = OLD.id AND actual_out IS NULL) THEN
            RAISE EXCEPTION 'Для завершения нужны отметки выезда во всех номерах';
        END IF;
        IF booking_paid(OLD.id) <> booking_total(OLD.id) THEN
            RAISE EXCEPTION 'Для выезда необходимо полностью оплатить бронь';
        END IF;
    ELSIF OLD.status = 'confirmed' AND NEW.status = 'cancelled' THEN
        IF EXISTS (SELECT 1 FROM booking_room WHERE booking_id = OLD.id AND actual_in IS NOT NULL)
           OR EXISTS (SELECT 1 FROM payment WHERE booking_id = OLD.id AND status IN ('posted', 'pending')) THEN
            RAISE EXCEPTION 'Отменить можно только бронь без заселения и действующих платежей';
        END IF;
    ELSE
        RAISE EXCEPTION 'Переход статуса % → % недопустим', OLD.status, NEW.status;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER booking_guard BEFORE INSERT OR UPDATE OR DELETE ON booking
FOR EACH ROW EXECUTE FUNCTION guard_booking();

CREATE FUNCTION guard_booking_room() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_booking booking%ROWTYPE;
    room_hotel_id bigint;
BEGIN
    IF TG_OP = 'UPDATE' AND (
        NEW.booking_id IS DISTINCT FROM OLD.booking_id OR NEW.room_id IS DISTINCT FROM OLD.room_id
        OR NEW.planned_in IS DISTINCT FROM OLD.planned_in OR NEW.planned_out IS DISTINCT FROM OLD.planned_out
        OR NEW.agreed_price IS DISTINCT FROM OLD.agreed_price
    ) THEN
        RAISE EXCEPTION 'Номер, период и согласованная цена позиции закреплены';
    END IF;

    PERFORM lock_booking_hotel(NEW.booking_id);
    SELECT * INTO STRICT parent_booking FROM booking WHERE id = NEW.booking_id;

    IF TG_OP = 'INSERT' THEN
        IF parent_booking.status <> 'confirmed' OR NEW.actual_in IS NOT NULL OR NEW.actual_out IS NOT NULL THEN
            RAISE EXCEPTION 'Добавить номер можно только в подтверждённую бронь до заезда';
        END IF;

        SELECT c.hotel_id INTO room_hotel_id FROM room AS r
        JOIN room_category AS c ON c.id = r.category_id WHERE r.id = NEW.room_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Номер с ID % не найден', NEW.room_id USING ERRCODE = 'P0002';
        END IF;
        IF room_hotel_id <> parent_booking.hotel_id THEN
            RAISE EXCEPTION 'Номер принадлежит другой гостинице';
        END IF;

        IF EXISTS (
            SELECT 1 FROM booking_room AS br JOIN booking AS b ON b.id = br.booking_id
            WHERE br.room_id = NEW.room_id AND b.status IN ('confirmed', 'checked_in')
              AND br.planned_in < NEW.planned_out AND NEW.planned_in < br.planned_out
        ) THEN
            RAISE EXCEPTION 'Номер % уже занят на выбранные даты', NEW.room_id;
        END IF;
        NEW.agreed_price := room_price(NEW.room_id, NEW.planned_in, NEW.planned_out);
        RETURN NEW;
    END IF;

    IF NEW.actual_in IS DISTINCT FROM OLD.actual_in THEN
        IF OLD.actual_in IS NOT NULL OR NEW.actual_in IS NULL OR parent_booking.status <> 'confirmed'
           OR (NEW.actual_in AT TIME ZONE 'Europe/Moscow')::date < NEW.planned_in
           OR (NEW.actual_in AT TIME ZONE 'Europe/Moscow')::date >= NEW.planned_out THEN
            RAISE EXCEPTION 'Заезд возможен один раз в пределах запланированного периода';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM room_guest WHERE booking_room_id = NEW.id) THEN
            RAISE EXCEPTION 'Добавьте проживающих до заселения';
        END IF;
        IF EXISTS (
            SELECT 1 FROM booking_room
            WHERE room_id = NEW.room_id AND id <> NEW.id AND actual_in IS NOT NULL AND actual_out IS NULL
        ) THEN
            RAISE EXCEPTION 'Из номера ещё не выехали предыдущие гости';
        END IF;
    END IF;

    IF NEW.actual_out IS DISTINCT FROM OLD.actual_out
       AND (OLD.actual_out IS NOT NULL OR NEW.actual_out IS NULL OR parent_booking.status <> 'checked_in') THEN
        RAISE EXCEPTION 'Выезд возможен один раз после заселения';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER booking_room_guard BEFORE INSERT OR UPDATE ON booking_room
FOR EACH ROW EXECUTE FUNCTION guard_booking_room();

CREATE FUNCTION guard_room_guest() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_booking_id bigint;
    category_capacity integer;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Измените размещение гостя отдельным удалением и добавлением';
    END IF;
    SELECT booking_id INTO parent_booking_id FROM booking_room WHERE id = NEW.booking_room_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Позиция брони не найдена' USING ERRCODE = '23503';
    END IF;
    PERFORM lock_booking_hotel(parent_booking_id);
    IF (SELECT status FROM booking WHERE id = parent_booking_id) <> 'confirmed' THEN
        RAISE EXCEPTION 'Добавить гостя можно до заселения';
    END IF;
    SELECT c.capacity INTO category_capacity
    FROM booking_room AS br JOIN room AS r ON r.id = br.room_id
    JOIN room_category AS c ON c.id = r.category_id WHERE br.id = NEW.booking_room_id;
    IF (SELECT COUNT(*) FROM room_guest WHERE booking_room_id = NEW.booking_room_id) >= category_capacity THEN
        RAISE EXCEPTION 'Число проживающих превышает вместимость номера';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER room_guest_guard BEFORE INSERT OR UPDATE ON room_guest
FOR EACH ROW EXECUTE FUNCTION guard_room_guest();

CREATE FUNCTION guard_service() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.hotel_id <> OLD.hotel_id THEN
        RAISE EXCEPTION 'Услугу нельзя перенести в другую гостиницу';
    END IF;
    PERFORM lock_hotel(NEW.hotel_id);
    RETURN NEW;
END;
$$;

CREATE TRIGGER service_guard BEFORE UPDATE ON service
FOR EACH ROW EXECUTE FUNCTION guard_service();

CREATE FUNCTION guard_service_order() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_booking booking%ROWTYPE;
    service_found service%ROWTYPE;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Количество и цена заказа услуги фиксируются при оформлении';
    END IF;
    PERFORM lock_booking_hotel(NEW.booking_id);
    SELECT * INTO STRICT parent_booking FROM booking WHERE id = NEW.booking_id;
    IF parent_booking.status NOT IN ('confirmed', 'checked_in') THEN
        RAISE EXCEPTION 'Услуга доступна только для действующей брони';
    END IF;
    SELECT * INTO service_found FROM service WHERE id = NEW.service_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Услуга не найдена' USING ERRCODE = 'P0002';
    END IF;
    IF service_found.hotel_id <> parent_booking.hotel_id THEN
        RAISE EXCEPTION 'Услуга принадлежит другой гостинице';
    END IF;
    NEW.unit_price := service_found.price;
    RETURN NEW;
END;
$$;

CREATE TRIGGER service_order_guard BEFORE INSERT OR UPDATE ON service_order
FOR EACH ROW EXECUTE FUNCTION guard_service_order();

CREATE FUNCTION guard_payment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' AND OLD.status = 'posted' THEN
        RAISE EXCEPTION 'Проведённый платёж изменять и удалять нельзя';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.booking_id IS DISTINCT FROM OLD.booking_id THEN
        RAISE EXCEPTION 'Платёж нельзя перенести в другую бронь';
    END IF;

    PERFORM lock_booking_hotel(NEW.booking_id);
    IF (SELECT status FROM booking WHERE id = NEW.booking_id) NOT IN ('confirmed', 'checked_in') THEN
        RAISE EXCEPTION 'Платёж доступен только для действующей брони';
    END IF;
    IF NEW.status = 'posted' AND booking_paid(NEW.booking_id) + NEW.amount > booking_total(NEW.booking_id) THEN
        RAISE EXCEPTION 'Платёж превышает остаток к оплате';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER payment_guard BEFORE INSERT OR UPDATE OR DELETE ON payment
FOR EACH ROW EXECUTE FUNCTION guard_payment();

CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_name text NOT NULL,
    operation text NOT NULL CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor text NOT NULL DEFAULT session_user,
    old_data jsonb,
    new_data jsonb
);

CREATE FUNCTION audit_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    INSERT INTO public.audit_log(table_name, operation, old_data, new_data)
    VALUES (TG_TABLE_NAME, TG_OP,
            CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END,
            CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END);
    RETURN NULL;
END;
$$;

CREATE TRIGGER booking_audit AFTER INSERT OR UPDATE OR DELETE ON booking
FOR EACH ROW EXECUTE FUNCTION audit_change();

CREATE TRIGGER payment_audit AFTER INSERT OR UPDATE OR DELETE ON payment
FOR EACH ROW EXECUTE FUNCTION audit_change();

-- Одна функция = одна транзакционная операция для API по лекциям 7 и 10.
-- Вызывающая роль получает право на операцию, а не на запись в таблицы напрямую.
CREATE FUNCTION create_booking(p_hotel_id bigint, p_guest_id bigint, p_rooms jsonb) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    new_booking_id bigint;
    new_position_id bigint;
    room_item jsonb;
    room_id_found bigint;
    start_date date;
    end_date date;
    guest_id_found bigint;
BEGIN
    IF p_hotel_id IS NULL OR p_guest_id IS NULL OR jsonb_typeof(p_rooms) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Укажите гостиницу, заказчика и список номеров' USING ERRCODE = '22023';
    END IF;
    IF jsonb_array_length(p_rooms) NOT BETWEEN 1 AND 20 THEN
        RAISE EXCEPTION 'В бронировании должно быть от 1 до 20 номеров' USING ERRCODE = '22023';
    END IF;

    PERFORM lock_hotel(p_hotel_id);
    PERFORM id FROM guest WHERE id = p_guest_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Заказчик с ID % не найден', p_guest_id USING ERRCODE = 'P0002';
    END IF;

    INSERT INTO booking(hotel_id, guest_id) VALUES (p_hotel_id, p_guest_id)
    RETURNING id INTO new_booking_id;

    FOR room_item IN SELECT value FROM jsonb_array_elements(p_rooms) LOOP
        room_id_found := (room_item ->> 'room_id')::bigint;
        start_date := (room_item ->> 'planned_in')::date;
        end_date := (room_item ->> 'planned_out')::date;
        IF room_id_found IS NULL OR start_date IS NULL OR end_date IS NULL
           OR jsonb_typeof(room_item -> 'guest_ids') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Для каждой позиции нужны номер, даты и список проживающих'
                USING ERRCODE = '22023';
        END IF;
        IF jsonb_array_length(room_item -> 'guest_ids') = 0 THEN
            RAISE EXCEPTION 'Для каждого номера нужен хотя бы один проживающий'
                USING ERRCODE = '22023';
        END IF;

        -- BEFORE-триггер подставляет согласованную цену из тарифов.
        INSERT INTO booking_room(booking_id, room_id, planned_in, planned_out)
        VALUES (new_booking_id, room_id_found, start_date, end_date)
        RETURNING id INTO new_position_id;

        FOR guest_id_found IN SELECT value::bigint FROM jsonb_array_elements_text(room_item -> 'guest_ids') LOOP
            INSERT INTO room_guest(booking_room_id, guest_id) VALUES (new_position_id, guest_id_found);
        END LOOP;
    END LOOP;

    -- Заезд оформляется одновременно для всех позиций брони.
    IF (SELECT MAX(planned_in) >= MIN(planned_out) FROM booking_room WHERE booking_id = new_booking_id) THEN
        RAISE EXCEPTION 'У номеров одной брони должен быть общий день заселения' USING ERRCODE = '22023';
    END IF;
    RETURN new_booking_id;
EXCEPTION
    WHEN invalid_text_representation OR invalid_datetime_format OR datetime_field_overflow THEN
        RAISE EXCEPTION 'Некорректный формат идентификатора или даты' USING ERRCODE = '22023';
END;
$$;

CREATE FUNCTION booking_check_in(p_booking_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    current_status text;
    check_in_time timestamptz;
BEGIN
    PERFORM lock_booking_hotel(p_booking_id);
    SELECT status INTO STRICT current_status FROM booking WHERE id = p_booking_id;
    IF current_status = 'checked_in' THEN
        RETURN;
    END IF;
    IF current_status <> 'confirmed' THEN
        RAISE EXCEPTION 'Заселение возможно только по подтверждённой брони';
    END IF;
    check_in_time := clock_timestamp();
    UPDATE booking_room SET actual_in = check_in_time WHERE booking_id = p_booking_id;
    UPDATE booking SET status = 'checked_in' WHERE id = p_booking_id;
END;
$$;

CREATE FUNCTION booking_check_out(p_booking_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    current_status text;
    check_out_time timestamptz;
BEGIN
    PERFORM lock_booking_hotel(p_booking_id);
    SELECT status INTO STRICT current_status FROM booking WHERE id = p_booking_id;
    IF current_status = 'completed' THEN
        RETURN;
    END IF;
    IF current_status <> 'checked_in' THEN
        RAISE EXCEPTION 'Выезд возможен только после заселения';
    END IF;
    check_out_time := clock_timestamp();
    UPDATE booking_room SET actual_out = check_out_time WHERE booking_id = p_booking_id;
    -- При неоплаченном остатке ошибка триггера откатывает и отметки выезда.
    UPDATE booking SET status = 'completed' WHERE id = p_booking_id;
END;
$$;

CREATE FUNCTION booking_cancel(p_booking_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    current_status text;
BEGIN
    PERFORM lock_booking_hotel(p_booking_id);
    SELECT status INTO STRICT current_status FROM booking WHERE id = p_booking_id;
    IF current_status = 'cancelled' THEN
        RETURN;
    END IF;
    IF current_status <> 'confirmed' THEN
        RAISE EXCEPTION 'Заселённую или завершённую бронь отменить нельзя';
    END IF;
    UPDATE payment SET status = 'failed' WHERE booking_id = p_booking_id AND status = 'pending';
    UPDATE booking SET status = 'cancelled' WHERE id = p_booking_id;
END;
$$;

CREATE FUNCTION booking_delete(p_booking_id bigint) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM lock_booking_hotel(p_booking_id);
    IF EXISTS (SELECT 1 FROM payment WHERE booking_id = p_booking_id) THEN
        RAISE EXCEPTION 'Бронь с сохранённой историей платежей удалять нельзя';
    END IF;
    DELETE FROM booking WHERE id = p_booking_id;
END;
$$;

CREATE FUNCTION booking_add_service(p_booking_id bigint, p_service_id bigint, p_quantity integer) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    new_order_id bigint;
BEGIN
    PERFORM lock_booking_hotel(p_booking_id);
    INSERT INTO service_order(booking_id, service_id, quantity)
    VALUES (p_booking_id, p_service_id, p_quantity)
    RETURNING id INTO new_order_id;
    RETURN new_order_id;
END;
$$;

CREATE FUNCTION booking_record_payment(p_booking_id bigint, p_amount numeric, p_method text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    new_payment_id bigint;
BEGIN
    PERFORM lock_booking_hotel(p_booking_id);
    INSERT INTO payment(booking_id, amount, method, status, paid_at)
    VALUES (p_booking_id, p_amount, p_method, 'posted', clock_timestamp())
    RETURNING id INTO new_payment_id;
    RETURN new_payment_id;
END;
$$;
