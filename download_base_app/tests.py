"""
Upload endpointlari serializer validatsiyasi testlari.

Ishga tushirish:
    python manage.py test download_base_app --settings=seismo_project.settings_test
"""

import json

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from .models import CorrectionLog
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


class XarabekApiUploadTests(SimpleTestCase):
    # geofizik.uz /api/wells va /api/hydrogen-seismologies dagi aynan shu kod
    API_XARABEK = "Xaрабек"

    def test_xarabek_api_well_matches_geofizik_code(self):
        from .views import STATIONS_AND_WELLS
        api_wells = [w["api_well"] for w in STATIONS_AND_WELLS["XRB"]["wells"]]
        self.assertIn(self.API_XARABEK, api_wells)


# ═══════════════════════ Qiymatni tuzatish (6-bo'lim) ═══════════════════════

import datetime as _dt
from unittest import mock

from .serializers import CorrectionLookupSerializer, CorrectionUpdateSerializer


class _AlldataCursor:
    """alldata + all_izmereniya ning xotiradagi soxta nusxasi.

    rows: [{"date": datetime, "<ssdi_id>": qiymat, ...}, ...]
    """

    def __init__(self, izmereniya, rows, columns=None):
        self.izmereniya = izmereniya  # [(stansiya, skvajina, izmereniya, ssdi_id)]
        self.rows = rows
        self.columns = set(columns if columns is not None else {"date"} | {str(r[3]) for r in izmereniya})
        self.writes = []
        self._result = []

    def execute(self, sql, params=()):
        sql_l = " ".join(sql.split())
        if sql_l.startswith("SELECT stansiya, skvajina, izmereniya, ssdi_id FROM all_izmereniya"):
            self._result = sorted(self.izmereniya, key=lambda r: (r[0], r[1], r[2]))
        elif sql_l.startswith("SELECT ssdi_id FROM all_izmereniya"):
            st, w, p = params
            self._result = [(r[3],) for r in self.izmereniya
                            if (r[0].strip(), r[1].strip(), r[2].strip()) == (st, w, p)]
        elif "information_schema" in sql_l:
            self._result = [(1 if params[0] in self.columns else 0,)]
        elif sql_l.startswith("SELECT date, `") and "date >= %s AND date < %s" in sql_l:
            col = sql_l.split("`")[1]
            lo, hi = params
            self._result = [(r["date"], r.get(col)) for r in sorted(self.rows, key=lambda r: r["date"])
                            if lo <= r["date"] < hi]
        elif sql_l.startswith("SELECT `") and "WHERE date = %s" in sql_l:
            col = sql_l.split("`")[1]
            self._result = [(r.get(col),) for r in self.rows if r["date"] == params[0]]
        elif sql_l.startswith("INSERT INTO alldata"):
            col = sql_l.split("`")[1]
            self.rows.append({"date": params[0], col: params[1]})
            self.writes.append(("insert", col, params))
            self._result = []
        elif sql_l.startswith("UPDATE alldata SET `"):
            col = sql_l.split("`")[1]
            value, when = params
            not_null = f"`{col}` IS NOT NULL" in sql_l
            limit_one = sql_l.endswith("LIMIT 1")
            for r in self.rows:
                if r["date"] != when:
                    continue
                if (r.get(col) is not None) != not_null:
                    continue
                r[col] = value
                self.writes.append(("update", col, params))
                if limit_one:
                    break
            self._result = []
        else:
            raise AssertionError(f"Kutilmagan SQL: {sql_l}")

    def fetchall(self):
        return self._result

    def fetchone(self):
        return self._result[0] if self._result else None

    def close(self):
        pass


class _AlldataConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return self._cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


IZM = [
    ("Xarabek", "Xarabek", "He", "101"),
    ("Xarabek", "Xarabek", "pH", "102"),
    ("Xarabek", "Bobur bulog'i", "He", "201"),
    ("Chortoq ", "Chortoq 2", "Rn", "301"),
]
D = _dt.datetime


class CorrectionSerializerTests(SimpleTestCase):
    base = {"station": "Xarabek", "well": "Xarabek", "param": "He", "date": "2026-03-01"}

    def test_lookup_valid(self):
        s = CorrectionLookupSerializer(data=self.base)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["date"], _dt.date(2026, 3, 1))

    def test_lookup_requires_param(self):
        data = dict(self.base)
        data.pop("param")
        self.assertFalse(CorrectionLookupSerializer(data=data).is_valid())

    def test_update_defaults_to_start_of_day(self):
        s = CorrectionUpdateSerializer(data={**self.base, "new_value": "1.5"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["datetime"], D(2026, 3, 1))
        self.assertIsNone(s.validated_data["old_value"])

    def test_update_datetime_must_match_date(self):
        s = CorrectionUpdateSerializer(data={**self.base, "new_value": 1, "datetime": "2026-03-02 00:00:00"})
        self.assertFalse(s.is_valid())

    def test_update_rejects_non_number(self):
        for bad in ("abc", "nan", "inf", ""):
            s = CorrectionUpdateSerializer(data={**self.base, "new_value": bad})
            self.assertFalse(s.is_valid(), bad)


class CorrectionHelperTests(SimpleTestCase):
    def test_options_tree_grouped_and_trimmed(self):
        from .views import get_correction_options
        tree = get_correction_options(_AlldataConn(_AlldataCursor(IZM, [])))
        self.assertEqual(sorted(tree), ["Chortoq", "Xarabek"])
        self.assertEqual(sorted(tree["Xarabek"]), ["Bobur bulog'i", "Xarabek"])
        self.assertEqual([p["param"] for p in tree["Xarabek"]["Xarabek"]], ["He", "pH"])

    def test_entries_for_day_only_and_values_first(self):
        from .views import get_cell_entries
        rows = [
            {"date": D(2026, 3, 1), "201": 5.0},            # boshqa quduq qatori
            {"date": D(2026, 3, 1, 9), "101": 3.25},
            {"date": D(2026, 3, 2), "101": 9.0},            # boshqa kun
        ]
        ssdi, entries = get_cell_entries(
            _AlldataConn(_AlldataCursor(IZM, rows)), "Xarabek", "Xarabek", "He", _dt.date(2026, 3, 1))
        self.assertEqual(ssdi, "101")
        self.assertEqual(entries, [
            {"datetime": "2026-03-01 09:00:00", "value": 3.25},
            {"datetime": "2026-03-01 00:00:00", "value": None},
        ])

    def test_unknown_combination_is_404(self):
        from .views import get_cell_entries, CorrectionError
        with self.assertRaises(CorrectionError) as ctx:
            get_cell_entries(_AlldataConn(_AlldataCursor(IZM, [])), "Xarabek", "Xarabek", "CO2", _dt.date(2026, 3, 1))
        self.assertEqual(ctx.exception.status, 404)

    def test_missing_alldata_column_is_404(self):
        from .views import get_cell_entries, CorrectionError
        cur = _AlldataCursor(IZM, [], columns={"date", "101"})
        with self.assertRaises(CorrectionError) as ctx:
            get_cell_entries(_AlldataConn(cur), "Xarabek", "Xarabek", "pH", _dt.date(2026, 3, 1))
        self.assertEqual(ctx.exception.status, 404)

    def test_unsafe_column_name_rejected(self):
        from .views import get_cell_entries, CorrectionError
        izm = [("S", "W", "P", "1`; DROP TABLE alldata; --")]
        with self.assertRaises(CorrectionError):
            get_cell_entries(_AlldataConn(_AlldataCursor(izm, [])), "S", "W", "P", _dt.date(2026, 3, 1))

    def test_update_existing_value(self):
        from .views import update_cell_value
        rows = [{"date": D(2026, 3, 1, 9), "101": 3.25, "102": 7.0}]
        conn = _AlldataConn(_AlldataCursor(IZM, rows))
        ssdi, old, new, action = update_cell_value(
            conn, "Xarabek", "Xarabek", "He", D(2026, 3, 1, 9), 0.42, 3.25)
        self.assertEqual((ssdi, old, new, action), ("101", 3.25, 0.42, "updated"))
        self.assertEqual(rows[0], {"date": D(2026, 3, 1, 9), "101": 0.42, "102": 7.0})
        self.assertEqual(conn.commits, 1)

    def test_float_noise_in_old_value_is_accepted(self):
        from .views import update_cell_value
        # FLOAT ustundan 3.3 -> 3.299999952316284 bo'lib qaytadi
        rows = [{"date": D(2026, 3, 1), "101": 3.299999952316284}]
        conn = _AlldataConn(_AlldataCursor(IZM, rows))
        update_cell_value(conn, "Xarabek", "Xarabek", "He", D(2026, 3, 1), 3.4, 3.3)
        self.assertEqual(rows[0]["101"], 3.4)

    def test_changed_meanwhile_is_rejected_without_write(self):
        from .views import update_cell_value, CorrectionError
        rows = [{"date": D(2026, 3, 1), "101": 8.0}]
        cur = _AlldataCursor(IZM, rows)
        conn = _AlldataConn(cur)
        with self.assertRaises(CorrectionError) as ctx:
            update_cell_value(conn, "Xarabek", "Xarabek", "He", D(2026, 3, 1), 1.0, 3.25)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(cur.writes, [])
        self.assertEqual(rows[0]["101"], 8.0)
        self.assertEqual(conn.commits, 0)

    def test_empty_cell_filled_in_only_one_row(self):
        from .views import update_cell_value
        # Bir vaqtda ikki quduqning qatori bor, He ustuni ikkalasida bo'sh
        rows = [{"date": D(2026, 3, 1), "201": 5.0}, {"date": D(2026, 3, 1), "102": 7.0}]
        conn = _AlldataConn(_AlldataCursor(IZM, rows))
        *_, action = update_cell_value(conn, "Xarabek", "Xarabek", "He", D(2026, 3, 1), 2.0, None)
        self.assertEqual(action, "filled")
        self.assertEqual(sum(1 for r in rows if r.get("101") == 2.0), 1)

    def test_no_row_on_date_inserts_new_row(self):
        from .views import update_cell_value
        rows = []
        conn = _AlldataConn(_AlldataCursor(IZM, rows))
        *_, action = update_cell_value(conn, "Xarabek", "Xarabek", "He", D(2026, 3, 1), 2.0, None)
        self.assertEqual(action, "inserted")
        self.assertEqual(rows, [{"date": D(2026, 3, 1), "101": 2.0}])


class CorrectionEndpointTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="tester", password="x")

    def _call(self, view, method, path, data, rows):
        from rest_framework.test import APIRequestFactory, force_authenticate
        factory = APIRequestFactory()
        request = (factory.get(path, data) if method == "get"
                   else factory.post(path, data, format="json"))
        force_authenticate(request, user=self.user)
        conn = self.conn = _AlldataConn(_AlldataCursor(IZM, rows))
        with mock.patch("download_base_app.views.get_db_connection", return_value=conn):
            response = view(request)
        return response.status_code, json.loads(response.content)

    def test_get_then_post_roundtrip(self):
        from .views import correction_value, correct_value
        rows = [{"date": D(2026, 3, 1, 9), "101": 3.25}]
        params = {"station": "Xarabek", "well": "Xarabek", "param": "He", "date": "2026-03-01"}

        status, body = self._call(correction_value, "get", "/upload/correct/value/", params, rows)
        self.assertEqual(status, 200, body)
        entry = body["entries"][0]
        self.assertEqual(entry, {"datetime": "2026-03-01 09:00:00", "value": 3.25})

        status, body = self._call(correct_value, "post", "/upload/correct/", {
            **params, "datetime": entry["datetime"], "old_value": entry["value"], "new_value": 0.5,
        }, rows)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["success"])
        self.assertEqual(rows[0]["101"], 0.5)

        log = CorrectionLog.objects.get()
        self.assertEqual(
            (log.user, log.username, log.well, log.param, log.measured_at, log.old_value, log.new_value),
            (self.user, "tester", "Xarabek", "He", "2026-03-01 09:00:00", 3.25, 0.5),
        )
        self.user.delete()
        self.assertEqual(CorrectionLog.objects.get().username, "tester")

    def test_value_is_not_saved_without_log(self):
        from .views import correct_value
        with mock.patch.object(CorrectionLog.objects, "create", side_effect=RuntimeError("log")):
            status, _ = self._call(correct_value, "post", "/upload/correct/", {
                "station": "Xarabek", "well": "Xarabek", "param": "He", "date": "2026-03-01",
                "old_value": 3.25, "new_value": 0.5,
            }, [{"date": D(2026, 3, 1), "101": 3.25}])
        self.assertEqual(status, 500)
        self.assertEqual(self.conn.commits, 0)

    def test_post_conflict_returns_409(self):
        from .views import correct_value
        rows = [{"date": D(2026, 3, 1), "101": 9.0}]
        status, body = self._call(correct_value, "post", "/upload/correct/", {
            "station": "Xarabek", "well": "Xarabek", "param": "He", "date": "2026-03-01",
            "old_value": 3.25, "new_value": 0.5,
        }, rows)
        self.assertEqual(status, 409)
        self.assertFalse(body["success"])
        self.assertEqual(rows[0]["101"], 9.0)
        self.assertFalse(CorrectionLog.objects.exists())

    def test_post_bad_value_returns_400(self):
        from .views import correct_value
        status, body = self._call(correct_value, "post", "/upload/correct/", {
            "station": "Xarabek", "well": "Xarabek", "param": "He", "date": "2026-03-01",
            "new_value": "abc",
        }, [])
        self.assertEqual(status, 400)


# ═══════════════════════ Fayldan yozish (2- va 5-bo'lim) ═══════════════════════

import io

from openpyxl import Workbook


class _UploadCursor(_AlldataCursor):
    """_AlldataCursor + fayl yuklash ishlatadigan so'rovlar va rowcount."""

    rowcount = -1

    def execute(self, sql, params=()):
        sql_l = " ".join(sql.split())
        before = len(self.writes)
        if sql_l.startswith("SELECT MAX(date) FROM alldata"):
            col = sql_l.split("`")[1] if "`" in sql_l else "date"
            self._result = [(max((r["date"] for r in self.rows if r.get(col) is not None),
                                 default=None),)]
        elif sql_l.startswith("INSERT INTO alldata (date) VALUES"):
            self.rows.append({"date": params[0]})
        elif sql_l.startswith("SELECT ssdi_id FROM all_izmereniya WHERE skvajina=%s"):
            self._result = [(r[3],) for r in self.izmereniya if (r[1], r[2]) == tuple(params)]
        elif "information_schema" in sql_l:
            self._result = [(int(params[1] in self.columns),)]
        else:
            super().execute(sql, params)
        self.rowcount = len(self.writes) - before


def _upload_file(rows, name="Gidrogeoseysmologiya-Xarabek_1.xlsx"):
    wb = Workbook()
    for r in [["a", "b", "c", "d"], ["T/r", "Sana", "He", "pH"], *rows]:
        wb.active.append(r)
    f = io.BytesIO()
    wb.save(f)
    f.seek(0)
    f.name = name
    return f


class WriteValuesTests(SimpleTestCase):
    def _write(self, rows, items):
        from .alldata import write_values
        cur = _UploadCursor(IZM, rows)
        return write_values(cur, "101", [i[0] for i in items], [i[1] for i in items])

    def _values(self, rows):
        return [(r["date"], r["101"]) for r in rows if r.get("101") is not None]

    def test_row_with_time_is_filled(self):
        rows = [{"date": D(2026, 3, 1, 8, 30)}]
        stats = self._write(rows, [(D(2026, 3, 1), 5.5)])
        self.assertEqual(stats["written"], 1)
        self.assertEqual(self._values(rows), [(D(2026, 3, 1, 8, 30), 5.5)])

    def test_only_one_of_several_rows_is_filled(self):
        rows = [{"date": D(2026, 3, 1), "201": n} for n in (1, 2, 3)]
        self.assertEqual(self._write(rows, [(D(2026, 3, 1), 5.5)])["written"], 1)
        self.assertEqual(len(self._values(rows)), 1)

    def test_missing_row_is_inserted_and_repeat_changes_nothing(self):
        rows = []
        self.assertEqual(self._write(rows, [(D(2026, 3, 1), 5.5)])["written"], 1)
        stats = self._write(rows, [(D(2026, 3, 1), 5.5)])
        self.assertEqual((stats["written"], stats["existing"]), (0, 1))
        self.assertEqual(rows, [{"date": D(2026, 3, 1), "101": 5.5}])

    def test_changed_value_at_same_time_is_updated(self):
        rows = [{"date": D(2026, 3, 1), "101": 1.0}]
        self.assertEqual(self._write(rows, [(D(2026, 3, 1), 2.0)])["written"], 1)
        self.assertEqual(rows[0]["101"], 2.0)

    def test_value_at_other_hour_is_kept_and_reported(self):
        rows = [{"date": D(2026, 3, 1, 8, 30), "101": 1.0}, {"date": D(2026, 3, 1)}]
        stats = self._write(rows, [(D(2026, 3, 1), 2.0)])
        self.assertEqual((stats["written"], stats["conflict"]), (0, 1))
        self.assertEqual(self._values(rows), [(D(2026, 3, 1, 8, 30), 1.0)])

    def test_two_measurements_on_one_day_are_both_kept(self):
        rows = [{"date": D(2026, 3, 1)}]
        stats = self._write(rows, [(D(2026, 3, 1, 9), 1.0), (D(2026, 3, 1, 15), 2.0)])
        self.assertEqual(stats["written"], 2)
        self.assertEqual([v for _, v in self._values(rows)], [1.0, 2.0])

    def test_days_before_last_filled_are_skipped(self):
        rows = [{"date": D(2026, 3, 1)}, {"date": D(2026, 3, 5), "101": 1.0}]
        self.assertEqual(self._write(rows, [(D(2026, 3, 1), 9.0)])["written"], 0)
        self.assertEqual(len(self._values(rows)), 1)

    def test_invalid_counted_and_blank_ignored(self):
        stats = self._write([], [(D(2026, 3, 1), "abc"), (None, 1.0), (D(2026, 3, 2), None)])
        self.assertEqual((stats["written"], stats["invalid"]), (0, 2))


class FileUploadTests(SimpleTestCase):
    def test_new_days_open_at_midnight(self):
        from .alldata import fill_missing_dates
        today = _dt.datetime.combine(_dt.date.today(), _dt.time())
        rows = [{"date": today - _dt.timedelta(days=2) + _dt.timedelta(hours=8, minutes=30)}]
        cur = _UploadCursor(IZM, rows)
        self.assertEqual(fill_missing_dates(cur, _AlldataConn(cur)), 2)
        self.assertEqual([r["date"] for r in rows[1:]], [today - _dt.timedelta(days=1), today])

    def test_excel_reports_only_what_was_written(self):
        from .views import _excel_result_message, save_excel_files_to_db
        rows = [{"date": D(2026, 12, 20, 8, 30), "101": 1.0}]
        files = [
            _upload_file([[1, "25.12.2026", 5.5, None], [2, "26.12.2026", 0, 7.1]]),
            _upload_file([[1, "25.12.2026", 5.5, None]], "Gidrogeoseysmologiya-Yoq_1.xlsx"),
        ]
        totals = save_excel_files_to_db(_AlldataConn(_UploadCursor(IZM, rows)), files)
        self.assertEqual(totals, {"written": 2, "existing": 0, "conflict": 0, "invalid": 0,
                                  "zeros": 1, "not_found": ["Yoq / He"]})
        self.assertEqual([(r["date"], r["101"]) for r in rows if r.get("101")],
                         [(D(2026, 12, 20, 8, 30), 1.0), (D(2026, 12, 25), 5.5)])
        message = _excel_result_message(totals)
        self.assertIn("2 ta qiymat bazaga yozildi", message)
        self.assertIn("Yoq / He", message)

    def test_spm_skips_zero_and_reports_it(self):
        from .spm_upload import process_spm_file
        rows = [{"date": D(2026, 12, 25, 8, 30)}]
        cur = _UploadCursor(IZM, rows)
        f = _upload_file([[1, "25.12.2026", 5.5, None], [2, "26.12.2026", 0, None]])
        report = process_spm_file(f, f.name, cur, _AlldataConn(cur), "db")
        self.assertEqual([(p["name"], p["updated"]) for p in report["params"]], [("He", 1)])
        self.assertEqual(rows, [{"date": D(2026, 12, 25, 8, 30), "101": 5.5}])
        self.assertIn("He: 1 ta qiymat 0 bo'lgani uchun yozilmadi", report["warnings"])


# ═══════════════════════ Geoseysmoga ko'chirish (3-bo'lim) ═══════════════════════

import re

import mysql.connector


class _CopyCursor:
    """Manzil alldata jadvalining xotiradagi nusxasi (unique=True — date UNIQUE)."""

    def __init__(self, rows, unique=False):
        self.rows, self.unique = rows, unique

    def execute(self, sql, params=()):
        cols = [c for c in re.findall(r"`(\w+)`", sql.split(" WHERE ")[0])]
        if sql.startswith("SELECT date"):
            lo, hi = params
            self._result = [(r["date"], *(r.get(c) for c in cols))
                            for r in self.rows if lo <= r["date"] < hi]
        elif sql.startswith("UPDATE alldata"):
            *values, when = params
            target = next((r for r in self.rows if r["date"] == when
                           and all(r.get(c) is None for c in cols)), None)
            if target:
                target.update(zip(cols, values))
            self.rowcount = int(target is not None)
        elif sql.startswith("INSERT INTO alldata"):
            when, *values = params
            if self.unique and any(r["date"] == when for r in self.rows):
                raise mysql.connector.IntegrityError("Duplicate entry")
            self.rows.append({"date": when, **dict(zip(cols, values))})
        else:
            raise AssertionError(sql)

    def fetchall(self):
        return self._result


class CopyRowsTests(SimpleTestCase):
    D5, D6 = D(2026, 3, 5), D(2026, 3, 6)

    def _copy(self, src, dst, unique=False):
        from .alldata import copy_rows
        s = copy_rows(_CopyCursor(dst, unique), src, ["101", "201"])
        return s["written"], s["existing"], s["conflict"]

    def test_repeat_adds_nothing(self):
        src = [{"date": self.D5, "101": 1.0, "201": None}, {"date": self.D5, "201": 9.0},
               {"date": self.D6, "101": 2.0}]
        for unique in (False, True):
            dst = []
            self.assertEqual(self._copy(src, dst, unique), (3, 0, 0))
            self.assertEqual(self._copy(src, dst, unique), (0, 3, 0))
            self.assertEqual(dst, [{"date": self.D5, "101": 1.0, "201": 9.0},
                                   {"date": self.D6, "101": 2.0}])

    def test_value_goes_to_one_row_only(self):
        dst = [{"date": self.D5}, {"date": self.D5}]
        self._copy([{"date": self.D5, "101": 1.0}], dst)
        self.assertEqual([r.get("101") for r in dst], [1.0, None])

    def test_existing_value_is_not_overwritten(self):
        dst = [{"date": self.D5, "101": 7.0}]
        self.assertEqual(self._copy([{"date": self.D5, "101": 1.0}], dst), (0, 0, 1))
        self.assertEqual(dst, [{"date": self.D5, "101": 7.0}])

    def test_same_value_without_hour_is_same_measurement(self):
        dst = [{"date": self.D5, "101": 3.299999952316284}]
        src = [{"date": D(2026, 3, 5, 8, 30), "101": 3.3}]
        self.assertEqual(self._copy(src, dst), (0, 1, 0))

    def test_several_measurements_per_day_are_kept(self):
        src = [{"date": D(2026, 3, 5, h), "101": 1.0} for h in (9, 15)]
        dst = []
        self.assertEqual(self._copy(src, dst), (2, 0, 0))
        self.assertEqual(self._copy(src, dst), (0, 2, 0))
        self.assertEqual(len(dst), 2)

    def test_zero_is_not_copied(self):
        dst = []
        self.assertEqual(self._copy([{"date": self.D5, "101": 0.0, "201": 9.0}], dst), (1, 0, 0))
        self.assertEqual(dst, [{"date": self.D5, "201": 9.0}])

    def test_two_values_at_same_time(self):
        src = [{"date": self.D5, "101": 1.0}, {"date": self.D5, "101": 2.0, "201": 9.0}]
        self.assertEqual(self._copy(src, []), (3, 0, 0))
        dst = []
        self.assertEqual(self._copy(src, dst, unique=True), (2, 0, 1))
        self.assertEqual(dst, [{"date": self.D5, "101": 1.0, "201": 9.0}])


class TransferWellNameTests(SimpleTestCase):
    """Frontend api_well yuboradi — bazadagi quduq nomiga o'girilishi kerak."""

    IZM = [("Xarabek", "101"), ("Tuyaqochar", "301"), ("Xavotog' 7", "401"), ("Gumbaz", "501")]

    def _columns(self, station, well):
        from . import views

        class SrcCursor:
            def __init__(self, izm):
                self.izm = izm

            def execute(self, sql, params=()):
                if "all_izmereniya" in sql:
                    self._result = [{"skvajina": w, "ssdi_id": i} for w, i in self.izm]
                elif "information_schema" in sql:
                    self._result = [{"COLUMN_NAME": i} for _, i in self.izm]
                else:
                    self._result = [{"date": D(2026, 3, 5), **{i: 1.0 for _, i in self.izm}}]

            def fetchall(self):
                return self._result

            def close(self):
                pass

        dst = mock.MagicMock()
        dst.cursor.return_value.fetchone.return_value = (1,)
        src = mock.Mock()
        src.cursor.return_value = SrcCursor(self.IZM)
        with mock.patch.object(views, "copy_rows", return_value={}) as copy:
            _, error = views._do_transfer_data(src, dst, station, well, "01.03.2026", "10.03.2026")
        return copy.call_args.args[2] if copy.called else error

    def test_api_name_is_mapped(self):
        from .views import STATIONS_AND_WELLS
        api_xarabek = STATIONS_AND_WELLS["XRB"]["wells"][0]["api_well"]
        self.assertEqual(self._columns("XRB", api_xarabek), ["101"])
        self.assertEqual(self._columns("DJAN", "Tuyaq-R"), ["301"])
        self.assertEqual(self._columns("Jizzax KPS", "Xavotog' 7"), ["401"])

    def test_db_name_still_works(self):
        self.assertEqual(self._columns("DJAN", "Tuyaqochar"), ["301"])

    def test_unknown_well_is_error(self):
        self.assertEqual(self._columns("DJAN", "Yo'q quduq"), "Quduq topilmadi")


# ═══════════════════════ API dan yozish (1-bo'lim) ═══════════════════════

class _ApiCursor(_CopyCursor):
    IZMERENIYA = [("Xarabek", "He", "101"), ("Xarabek", "CO2", "102"),
                  ("Bobur bulogʻi", "He", "201"), ("Xarabek", "pH", "999")]

    def execute(self, sql, params=()):
        if sql.startswith("SELECT skvajina"):
            self._result = self.IZMERENIYA
        elif "information_schema" in sql:
            self._result = [(c,) for c in ("date", "101", "102", "201")]
        else:
            super().execute(sql, params)

    def close(self):
        pass


class SaveApiDataTests(SimpleTestCase):
    XRB = XarabekApiUploadTests.API_XARABEK

    def _save(self, rows, *items):
        from .views import save_api_data_to_db
        data = [{"station_code": "XRB", "well_code": self.XRB, **i} for i in items]
        s = save_api_data_to_db(_AlldataConn(_ApiCursor(rows)), data)
        return s["written"], s["existing"], s["conflict"], s["invalid"]

    def test_gaps_are_filled_per_well_without_duplicates(self):
        # Xarabek 15.10.2025 da to'xtagan; Bobur da 01.02.2026 bo'shliq bor,
        # lekin undan keyingi sanalar bazada mavjud
        rows = [{"date": D(2025, 10, 15), "101": 1.0, "201": 1.0}, {"date": D(2026, 12, 16), "201": 4.0}]
        items = [
            {"date": "15.10.2025", "he": 1},
            {"date": "01.03.2026", "he": 2},
            {"date": "01.02.2026", "well_code": "Bobur bulog'i", "he": 3},
            {"date": "16.12.2026", "well_code": "Bobur bulog'i", "he": 4},
            {"date": "01.03.2026", "he": 2},
        ]
        self.assertEqual(self._save(rows, *items), (2, 3, 0, 0))
        self.assertEqual(rows[2:], [{"date": D(2026, 2, 1), "201": 3.0}, {"date": D(2026, 3, 1), "101": 2.0}])
        self.assertEqual(self._save(rows, *items), (0, 5, 0, 0))
        self.assertEqual(len(rows), 4)

    def test_late_parameter_is_added(self):
        rows = []
        self._save(rows, {"date": "05.03.2026", "he": 1.0})
        self.assertEqual(self._save(rows, {"date": "05.03.2026", "he": 1.0, "co2": 7.0}), (1, 1, 0, 0))
        self.assertEqual(rows, [{"date": D(2026, 3, 5), "101": 1.0, "102": 7.0}])

    def test_two_measurements_in_one_response_are_kept(self):
        rows = []
        items = [{"date": "05.03.2026", "he": 1.0}, {"date": "05.03.2026", "he": 1.4}]
        self.assertEqual(self._save(rows, *items), (2, 0, 0, 0))
        self.assertEqual(self._save(rows, *items), (0, 2, 0, 0))

    def test_corrected_value_is_not_overwritten(self):
        rows = [{"date": D(2026, 3, 5, 8, 30), "101": 0.5}]
        self.assertEqual(self._save(rows, {"date": "05.03.2026", "he": 50}), (0, 0, 1, 0))
        self.assertEqual(rows, [{"date": D(2026, 3, 5, 8, 30), "101": 0.5}])

    def test_bad_value_does_not_stop_others(self):
        rows = []
        self.assertEqual(self._save(rows, {"date": "05.03.2026", "he": "abc", "co2": "7.5", "ph": 7}), (1, 0, 0, 2))
        self.assertEqual(rows, [{"date": D(2026, 3, 5), "102": 7.5}])


class UploadApiPartialTests(SimpleTestCase):
    """Bir quduq yuklanmasa ham, qolganlari saqlanadi."""

    def _upload(self, chunks):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from . import views
        request = APIRequestFactory().post("/upload/api/", {
            "station": "SMRM", "well": "all_wells",
            "start_date": "01.03.2026", "end_date": "10.03.2026"}, format="json")
        force_authenticate(request, user=mock.Mock(is_authenticated=True))
        saved = []

        def save(conn, chunk):
            saved.append(chunk)
            return {"written": 2, "existing": 0, "conflict": 0, "invalid": 0, "zeros": 0}

        with mock.patch.object(views, "get_auth_token", return_value=("t", None)), \
                mock.patch.object(views, "fetch_data_from_api", side_effect=chunks) as fetch, \
                mock.patch.object(views.time, "sleep"), \
                mock.patch.object(views, "get_db_connection"), \
                mock.patch.object(views, "save_api_data_to_db", side_effect=save):
            response = views.upload_api(request)
        return response.status_code, json.loads(response.content), len(saved), fetch.call_count

    def test_other_wells_are_saved(self):
        from .views import STATIONS_AND_WELLS
        wells = [w["db_well"] for w in STATIONS_AND_WELLS["SMRM"]["wells"]]
        status, body, saved, _ = self._upload([[], None] + [[]] * (len(wells) - 2))
        self.assertEqual((status, body["success"], saved), (200, False, len(wells) - 1))
        self.assertEqual(body["failed"], [wells[1]])
        self.assertEqual(body["stats"]["written"], 2 * (len(wells) - 1))
        self.assertIn(wells[1], body["message"])

    def test_stops_when_api_is_down(self):
        from .views import STATIONS_AND_WELLS
        wells = STATIONS_AND_WELLS["SMRM"]["wells"]
        status, body, saved, calls = self._upload([None] * len(wells))
        self.assertEqual((status, saved, calls), (502, 0, 2))
        self.assertEqual(len(body["failed"]), len(wells))


# ═══════════════════════ Magnitka yuklash (4-bo'lim) ═══════════════════════

import requests


class MagnitkaUploadTests(SimpleTestCase):
    def test_503_is_retried(self):
        from . import views
        bad, good = requests.Response(), requests.Response()
        bad.status_code, good.status_code = 503, 200
        good._content = b'{"result": {"data": [{"x": 1}]}}'
        with mock.patch.object(views.requests, "get", side_effect=[bad, bad, good]) as get, \
                mock.patch.object(views.time, "sleep"):
            data = views.fetch_magnitka_chunk("2026-01-01", "2026-01-07", "t")
        self.assertEqual((data, get.call_count), ([{"x": 1}], 3))

    def _upload(self, chunks):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from . import views
        request = APIRequestFactory().post(
            "/upload/magnitka/", {"date_start": "2026-01-01", "date_end": "2026-01-21"}, format="json")
        force_authenticate(request, user=mock.Mock(is_authenticated=True))
        with mock.patch.object(views, "get_auth_token_magnitka", return_value=("t", None)), \
                mock.patch.object(views, "fetch_magnitka_chunk", side_effect=chunks), \
                mock.patch.object(views.time, "sleep"), \
                mock.patch.object(views, "get_db_connection"), \
                mock.patch.object(views, "sync_stations"), \
                mock.patch.object(views, "save_to_measurements", side_effect=lambda c, d: len(d)):
            response = views.upload_measurements(request)
        return response.status_code, json.loads(response.content)

    def test_full_load_is_success(self):
        status, body = self._upload([[{"x": 1}]] * 3)
        self.assertEqual((status, body["success"], body["processed"]), (200, True, 3))

    def test_partial_load_names_missing_dates(self):
        status, body = self._upload([[{"x": 1}], None, [{"x": 1}]])
        self.assertEqual((status, body["success"], body["processed"]), (200, False, 2))
        self.assertIn("2026-01-08 – 2026-01-14", body["message"])

    def test_nothing_loaded_is_502(self):
        status, body = self._upload([None] * 3)
        self.assertEqual((status, body["success"]), (502, False))


# ═══════════════════════ SPM papkasi (5-bo'lim) ═══════════════════════

import tempfile
from pathlib import Path


class SpmFolderTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "spm"
        self.outside = Path(tmp.name) / "boshqa"
        for d in (self.folder, self.outside):
            d.mkdir()
        self.good = self.folder / "Gidrogeoseysmologiya-A_1.xlsx"
        self.bad = self.folder / "Gidrogeoseysmologiya-B_1.xlsx"
        self.foreign = self.outside / "Gidrogeoseysmologiya-C_1.xlsx"
        for f in (self.good, self.bad, self.foreign):
            f.write_bytes(b"x")

    def _call(self, data, folder=None):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from . import views

        def fake_process(items):
            self.processed = [name for _, name in items]
            return 0, [{"file": n, "skvajina": n, "warnings": [],
                        "params": [{"name": "He"}] if "-A_" in n else []}
                       for _, n in items]

        self.processed = []
        request = APIRequestFactory().post("/upload/spm/folder/", data, format="json")
        force_authenticate(request, user=mock.Mock(is_authenticated=True))
        folder = str(self.folder) if folder is None else folder
        with mock.patch.object(views, "SPM_FOLDER", folder), \
                mock.patch.object(views, "_spm_process_files", side_effect=fake_process):
            response = views.spm_upload_folder(request)
        return response.status_code, json.loads(response.content)

    def test_not_configured_is_rejected(self):
        status, _ = self._call({"folder_path": str(self.outside)}, folder="")
        self.assertEqual(status, 400)
        self.assertEqual(self.processed, [])

    def test_path_from_request_is_ignored_and_nothing_deleted(self):
        status, body = self._call({"folder_path": str(self.outside), "delete_after": True})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.processed, [self.good.name, self.bad.name])
        self.assertTrue(self.good.exists() and self.bad.exists() and self.foreign.exists())

    def test_symlink_is_skipped(self):
        (self.folder / "Gidrogeoseysmologiya-C_1.xlsx").symlink_to(self.foreign)
        self._call({})
        self.assertEqual(self.processed, [self.good.name, self.bad.name])

    def test_archive_moves_only_processed_files(self):
        status, body = self._call({"archive_after": True})
        self.assertEqual((status, body["archived"]), (200, 1))
        self.assertFalse(self.good.exists())
        self.assertTrue(self.bad.exists())
        moved = list((self.folder / "arxiv").rglob("*.xlsx"))
        self.assertEqual([p.name for p in moved], [self.good.name])
        self.assertEqual(moved[0].read_bytes(), b"x")
