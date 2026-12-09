import unittest

from scripts.manage import connect_admin
from scripts.seed import seed


def counts(connection):
    return connection.execute('''SELECT (SELECT count(*) FROM booking) AS bookings,
        (SELECT count(*) FROM booking_room) AS positions, (SELECT count(*) FROM room_guest) AS occupants,
        (SELECT count(*) FROM payment) AS payments, (SELECT count(*) FROM service_order) AS services''').fetchone()


class SeedTests(unittest.TestCase):
    def test_seed_size_states_and_repeat(self):
        with connect_admin() as connection:
            before = counts(connection)
            seed(connection)
            after = counts(connection)
            difference = {name: after[name] - before[name] for name in before}
            self.assertEqual(difference['bookings'], 432)
            self.assertGreaterEqual(sum(difference.values()), 1000)
            statuses = {row['status'] for row in connection.execute("""SELECT DISTINCT b.status FROM booking b
                JOIN guest g ON g.id=b.guest_id WHERE g.email LIKE 'hotel-demo-%@example.test'""")}
            self.assertEqual(statuses, {'confirmed', 'checked_in', 'completed', 'cancelled'})
            seed(connection)
            self.assertEqual(after, counts(connection))
            print(f'Начальное наполнение по операционным таблицам: {difference}', flush=True)
