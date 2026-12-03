"""Примеры тарифа из ТЗ Smart Parking (15 мин бесплатно, далее 100 ₸ за каждый начатый час)."""
import unittest

from domain.tariff import tariff

MIN = 60_000


class TzExamples(unittest.TestCase):
    def test_examples_from_spec(self):
        for minutes, kzt in ((15, 0), (16, 100), (75, 100), (76, 200), (135, 200), (185, 300)):
            with self.subTest(minutes=minutes):
                self.assertEqual(tariff(minutes * MIN).amount_kzt, kzt)

    def test_boundaries_to_the_millisecond(self):
        self.assertEqual(tariff(15 * MIN + 1).amount_kzt, 100)
        self.assertEqual(tariff(75 * MIN + 1).amount_kzt, 200)
        self.assertEqual(tariff(0).amount_kzt, 0)
