"""
Katalog serializer validatsiyasi uchun unit testlar.

Ishga tushirish:
    python manage.py test upload_catalog_app --settings=seismo_project.settings_test

Eslatma: Catalog modeli `managed = False` (jadval MySQL'da qo'lda yaratilgan).
Test bazasida `catalog` jadvalini app_magnitka migratsiyasi ochadi.
"""

import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from rest_framework import serializers
from rest_framework.test import APIClient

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


class CatalogSearchTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="qidiruv", password="x")
        self.client = APIClient()
        self.client.force_authenticate(user)
        for day in (1, 2, 3):
            Catalog.objects.create(Event_date=datetime.date(2026, 3, day), Event_time=datetime.time(1),
                                   Latitude=41, Longitude=71, Depth=10, Mb=5, Epicenter="x")

    def _get(self, **params):
        return self.client.get(reverse("catalog:catalog_list"), params)

    def test_bad_dates_return_400(self):
        for params in ({"start_date": "abc"}, {"end_date": "2026-02-31"},
                       {"start_date": "2026-03-03", "end_date": "2026-03-01"}):
            self.assertEqual(self._get(**params).status_code, 400, params)

    def test_range_includes_both_ends(self):
        data = self._get(start_date="2026-03-02", end_date="2026-03-03").json()
        self.assertEqual(data["count"], 2)

    def test_pages_cover_everything_once(self):
        with mock.patch.object(views, "PAGE_SIZE", 2):
            pages = [self._get(start_date="2026-01-01", page=p).json() for p in (1, 2)]
            last = self._get(start_date="2026-01-01", page=99).json()
        self.assertEqual([r["Event_date"] for p in pages for r in p["records"]],
                         ["2026-03-03", "2026-03-02", "2026-03-01"])
        self.assertEqual([(p["count"], p["page"], p["pages"]) for p in pages], [(3, 1, 2), (3, 2, 2)])
        self.assertEqual(last["page"], 2)

    def test_empty_dates_mean_no_filter(self):
        data = self._get(start_date="", end_date="").json()
        self.assertEqual((data["count"], data["filtered"]), (3, False))
