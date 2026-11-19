CREATE TABLE hotel (
	id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
	name text NOT NULL CHECK (btrim(name) <> ''),
	city text NOT NULL CHECK (btrim(city) <> ''),
	street text NOT NULL CHECK (btrim(street) <> ''),
	house_number text NOT NULL CHECK (btrim(house_number) <> ''),
	phone text NOT NULL CHECK (btrim(phone) <> '')
);

CREATE TABLE room_category (
	id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
	hotel_id bigint NOT NULL REFERENCES hotel(id) ON DELETE RESTRICT,
	name text NOT NULL CHECK (btrim(name) <> ''),
	capacity integer NOT NULL CHECK (capacity > 0),
	UNIQUE (hotel_id, name)
);

CREATE TABLE room (
	id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
	category_id bigint NOT NULL REFERENCES room_category(id) ON DELETE RESTRICT,
	room_number text NOT NULL CHECK (btrim(room_number) <> ''),
	floor integer NOT NULL
);

CREATE TABLE tariff (
	id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
	category_id bigint NOT NULL REFERENCES room_category(id) ON DELETE RESTRICT,
	valid_from date NOT NULL,
	valid_to date NOT NULL,
	price_per_night numeric(10,2) NOT NULL CHECK (price_per_night > 0),
	CHECK (valid_to > valid_from)
);

CREATE TABLE guest (
	id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
	full_name text NOT NULL CHECK (btrim(full_name) <> ''),
	phone text CHECK (btrim(phone) <> ''),
	email text CHECK (btrim(email) <> ''),
	CHECK (phone IS NOT NULL OR email IS NOT NULL)
);

CREATE TABLE booking (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    hotel_id bigint NOT NULL REFERENCES hotel(id) ON DELETE RESTRICT,
    guest_id bigint NOT NULL REFERENCES guest(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'confirmed'
        CHECK (status IN ('confirmed', 'checked_in', 'completed', 'cancelled'))
);

ALTER TABLE guest
    ADD CONSTRAINT guest_name_phone_key UNIQUE (full_name, phone),
    ADD CONSTRAINT guest_name_email_key UNIQUE (full_name, email);

CREATE TABLE booking_room (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    booking_id bigint NOT NULL REFERENCES booking(id) ON DELETE CASCADE,
    room_id bigint NOT NULL REFERENCES room(id) ON DELETE RESTRICT,
    planned_in date NOT NULL,
    planned_out date NOT NULL,
    agreed_price numeric(10, 2) NOT NULL CHECK (agreed_price >= 0),
    actual_in timestamptz,
    actual_out timestamptz,
    UNIQUE (booking_id, room_id),
    CHECK (planned_out > planned_in),
    CHECK (
        actual_out IS NULL
        OR (actual_in IS NOT NULL AND actual_out >= actual_in)
    )
);

CREATE TABLE room_guest (
    booking_room_id bigint NOT NULL REFERENCES booking_room(id) ON DELETE CASCADE,
    guest_id bigint NOT NULL REFERENCES guest(id) ON DELETE RESTRICT,
    PRIMARY KEY (booking_room_id, guest_id)
);

CREATE TABLE payment (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    booking_id bigint NOT NULL REFERENCES booking(id) ON DELETE RESTRICT,
    amount numeric(10, 2) NOT NULL CHECK (amount > 0),
    method text NOT NULL CHECK (method IN ('cash', 'card', 'transfer')),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'posted', 'failed')),
    paid_at timestamptz,
    CHECK (
        (status = 'posted' AND paid_at IS NOT NULL)
        OR (status IN ('pending', 'failed') AND paid_at IS NULL)
    )
);

CREATE TABLE service (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    hotel_id bigint NOT NULL REFERENCES hotel(id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (btrim(name) <> ''),
    price numeric(10, 2) NOT NULL CHECK (price >= 0),
    UNIQUE (hotel_id, name)
);

CREATE TABLE service_order (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    booking_id bigint NOT NULL REFERENCES booking(id) ON DELETE CASCADE,
    service_id bigint NOT NULL REFERENCES service(id) ON DELETE RESTRICT,
    quantity integer NOT NULL CHECK (quantity > 0),
    unit_price numeric(10, 2) NOT NULL CHECK (unit_price >= 0),
    ordered_at timestamptz NOT NULL DEFAULT now()
);
