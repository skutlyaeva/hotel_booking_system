import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.main import app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.today = datetime.now(ZoneInfo("Europe/Moscow")).date()

    def post(self, url, body=None, expected=201):
        response = self.client.post(url, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def get(self, url, **parameters):
        response = self.client.get(url, params=parameters)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def sample(self):
        suffix = uuid4().hex[:8]
        hotel = self.post("/hotels", dict(
            name=f"Учебная гостиница {suffix}", city="Казань", street="Учебная",
            house_number="10А", phone="+70000000000",
        ))
        category = self.post("/categories", dict(hotel_id=hotel["id"], name="Стандарт", capacity=2))
        rooms = [self.post("/rooms", dict(category_id=category["id"], room_number=number, floor=2))
                 for number in ("201", "202")]
        self.post("/tariffs", dict(
            category_id=category["id"], valid_from=self.today.isoformat(),
            valid_to=(self.today + timedelta(days=30)).isoformat(), price_per_night="3500.00",
        ))
        guests = [self.post("/guests", dict(full_name=f"Гость {index} {suffix}", phone="+70000000001"))
                  for index in range(3)]
        service = self.post("/services", dict(hotel_id=hotel["id"], name="Завтрак", price="800.00"))
        return hotel, rooms, guests, service

    def booking_request(self, hotel, rooms, guests):
        return dict(
            hotel_id=hotel["id"], guest_id=guests[0]["id"],
            rooms=[dict(room_id=room["id"], planned_in=self.today.isoformat(),
                        planned_out=(self.today + timedelta(days=2)).isoformat(),
                        guest_ids=[guests[index]["id"]])
                   for index, room in enumerate(rooms)],
        )

    def test_connections_ui_docs_and_catalog_crud(self):
        self.assertEqual(self.get("/health")["status"], "ok")
        openapi = self.get("/openapi.json")
        self.assertIn("/bookings", openapi["paths"])
        self.assertEqual(self.client.get("/docs").status_code, 200)
        name = f"Учебный гость {uuid4().hex[:8]}"
        first = self.post("/guests", dict(full_name=name + " первый", phone="+70000000002"))
        second = self.post("/guests", dict(full_name=name + " второй", phone="+70000000002"))
        self.assertEqual(self.get("/guests", q=name, order="desc", limit=1, offset=1)[0]["id"], first["id"])
        changed = self.client.put(f"/guests/{second['id']}", json=dict(full_name=name, phone="+70000000002"))
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.get(f"/guests/{second['id']}")["full_name"], name)
        self.assertEqual(self.client.delete(f"/guests/{second['id']}").status_code, 200)
        self.assertEqual(self.client.get(f"/guests/{second['id']}").status_code, 404)
        self.assertEqual(self.client.post("/guests", json=dict(full_name=name)).status_code, 422)

    def test_booking_with_services_payment_and_checkout(self):
        hotel, rooms, guests, service = self.sample()
        booking = self.post("/bookings", self.booking_request(hotel, rooms, guests))
        booking_id = booking["id"]
        self.assertEqual(booking["status"], "confirmed")
        self.assertEqual(len(booking["rooms"]), 2)
        self.assertEqual(Decimal(str(booking["balance"]["rooms_total"])), Decimal("14000.00"))
        checked_in = self.post(f"/bookings/{booking_id}/check-in", expected=200)
        self.assertEqual(checked_in["status"], "checked_in")
        self.assertTrue(all(room["actual_in"] for room in checked_in["rooms"]))
        order = self.post(f"/bookings/{booking_id}/services", dict(service_id=service["id"], quantity=2))
        self.assertEqual(Decimal(str(order["unit_price"])), Decimal("800.00"))
        self.post(f"/bookings/{booking_id}/payments", dict(amount="3000", method="card"))
        self.post(f"/bookings/{booking_id}/check-out", expected=409)
        self.assertTrue(all(room["actual_out"] is None for room in self.get(f"/bookings/{booking_id}")["rooms"]))
        self.post(f"/bookings/{booking_id}/payments", dict(amount="12601", method="cash"), expected=409)
        self.post(f"/bookings/{booking_id}/payments", dict(amount="12600", method="cash"))
        completed = self.post(f"/bookings/{booking_id}/check-out", expected=200)
        self.assertEqual(completed["status"], "completed")
        self.assertTrue(all(room["actual_out"] for room in completed["rooms"]))
        self.assertEqual(Decimal(str(completed["balance"]["amount_due"])), Decimal("0.00"))

    def test_overlap_cancel_and_reuse(self):
        hotel, rooms, guests, _ = self.sample()
        body = self.booking_request(hotel, rooms[:1], guests)
        requested = body["rooms"][0]
        filters = dict(start=requested["planned_in"], end=requested["planned_out"], hotel_id=hotel["id"])
        self.assertEqual(len(self.get("/available-rooms", **filters)), 2)
        booking = self.post("/bookings", body)
        self.assertEqual(len(self.get("/available-rooms", **filters)), 1)
        self.post("/bookings", body, expected=409)
        cancelled = self.post(f"/bookings/{booking['id']}/cancel", expected=200)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(len(self.get("/available-rooms", **filters)), 2)
        self.assertEqual(self.client.delete(f"/bookings/{booking['id']}").status_code, 200)
        self.post("/bookings", body)

    def test_failed_second_position_rolls_back_first(self):
        hotel, rooms, guests, _ = self.sample()
        body = self.booking_request(hotel, rooms, guests)
        body["rooms"][1]["guest_ids"] = [guest["id"] for guest in guests]
        self.post("/bookings", body, expected=409)
        self.assertEqual(self.get("/bookings", hotel_id=hotel["id"]), [])
        # Успешная вставка в первый номер доказывает, что его интервал не остался занят.
        self.post("/bookings", self.booking_request(hotel, rooms[:1], guests))

    def test_report_values_and_refresh(self):
        hotel, rooms, guests, service = self.sample()
        first = self.post("/bookings", self.booking_request(hotel, rooms[:1], guests))
        second_request = self.booking_request(hotel, rooms[1:], guests)
        second_request["rooms"][0]["guest_ids"] = [guests[1]["id"]]
        second = self.post("/bookings", second_request)
        self.post(f"/bookings/{first['id']}/services", dict(service_id=service["id"], quantity=2))
        self.post(f"/bookings/{first['id']}/payments", dict(amount="3000", method="card"))
        self.assertEqual(len(self.get("/reports")), 8)
        self.assertEqual(self.client.get("/reports/9").status_code, 404)
        reports = {number: self.get(f"/reports/{number}", limit=100) for number in range(1, 9)}

        balances = {row["booking_id"]: row for row in reports[3]}
        self.assertEqual(Decimal(str(balances[first["id"]]["amount_due"])), Decimal("5600.00"))
        self.assertEqual(Decimal(str(balances[second["id"]]["amount_due"])), Decimal("7000.00"))

        repeat = next(row for row in reports[4] if row["guest_id"] == guests[0]["id"])
        self.assertEqual(repeat["booking_count"], 2)

        demand = next(row for row in reports[5] if row["hotel_name"] == hotel["name"])
        self.assertEqual(demand["total_quantity"], 2)
        self.assertEqual(Decimal(str(demand["charged_amount"])), Decimal("1600.00"))

        receipts = next(row for row in reports[7] if row["hotel_name"] == hotel["name"])
        self.assertEqual(receipts["payment_count"], 1)
        self.assertEqual(Decimal(str(receipts["receipts"])), Decimal("3000.00"))
        self.post("/reports/refresh", expected=200)
        saved = self.get("/statistics/daily-receipts", limit=100)
        saved_day = next(row for row in saved if row["hotel_id"] == hotel["id"])
        self.assertEqual(Decimal(str(saved_day["receipts"])), Decimal("3000.00"))
