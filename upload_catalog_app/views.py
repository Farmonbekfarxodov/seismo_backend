import math

import pandas as pd
import requests
import json
import datetime

from django.db.models import Min, Max
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status

from seismos_app.cache_version import CATALOG, bump_version
from .models import Catalog
from .serializers import CatalogSearchSerializer, CatalogSerializer, ManualEntrySerializer

PAGE_SIZE = 100

DATA_URL = "https://api.smrm.uz/api/earthquakes/central-asia"

# Ba'zan klaviatura tili kirillchada qolgan holda yozilgan epitsentr nomlari
# uchraydi — masalan "Аfg'oniston" (birinchi harf kirillcha "А", qolgani
# lotincha). Natijada bir xil joy nomi ikki xil "matn" bo'lib ko'rinadi.
# Faqat bitta so'z ICHIDA ham kirill, ham lotin harf aralashgan holatda
# ishlatiladi — sof kirillcha (masalan ruscha) matnga tegilmaydi.
_CYR_TO_LAT_HOMOGLYPHS = {
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "У": "Y", "Х": "X",
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
}


def normalize_mixed_script(text):
    """Bir so'z ichidagi kirill-lotin aralashmasini (klaviatura xatosi) tuzatadi."""
    if not text:
        return text
    fixed_words = []
    for word in str(text).split():
        has_latin = any(c.isalpha() and c.isascii() for c in word)
        has_cyr_homoglyph = any(c in _CYR_TO_LAT_HOMOGLYPHS for c in word)
        if has_latin and has_cyr_homoglyph:
            word = "".join(_CYR_TO_LAT_HOMOGLYPHS.get(c, c) for c in word)
        fixed_words.append(word)
    return " ".join(fixed_words)


# Tashqi API'dan bir xil hodisa bir necha soniya farq bilan (ba'zan boshqa
# magnitudayoq) ikki marta kelishi mumkin (masalan 2025-10-05 Mb5.4 va
# Mb5.7 — bitta zilzila). Shuning uchun endi shunчaki "oxirgi yozuvdan
# keyin" emas, shu kunning barcha yozuvlariga nisbatan yaqin-dublikatlik
# tekshiriladi.
NEAR_DUP_MAX_SECONDS = 120
NEAR_DUP_MAX_DEG = 0.5


def _is_near_duplicate(candidate_date, candidate_time, lat, lon, existing_same_day):
    """existing_same_day — [(date, time, lat, lon), ...] shu kun uchun."""
    if candidate_time is None:
        return False
    cand_dt = datetime.datetime.combine(candidate_date, candidate_time)
    for ex_date, ex_time, ex_lat, ex_lon in existing_same_day:
        if ex_time is None:
            continue
        delta = abs((cand_dt - datetime.datetime.combine(ex_date, ex_time)).total_seconds())
        if (
            delta <= NEAR_DUP_MAX_SECONDS
            and abs(ex_lat - lat) <= NEAR_DUP_MAX_DEG
            and abs(ex_lon - lon) <= NEAR_DUP_MAX_DEG
        ):
            return True
    return False


# Bazadagi oxirgi zilziladan shuncha kun oldingi yozuvlar ham qayta
# tekshiriladi: ba'zi zilzilalar API'ga kechikib qo'shiladi.
LOOKBACK_DAYS = 60


def _parse_api_date(value):
    try:
        return datetime.datetime.strptime(value, "%d.%m.%Y").date()
    except (ValueError, TypeError):
        return None


def _load_from_date():
    """Shu sanadan oldingi yozuvlar o'qilmaydi (baza bo'sh bo'lsa None)."""
    last_date = Catalog.objects.aggregate(last=Max("Event_date"))["last"]
    return last_date - datetime.timedelta(days=LOOKBACK_DAYS) if last_date else None


def _is_past(page, since):
    """Sahifa yangidan eskiga tartiblangan va butunlay `since` dan oldinmi."""
    dates = [_parse_api_date(item.get("date")) for item in page]
    return (
        since is not None and bool(dates) and None not in dates
        and dates == sorted(dates, reverse=True) and dates[0] < since
    )


def fetch_data_from_api(params, since=None):
    """Yozuvlarni sahifalab oladi, `since` dan eskilariga yetganda to'xtaydi."""
    all_data = []
    page = 1
    try:
        while True:
            response = requests.get(DATA_URL, params={**params, "page": page}, timeout=30)
            response.raise_for_status()
            result = (response.json() or {}).get("result") or {}
            data = result.get("data", [])
            all_data.extend(data)
            if not data or not result.get("next_page_url") or _is_past(data, since):
                return all_data
            page += 1
    except (requests.exceptions.RequestException, json.JSONDecodeError) as e:
        print(f"API dan ma'lumot olishda xato: {e}")
        return None


def save_data_to_db(data_list, since=None):
    """Yangi zilzilalarni saqlaydi. (qo'shilgan, to'liq bo'lmagan) sonini qaytaradi."""
    rows_to_create = []
    incomplete = 0

    # Kun bo'yicha keshlangan mavjud yozuvlar — yaqin-dublikat tekshiruvi
    # uchun (bir necha soniya farqli, ba'zan boshqa magnitudali "bir xil
    # zilzila" holatlarini ushlab qolish uchun kerak).
    existing_by_day = {}

    for item in data_list:
        formatted_date_naive = _parse_api_date(item.get("date"))
        if formatted_date_naive and since and formatted_date_naive < since:
            continue

        try:
            formatted_time = datetime.datetime.strptime(item.get("time"), "%H:%M:%S").time()
            lat, lon, depth, magnitude = (
                float(item.get(k)) for k in ("latitude", "longitude", "depth", "magnitude")
            )
        except (TypeError, ValueError):
            formatted_time = None

        # Bitta to'liq bo'lmagan yozuv qolganlarini to'xtatib qo'ymasligi kerak
        if formatted_date_naive is None or formatted_time is None:
            incomplete += 1
            continue

        if formatted_date_naive not in existing_by_day:
            existing_by_day[formatted_date_naive] = list(
                Catalog.objects.filter(Event_date=formatted_date_naive)
                .values_list("Event_date", "Event_time", "Latitude", "Longitude")
            )

        if _is_near_duplicate(formatted_date_naive, formatted_time, lat, lon, existing_by_day[formatted_date_naive]):
            continue

        new_record = Catalog(
            Event_date=formatted_date_naive,
            Event_time=formatted_time,
            Latitude=lat,
            Longitude=lon,
            Depth=depth,
            Mb=magnitude,
            Epicenter=normalize_mixed_script(item.get('epicenter')) or "",
        )
        rows_to_create.append(new_record)
        # Shu partiya ichida ham takrorlanmasin (API bir marta chaqirilib
        # bir necha bet ma'lumot qaytarsa, o'zaro dublikat bo'lishi mumkin)
        existing_by_day[formatted_date_naive].append(
            (formatted_date_naive, formatted_time, lat, lon)
        )

    rows_to_create.sort(key=lambda r: (r.Event_date, r.Event_time))
    Catalog.objects.bulk_create(rows_to_create)
    return len(rows_to_create), incomplete


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def catalog_list(request):
    """GET /api/catalog/  — so'nggi 20 ta yozuv + sana oralig'i."""
    search = CatalogSearchSerializer(
        data={k: v for k, v in request.query_params.items() if v}
    )
    if not search.is_valid():
        order_error = search.errors.get("non_field_errors")
        return Response(
            {"message": str(order_error[0]) if order_error
             else "Sana noto'g'ri. YYYY-MM-DD ko'rinishida kiriting.",
             "errors": search.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )
    start_date = search.validated_data.get("start_date")
    end_date = search.validated_data.get("end_date")
    all_records = Catalog.objects.all().order_by("-Event_date", "-Event_time")

    #Sana oralig'i bo'yicha filtrlash
    if start_date and end_date:
        records = all_records.filter(Event_date__range=[start_date, end_date])
    elif start_date:
        records = all_records.filter(Event_date__gte=start_date)
    elif end_date:
        records = all_records.filter(Event_date__lte=end_date)
    else:
        records = all_records[:20]

    filtered = bool(start_date or end_date)
    count = records.count() if filtered else len(records)
    page, pages = 1, 1
    # Sahifa so'ralmasa, avvalgidek hammasi qaytadi
    if filtered and "page" in search.validated_data:
        pages = max(1, math.ceil(count / PAGE_SIZE))
        page = min(search.validated_data["page"], pages)
        # id — vaqti bir xil zilzilalar sahifalar orasida takrorlanmasligi uchun
        records = records.order_by("-Event_date", "-Event_time", "-id")[
            (page - 1) * PAGE_SIZE:page * PAGE_SIZE
        ]

    date_range = Catalog.objects.aggregate(
        start_date=Min("Event_date"),
        end_date=Max("Event_date")
    )

    return Response({
        "records": CatalogSerializer(records, many=True).data,
        "start_date": date_range["start_date"],
        "end_date": date_range["end_date"],
        "filtered": filtered,
        "count": count,
        "page": page,
        "pages": pages
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def upload_catalog(request):
    """POST /api/catalog/upload-catalog/ — tashqi API'dan zilzilalarni tortib olish."""
    since = _load_from_date()
    data = fetch_data_from_api({"sort": "datetime_desc", "per_page": 50}, since)

    if data is None:
        return Response(
            {"success": False, "message": "Tashqi API'dan ma'lumot olishda xatolik."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    new_count, incomplete = save_data_to_db(data, since)
    bump_version(CATALOG)
    message = f"{new_count} ta yangi ma'lumot qo'shildi." if new_count > 0 else "Yangi ma'lumotlar yo'q."
    if incomplete:
        message += f" {incomplete} ta yozuv to'liq emas (sana, vaqt, koordinata, chuqurlik yoki magnituda yo'q), o'tkazib yuborildi."

    return Response({
        "success": True,
        "added": new_count,
        "incomplete": incomplete,
        "message": message,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def upload_from_file(request):
    """POST /api/catalog/upload-file/  (multipart/form-data, 'file' maydoni bilan)."""
    uploaded_file = request.FILES.get("file")

    if not uploaded_file:
        return Response(
            {"success": False, "message": "Iltimos, fayl tanlang!"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    ext = uploaded_file.name.split(".")[-1].lower()

    try:
        if ext == "csv":
            df = pd.read_csv(uploaded_file, encoding="utf-8-sig")
        elif ext in ["xlsx", "xls"]:
            df = pd.read_excel(uploaded_file)
        else:
            return Response(
                {"success": False, "message": f"Noto'g'ri fayl turi: {ext}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        added_count, errors = save_file_data_to_db(df)
        bump_version(CATALOG)

        return Response({
            "success": True,
            "added": added_count,
            "errors": errors[:10],
            "error_count": len(errors),
        })

    except Exception as e:
        return Response(
            {"success": False, "message": f"Xatolik: {str(e)}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


def save_file_data_to_db(df):
    """
    Optimallashtirilgan va bardavom versiya:
    - Pandas bilan to'g'ri konvertatsiya (numeric/date/time)
    - Bo'sh yoki noto'g'ri qiymatlarni aniqlash va o'tkazib yuborish
    - Dublikatlar bitta so'rov bilan tekshirish
    - bulk_create bilan saqlash
    """

    # pastga tushuncha: ustun nomlarini kichik harflarga o'tkazamiz
    df.columns = [c.lower() for c in df.columns]

    required_columns = ["date", "time", "latitude", "longitude", "depth", "mb", "epicenter"]
    for col in required_columns:
        if col not in df.columns:
            raise ValueError(f"{col} ustuni topilmadi!")

    # 1) Sana va vaqtlarni parse qilish
    parsed_dates = pd.to_datetime(df['date'], dayfirst=True, errors='coerce')

    # TIME PARSE QILISH - TUZATILGAN QISM
    # Turli xil formatlarni qo'llab-quvvatlash uchun
    def parse_time_column(time_series):
        """Vaqtni parse qilish - turli formatlarni qo'llab-quvvatlaydi"""
        parsed_times = []

        for val in time_series:
            if pd.isna(val) or val == '' or str(val).strip() == '':
                parsed_times.append(None)
                continue

            val_str = str(val).strip()

            try:
                # Avval to'g'ridan-to'g'ri time formatida parse qilishga harakat
                if ':' in val_str:
                    # Format: "14:30:45" yoki "14:30"
                    parts = val_str.split(':')
                    if len(parts) == 3:
                        h, m, s = int(parts[0]), int(parts[1]), int(parts[2])
                        parsed_times.append(datetime.time(h, m, s))
                    elif len(parts) == 2:
                        h, m = int(parts[0]), int(parts[1])
                        parsed_times.append(datetime.time(h, m, 0))
                    else:
                        parsed_times.append(None)
                else:
                    # Agar ':' bo'lmasa, pd.to_datetime bilan harakat qilamiz
                    dt = pd.to_datetime(val_str, errors='coerce')
                    if pd.notna(dt):
                        parsed_times.append(dt.time())
                    else:
                        parsed_times.append(None)
            except:
                parsed_times.append(None)

        return parsed_times

    parsed_times = parse_time_column(df['time'])

    # 2) Raqamli ustunlarni numeric ga o'tkazish
    def to_numeric_series(s):
        s = s.astype(str).str.replace(',', '.')
        s = s.replace(r'^\s*$', pd.NA, regex=True)
        return pd.to_numeric(s, errors='coerce')

    lat_s = to_numeric_series(df['latitude'])
    lon_s = to_numeric_series(df['longitude'])
    depth_s = to_numeric_series(df['depth'])
    mag_s = to_numeric_series(df['mb'])

    # 3) Yangi DataFrame
    clean_df = pd.DataFrame({
        'date': parsed_dates.dt.date,
        'time': parsed_times,
        'latitude': lat_s,
        'longitude': lon_s,
        'depth': depth_s,
        'magnitude': mag_s,
        'epicenter': df['epicenter'].astype(str).fillna('').replace('nan', '')
    }, index=df.index)

    # 4) Aniqlash: qaysi qatorlar yetishmayapti
    missing_mask = (
            clean_df['date'].isna() |
            clean_df['time'].isna() |
            clean_df['latitude'].isna() |
            clean_df['longitude'].isna() |
            clean_df['depth'].isna() |
            clean_df['magnitude'].isna()
    )

    errors = []
    if missing_mask.any():
        missing_idxs = clean_df[missing_mask].index.tolist()
        for idx in missing_idxs[:20]:
            row = df.loc[idx].to_dict()
            missing_cols = clean_df.columns[clean_df.loc[idx].isna()].tolist()
            errors.append(
                f"Qator {idx + 2}: Yetishmayotgan yoki noto'g'ri qiymatlar: {', '.join(missing_cols)} | Asl qiymat: time='{df.loc[idx, 'time']}'")
        if len(missing_idxs) > 20:
            errors.append(f"... va yana {len(missing_idxs) - 20} ta qator noto'g'ri yoki bo'sh qiymatga ega.")

    # 5) Faqat to'g'ri qatorlarni saqlaymiz
    good_df = clean_df[~missing_mask].copy()
    if good_df.empty:
        print("⚠️ Saqlanadigan yangi ma'lumotlar yo'q - barcha qatorlarda yetishmaydigan qiymatlar bor.")
        if errors:
            print("Birinchi xatolar (maks 20):")
            for e in errors[:20]:
                print(" -", e)
        return 0, errors

    # 6) Dublikatlarni tekshirish
    existing_keys = set(
        Catalog.objects.values_list("Event_date", "Event_time", "Latitude", "Longitude")
    )

    rows_to_create = []
    skipped_duplicates = 0
    for idx, row in good_df.iterrows():
        key = (row['date'], row['time'], float(row['latitude']), float(row['longitude']))
        if key in existing_keys:
            skipped_duplicates += 1
            continue

        rows_to_create.append(Catalog(
            Event_date=row['date'],
            Event_time=row['time'],
            Latitude=float(row['latitude']),
            Longitude=float(row['longitude']),
            Depth=float(row['depth']),
            Mb=float(row['magnitude']),
            Epicenter=normalize_mixed_script(str(row['epicenter']).strip()),
        ))
        existing_keys.add(key)

    # 7) Bulk save
    if rows_to_create:
        Catalog.objects.bulk_create(rows_to_create, ignore_conflicts=True)

    # 8) Konsolga summarizatsiya
    print(
        f"✅ Fayldan ishlov berildi: Jami qatorlar: {len(df)}, to'g'ri qatorlar: {len(good_df)}, saqlandi: {len(rows_to_create)}, dublikat o'tkazib yuborildi: {skipped_duplicates}, xatolar: {len(errors)}")

    return len(rows_to_create), errors



@api_view(['POST'])
@permission_classes([IsAuthenticated])
def manual_entry(request):
    """
    POST /api/catalog/manual-entry/
    Body (JSON): { event_date, event_time, latitude, longitude, depth, magnitude, epicenter }
    """
    payload = {
        "Event_date": request.data.get("event_date"),
        "Event_time": request.data.get("event_time"),
        "Latitude": request.data.get("latitude"),
        "Longitude": request.data.get("longitude"),
        "Depth": request.data.get("depth"),
        "Mb": request.data.get("magnitude"),
        "Epicenter": normalize_mixed_script(request.data.get("epicenter", "")),
    }

    serializer = ManualEntrySerializer(data=payload)
    if not serializer.is_valid():
        return Response(
            {"success": False, "errors": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    instance = serializer.save()
    bump_version(CATALOG)
    return Response({
        "success": True,
        "message": "Ma'lumot muvaffaqiyatli qo'shildi.",
        "record": CatalogSerializer(instance).data,
    }, status=status.HTTP_201_CREATED)