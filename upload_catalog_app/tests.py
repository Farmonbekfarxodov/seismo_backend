"""
Katalog serializer validatsiyasi uchun unit testlar.

Ishga tushirish:
    python manage.py test upload_catalog_app --settings=seismo_project.settings_test

Eslatma: Catalog modeli `managed = False` (jadval MySQL'da qo'lda yaratilgan).
Test bazasida `catalog` jadvalini app_magnitka migratsiyasi ochadi.
"""

import datetime
from unittest import mock

from django.test import SimpleTestCase, TestCase
from rest_framework import serializers

from . import views
from .models import Catalog
from .serializers import ManualEntrySerializer


class ManualEntryValidatorTests(SimpleTestCase):
    def setUp(self):
        self.s = ManualEntrySerializer()

    # --- Latitude ---
    def test_valid_latitude_passes(self):
        self.assertEqual(self.s.validate_Latitude(41.3), 41.3)

    def test_latitude_above_90_rejected(self):
        with self.assertRaises(serializers.ValidationError):
            self.s.validate_Latitude(91)

    def test_latitude_below_minus_90_rejected(self):
        with self.assertRaises(serializers.ValidationError):
            self.s.validate_Latitude(-90.5)

    def test_latitude_boundaries_allowed(self):
        self.assertEqual(self.s.validate_Latitude(90), 90)
        self.assertEqual(self.s.validate_Latitude(-90), -90)

    # --- Longitude ---
    def test_valid_longitude_passes(self):
        self.assertEqual(self.s.validate_Longitude(69.24), 69.24)

    def test_longitude_out_of_range_rejected(self):
        with self.assertRaises(serializers.ValidationError):
            self.s.validate_Longitude(181)
        with self.assertRaises(serializers.ValidationError):
            self.s.validate_Longitude(-180.1)

    # --- Depth ---
    def test_negative_depth_rejected(self):
        with self.assertRaises(serializers.ValidationError):
            self.s.validate_Depth(-1)

    def test_zero_depth_allowed(self):
        self.assertEqual(self.s.validate_Depth(0), 0)

    # --- Mb ---
    def test_negative_magnitude_rejected(self):
        with self.assertRaises(serializers.ValidationError):
            self.s.validate_Mb(-0.5)

    def test_valid_magnitude_passes(self):
        self.assertEqual(self.s.validate_Mb(4.2), 4.2)


def _item(date, time="05:00:00", **extra):
    return {"date": date, "time": time, "latitude": "40", "longitude": "70",
            "depth": "10", "magnitude": "4.5", "epicenter": "x", **extra}


class CatalogUploadTests(TestCase):
    def setUp(self):
        Catalog.objects.create(Event_date=datetime.date(2026, 3, 2), Event_time=datetime.time(1),
                               Latitude=41, Longitude=71, Depth=10, Mb=5, Epicenter="x")

    def _save(self, *items):
        return views.save_data_to_db(list(items), views._load_from_date())

    def test_late_quake_is_added_once(self):
        self.assertEqual(self._save(_item("20.02.2026")), (1, 0))
        self.assertEqual(self._save(_item("20.02.2026")), (0, 0))

    def test_older_than_lookback_is_not_loaded(self):
        self.assertEqual(self._save(_item("01.12.2025")), (0, 0))

    def test_incomplete_records_do_not_stop_others(self):
        result = self._save(
            _item("03.03.2026"), _item("04.03.2026", depth=None), _item("02.03.2026", time=None),
            _item("05.03.2026", magnitude=""), _item("06.03.2026"))
        self.assertEqual(result, (2, 3))
        self.assertEqual(Catalog.objects.count(), 3)

    def test_same_quake_seconds_apart_is_skipped(self):
        item = _item("02.03.2026", "01:00:30", latitude="41.1", longitude="71")
        self.assertEqual(self._save(item), (0, 0))


class CatalogFetchTests(SimpleTestCase):
    def _fetch(self, pages, since):
        def get(url, params, timeout):
            n = params["page"]
            response = mock.Mock()
            response.json.return_value = {"result": {
                "data": pages[n - 1], "next_page_url": "x" if n < len(pages) else None}}
            return response
        with mock.patch.object(views.requests, "get", side_effect=get) as m:
            return len(views.fetch_data_from_api({"per_page": 50}, since)), m.call_count

    def test_stops_at_old_page(self):
        pages = [[_item("02.03.2026")], [_item("20.12.2025"), _item("01.12.2025")], [_item("01.11.2025")]]
        self.assertEqual(self._fetch(pages, datetime.date(2026, 1, 1)), (3, 2))
        self.assertEqual(self._fetch(pages, None), (4, 3))

    def test_unsorted_pages_are_read_to_the_end(self):
        pages = [[_item("01.11.2025"), _item("20.12.2025")], [_item("02.03.2026")]]
        self.assertEqual(self._fetch(pages, datetime.date(2026, 1, 1)), (3, 2))
