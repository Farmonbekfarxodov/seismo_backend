"""
app_informativlik uchun JSON API qatlami (React frontend uchun).

Eski informativity_view'ga tegilmagan — bu fayl undagi tayyor funksiyalarni
qayta ishlatadi: calculate_informativity_improved.

Zilzilalar boshqa sahifalardagi kabi bazadagi `catalog` jadvalidan olinadi.
Kuzatuv davri katalog qamragan sanalar bilan cheklanadi: katalogda hali yo'q
kunlar T ga kirsa, zilzilalari n ga kirmay, natija buzilardi.

Endpointlar:
  GET  /informativlik/api/options/  — quduqlar, parametrlar
  POST /informativlik/api/analyze/  — informativlik tahlili (JSON)
  POST /informativlik/api/export/   — natijalar jadvalini Excel qilib qaytarish
"""

import io
import logging

import numpy as np
import pandas as pd
import xlsxwriter
from django.db.models import Max, Min
from django.http import HttpResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from sqlalchemy import text

from seismos_app.views import (
    fetch_data,
    destenc_vectorized,
    get_db_engine,
    DEFAULT_ELEMENTS_GROUPS,
)
from upload_catalog_app.models import Catalog
from .serializers import InformativityRequestSerializer, ExportRequestSerializer
from .views import (
    MAIN_MAGNITUDE_COLUMN,
    calculate_informativity_improved,
    dedupe_same_day,
    fill_short_gaps,
)

logger = logging.getLogger(__name__)

# Shundan uzun bo'shliqlar interpolatsiya qilinmaydi (kuzatilmagan kun)
MAX_GAP_DAYS = 10


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def api_options(request):
    lst_stansiya, _ = fetch_data()
    all_params = sorted(set(sum(DEFAULT_ELEMENTS_GROUPS.values(), [])))
    return Response({
        "wells": sorted(lst_stansiya.keys()),
        "params": all_params,
    })


def _catalog_period():
    """Bazadagi katalogning birinchi va oxirgi zilzilasi sanasi (bo'sh bo'lsa None)."""
    period = Catalog.objects.aggregate(first=Min("Event_date"), last=Max("Event_date"))
    if period["first"] is None:
        return None
    return pd.Timestamp(period["first"]), pd.Timestamp(period["last"])


def _load_earthquakes(min_mag, start_date, end_date):
    """Bazadagi katalogdan sana va magnituda bo'yicha tanlangan zilzilalar."""
    rows = Catalog.objects.filter(
        Mb__gte=min_mag, Event_date__range=(start_date.date(), end_date.date())
    ).order_by("Event_date", "Event_time").values("Event_date", "Latitude", "Longitude", MAIN_MAGNITUDE_COLUMN)
    df = pd.DataFrame(list(rows), columns=["Event_date", "Latitude", "Longitude", MAIN_MAGNITUDE_COLUMN])
    df["Event_date"] = pd.to_datetime(df["Event_date"])
    return df


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def api_analyze(request):
    """
    Body (JSON):
    {
      "wells": [...], "params": [...],          (majburiy)
      "window_years": 5, "anomaly_duration": 5, "std_factor": 2.0,
      "timedelta_before": 30, "timedelta_after": 10,
      "min_mag": 4.0, "min_mlgr": 2.5,
      "start_date": "YYYY-MM-DD" (ixtiyoriy), "end_date": "..." (ixtiyoriy),
      "median_window": 7 (ixtiyoriy)
    }
    """
    req = InformativityRequestSerializer(data=request.data)
    if not req.is_valid():
        first_error = next(iter(req.errors.values()))
        msg = first_error[0] if isinstance(first_error, list) else str(first_error)
        return Response(
            {"error": str(msg), "details": req.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )
    v = req.validated_data

    selected_keys = v["wells"]
    selected_params = v["params"]
    window_years = v["window_years"]
    anomaly_duration = v["anomaly_duration"]
    std_factor = v["std_factor"]
    timedelta_before = v["timedelta_before"]
    timedelta_after = v["timedelta_after"]
    min_mag = v["min_mag"]
    min_mlgr = v["min_mlgr"]
    median_window = v["median_window"]

    start_date = pd.Timestamp(v["start_date"]) if v["start_date"] else None
    end_date = pd.Timestamp(v["end_date"]) if v["end_date"] else None

    lst_stansiya, well_coords = fetch_data()

    period = _catalog_period()
    if period is None:
        return Response(
            {"error": "Bazadagi zilzilalar katalogi bo'sh. Avval Katalog sahifasida yuklang."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    start_date = max(start_date, period[0]) if start_date is not None else period[0]
    end_date = min(end_date, period[1]) if end_date is not None else period[1]

    earthquakes_df = _load_earthquakes(min_mag, start_date, end_date)
    if earthquakes_df.empty:
        return Response(
            {"error": "Tanlangan parametrlar bo'yicha zilzilalar topilmadi."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    results_table = []
    series_out = []

    engine = get_db_engine()
    conn = engine.connect()
    try:
        for key in selected_keys:
            _, skvajina = key.split(" | ") if " | " in key else ("", key)
            skvajina = skvajina.strip()
            coords = well_coords.get(skvajina)
            if not coords:
                logger.warning(f"Koordinatalar topilmadi: {skvajina}")
                continue
            lat, lon = coords

            # Shu quduq uchun M/lgR filtri
            eq = earthquakes_df.copy()
            eq["R(km)"] = np.round(
                destenc_vectorized(lat, lon, eq["Latitude"], eq["Longitude"])
            )
            with np.errstate(divide="ignore", invalid="ignore"):
                eq["M/lgR"] = np.where(
                    eq["R(km)"] > 1, eq[MAIN_MAGNITUDE_COLUMN] / np.log10(eq["R(km)"]), np.nan
                )
            eq = eq[eq["M/lgR"] >= min_mlgr]
            eq = dedupe_same_day(eq, MAIN_MAGNITUDE_COLUMN)
            if eq.empty:
                continue

            for param in selected_params:
                ssdi_id = lst_stansiya.get(key, {}).get(param)
                if not ssdi_id:
                    continue

                try:
                    data = conn.execute(
                        # 0 "ma'lumot yo'q" degani (NULL ham bu shartdan o'tmaydi)
                        text(f"SELECT date, `{ssdi_id}` FROM alldata WHERE `{ssdi_id}` != 0")
                    ).fetchall()
                except Exception as e:
                    logger.error(f"Query xatosi {key} - {param}: {e}")
                    continue
                if not data:
                    continue

                df = pd.DataFrame(data, columns=["date", "value"])
                df["date"] = pd.to_datetime(df["date"], errors="coerce")
                df.dropna(subset=["date", "value"], inplace=True)
                # Oxirgi kun to'liq kiradi (o'lchov 08:30 da bo'lsa ham)
                df = df[(df["date"] >= start_date)
                        & (df["date"] < end_date + pd.Timedelta(days=1))]
                if df.empty:
                    continue

                # 1-qadam: median (eski view bilan aynan bir xil tartib)
                if median_window and median_window > 0:
                    daily = (
                        df.groupby(df["date"].dt.date)["value"]
                        .median().reset_index()
                        .rename(columns={"value": "daily_median"})
                    )
                    daily["rolling_median"] = (
                        daily["daily_median"]
                        .rolling(window=median_window, min_periods=1, center=True)
                        .median()
                    )
                    df = pd.DataFrame({
                        "date": pd.to_datetime(daily["date"]),
                        "value": daily["rolling_median"].values,
                    }).dropna(subset=["value"])
                    if df.empty:
                        continue

                # 2-qadam: faqat qisqa bo'shliqlarni interpolatsiya qilish.
                # Uzun bo'shliqlar kuzatilmagan kun bo'lib qoladi.
                values = fill_short_gaps(
                    df.set_index("date")["value"].astype(float), MAX_GAP_DAYS
                )
                if values.empty:
                    continue

                inf = calculate_informativity_improved(
                    values, eq, window_years,
                    anomaly_duration, std_factor,
                    timedelta_before, timedelta_after,
                )
                if not inf:
                    continue

                results_table.append({
                    "skvajina": skvajina,
                    "parametr": param,
                    "T": int(inf["T"]),
                    "t": int(inf["t"]),
                    "n": int(inf["n"]),
                    "m": int(inf["m"]),
                    "t_anom": int(inf["t_anom"]),
                    "t_T": round(float(inf["t_T"]), 4),
                    "m_n": round(float(inf["m_n"]), 4),
                    "phi_xi": round(float(inf["phi_xi"]), 4),
                    "q": round(float(inf["q"]), 4),
                    "reliability": inf["reliability"],
                    "informativity": inf["informativity"],
                })

                # Grafik uchun seriya: bo'shliqlar null bo'lib qoladi,
                # shunda chiziq ularni to'g'ri chiziq bilan ulamaydi.
                plot = values.asfreq("D")
                if len(plot) > 5000:
                    plot = plot.resample("W").median()
                dates = plot.index
                plot_values = [
                    None if pd.isna(x) else round(float(x), 6) for x in plot.values
                ]

                captured = set(inf["captured_earthquakes"])
                used = eq.loc[inf["used_earthquakes"]]
                eq_list = [
                    {
                        "date": row["Event_date"].strftime("%Y-%m-%d"),
                        "mb": round(float(row[MAIN_MAGNITUDE_COLUMN]), 2),
                        "captured": idx in captured,
                    }
                    for idx, row in used.iterrows()
                ]

                series_out.append({
                    "key": key,
                    "skvajina": skvajina,
                    "param": param,
                    "lat": lat,
                    "lon": lon,
                    "q": round(float(inf["q"]), 4),
                    "dates": [d.strftime("%Y-%m-%d") for d in dates],
                    "values": plot_values,
                    # Hisobda ishlatilgan chegaralar (har segment uchun)
                    "segments": [
                        {
                            "start": seg["start"], "end": seg["end"],
                            "mean": round(seg["mean"], 6),
                            "upper": round(seg["upper"], 6),
                            "lower": round(seg["lower"], 6),
                        }
                        for seg in inf["segment_results"]
                    ],
                    "anomalies": [
                        {"start": a, "end": b} for a, b in inf["anomaly_intervals"]
                    ],
                    "std_factor": std_factor,
                    "earthquakes": eq_list,
                })
    finally:
        conn.close()

    if not results_table:
        return Response(
            {"error": "Hech qanday natija topilmadi."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    results_table.sort(key=lambda r: r["q"], reverse=True)
    series_out.sort(key=lambda s: s["q"], reverse=True)

    return Response({
        "results": results_table,
        "series": series_out,
        "map": {
            "wells": [
                {"name": name, "lat": la, "lon": lo,
                 "selected": any(name == s["skvajina"] for s in series_out)}
                for name, (la, lo) in well_coords.items()
            ],
        },
        "meta": {
            "window_years": window_years, "std_factor": std_factor,
            "timedelta_before": timedelta_before, "timedelta_after": timedelta_after,
            "max_gap_days": MAX_GAP_DAYS,
            "min_mag": min_mag, "min_mlgr": min_mlgr,
            "period_start": start_date.strftime("%Y-%m-%d"),
            "period_end": end_date.strftime("%Y-%m-%d"),
        },
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def api_export(request):
    """
    Frontend tahlil natijalarini shu endpointga qaytarib yuboradi,
    javobda tayyor Excel fayl keladi. Session ishlatilmaydi (JWT bilan mos).

    Body: { "results": [ {skvajina, parametr, T, t, n, m, t_T, m_n, phi_xi, q,
                          reliability, informativity}, ... ] }
    """
    req = ExportRequestSerializer(data=request.data)
    if not req.is_valid():
        return Response(
            {"error": "Natijalar yo'q. Avval tahlil o'tkazing.", "details": req.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )
    results = req.validated_data["results"]

    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True})
    ws = workbook.add_worksheet("Informativlik")

    header = workbook.add_format({
        "bold": True, "bg_color": "#28a745", "font_color": "white",
        "border": 1, "align": "center", "valign": "vcenter",
    })
    cell = workbook.add_format({"border": 1, "align": "center"})
    cell_left = workbook.add_format({"border": 1, "align": "left"})

    headers = [
        "№", "Skvajina", "Parametr", "T (kun)", "t (xavf kunlari)", "n (zilz.)",
        "m (tut.)", "t/T", "m/n", "Φ(ξ)", "q", "Ishonchlilik", "Informativlik",
        "Anomaliya kunlari",
    ]
    ws.set_column("A:A", 5)
    ws.set_column("B:C", 15)
    ws.set_column("D:G", 10)
    ws.set_column("H:K", 12)
    ws.set_column("L:M", 20)
    ws.set_column("N:N", 12)

    for col, h in enumerate(headers):
        ws.write(0, col, h, header)

    for row, res in enumerate(results, start=1):
        ws.write(row, 0, row, cell)
        ws.write(row, 1, res.get("skvajina", ""), cell_left)
        ws.write(row, 2, res.get("parametr", ""), cell_left)
        ws.write(row, 3, res.get("T", ""), cell)
        ws.write(row, 4, res.get("t", ""), cell)
        ws.write(row, 5, res.get("n", ""), cell)
        ws.write(row, 6, res.get("m", ""), cell)
        ws.write(row, 7, res.get("t_T", ""), cell)
        ws.write(row, 8, res.get("m_n", ""), cell)
        ws.write(row, 9, res.get("phi_xi", ""), cell)
        ws.write(row, 10, res.get("q", ""), cell)
        ws.write(row, 11, res.get("reliability", ""), cell_left)
        ws.write(row, 12, res.get("informativity", ""), cell_left)
        ws.write(row, 13, res.get("t_anom", ""), cell)

    workbook.close()
    output.seek(0)

    response = HttpResponse(
        output.read(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="informativlik.xlsx"'
    return response
