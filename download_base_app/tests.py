"""
Upload endpointlari serializer validatsiyasi testlari.

Ishga tushirish:
    python manage.py test download_base_app --settings=seismo_project.settings_test
"""

from django.test import SimpleTestCase

from .serializers import MagnitkaSyncRequestSerializer, ApiUploadRequestSerializer


class MagnitkaSyncSerializerTests(SimpleTestCase):
    def test_valid_request(self):
        s = MagnitkaSyncRequestSerializer(data={
            "date_start": "2026-01-01", "date_end": "2026-02-01",
        })
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["chunk_days"], 7)
        self.assertIsNone(s.validated_data["station_code"])

    def test_end_before_start_rejected(self):
        s = MagnitkaSyncRequestSerializer(data={
            "date_start": "2026-02-01", "date_end": "2026-01-01",
        })
        self.assertFalse(s.is_valid())

    def test_missing_dates_rejected(self):
        s = MagnitkaSyncRequestSerializer(data={"date_start": "2026-01-01"})
        self.assertFalse(s.is_valid())


class ApiUploadSerializerTests(SimpleTestCase):
    def test_valid_ddmmyyyy(self):
        s = ApiUploadRequestSerializer(data={
            "station": "all", "well": "all_wells",
            "start_date": "01.01.2026", "end_date": "01.02.2026",
        })
        self.assertTrue(s.is_valid(), s.errors)

    def test_iso_format_rejected(self):
        # Bu endpoint DD.MM.YYYY kutadi — ISO format qabul qilinmasligi kerak
        s = ApiUploadRequestSerializer(data={
            "station": "all", "well": "all_wells",
            "start_date": "2026-01-01", "end_date": "2026-02-01",
        })
        self.assertFalse(s.is_valid())

    def test_missing_fields_rejected(self):
        s = ApiUploadRequestSerializer(data={"station": "all"})
        self.assertFalse(s.is_valid())


class _FakeCursor:
    """save_api_data_to_db uchun minimal soxta MySQL cursor."""

    def __init__(self, izmereniya, columns, existing):
        self.izmereniya = izmereniya
        self.columns = columns
        self.existing = existing  # {ssdi_id: ["dd.mm.yyyy", ...]} bazada bor sanalar
        self.inserts = []
        self._result = []

    def execute(self, sql, params=None):
        if sql.startswith("SELECT skvajina"):
            self._result = list(self.izmereniya)
        elif "information_schema" in sql:
            self._result = [(c,) for c in self.columns]
        elif sql.startswith("SELECT date FROM alldata WHERE"):
            self._result = [
                (d,) for c, ds in self.existing.items()
                if f"`{c}` IS NOT NULL" in sql for d in ds
            ]
        elif sql.startswith("INSERT INTO alldata"):
            self.inserts.append((sql, params))
            self._result = []
        else:
            raise AssertionError(f"Kutilmagan SQL: {sql}")

    def fetchall(self):
        return self._result

    def fetchone(self):
        return self._result[0] if self._result else None

    def close(self):
        pass


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def commit(self):
        pass


class XarabekApiUploadTests(SimpleTestCase):
    # geofizik.uz /api/wells va /api/hydrogen-seismologies dagi aynan shu kod
    API_XARABEK = "Xaрабек"

    def test_xarabek_api_well_matches_geofizik_code(self):
        from .views import STATIONS_AND_WELLS
        api_wells = [w["api_well"] for w in STATIONS_AND_WELLS["XRB"]["wells"]]
        self.assertIn(self.API_XARABEK, api_wells)

    def test_gaps_are_filled_per_well_without_duplicates(self):
        from .views import save_api_data_to_db
        cur = _FakeCursor(
            izmereniya=[("Xarabek", "He", "101"), ("Bobur bulogʻi", "He", "201")],
            columns=["date", "101", "201"],
            # Xarabek 15.10.2025 da to'xtagan; Bobur da 01.02.2026 bo'shliq bor,
            # lekin undan keyingi sanalar bazada mavjud
            existing={"101": ["15.10.2025"], "201": ["15.10.2025", "16.12.2026"]},
        )
        data = [
            {"date": "15.10.2025", "station_code": "XRB", "well_code": self.API_XARABEK, "he": 1},
            {"date": "01.03.2026", "station_code": "XRB", "well_code": self.API_XARABEK, "he": 2},
            {"date": "01.02.2026", "station_code": "XRB", "well_code": "Bobur bulog'i", "he": 3},
            {"date": "16.12.2026", "station_code": "XRB", "well_code": "Bobur bulog'i", "he": 4},
            {"date": "01.03.2026", "station_code": "XRB", "well_code": self.API_XARABEK, "he": 2},
        ]
        inserted = save_api_data_to_db(_FakeConn(cur), data)
        # Xarabek 01.03.2026 (bir marta) va Bobur 01.02.2026 bo'shlig'i qo'shiladi,
        # bazada bor sanalar va bir xil yozuvning ikkinchi nusxasi qo'shilmaydi
        self.assertEqual(inserted, 2)
        self.assertEqual(sorted(p[0].count("`101`") + 2 * p[0].count("`201`") for p in cur.inserts), [1, 2])
