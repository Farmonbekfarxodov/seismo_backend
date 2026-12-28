"""
detect_anomalies_in_data algoritmi uchun unit testlar.

Ishga tushirish:
    python manage.py test app_anomaly --settings=seismo_project.settings_test
"""

from unittest import mock

import pandas as pd
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from . import api_views, views
from .api_views import _anomaly_segments
from .models import AnomalyRecord
from .views import daily_median, detect_anomalies_in_data


def make_df(values, start="2026-01-01"):
    dates = pd.date_range(start=start, periods=len(values), freq="D")
    return pd.DataFrame({"date": dates, "value": values})


class DetectAnomaliesTests(SimpleTestCase):
    def test_empty_dataframe_returns_empty_list(self):
        self.assertEqual(detect_anomalies_in_data(pd.DataFrame()), [])

    def test_too_few_rows_returns_empty_list(self):
        df = make_df([1, 2, 3, 4])  # < 5 qator
        self.assertEqual(detect_anomalies_in_data(df), [])

    def test_no_anomalies_in_flat_data(self):
        # Deyarli o'zgarmas ma'lumot — sigma chegarasidan chiqish yo'q
        df = make_df([10.0, 10.1, 9.9, 10.0, 10.05, 9.95, 10.0, 10.1, 9.9, 10.0])
        anomalies = detect_anomalies_in_data(df, sigma=2.0, min_duration_days=1)
        self.assertEqual(anomalies, [])

    def test_single_spike_detected_with_min_duration_1(self):
        # 20 ta normal qiymat orasida bitta keskin sakrash
        values = [10.0] * 10 + [100.0] + [10.0] * 10
        # Bir xil qiymatlar std=0 bermasligi uchun ozgina shovqin
        values = [v + (i % 3) * 0.01 for i, v in enumerate(values)]
        df = make_df(values)
        anomalies = detect_anomalies_in_data(df, sigma=2.0, min_duration_days=1)
        self.assertEqual(len(anomalies), 1)
        self.assertEqual(anomalies[0]["count"], 1)

    def test_short_anomaly_filtered_by_min_duration(self):
        # Xuddi shu sakrash, lekin min_duration=3 — 1 ta qiymat yetmaydi
        values = [10.0] * 10 + [100.0] + [10.0] * 10
        values = [v + (i % 3) * 0.01 for i, v in enumerate(values)]
        df = make_df(values)
        anomalies = detect_anomalies_in_data(df, sigma=2.0, min_duration_days=3)
        self.assertEqual(anomalies, [])

    def test_consecutive_anomaly_run_counted_correctly(self):
        # 4 ta ketma-ket anomal qiymat
        values = [10.0] * 10 + [100.0, 101.0, 102.0, 100.0] + [10.0] * 10
        values = [v + (i % 3) * 0.01 for i, v in enumerate(values)]
        df = make_df(values)
        anomalies = detect_anomalies_in_data(df, sigma=2.0, min_duration_days=3)
        self.assertEqual(len(anomalies), 1)
        self.assertEqual(anomalies[0]["count"], 4)
        # start/end sanalar to'g'ri: 11-kun (index 10) dan 14-kungacha
        self.assertEqual(
            anomalies[0]["start_date"].strftime("%Y-%m-%d"), "2026-01-11"
        )
        self.assertEqual(
            anomalies[0]["end_date"].strftime("%Y-%m-%d"), "2026-01-14"
        )

    def test_anomaly_at_end_of_series_is_captured(self):
        # Seriya oxirida tugagan anomaliya ham hisobga olinishi kerak
        values = [10.0] * 15 + [100.0, 101.0, 102.0]
        values = [v + (i % 3) * 0.01 for i, v in enumerate(values)]
        df = make_df(values)
        anomalies = detect_anomalies_in_data(df, sigma=2.0, min_duration_days=2)
        self.assertEqual(len(anomalies), 1)
        self.assertEqual(anomalies[0]["count"], 3)

    def test_negative_anomalies_below_lower_bound(self):
        # Pastga chetlashishlar ham anomaliya hisoblanadi
        values = [10.0] * 10 + [-80.0, -85.0] + [10.0] * 10
        values = [v + (i % 3) * 0.01 for i, v in enumerate(values)]
        df = make_df(values)
        anomalies = detect_anomalies_in_data(df, sigma=2.0, min_duration_days=2)
        self.assertEqual(len(anomalies), 1)

    def test_nan_values_are_skipped(self):
        values = [10.0] * 8 + [float("nan")] + [10.0] * 8
        df = make_df(values)
        anomalies = detect_anomalies_in_data(df, sigma=2.0, min_duration_days=1)
        self.assertEqual(anomalies, [])

    def _runs(self, tail):
        base = make_df([10.0 + (i % 3) * 0.1 for i in range(40)])
        df = pd.concat([base, pd.DataFrame(
            {"date": pd.to_datetime([d for d, _ in tail]), "value": [v for _, v in tail]})])
        return [(a["start_date"].strftime("%m-%d"), a["end_date"].strftime("%m-%d"), a["count"])
                for a in detect_anomalies_in_data(df, sigma=2.0, min_duration_days=3)]

    def test_long_gap_breaks_run(self):
        self.assertEqual(self._runs([("2026-03-10", 50), ("2026-05-10", 50), ("2026-07-10", 50)]), [])

    def test_weekly_measurements_are_still_one_run(self):
        self.assertEqual(self._runs([("2026-03-10", 50), ("2026-03-17", 50), ("2026-03-24", 50)]),
                         [("03-10", "03-24", 3)])

    def test_several_measurements_of_one_day_are_one_day(self):
        df = daily_median(pd.DataFrame({
            "date": pd.to_datetime(["2026-03-10 08:00", "2026-03-10 12:00", "2026-03-10 20:00", "2026-03-11 00:00"]),
            "value": [1.0, 5.0, 2.0, 3.0]}))
        self.assertEqual([(d.strftime("%m-%d %H"), v) for d, v in zip(df["date"], df["value"])],
                         [("03-10 00", 2.0), ("03-11 00", 3.0)])

    def test_chart_segments_break_at_long_gap(self):
        dates = list(pd.to_datetime(["2026-01-01", "2026-01-02", "2026-04-01", "2026-04-02"]))
        segments = _anomaly_segments(dates, [50, 51, 52, 53], 20, 0, pd.Timestamp("2025-01-01"))
        self.assertEqual([len(s["dates"]) for s in segments], [2, 2])


class AnomalyAfterCorrectionTests(TestCase):
    """Qiymat tuzatilgach anomaliya darhol yo'qoladi va tarixda faol qolmaydi."""

    def test_corrected_value_clears_anomaly(self):
        today = pd.Timestamp.now().normalize()
        values = {today - pd.Timedelta(days=i): 100.0 if i in (1, 2, 3) else 10.0 + i % 3
                  for i in range(60)}
        engine = mock.MagicMock()
        engine.connect.return_value.execute.return_value.fetchall.side_effect = \
            lambda: list(values.items())
        client = APIClient()
        client.force_authenticate(get_user_model().objects.create_user("u", password="x"))

        def analyze():
            with mock.patch.object(views, "create_engine", return_value=engine), \
                    mock.patch.object(api_views, "fetch_data", return_value=(
                        {"S | W": {"He": "101"}}, {"W": (40.9, 71.4)})):
                resp = client.post("/anomaly/api/analyze/",
                                   {"wells": ["S | W"], "parameters": ["He"]}, format="json")
            return len(resp.data["results"]), AnomalyRecord.objects.filter(is_active=True).count()

        cache.clear()
        self.assertEqual(analyze(), (1, 1))
        for day in values:
            values[day] = min(values[day], 11.0)
        self.assertEqual(analyze(), (1, 1))  # yozish bildirilmagan — kesh ishlaydi

        day = (today - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        with mock.patch("download_base_app.views.get_db_connection"), \
                mock.patch("download_base_app.views.update_cell_value",
                           return_value=("101", 100.0, 11.0, "updated")):
            resp = client.post("/upload/correct/", {
                "station": "S", "well": "W", "param": "He", "date": day,
                "old_value": 100, "new_value": 11}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(analyze(), (0, 0))
