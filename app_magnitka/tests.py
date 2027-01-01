"""
Magnitka API testlari.

Ishga tushirish:
    python manage.py test app_magnitka --settings=seismo_project.settings_test
"""

from datetime import datetime, timedelta, timezone
from unittest import mock

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from . import views
from .models import Measurement, Station


class MeasurementPeriodTests(APITestCase):
    """Sana oralig'i bazadagi (Toshkent) soat bo'yicha to'liq kunlarni oladi."""

    def setUp(self):
        self.client.force_authenticate(get_user_model().objects.create_user("u", password="x"))
        self.station = Station.objects.create(name="Sinov", code="S", is_active=True)
        # Bazaga soat o'zgarishsiz yoziladi, Django uni UTC deb o'qiydi
        start = datetime(2026, 3, 1, tzinfo=timezone.utc)
        Measurement.objects.bulk_create(
            Measurement(station=self.station, measured_at=start + timedelta(hours=h), value=h)
            for h in range(72)
        )

    def _used_hours(self, **params):
        used = []
        daily = views.aggregate_to_daily
        with mock.patch.object(views, "aggregate_to_daily",
                               side_effect=lambda df: used.append(df) or daily(df)):
            resp = self.client.get("/magnitka/api/measurements/",
                                   {"station_ids": str(self.station.id), **params})
        self.assertEqual(resp.status_code, 200)
        times = used[0]["measured_at"]
        return str(times.min()), str(times.max()), len(times)

    def test_one_day_is_whole_day(self):
        self.assertEqual(
            self._used_hours(start_date="2026-03-02", end_date="2026-03-02"),
            ("2026-03-02 00:00:00", "2026-03-02 23:00:00", 24),
        )

    def test_without_dates_everything_is_returned(self):
        self.assertEqual(self._used_hours()[2], 72)
