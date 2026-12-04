from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_BIGINT = 9_223_372_036_854_775_807
MAX_INTEGER = 2_147_483_647
Id = Annotated[int, Field(gt=0, le=MAX_BIGINT)]
Name = Annotated[str, Field(min_length=1, max_length=250)]
Contact = Annotated[str, Field(min_length=1, max_length=254)]
PositiveInt = Annotated[int, Field(gt=0, le=MAX_INTEGER)]
Money = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
PositiveMoney = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]
BookingStatus = Literal["confirmed", "checked_in", "completed", "cancelled"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Hotel(Input):
    name: Name
    city: Name
    street: Name
    house_number: Name
    phone: Contact


class Category(Input):
    hotel_id: Id
    name: Name
    capacity: PositiveInt


class Room(Input):
    category_id: Id
    room_number: Name
    floor: Annotated[int, Field(ge=-MAX_INTEGER - 1, le=MAX_INTEGER)]


class Tariff(Input):
    category_id: Id
    valid_from: date
    valid_to: date
    price_per_night: PositiveMoney

    @model_validator(mode="after")
    def valid_dates(self):
        if self.valid_to <= self.valid_from:
            raise ValueError("Конец тарифа должен быть позже начала")
        return self


class Guest(Input):
    full_name: Name
    phone: Contact | None = None
    email: Contact | None = None

    @model_validator(mode="after")
    def has_contact(self):
        if self.phone is None and self.email is None:
            raise ValueError("Укажите телефон или электронную почту")
        return self


class Service(Input):
    hotel_id: Id
    name: Name
    price: Money


class BookingRoom(Input):
    room_id: Id
    planned_in: date
    planned_out: date
    guest_ids: Annotated[list[Id], Field(min_length=1)]

    @model_validator(mode="after")
    def valid_period_and_guests(self):
        if self.planned_out <= self.planned_in:
            raise ValueError("Выезд должен быть позже заезда")
        if len(set(self.guest_ids)) != len(self.guest_ids):
            raise ValueError("В позиции брони указан повторяющийся гость")
        return self


class Booking(Input):
    hotel_id: Id
    guest_id: Id
    rooms: Annotated[list[BookingRoom], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def unique_rooms(self):
        if len({room.room_id for room in self.rooms}) != len(self.rooms):
            raise ValueError("В брони указан повторяющийся номер")
        return self


class ServiceOrder(Input):
    service_id: Id
    quantity: PositiveInt = 1


class Payment(Input):
    amount: PositiveMoney
    method: Literal["cash", "card", "transfer"]
