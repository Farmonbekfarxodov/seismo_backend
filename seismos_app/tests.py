"""
SeriesRequestSerializer validatsiyasi uchun unit testlar.

Ishga tushirish:
    python manage.py test seismos_app --settings=seismo_project.settings_test
"""

from unittest.mock import Mock

from django.test import SimpleTestCase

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


class LoadDailyValuesTests(SimpleTestCase):
    """Quduq grafiklari sahifasi uchun kunlik qiymatlar (bazasiz)."""

    def _load(self, rows):
        from .api_views import _load_daily_values

        conn = Mock()
        conn.execute.return_value.fetchall.return_value = rows
        return _load_daily_values(conn, "1")

    def test_zeros_are_kept_and_dates_sorted(self):
        out = self._load([("2025-01-03", 5.0), ("2025-01-01", 0), ("2025-01-02", "1.5")])
        self.assertEqual(out["dates"], ["2025-01-01", "2025-01-02", "2025-01-03"])
        self.assertEqual(out["values"], [0.0, 1.5, 5.0])

    def test_same_day_uses_median_of_nonzero(self):
        out = self._load([
            ("2025-01-01 08:00:00", 0), ("2025-01-01 12:00:00", 2), ("2025-01-01 18:00:00", 4),
        ])
        self.assertEqual(out, {"dates": ["2025-01-01"], "values": [3.0]})

    def test_no_usable_rows_returns_none(self):
        self.assertIsNone(self._load([]))
        self.assertIsNone(self._load([("2025-01-01", "abc")]))
