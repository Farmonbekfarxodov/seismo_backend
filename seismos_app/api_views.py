"""
seismos_app uchun JSON API qatlami (React frontend uchun).

Eski views.py'dagi HTML render qiladigan view'larga tegilmagan — bu fayl
ularning yonida ishlaydi va o'sha yerdagi tayyor funksiyalarni qayta ishlatadi:
fetch_data, fetch_and_filter_earthquakes, destenc_vectorized.

Endpointlar:
  GET  /seismos/api/options/  — quduqlar, parametrlar, median oynalari, koordinatalar
  POST /seismos/api/series/   — tanlangan quduq+parametrlar uchun vaqt qatorlari,
                                statistika va tegishli zilzilalar (M/lgR filtri bilan)
  GET  /seismos/api/well-series/ — bitta quduqning barcha parametrlari (0 qiymatlari bilan)
"""

import logging

import numpy as np
import pandas as pd
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from sqlalchemy import text

from .serializers import SeriesRequestSerializer
from .views import (
    fetch_data,
    fetch_and_filter_earthquakes,
    destenc_vectorized,
    get_db_engine,
    get_well_detailed_info,
    DEFAULT_ELEMENTS_GROUPS,
)

logger = logging.getLogger(__name__)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def api_layers(request):
    """Xarita qatlamlari: yer yoriqlari (AFEAD) va seysmogen zonalar.

    Shapefile'lar GeoJSON'ga aylantirilib, geometriya soddalashtiriladi
    (payload ~1MB gacha) va 24 soat keshlanadi.
    Eski folium xaritadagi load_all_cracks_shapefiles /
    load_seismogenic_zones qatlamlarining aynan o'zi.
    """
    import glob
    import json
    import os

    import geopandas as gpd
    from django.conf import settings
    from django.core.cache import cache

    # Redis ishlamayotgan bo'lsa ham endpoint ishlashda davom etadi
    # (shunchaki keshsiz, har safar qayta hisoblaydi)
    try:
        # v4: zonalarga zone_number/roman maydonlari qo'shildi — kalit
        # versiyasi oshirildi, aks holda eski (raqamsiz) kesh 24 soat
        # davomida qaytarilib turardi.
        cached = cache.get("seismos_map_layers_v4")
        if cached:
            return Response(cached)
    except Exception as e:
        logger.warning(f"Kesh o'qishda xato (Redis ishlayaptimi?): {e}")

    # Shapefile'lar joylashuvi loyihadan loyihaga farq qiladi — bir necha
    # ehtimoliy joyni ketma-ket tekshiramiz, .shp fayl topilgan birinchisini olamiz.
    candidate_dirs = [
        os.path.join(settings.BASE_DIR, "seismos_app", "static", "shapefiles"),
        os.path.join(settings.BASE_DIR, "static", "shapefiles"),
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "shapefiles"),
        os.path.join(os.path.dirname(__file__), "static", "shapefiles"),
    ]
    shp_dir = next(
        (d for d in candidate_dirs
         if os.path.isdir(d) and glob.glob(os.path.join(d, "*.shp"))),
        candidate_dirs[0],
    )
    logger.info(f"Shapefile papkasi: {shp_dir}")
    if not (os.path.isdir(shp_dir) and glob.glob(os.path.join(shp_dir, "*.shp"))):
        logger.warning(
            "Shapefile topilmadi! Tekshirilgan joylar: " + "; ".join(candidate_dirs)
        )

    def load_many(patterns, keep_cols):
        frames = []
        for pattern in patterns:
            for path in glob.glob(os.path.join(shp_dir, pattern)):
                try:
                    gdf = gpd.read_file(path)
                    if gdf.crs and gdf.crs.to_epsg() != 4326:
                        gdf = gdf.to_crs(4326)
                    cols = [c for c in keep_cols if c in gdf.columns]
                    frames.append(gdf[cols + ["geometry"]])
                except Exception as e:
                    logger.error(f"Shapefile o'qishda xato {path}: {e}")
        if not frames:
            return None
        merged = pd.concat(frames, ignore_index=True)
        # Kuchliroq soddalashtirish: xarita masshtabida farq sezilmaydi,
        # lekin nuqtalar soni (va render vaqti) bir necha barobar kamayadi
        merged["geometry"] = merged.geometry.simplify(0.005)
        geo = json.loads(merged.to_json())

        # Koordinatalarni 4 xonagacha yaxlitlash (~11 m aniqlik) — JSON hajmi ~40% kichrayadi
        def _round(coords):
            if isinstance(coords, (list, tuple)):
                if coords and isinstance(coords[0], (int, float)):
                    return [round(coords[0], 4), round(coords[1], 4)]
                return [_round(x) for x in coords]
            return coords

        for feat in geo.get("features", []):
            geom = feat.get("geometry") or {}
            if "coordinates" in geom:
                geom["coordinates"] = _round(geom["coordinates"])
        return geo

    def _to_roman(num):
        """Butun sonni rim raqamiga o'zgartiradi (v1 folium xaritasidagi bilan bir xil)."""
        vals = [1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1]
        syms = ["M", "CM", "D", "CD", "C", "XC", "L", "XL", "X", "IX", "V", "IV", "I"]
        roman, i = "", 0
        while num > 0:
            while num >= vals[i]:
                roman += syms[i]
                num -= vals[i]
            i += 1
        return roman

    cracks = load_many(["AFEAD_*.shp", "Export_Output*.shp"], ["NAME", "RATE"])
    zones = load_many(
        ["Seysmogen_*.shp"], ["seysmogen_", "hududiy_ma", "seysmogen1", "OBJECTID"]
    )
    if zones:
        # Har bir zonaga v1 xaritasidagi bilan bir xil tartibda (OBJECTID,
        # bo'lmasa qator tartibi) rim raqami beriladi — xaritadagi belgi va
        # yon tarafdagi "shartli belgilar" ro'yxati shu raqam orqali bog'lanadi.
        for i, feat in enumerate(zones.get("features", [])):
            props = feat.setdefault("properties", {}) or {}
            try:
                zone_number = int(props["OBJECTID"]) if props.get("OBJECTID") is not None else i + 1
            except (TypeError, ValueError):
                zone_number = i + 1
            props["zone_number"] = zone_number
            props["roman"] = _to_roman(zone_number)

    payload = {"cracks": cracks, "zones": zones}
    # Faqat haqiqiy ma'lumot keshlanadi — null natija keshlanmaydi,
    # aks holda fayl topilmagan holat 24 soat "yopishib" qolardi
    if cracks is not None or zones is not None:
        try:
            cache.set("seismos_map_layers_v4", payload, 60 * 60 * 24)
        except Exception as e:
            logger.warning(f"Kesh yozishda xato (Redis ishlayaptimi?): {e}")
    return Response(payload)

MEDIAN_VALUES = [3, 5, 7, 15, 31, 91, 183, 365, 731]

# Bitta seriya uchun frontendga yuboriladigan maksimal nuqtalar soni.
# Bundan ko'p bo'lsa kunlik medianga avtomatik siqiladi (grafik sifatiga
# ta'sir qilmaydi, brauzer esa sekinlashmaydi).
MAX_POINTS_PER_SERIES = 3000


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def api_options(request):
    """Tanlash sahifasi uchun boshlang'ich ma'lumotlar."""
    lst_stansiya, well_coords = fetch_data()

    all_params = sorted(set(sum(DEFAULT_ELEMENTS_GROUPS.values(), [])))

    # "Mavjud ma'lumotlar oralig'i" banneri uchun (eski sahifadagidek)
    data_min_date, data_max_date = None, None
    try:
        engine = get_db_engine()
        with engine.connect() as conn:
            row = conn.execute(text("SELECT MIN(date), MAX(date) FROM alldata")).fetchone()
            if row and row[0]:
                data_min_date = pd.to_datetime(row[0]).strftime("%Y-%m-%d")
                data_max_date = pd.to_datetime(row[1]).strftime("%Y-%m-%d")
    except Exception as e:
        logger.warning(f"Data oralig'ini olishda xato: {e}")

    return Response({
        "wells": sorted(lst_stansiya.keys()),
        "params": all_params,
        "param_groups": DEFAULT_ELEMENTS_GROUPS,
        "median_values": MEDIAN_VALUES,
        "data_min_date": data_min_date,
        "data_max_date": data_max_date,
        "well_coords": {
            name: {"lat": lat, "lon": lon}
            for name, (lat, lon) in well_coords.items()
        },
    })


def _load_series(conn, ssdi_id, start_date, end_date, median_window):
    """Bitta (quduq, parametr) juftligi uchun tozalangan vaqt qatorini yuklaydi.

    Eski generate_all_graphs ichidagi ma'lumot yig'ish mantiqining ko'chirmasi,
    faqat grafiksiz — sof sonlar qaytaradi.
    """
    query = text(f"SELECT date, `{ssdi_id}` FROM alldata WHERE `{ssdi_id}` IS NOT NULL")
    data = conn.execute(query).fetchall()
    if not data:
        return None

    df = pd.DataFrame(data, columns=["date", "value"])
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df[(df["value"] != 0) & df["value"].notna() & df["date"].notna()]
    if df.empty:
        return None

    if start_date is not None:
        df = df[df["date"] >= start_date]
    if end_date is not None:
        df = df[df["date"] <= end_date]
    if df.empty or len(df) < 2:
        return None

    # alldata da qatorlar qo'shilish tartibida qaytadi. Keyinroq yuklangan eski
    # sanalar (bo'shliqlarni to'ldirish) jadval oxirida bo'ladi va saralanmasa
    # grafik chizig'i orqaga "sakraydi". Shuning uchun sana bo'yicha saralanadi.
    df = df.sort_values("date", kind="stable").reset_index(drop=True)

    # Median oyna (foydalanuvchi tanlagan bo'lsa) — kunlik median + rolling median
    if median_window and median_window > 0:
        daily = (
            df.groupby(df["date"].dt.date)["value"]
            .median()
            .reset_index()
            .rename(columns={"value": "daily_median"})
        )
        daily["rolling"] = (
            daily["daily_median"]
            .rolling(window=median_window, min_periods=1, center=True)
            .median()
        )
        dates = pd.to_datetime(daily["date"])
        values = daily["rolling"]
    else:
        dates = df["date"]
        values = df["value"]

    # Juda katta seriyalarni kunlik medianga siqish (frontend uchun)
    if len(values) > MAX_POINTS_PER_SERIES:
        tmp = pd.DataFrame({"date": dates, "value": values})
        daily = tmp.groupby(tmp["date"].dt.date)["value"].median().reset_index()
        dates = pd.to_datetime(daily["date"])
        values = daily["value"]

    values = pd.to_numeric(values, errors="coerce")
    mask = values.notna()
    dates, values = dates[mask], values[mask]
    if len(values) < 2:
        return None

    mean = float(np.mean(values))
    sigma = float(np.std(values))
    if sigma == 0 or np.isnan(sigma) or np.isnan(mean):
        return None

    return {
        "dates": [d.strftime("%Y-%m-%d") for d in dates],
        "values": [round(float(v), 6) for v in values],
        "mean": round(mean, 6),
        "sigma": round(sigma, 6),
    }


def _earthquakes_for_well(eq_df, well_lat, well_lon, min_mag, min_mlgr, filter_mode):
    """Berilgan quduq uchun tegishli zilzilalarni M/lgR yoki Mb bo'yicha filtrlaydi."""
    if eq_df is None or eq_df.empty:
        return []

    df = eq_df.copy()

    if filter_mode == "mb":
        df = df[df["Mb"] >= min_mag]
        df["R(km)"] = np.round(
            destenc_vectorized(well_lat, well_lon, df["Latitude"], df["Longitude"])
        )
        df["M/lgR"] = np.nan
    else:
        df["R(km)"] = np.round(
            destenc_vectorized(well_lat, well_lon, df["Latitude"], df["Longitude"])
        )
        with np.errstate(divide="ignore", invalid="ignore"):
            df["M/lgR"] = np.where(
                df["R(km)"] > 1, df["Mb"] / np.log10(df["R(km)"]), np.nan
            )
        df = df[(df["Mb"] >= min_mag) & (df["M/lgR"] >= min_mlgr)]

    df = df.dropna(subset=["combined_datetime"])

    return [
        {
            "datetime": row["combined_datetime"].strftime("%Y-%m-%dT%H:%M:%S"),
            "lat": float(row["Latitude"]),
            "lon": float(row["Longitude"]),
            "mb": round(float(row["Mb"]), 2),
            "depth": float(row["Depth"]) if pd.notna(row["Depth"]) else None,
            "r_km": float(row["R(km)"]) if pd.notna(row["R(km)"]) else None,
            "mlgr": round(float(row["M/lgR"]), 2) if pd.notna(row["M/lgR"]) else None,
        }
        for _, row in df.iterrows()
    ]


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def api_series(request):
    """
    Body (JSON):
    {
      "selected_keys":   ["Stansiya | Skvajina", ...],   (majburiy)
      "selected_params": ["He", "CH4", ...],             (bo'sh bo'lsa — barchasi)
      "min_mag":       4.0,
      "min_mlgr":      2.5,
      "filter_mode":   "mlgr" | "mb",
      "start_date":    "YYYY-MM-DD"  (ixtiyoriy),
      "end_date":      "YYYY-MM-DD"  (ixtiyoriy),
      "median_window": 7             (ixtiyoriy, MEDIAN_VALUES dan)
    }
    """
    req = SeriesRequestSerializer(data=request.data)
    if not req.is_valid():
        # Birinchi xato matnini eski uslubda qaytaramiz (frontend shu formatni kutadi)
        first_error = next(iter(req.errors.values()))
        msg = first_error[0] if isinstance(first_error, list) else str(first_error)
        return Response(
            {"error": str(msg), "details": req.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )
    v = req.validated_data

    selected_keys = v["selected_keys"]
    selected_params = v["selected_params"] or sorted(
        set(sum(DEFAULT_ELEMENTS_GROUPS.values(), []))
    )
    min_mag = v["min_mag"]
    min_mlgr = v["min_mlgr"]
    sigma_factor = v["sigma"]
    segment_years = v["segment_years"]
    median_window = v["median_window"]
    filter_mode = v["filter_mode"]

    start_date = pd.Timestamp(v["start_date"]) if v["start_date"] else pd.to_datetime("1984-01-01")
    end_date = pd.Timestamp(v["end_date"]) if v["end_date"] else None

    lst_stansiya, well_coords = fetch_data()
    eq_df = fetch_and_filter_earthquakes(min_mag=min_mag, start_date=start_date, end_date=end_date)

    series_out = []
    # Xarita uchun: har quduq zilzilalarini (grafik bilan AYNAN bir xil
    # filtrlangan) to'playmiz — koordinata bo'yicha, dublikatsiz
    map_eq_by_coord = {}
    engine = get_db_engine()
    conn = engine.connect()
    try:
        for key in selected_keys:
            _, skvajina = key.split(" | ") if " | " in key else ("", key)
            coords = well_coords.get(skvajina.strip())

            # Shu quduq uchun zilzilalar (barcha parametrlariga bitta ro'yxat)
            well_earthquakes = []
            if coords:
                well_earthquakes = _earthquakes_for_well(
                    eq_df, coords[0], coords[1], min_mag, min_mlgr, filter_mode
                )
                # Xarita uchun: shu quduq zilzilalarini koordinata bo'yicha
                # to'playmiz. Bir zilzila bir necha quduqqa yaqin bo'lsa,
                # eng katta M/lgR (eng yaqin) qiymatli nusxa qoladi.
                for we in well_earthquakes:
                    ck = (round(we["lat"], 4), round(we["lon"], 4))
                    prev = map_eq_by_coord.get(ck)
                    if prev is None or (we.get("mlgr") or 0) > (prev.get("mlgr") or 0):
                        map_eq_by_coord[ck] = we

            for param in selected_params:
                ssdi_id = lst_stansiya.get(key, {}).get(param)
                if not ssdi_id:
                    continue
                try:
                    series = _load_series(conn, ssdi_id, start_date, end_date, median_window)
                except Exception as e:
                    logger.error(f"Series query error {key} - {param}: {e}")
                    continue
                if series is None:
                    continue

                # Sigma-faktorli chegaralar (eski grafikdagi mean ± σ·std)
                upper = series["mean"] + sigma_factor * series["sigma"]
                lower = series["mean"] - sigma_factor * series["sigma"]

                # Yillik segmentlar (eski "Yillik UB/LB (Ny)" chiziqlari):
                # ma'lumot N-yillik guruhlarga bo'linib, har biriga alohida chegara
                segments = []
                if segment_years and segment_years > 0:
                    seg_df = pd.DataFrame({
                        "date": pd.to_datetime(series["dates"]),
                        "value": series["values"],
                    })
                    seg_df["group"] = (seg_df["date"].dt.year // segment_years) * segment_years
                    for g, grp in seg_df.groupby("group"):
                        if len(grp) < 2:
                            continue
                        g_mean = float(grp["value"].mean())
                        g_std = float(grp["value"].std())
                        segments.append({
                            "start": grp["date"].min().strftime("%Y-%m-%d"),
                            "end": grp["date"].max().strftime("%Y-%m-%d"),
                            "ub": round(g_mean + sigma_factor * g_std, 6),
                            "lb": round(g_mean - sigma_factor * g_std, 6),
                        })

                series_out.append({
                    "key": key,
                    "skvajina": skvajina.strip(),
                    "param": param,
                    "lat": coords[0] if coords else None,
                    "lon": coords[1] if coords else None,
                    **series,
                    "upper": round(upper, 6),
                    "lower": round(lower, 6),
                    "segments": segments,
                    "earthquakes": well_earthquakes,
                })
    finally:
        conn.close()

    # Xarita zilzilalari — yuqorida har quduq uchun hisoblangan (grafik bilan
    # AYNAN bir xil filtrlangan) zilzilalardan to'plandi. Bu grafik va xarita
    # doim mos bo'lishini kafolatlaydi.
    map_earthquakes = list(map_eq_by_coord.values())

    selected_wells = {
        (k.split(" | ")[1].strip() if " | " in k else k) for k in selected_keys
    }

    # Juda ko'p zilzila brauzerni sekinlatadi — eng katta 1500 tasi ko'rsatiladi
    earthquakes_truncated = False
    MAX_MAP_EQ = 1500
    if len(map_earthquakes) > MAX_MAP_EQ:
        map_earthquakes.sort(key=lambda e: e["mb"], reverse=True)
        map_earthquakes = map_earthquakes[:MAX_MAP_EQ]
        earthquakes_truncated = True

    return Response({
        "series": series_out,
        "map": {
            "wells": [
                {
                    "name": name,
                    "lat": lat,
                    "lon": lon,
                    "selected": name in selected_wells,
                }
                for name, (lat, lon) in well_coords.items()
            ],
            "earthquakes": map_earthquakes,
        },
        "meta": {
            "min_mag": min_mag,
            "min_mlgr": min_mlgr,
            "filter_mode": filter_mode,
            "median_window": median_window,
            "series_count": len(series_out),
            "earthquakes_truncated": earthquakes_truncated,
        },
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def api_well_info(request):
    """Bitta skvajinaning batafsil ma'lumoti (popup bosilganda yuklanadi).

    Mineralizatsiya rasmi (base64, bir necha MB bo'lishi mumkin) shu sababli
    asosiy tahlil javobiga qo'shilmaydi — faqat kerak bo'lganda olinadi.
    """
    name = (request.GET.get("name") or "").strip()
    if not name:
        return Response({"error": "name parametri kerak"}, status=status.HTTP_400_BAD_REQUEST)
    try:
        info = get_well_detailed_info(name)
        return Response(info)
    except Exception as e:
        logger.error(f"Well info xato ({name}): {e}")
        return Response({"error": "Ma'lumot olinmadi"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

def _load_daily_values(conn, ssdi_id):
    """Bitta parametrning butun tarixi, kunlik qiymat ko'rinishida.

    _load_series'dan farqi: 0 qiymatlar TASHLAB YUBORILMAYDI va qator
    siqilmaydi. 0 "o'lchanmagan" yoki haqiqiy 0 ekani hal qilinmagan, shuning
    uchun ularni ko'rsatish/yashirishni frontend tanlaydi.
    Bir kunda bir nechta o'lchov bo'lsa, noldan farqlilarining medianasi olinadi;
    kunning hamma o'lchovi 0 bo'lsa, 0 qoladi.
    """
    query = text(f"SELECT date, `{ssdi_id}` FROM alldata WHERE `{ssdi_id}` IS NOT NULL")
    data = conn.execute(query).fetchall()
    if not data:
        return None

    df = pd.DataFrame(data, columns=["date", "value"])
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df.dropna()
    if df.empty:
        return None

    nonzero = df[df["value"] != 0].groupby("date")["value"].median()
    all_days = pd.Index(df["date"].unique()).sort_values()
    daily = nonzero.reindex(all_days, fill_value=0.0)
    return {
        "dates": [d.strftime("%Y-%m-%d") for d in daily.index],
        "values": [round(float(v), 6) for v in daily],
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def api_well_series(request):
    """Bitta skvajinaning barcha parametrlari (quduq grafiklari sahifasi).

    GET /seismos/api/well-series/?key=Stansiya | Skvajina
    """
    key = (request.GET.get("key") or "").strip()
    if not key:
        return Response({"error": "key parametri kerak"}, status=status.HTTP_400_BAD_REQUEST)

    lst_stansiya, _ = fetch_data()
    if key not in lst_stansiya:
        return Response({"error": "Bunday skvajina topilmadi"}, status=status.HTTP_404_NOT_FOUND)

    series, failed = {}, []
    with get_db_engine().connect() as conn:
        for param in sum(DEFAULT_ELEMENTS_GROUPS.values(), []):
            ssdi_id = lst_stansiya[key].get(param)
            if not ssdi_id:
                continue
            try:
                loaded = _load_daily_values(conn, ssdi_id)
            except Exception as e:
                logger.error(f"Quduq grafigi: {key}/{param} o'qishda xato: {e}")
                failed.append(param)
                continue
            if loaded:
                series[param] = loaded

    return Response({"key": key, "series": series, "failed": failed})


from .serializers import EpochRequestSerializer

MAX_EPOCH_CHARTS = 200


def _load_raw_series(conn, ssdi_id):
    """Bitta parametrning butun vaqt qatori (sana filtrsiz, medianasiz).

    Epoch tahlilida har bir zilzila atrofidan kesib olinadi, shuning uchun
    bir marta o'qib, keyin xotirada kesish tezroq.
    """
    query = text(f"SELECT date, `{ssdi_id}` FROM alldata WHERE `{ssdi_id}` IS NOT NULL")
    data = conn.execute(query).fetchall()
    if not data:
        return None
    df = pd.DataFrame(data, columns=["date", "value"])
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df[(df["value"] != 0) & df["value"].notna() & df["date"].notna()]
    if df.empty:
        return None
    # Bir kunda bir nechta o'lchov bo'lsa — kunlik median
    daily = df.groupby(df["date"].dt.normalize())["value"].median()
    # Sigma BUTUN TARIX bo'yicha hisoblanadi (oyna ichidagi emas) —
    # shuning uchun uni shu yerda, kesishdan oldin olamiz
    stats = {
        "mean": float(daily.mean()),
        "std": float(daily.std()) if len(daily) > 1 else 0.0,
    }
    return daily, stats

@api_view(["POST"])
@permission_classes([IsAuthenticated])
def api_epoch_analysis(request):
    """Zilzila tahlili: har bir mos zilzila uchun alohida oyna grafigi.

    Zilzila sanasi = 0-kun. X o'qi nisbiy kunlarda: -days_before ... +days_after.
    Ma'lumot yo'q kunlar null bo'lib qaytadi — grafikda tabiiy uzilish
    (gap) sifatida ko'rinadi, sun'iy to'ldirish qilinmaydi.
    """
    req = EpochRequestSerializer(data=request.data)
    if not req.is_valid():
        first_error = next(iter(req.errors.values()))
        msg = first_error[0] if isinstance(first_error, list) else str(first_error)
        return Response({"error": str(msg), "details": req.errors},
                        status=status.HTTP_400_BAD_REQUEST)
    v = req.validated_data

    selected_keys = v["selected_keys"]
    selected_params = v["selected_params"] or sorted(
        set(sum(DEFAULT_ELEMENTS_GROUPS.values(), []))
    )
    min_mag, min_mlgr = v["min_mag"], v["min_mlgr"]
    days_before, days_after = v["days_before"], v["days_after"]

    start_date = pd.Timestamp(v["start_date"]) if v.get("start_date") else pd.to_datetime("1984-01-01")
    end_date = pd.Timestamp(v["end_date"]) if v.get("end_date") else None

    lst_stansiya, well_coords = fetch_data()
    # Sana oralig'i — ZILZILALARNI tanlash uchun
    eq_df = fetch_and_filter_earthquakes(min_mag=min_mag, start_date=start_date, end_date=end_date)

    charts = []
    truncated = False
    engine = get_db_engine()
    conn = engine.connect()
    try:
        for key in selected_keys:
            _, skvajina = key.split(" | ") if " | " in key else ("", key)
            coords = well_coords.get(skvajina.strip())
            if not coords:
                continue

            # Seysmik tahlil bilan AYNAN bir xil M/lgR filtri
            well_eqs = _earthquakes_for_well(
                eq_df, coords[0], coords[1], min_mag, min_mlgr, "mlgr"
            )
            if not well_eqs:
                continue

            for param in selected_params:
                ssdi_id = lst_stansiya.get(key, {}).get(param)
                if not ssdi_id:
                    continue
                try:
                    loaded = _load_raw_series(conn, ssdi_id)
                except Exception as e:
                    logger.error(f"Epoch: {key}/{param} o'qishda xato: {e}")
                    continue
                if loaded is None:
                    continue
                daily, stats = loaded
                if daily.empty:
                    continue

                for eq in well_eqs:
                    if len(charts) >= MAX_EPOCH_CHARTS:
                        truncated = True
                        break

                    eq_day = pd.Timestamp(eq["datetime"]).normalize()
                    win_start = eq_day - pd.Timedelta(days=days_before)
                    win_end = eq_day + pd.Timedelta(days=days_after)

                    window = daily[(daily.index >= win_start) & (daily.index <= win_end)]
                    if window.empty:
                        continue  # bu oynada umuman ma'lumot yo'q

                    # To'liq kun diapazoni: yo'q kunlar null bo'ladi (gap)
                    offsets, values, dates = [], [], []
                    for off in range(-days_before, days_after + 1):
                        day = eq_day + pd.Timedelta(days=off)
                        offsets.append(off)
                        dates.append(day.strftime("%Y-%m-%d"))
                        val = window.get(day)
                        values.append(round(float(val), 6) if val is not None and pd.notna(val) else None)

                    charts.append({
                        "key": key,
                        "skvajina": skvajina.strip(),
                        "param": param,
                        "earthquake": {
                            "datetime": eq["datetime"],
                            "mb": eq["mb"],
                            "r_km": eq.get("r_km"),
                            "mlgr": eq.get("mlgr"),
                            "depth": eq.get("depth"),
                        },
                        "offsets": offsets,
                        "values": values,
                        "dates": dates,
                        "stats": {
                            "mean": round(stats["mean"], 6),
                            "std": round(stats["std"], 6),
                        },
                        "points_count": int(window.notna().sum()),
                        "days_before": days_before,
                        "days_after": days_after,
                    })
                if len(charts) >= MAX_EPOCH_CHARTS:
                    break
            if len(charts) >= MAX_EPOCH_CHARTS:
                break
    finally:
        conn.close()

    return Response({
        "charts": charts,
        "meta": {
            "count": len(charts),
            "truncated": truncated,
            "min_mag": min_mag,
            "min_mlgr": min_mlgr,
            "days_before": days_before,
            "days_after": days_after,
        },
    })