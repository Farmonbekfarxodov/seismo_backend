"""
API endpoint testlari: autentifikatsiya, himoya va kirish validatsiyasi.

Ishga tushirish:
    python manage.py test app_users --settings=seismo_project.settings_test

Eslatma: bu testlar tashqi MySQL/Redis'ga tegmaydi (settings_test SQLite +
LocMem kesh ishlatadi). Ma'lumot bazasiga bog'liq og'ir endpointlar
(masalan, /seismos/api/series/ ning to'liq oqimi) bu yerda faqat
validatsiya darajasida tekshiriladi — chunki ular haqiqiy `alldata`
jadvalini talab qiladi.
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.db.models import DateTimeField
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from app_magnitka.models import Measurement, Station
from download_base_app.models import HydrogenSeismology
from seismos_app.models import AllIzmereniya, Malumot

from .models import LoginHistory

User = get_user_model()


def make_user(username="testuser", password="testpass123", **extra):
    return User.objects.create_user(username=username, password=password, **extra)


class JwtAuthTests(APITestCase):
    """JWT olish oqimi (POST /api/token/)."""

    def setUp(self):
        make_user()

    def test_token_obtain_success(self):
        resp = self.client.post(
            "/api/token/", {"username": "testuser", "password": "testpass123"}
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("access", resp.data)
        self.assertIn("refresh", resp.data)

    def test_token_obtain_wrong_password(self):
        resp = self.client.post(
            "/api/token/", {"username": "testuser", "password": "notright"}
        )
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_token_refresh(self):
        obtain = self.client.post(
            "/api/token/", {"username": "testuser", "password": "testpass123"}
        )
        resp = self.client.post("/api/token/refresh/", {"refresh": obtain.data["refresh"]})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("access", resp.data)


class LoginProtectionTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()

    def _login(self, password, username="testuser", ip="10.0.0.1"):
        return self.client.post(
            "/api/token/", {"username": username, "password": password},
            HTTP_X_FORWARDED_FOR=ip,
        ).status_code

    def test_sixth_attempt_is_blocked_even_with_right_password(self):
        self.assertEqual([self._login("x") for _ in range(5)], [401] * 5)
        self.assertEqual(self._login("testpass123"), 429)

    def test_fake_forwarded_ip_does_not_bypass(self):
        codes = [self._login("x", ip=f"1.2.3.{i}, 10.0.0.1") for i in range(6)]
        self.assertEqual(codes[-1], 429)

    def test_others_are_not_blocked(self):
        make_user("boshqa")
        for _ in range(6):
            self._login("x")
        self.assertEqual(self._login("testpass123", username="boshqa"), 200)
        self.assertEqual(self._login("testpass123", ip="10.0.0.2"), 200)

    def test_success_resets_counter(self):
        for _ in range(2):
            self.assertEqual([self._login("x") for _ in range(4)], [401] * 4)
            self.assertEqual(self._login("testpass123"), 200)

    def test_history_is_written(self):
        self._login("x")
        self._login("x", username="yoq")
        self._login("testpass123")
        rows = LoginHistory.objects.order_by("id").values_list("user", "success", "ip_address")
        self.assertEqual(list(rows), [
            (self.user.pk, False, "10.0.0.1"), (self.user.pk, True, "10.0.0.1"),
        ])

    def test_malformed_body_is_400(self):
        resp = self.client.post("/api/token/", ["x"], format="json")
        self.assertEqual(resp.status_code, 400)


class EndpointSecurityTests(APITestCase):
    """Barcha API endpointlar tokensiz 401 qaytarishi SHART."""

    PROTECTED_GET = [
        "/seismos/api/options/",
        "/seismos/api/layers/",
        "/magnitka/api/stations/",
        "/magnitka/api/measurements/",
        "/magnitka/api/earthquakes/",
        "/anomaly/history/",
        "/anomaly/api/options/",
        "/informativlik/api/options/",
        "/upload/stations-wells/",
        "/upload/get-stations/",
    ]
    PROTECTED_POST = [
        "/seismos/api/series/",
        "/anomaly/api/analyze/",
        "/informativlik/api/analyze/",
        "/informativlik/api/export/",
        "/upload/magnitka/",
        "/upload/api/",
        "/upload/transfer/",
    ]

    def test_get_endpoints_require_auth(self):
        for url in self.PROTECTED_GET:
            resp = self.client.get(url)
            self.assertEqual(
                resp.status_code, status.HTTP_401_UNAUTHORIZED,
                f"{url} himoyalanmagan! ({resp.status_code})",
            )

    def test_post_endpoints_require_auth(self):
        for url in self.PROTECTED_POST:
            resp = self.client.post(url, {}, format="json")
            self.assertEqual(
                resp.status_code, status.HTTP_401_UNAUTHORIZED,
                f"{url} himoyalanmagan! ({resp.status_code})",
            )


class InputValidationTests(APITestCase):
    """Serializer validatsiyasi: noto'g'ri kirish -> 400 (bazaga tegmasdan)."""

    def setUp(self):
        self.user = make_user()
        self.client.force_authenticate(user=self.user)

    def test_seismos_series_requires_wells(self):
        resp = self.client.post("/seismos/api/series/", {"selected_keys": []}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_seismos_series_rejects_bad_filter_mode(self):
        resp = self.client.post(
            "/seismos/api/series/",
            {"selected_keys": ["X | Y"], "filter_mode": "noto'g'ri"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_anomaly_analyze_requires_wells_and_params(self):
        resp = self.client.post(
            "/anomaly/api/analyze/", {"wells": [], "parameters": []}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_informativlik_analyze_requires_selection(self):
        resp = self.client.post(
            "/informativlik/api/analyze/", {"wells": [], "params": []}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_informativlik_export_requires_results(self):
        resp = self.client.post("/informativlik/api/export/", {"results": []}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_upload_magnitka_requires_dates(self):
        resp = self.client.post("/upload/magnitka/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_magnitka_measurements_requires_station_ids(self):
        resp = self.client.get("/magnitka/api/measurements/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class WorkingEndpointTests(APITestCase):
    """Boshqariladigan (managed) modellarga tayanadigan endpointlarning ish oqimi."""

    def setUp(self):
        self.user = make_user()
        self.client.force_authenticate(user=self.user)

    def test_magnitka_stations_returns_list(self):
        from app_magnitka.models import Station

        Station.objects.create(name="Test stansiya", code="TST",
                               latitude=41.3, longitude=69.2, is_active=True)
        resp = self.client.get("/magnitka/api/stations/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(len(data["stations"]), 1)
        st = data["stations"][0]
        self.assertEqual(st["code"], "TST")
        self.assertAlmostEqual(st["lat"], 41.3)

    def test_anomaly_history_returns_records(self):
        from app_anomaly.models import AnomalyRecord

        AnomalyRecord.objects.create(
            skvajina="Skv-1", parameter="He",
            time_period_months=6, anomaly_duration_days=3,
            recent_days_filter=7, detected_anomalies_count=2, is_active=True,
        )
        resp = self.client.get("/anomaly/history/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data["total_count"], 1)
        self.assertEqual(data["records"][0]["skvajina"], "Skv-1")

    def test_anomaly_inactive_records_hidden(self):
        from app_anomaly.models import AnomalyRecord

        AnomalyRecord.objects.create(
            skvajina="Skv-2", parameter="CO2",
            time_period_months=6, anomaly_duration_days=3,
            recent_days_filter=7, detected_anomalies_count=1, is_active=False,
        )
        resp = self.client.get("/anomaly/history/")
        self.assertEqual(resp.json()["total_count"], 0)


class AdminOnlyTests(APITestCase):
    """/api/users/ faqat adminlarga ochiq."""

    NEW_USER = {"username": "yangi", "password": "Zilzila-2026x"}

    def test_ordinary_user_gets_403(self):
        self.client.force_authenticate(user=make_user())
        self.assertEqual(self.client.get("/api/users/").status_code, 403)
        resp = self.client.post("/api/users/", self.NEW_USER, format="json")
        self.assertEqual(resp.status_code, 403)

    def test_ordinary_user_keeps_read_access(self):
        self.addCleanup(cache.clear)  # bo'sh ro'yxat keyingi testga keshda o'tib ketmasin
        self.client.force_authenticate(user=make_user())
        self.assertEqual(self.client.get("/catalog-list/").status_code, 200)
        self.assertEqual(self.client.get("/magnitka/api/stations/").status_code, 200)

    def test_admin_and_superuser_allowed(self):
        for user in (make_user("a", is_admin=True), make_user("s", is_superuser=True)):
            self.client.force_authenticate(user=user)
            self.assertEqual(self.client.get("/api/users/").status_code, 200)
            self.assertEqual(self.client.get("/upload/stations-wells/").status_code, 200)

    def test_admin_cannot_create_admin(self):
        self.client.force_authenticate(user=make_user("a", is_admin=True))
        resp = self.client.post("/api/users/", {**self.NEW_USER, "is_admin": True}, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertFalse(User.objects.get(username="yangi").is_admin)

    def test_superuser_creates_admin_only_when_asked(self):
        self.client.force_authenticate(user=make_user("s", is_superuser=True))
        self.client.post("/api/users/", self.NEW_USER, format="json")
        self.client.post(
            "/api/users/", {**self.NEW_USER, "username": "yangi2", "is_admin": True}, format="json"
        )
        self.assertFalse(User.objects.get(username="yangi").is_admin)
        self.assertTrue(User.objects.get(username="yangi2").is_admin)

    def test_weak_password_rejected(self):
        self.client.force_authenticate(user=make_user("a", is_admin=True))
        for bad in ("1", "password", "1234567890"):
            resp = self.client.post(
                "/api/users/", {"username": "yangi", "password": bad}, format="json"
            )
            self.assertEqual(resp.status_code, 400, bad)
            self.assertIn("password", resp.data)
        self.assertFalse(User.objects.filter(username="yangi").exists())


class AdminPagesTests(TestCase):
    """Admin paneldagi har bir ro'yxat ochilishi kerak."""

    @classmethod
    def setUpClass(cls):
        # managed=False jadvallar migratsiyada bazadagidan farqli yaratiladi yoki
        # umuman yaratilmaydi, shuning uchun modelga qarab qaytadan yaratiladi.
        # SQLite'da bu tranzaksiyadan tashqarida, ya'ni super() dan oldin bo'lishi shart
        existing = connection.introspection.table_names()
        with connection.schema_editor() as editor:
            for model in admin.site._registry:
                if not model._meta.managed:
                    if model._meta.db_table in existing:
                        editor.delete_model(model)
                    editor.create_model(model)
        super().setUpClass()

    def setUp(self):
        self.client.force_login(make_user("boshliq", is_staff=True, is_superuser=True))

    def test_every_changelist_opens(self):
        LoginHistory.objects.create(user=make_user(), success=True)
        Measurement.objects.create(
            station=Station.objects.create(name="A", code="A"), measured_at=timezone.now(), value=1
        )
        HydrogenSeismology.objects.create(station_code="A", well_code="B", date=timezone.now())
        AllIzmereniya.objects.create(stansiya="A", skvajina="B", izmereniya="He")
        for model in admin.site._registry:
            meta = model._meta
            url = reverse(f"admin:{meta.app_label}_{meta.model_name}_changelist")
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_malumot_shows_image_from_database(self):
        with_image = Malumot.objects.create(nomi="Rasmli", mineralizatsiya=b"\x89PNG")
        Malumot.objects.create(nomi="Bo'sh", mineralizatsiya=b"")
        page = self.client.get(reverse("admin:seismos_app_malumot_changelist"))
        self.assertContains(page, "data:image/png;base64,iVBORw==", count=1)
        self.assertContains(page, "Rasm yo‘q", count=1)
        page = self.client.get(reverse("admin:seismos_app_malumot_change", args=[with_image.pk]))
        self.assertContains(page, "data:image/png;base64,iVBORw==")

    def test_no_date_hierarchy_on_datetime_fields(self):
        # SQLite'da bu xato chiqmaydi: MySQL'da vaqt zonalari jadvali kerak bo'ladi
        for model, model_admin in admin.site._registry.items():
            if model_admin.date_hierarchy:
                field = model._meta.get_field(model_admin.date_hierarchy)
                self.assertNotIsInstance(field, DateTimeField, model.__name__)
