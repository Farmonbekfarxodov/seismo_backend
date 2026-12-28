"""
Informativlik hisobidagi sof matematik funksiyalar uchun unit testlar.

Ishga tushirish:
    python manage.py test app_informativlik --settings=seismo_project.settings_test
"""

from unittest import mock

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from upload_catalog_app.models import Catalog

from . import api_views

from .views import merge_intervals, gauss_phi, compute_q_advanced


class MergeIntervalsTests(SimpleTestCase):
    def test_empty_list(self):
        self.assertEqual(merge_intervals([]), [])

    def test_single_interval(self):
        self.assertEqual(merge_intervals([(1, 5)]), [(1, 5)])

    def test_non_overlapping_kept_separate(self):
        self.assertEqual(merge_intervals([(1, 3), (5, 8)]), [(1, 3), (5, 8)])

    def test_overlapping_merged(self):
        self.assertEqual(merge_intervals([(1, 5), (3, 8)]), [(1, 8)])

    def test_touching_intervals_merged(self):
        # Chegara ustma-ust tushsa ham birlashadi
        self.assertEqual(merge_intervals([(1, 5), (5, 9)]), [(1, 9)])

    def test_unsorted_input_handled(self):
        self.assertEqual(merge_intervals([(6, 9), (1, 3), (2, 5)]), [(1, 5), (6, 9)])

    def test_contained_interval_absorbed(self):
        self.assertEqual(merge_intervals([(1, 10), (3, 5)]), [(1, 10)])


class GaussPhiTests(SimpleTestCase):
    def test_phi_at_zero_is_half(self):
        # Standart normal taqsimotda Φ(0) = 0.5
        self.assertAlmostEqual(gauss_phi(0), 0.5, places=6)

    def test_phi_is_monotonic(self):
        self.assertLess(gauss_phi(-1), gauss_phi(0))
        self.assertLess(gauss_phi(0), gauss_phi(1))

    def test_phi_known_value(self):
        # Φ(1.96) ≈ 0.975 (statistikadagi mashhur qiymat)
        self.assertAlmostEqual(gauss_phi(1.96), 0.975, places=3)

    def test_phi_bounds(self):
        self.assertGreaterEqual(gauss_phi(-10), 0.0)
        self.assertLessEqual(gauss_phi(10), 1.0)


class ComputeQAdvancedTests(SimpleTestCase):
    """compute_q_advanced (q, delta, mu) tuple qaytaradi."""

    def test_perfect_predictor(self):
        # Ko'pchilik zilzilalar tutilgan va anomaliya vaqti kichik (t << T):
        # q musbat bo'lishi kerak
        q, delta, mu = compute_q_advanced(m=9, n=10, t=30, T=3650)
        self.assertGreater(q, 0)

    def test_useless_predictor(self):
        # Hech narsa tutilmagan (m=0): q = 0 qaytadi (himoya sharti)
        q, delta, mu = compute_q_advanced(m=0, n=10, t=100, T=3650)
        self.assertEqual(q, 0.0)

    def test_more_captures_higher_q(self):
        # Boshqa hamma narsa teng bo'lsa, ko'proq tutish yuqoriroq q beradi
        q_low, _, _ = compute_q_advanced(m=2, n=10, t=100, T=3650)
        q_high, _, _ = compute_q_advanced(m=8, n=10, t=100, T=3650)
        self.assertGreater(q_high, q_low)

    def test_zero_division_guarded(self):
        # Nolga bo'linish holatlari xato bermasligi, (0,0,0) qaytishi kerak
        q, delta, mu = compute_q_advanced(m=0, n=0, t=0, T=0)
        self.assertEqual((q, delta, mu), (0.0, 0.0, 0.0))

    def test_full_capture_is_better_than_one_missed(self):
        # m == n: m o'rniga n - 0.5 olinadi, q = 0 bo'lib qolmaydi
        for n in range(2, 60):
            q_all, _, _ = compute_q_advanced(m=n, n=n, t=100, T=3650)
            q_one_missed, _, _ = compute_q_advanced(m=n - 1, n=n, t=100, T=3650)
            self.assertGreater(q_all, q_one_missed, n)
            self.assertGreater(q_all, 0, n)


import numpy as np
import pandas as pd

from .views import (
    calculate_informativity_improved,
    dedupe_same_day,
    fill_short_gaps,
    filter_long_sequences,
)


def _flat_series(start, end, value=10.0, seed=0):
    """Kichik shovqinli kunlik qator (std > 0 bo'lishi uchun)."""
    idx = pd.date_range(start, end, freq="D")
    rng = np.random.default_rng(seed)
    return pd.Series(value + rng.normal(0, 0.1, len(idx)), index=idx)


def _quakes(dates, mb=5.0):
    return pd.DataFrame({
        "Event_date": pd.to_datetime(dates),
        "Mb": [mb] * len(dates),
    })


class FilterLongSequencesTests(SimpleTestCase):
    def test_short_run_removed(self):
        s = pd.Series([0, 1, 1, 0, 1, 1, 1, 1, 1, 0])
        out = filter_long_sequences(s, 5)
        self.assertEqual(out.tolist(), [0, 0, 0, 0, 1, 1, 1, 1, 1, 0])

    def test_gap_in_dates_breaks_run(self):
        # 3 + 3 kun, o'rtada 10 kunlik bo'shliq: 5 kunlik run hosil bo'lmaydi
        idx = pd.to_datetime(
            ["2020-01-01", "2020-01-02", "2020-01-03",
             "2020-01-14", "2020-01-15", "2020-01-16"]
        )
        s = pd.Series([1] * 6, index=idx)
        self.assertEqual(filter_long_sequences(s, 5).sum(), 0)


class FillShortGapsTests(SimpleTestCase):
    def test_short_gap_filled_long_gap_left_out(self):
        idx = pd.to_datetime(["2020-01-01", "2020-01-04", "2020-03-01"])
        s = pd.Series([1.0, 4.0, 10.0], index=idx)
        out = fill_short_gaps(s, max_gap_days=10)
        # 2- va 3-yanvar to'ldiriladi, 5-yanvar..29-fevral esa yo'q
        self.assertIn(pd.Timestamp("2020-01-02"), out.index)
        self.assertAlmostEqual(out[pd.Timestamp("2020-01-02")], 2.0)
        self.assertNotIn(pd.Timestamp("2020-02-01"), out.index)
        self.assertEqual(len(out), 5)


class DedupeSameDayTests(SimpleTestCase):
    def test_keeps_largest_of_day(self):
        df = pd.DataFrame({
            "Event_date": pd.to_datetime(
                ["2020-01-01 03:00", "2020-01-01 10:00", "2020-01-02 00:00"]),
            "Mb": [4.2, 5.1, 4.5],
        })
        out = dedupe_same_day(df, "Mb")
        self.assertEqual(sorted(out["Mb"].tolist()), [4.5, 5.1])


class InformativityTests(SimpleTestCase):
    def test_quakes_outside_data_not_counted(self):
        s = _flat_series("2010-01-01", "2014-12-31")
        s[pd.Timestamp("2011-03-01"):pd.Timestamp("2011-03-10")] = 50.0
        eq = _quakes(["2005-06-01", "2012-06-01", "2020-06-01"])
        res = calculate_informativity_improved(s, eq, 5, 5, 2.0, 30, 10)
        self.assertEqual(res["n"], 1)
        self.assertEqual(res["used_earthquakes"], [1])

    def test_quake_in_long_gap_not_counted(self):
        s = pd.concat([
            _flat_series("2010-01-01", "2010-12-31"),
            _flat_series("2013-01-01", "2014-12-31", seed=1),
        ])
        s[pd.Timestamp("2010-03-01"):pd.Timestamp("2010-03-10")] = 50.0
        eq = _quakes(["2011-06-01", "2014-06-01"])
        res = calculate_informativity_improved(s, eq, 5, 5, 2.0, 30, 10)
        self.assertEqual(res["n"], 1)
        self.assertEqual(res["T"], len(s))

    def test_anomaly_ending_before_quake_is_captured(self):
        s = _flat_series("2010-01-01", "2014-12-31")
        s[pd.Timestamp("2012-05-10"):pd.Timestamp("2012-05-20")] = 50.0
        eq = _quakes(["2012-05-25", "2013-09-01"])
        res = calculate_informativity_improved(s, eq, 5, 5, 2.0, 30, 10)
        self.assertEqual(res["m"], 1)
        self.assertEqual(res["captured_earthquakes"], [0])

    def test_timedelta_after_is_used(self):
        s = _flat_series("2010-01-01", "2014-12-31")
        s[pd.Timestamp("2012-06-05"):pd.Timestamp("2012-06-15")] = 50.0
        eq = _quakes(["2012-06-01"])  # anomaliya zilziladan 4 kun keyin
        with_after = calculate_informativity_improved(s, eq, 5, 5, 2.0, 30, 10)
        no_after = calculate_informativity_improved(s, eq, 5, 5, 2.0, 30, 0)
        self.assertEqual(with_after["m"], 1)
        self.assertEqual(no_after["m"], 0)

    def test_t_is_alarm_days(self):
        s = _flat_series("2010-01-01", "2014-12-31")
        s[pd.Timestamp("2012-05-10"):pd.Timestamp("2012-05-20")] = 50.0
        eq = _quakes(["2013-09-01"])
        res = calculate_informativity_improved(s, eq, 5, 5, 2.0, 30, 10)
        self.assertEqual(res["t_anom"], 11)
        self.assertEqual(res["t"], 11 + 30 + 10)

    def test_anomaly_across_segment_boundary_not_split(self):
        # 2014-12-29 .. 2015-01-02: 5 kun, ikki segmentga bo'lingan
        s = _flat_series("2010-01-01", "2019-12-31")
        s[pd.Timestamp("2014-12-29"):pd.Timestamp("2015-01-02")] = 50.0
        eq = _quakes(["2015-01-10"])
        res = calculate_informativity_improved(s, eq, 5, 5, 2.0, 30, 10)
        self.assertEqual(res["anomaly_intervals"], [("2014-12-29", "2015-01-02")])
        self.assertEqual(res["m"], 1)


class CatalogSourceTests(TestCase):
    """Zilzilalar bazadagi katalogdan olinadi, davr katalog bilan cheklanadi."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_user("u", password="x"))

    def _quake(self, day, mb=5.0):
        Catalog.objects.create(Event_date=day, Event_time="01:00:00", Latitude=41.0,
                               Longitude=71.5, Depth=10, Mb=mb, Epicenter="x")

    def _analyze(self, last_day, **body):
        s = _flat_series("2024-01-01", last_day)
        s["2024-06-01":"2024-06-10"] = 50.0
        s["2026-05-20":"2026-05-30"] = 50.0
        rows = [(d + pd.Timedelta(hours=8, minutes=30), v) for d, v in s.items()]
        engine = mock.MagicMock()
        engine.connect.return_value.execute.return_value.fetchall.return_value = rows
        with mock.patch.object(api_views, "get_db_engine", return_value=engine), \
                mock.patch.object(api_views, "fetch_data", return_value=(
                    {"S | W": {"He": "101"}}, {"W": (40.9, 71.4)})):
            return self.client.post("/informativlik/api/analyze/", {
                "wells": ["S | W"], "params": ["He"], "median_window": 1, **body}, format="json")

    def test_recent_quake_is_counted(self):
        self._quake("2024-01-01", mb=3.0)
        self._quake("2024-06-15")
        self._quake("2026-06-01")
        self._quake("2026-12-20", mb=3.0)
        resp = self._analyze("2026-12-27")
        self.assertEqual(resp.status_code, 200, resp.data)
        row = resp.data["results"][0]
        self.assertEqual((row["n"], row["m"]), (2, 2))
        self.assertEqual(resp.data["meta"]["period_end"], "2026-12-20")

    def test_days_outside_catalog_are_not_observed(self):
        self._quake("2024-02-01", mb=3.0)
        self._quake("2024-06-15")
        self._quake("2024-12-31", mb=3.0)
        row = self._analyze("2026-12-27").data["results"][0]
        self.assertEqual(row["T"], (pd.Timestamp("2024-12-31") - pd.Timestamp("2024-02-01")).days + 1)

    def test_empty_catalog_is_clear_error(self):
        resp = self._analyze("2026-12-27")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("katalogi bo'sh", resp.data["error"])
