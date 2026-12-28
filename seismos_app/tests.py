"""
SeriesRequestSerializer validatsiyasi uchun unit testlar.

Ishga tushirish:
    python manage.py test seismos_app --settings=seismo_project.settings_test
"""

from unittest import mock

import pandas as pd
from django.test import SimpleTestCase, TestCase

from . import api_views
from .serializers import SeriesRequestSerializer


class SeriesRequestSerializerTests(SimpleTestCase):
    def test_minimal_valid_request_gets_defaults(self):
        s = SeriesRequestSerializer(data={"selected_keys": ["Stansiya | Skv-1"]})
        self.assertTrue(s.is_valid(), s.errors)
        v = s.validated_data
        self.assertEqual(v["min_mag"], 4.0)
        self.assertEqual(v["min_mlgr"], 2.5)
        self.assertEqual(v["sigma"], 1.0)
        self.assertEqual(v["filter_mode"], "mlgr")
        self.assertIsNone(v["segment_years"])
        self.assertIsNone(v["median_window"])

    def test_empty_keys_rejected(self):
        s = SeriesRequestSerializer(data={"selected_keys": []})
        self.assertFalse(s.is_valid())

    def test_missing_keys_rejected(self):
        s = SeriesRequestSerializer(data={})
        self.assertFalse(s.is_valid())

    def test_invalid_filter_mode_rejected(self):
        s = SeriesRequestSerializer(
            data={"selected_keys": ["A | B"], "filter_mode": "xyz"}
        )
        self.assertFalse(s.is_valid())

    def test_end_before_start_rejected(self):
        s = SeriesRequestSerializer(data={
            "selected_keys": ["A | B"],
            "start_date": "2025-01-01", "end_date": "2024-01-01",
        })
        self.assertFalse(s.is_valid())

    def test_non_numeric_sigma_rejected(self):
        s = SeriesRequestSerializer(
            data={"selected_keys": ["A | B"], "sigma": "abc"}
        )
        self.assertFalse(s.is_valid())

    def test_negative_segment_years_rejected(self):
        s = SeriesRequestSerializer(
            data={"selected_keys": ["A | B"], "segment_years": -2}
        )
        self.assertFalse(s.is_valid())


class SeriesEndDateTests(SimpleTestCase):
    def test_last_day_is_included(self):
        conn = mock.Mock()
        conn.execute.return_value.fetchall.return_value = [
            (pd.Timestamp(2026, 3, d, 8, 30), float(d)) for d in range(7, 13)]
        series = api_views._load_series(
            conn, "101", pd.Timestamp("2026-03-08"), pd.Timestamp("2026-03-10"), None)
        self.assertEqual(series["dates"], ["2026-03-08", "2026-03-09", "2026-03-10"])


class SeriesMapTests(TestCase):
    """/seismos/api/series/ — xarita, grafik va kesh."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.core.cache import cache
        from rest_framework.test import APIClient
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user("u", password="x"))
        for day in ("2026-03-02", "2026-03-07"):
            self._quake(day)

    def _quake(self, day):
        from upload_catalog_app.models import Catalog
        Catalog.objects.create(Event_date=day, Event_time="01:00:00", Latitude=40.9,
                               Longitude=71.6, Depth=10, Mb=5, Epicenter="x")

    def _counts(self):
        engine = mock.MagicMock()
        engine.connect.return_value.execute.return_value.fetchall.return_value = [
            (pd.Timestamp(2026, 3, d), float(d)) for d in range(1, 11)]
        with mock.patch.object(api_views, "get_db_engine", return_value=engine), \
                mock.patch.object(api_views, "fetch_data", return_value=(
                    {"S | W": {"He": "101"}, "S | V": {"He": "102"}},
                    {"W": (40.9, 71.4), "V": (40.8, 71.5)})):
            data = self.client.post("/seismos/api/series/", {
                "selected_keys": ["S | W", "S | V"], "selected_params": ["He"],
                "start_date": "2026-03-01", "end_date": "2026-03-10"}, format="json").data
        return len(data["series"][0]["earthquakes"]), len(data["map"]["earthquakes"])

    def test_quakes_at_same_place_are_all_on_map(self):
        self.assertEqual(self._counts(), (2, 2))

    def test_new_quake_is_visible_immediately(self):
        self._counts()
        resp = self.client.post("/catalog-list/manual-entry/", {
            "event_date": "2026-03-09", "event_time": "02:00:00", "latitude": 40.9,
            "longitude": 71.7, "depth": 10, "magnitude": 6, "epicenter": "x"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(self._counts(), (3, 3))
