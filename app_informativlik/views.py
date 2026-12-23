import numpy as np
import pandas as pd
import math
from math import erf
from scipy.stats import norm
import logging

# --- Constants ---
DATE_COLUMN = "Event_date"
TIME_COLUMN = "Event_time"
LATITUDE_COLUMN = "Latitude"
LONGITUDE_COLUMN = "Longitude"

MAIN_MAGNITUDE_COLUMN = "Mb"


DEFAULT_ELEMENTS_GROUPS = {
    "gazli": ["He", "H2", "O2", "N2", "CH4", "CO2"],
    "kimyoviy": ["F", "C2H6", "pH", "Eh", "HCO3", "Cl2"],
    "fizikaviy": ["T0", "Q", "P", "EOCC"],
}

# --- Yangi ranglar palitrasi ---
COLOR_PALETTE = [
    "blue",
    "green",
    "orange",
    "purple",
    "yellow",
    "brown",
    "pink",
    "cyan",
    "lime",
    "teal",
    "gold",
    "navy",
    "magenta",
    "olive",
    "indigo",
    "turquoise",
    "plum",
]


def merge_intervals(intervals):
    """
    Intervallarni birlashtirish (1-koddan)
    """
    if not intervals:
        return []

    intervals = sorted(intervals, key=lambda x: x[0])
    merged = [intervals[0]]

    for current in intervals[1:]:
        last = merged[-1]
        if current[0] <= last[1]:
            merged[-1] = (last[0], max(last[1], current[1]))
        else:
            merged.append(current)

    return merged


def compute_q_advanced(m, n, t, T):
    """
    1-koddagi TO'LIQ Q FORMULASI
    μ va δ tuzatish koeffitsientlari bilan
    """
    if n == 0 or T == 0 or t == 0:
        return 0.0, 0.0, 0.0

    mn = m / n
    P = t / T

    # Nolga bo'lishni oldini olish
    if mn == 0 or mn == 1 or P == 0 or P == 1:
        return 0.0, 0.0, 0.0

    try:
        # μ va δ (1-koddagi formula)
        mu = (1 - mn) / (0.5 + math.sqrt(0.25 + m * (1 - mn)))
        delta = (1 - mu) / (1 + mu)

        # Q formulasi (to'liq)
        numerator = (delta * mn / (1 - mn)) * ((1 - P) / P)

        if numerator <= 0:
            return 0.0, delta, mu

        q = 0.25 * math.log(numerator)

        return q, delta, mu

    except Exception as e:
        logging.error(f"Q hisoblashda xato: {e}")
        return 0.0, 0.0, 0.0


def gauss_phi(xi):
    """
    Gauss ehtimollik funksiyasi (1-koddan)
    """
    return 0.5 * (1 + erf(xi / math.sqrt(2)))


def filter_long_sequences(anom_series, min_len):
    """
    Faqat ketma-ket kamida `min_len` kunlik anomaliyalarni saqlaydi.

    Indeks DatetimeIndex bo'lsa, "ketma-ket" kalendar kunlar bo'yicha
    tushuniladi: ma'lumotdagi bo'shliq (1 kundan katta oraliq) ketma-ketlikni
    uzadi. Aks holda oddiy qatorlar bo'yicha sanaladi.
    """
    if anom_series.empty:
        return anom_series

    seq = anom_series.copy()
    values = seq.to_numpy()
    idx = seq.index
    is_dt = isinstance(idx, pd.DatetimeIndex)

    indices_to_zero = []
    run_start = None
    for i in range(len(values)):
        broken = (
            is_dt and i > 0 and (idx[i] - idx[i - 1]).days > 1
        )
        if run_start is not None and (values[i] != 1 or broken):
            if i - run_start < min_len:
                indices_to_zero.extend(range(run_start, i))
            run_start = None
        if values[i] == 1 and run_start is None:
            run_start = i

    if run_start is not None and len(values) - run_start < min_len:
        indices_to_zero.extend(range(run_start, len(values)))

    if indices_to_zero:
        seq.iloc[indices_to_zero] = 0

    return seq


def anomaly_runs(anom_series):
    """
    Anomaliya bayroqlaridan (0/1, kunlik DatetimeIndex) uzluksiz
    intervallar ro'yxatini qaytaradi: [(boshlanish, tugash), ...].
    Ma'lumotdagi bo'shliq intervalni uzadi.
    """
    flagged = anom_series[anom_series == 1].index
    if len(flagged) == 0:
        return []

    intervals = []
    current_start = flagged[0]
    for i in range(1, len(flagged)):
        if (flagged[i] - flagged[i - 1]).days > 1:
            intervals.append((current_start, flagged[i - 1]))
            current_start = flagged[i]
    intervals.append((current_start, flagged[-1]))
    return merge_intervals(intervals)


def fill_short_gaps(series, max_gap_days):
    """
    Kunlik qatorga o'tkazadi va faqat `max_gap_days` kundan qisqa
    bo'shliqlarni chiziqli interpolatsiya bilan to'ldiradi.
    Uzun bo'shliqlar to'ldirilmaydi va natijadan chiqarib tashlanadi,
    shunda ular T ga ham, mean/std ga ham qo'shilmaydi.
    """
    s = series.dropna().sort_index()
    if s.empty:
        return s
    s = s.groupby(s.index.normalize()).mean()
    daily = s.asfreq("D")

    is_nan = daily.isna()
    run_id = (~is_nan).cumsum()
    gap_len = is_nan.groupby(run_id).transform("sum")
    fillable = is_nan & (gap_len <= max_gap_days)

    interpolated = daily.interpolate(method="time", limit_area="inside")
    daily = daily.where(~fillable, interpolated)
    return daily.dropna()


def pick_magnitude_column(columns):
    """
    Katalogdagi magnituda ustunini tanlaydi. Avval aynan "Mb", keyin
    katta-kichik harfga qaramay mb, m, ml (shu tartibda).
    """
    cols = list(columns)
    if MAIN_MAGNITUDE_COLUMN in cols:
        return MAIN_MAGNITUDE_COLUMN
    lower = {c.lower(): c for c in cols if isinstance(c, str)}
    for name in ("mb", "m", "ml"):
        if name in lower:
            return lower[name]
    return MAIN_MAGNITUDE_COLUMN


def dedupe_same_day(earthquakes_df, mag_col, date_col=DATE_COLUMN):
    """
    Bir kunda bir nechta zilzila bo'lsa, eng kattasini qoldiradi
    (aftershoklar n ni sun'iy oshirmasligi uchun).
    """
    if earthquakes_df.empty:
        return earthquakes_df
    day = pd.to_datetime(earthquakes_df[date_col]).dt.normalize()
    order = earthquakes_df.assign(_day=day).sort_values(
        ["_day", mag_col], ascending=[True, False]
    )
    keep = order.drop_duplicates(subset="_day", keep="first").index
    return earthquakes_df.loc[earthquakes_df.index.isin(keep)]


def calculate_informativity_improved(data_series, earthquakes_df, window_years,
                                     anomaly_duration, std_factor,
                                     timedelta_before, timedelta_after,
                                     date_col=DATE_COLUMN):
    """
    Parametrning informativligi (zilzilani tasodifdan yaxshiroq
    oldindan ko'rsatadimi).

    data_series  — kunlik qiymatlar (DatetimeIndex). Uzun bo'shliqlar
                   bo'lishi mumkin: ular kuzatilmagan kun hisoblanadi.
    earthquakes_df — zilzilalar (date_col ustuni bilan).

    Usul:
    1. Har `window_years` yillik segmentda mean ± std_factor·std chegarasi;
       chegaradan chiqqan kunlar anomaliya.
    2. Kamida `anomaly_duration` kun uzluksiz davom etgan anomaliyalar
       qoldiriladi (segment chegarasi anomaliyani uzmaydi).
    3. Zilzila "tutilgan": biror anomaliya intervali
       [zilzila − timedelta_before, zilzila + timedelta_after] oynasi
       bilan kesishsa.
    4. t — "xavf" kunlari: har anomaliya [boshlanish − after,
       tugash + before] gacha kengaytirilib, kuzatilgan kunlar bilan
       kesishmasi. Shunda t/T tasodifiy kunning tutilish ehtimoli bo'ladi
       va m/n bilan to'g'ri solishtiriladi.
    5. T va n faqat kuzatilgan kunlar bo'yicha: ma'lumot yo'q kundagi
       zilzila n ga kirmaydi.
    """
    if data_series is None or data_series.empty or earthquakes_df.empty:
        logging.warning("Ma'lumotlar yoki zilzilalar bo'sh")
        return None

    s = data_series.dropna().sort_index()
    if s.empty:
        return None
    s = s.groupby(s.index.normalize()).mean()
    observed = s.index  # kuzatilgan kunlar
    T = len(s)

    # ---- 1. Segmentlar bo'yicha anomaliya bayroqlari ----
    flags = pd.Series(0, index=observed)
    segment_results = []
    start_year = observed.min().year
    end_year = observed.max().year

    for year_start in range(start_year, end_year + 1, window_years):
        year_end = year_start + window_years - 1
        mask = (observed >= pd.Timestamp(f"{year_start}-01-01")) & \
               (observed <= pd.Timestamp(f"{year_end}-12-31"))
        segment = s[mask]
        if segment.empty:
            continue

        mean_val = segment.mean()
        std_val = segment.std()
        if std_val == 0 or np.isnan(std_val):
            continue

        upper = mean_val + std_factor * std_val
        lower = mean_val - std_factor * std_val
        flags[mask] = ((segment > upper) | (segment < lower)).astype(int).values

        segment_results.append({
            'year_start': year_start,
            'year_end': year_end,
            'start': segment.index.min().strftime("%Y-%m-%d"),
            'end': segment.index.max().strftime("%Y-%m-%d"),
            'T': int(len(segment)),
            'n': 0,
            'm': 0,
            'mean': float(mean_val),
            'std': float(std_val),
            'upper': float(upper),
            'lower': float(lower),
        })

    # ---- 2. Qisqa anomaliyalarni olib tashlash (butun qator bo'yicha) ----
    flags = filter_long_sequences(flags, anomaly_duration)
    intervals = anomaly_runs(flags)
    t_anom = int(flags.sum())

    # ---- 3. Xavf (alarm) kunlari: t ----
    before = pd.Timedelta(days=timedelta_before)
    after = pd.Timedelta(days=timedelta_after)
    alarm = merge_intervals([(st - after, en + before) for st, en in intervals])
    alarm_mask = np.zeros(T, dtype=bool)
    for st, en in alarm:
        alarm_mask |= (observed >= st) & (observed <= en)
    total_t = int(alarm_mask.sum())

    # ---- 4. Zilzilalar: faqat kuzatilgan kunlardagilari ----
    eq_days = pd.to_datetime(earthquakes_df[date_col]).dt.normalize()
    in_obs = eq_days.isin(observed)
    used = earthquakes_df[in_obs.values]
    used_days = eq_days[in_obs.values]
    n = len(used)

    captured_earthquake_indices = []
    for eq_idx, eq_day in zip(used.index, used_days):
        w_start = eq_day - before
        w_end = eq_day + after
        hit = any(st <= w_end and en >= w_start for st, en in intervals)
        for seg in segment_results:
            if seg['year_start'] <= eq_day.year <= seg['year_end']:
                seg['n'] += 1
                if hit:
                    seg['m'] += 1
                break
        if hit:
            captured_earthquake_indices.append(eq_idx)
    total_m = len(captured_earthquake_indices)

    # ---- 5. Umumiy statistika ----
    if T == 0 or n == 0 or total_t == 0:
        logging.warning(f"Yetarli ma'lumot yo'q: T={T}, n={n}, t={total_t}")
        return None

    t_T = float(total_t / T)
    m_n = float(total_m / n)

    denominator = np.sqrt((1 / n) * t_T * (1 - t_T))
    if denominator == 0:
        xi = 0.0
        phi_xi = 0.5
    else:
        xi = float((m_n - t_T) / denominator)
        phi_xi = float(norm.cdf(xi))

    q, delta, mu = compute_q_advanced(total_m, n, total_t, T)

    if phi_xi > 0.95:
        reliability = "Ishonchli (tasodifiy emas)"
        reliability_level = "Yuqori"
    else:
        reliability = "Ishonchsiz (tasodifiy bo'lishi mumkin)"
        reliability_level = "Past"

    if q > 0.5:
        informativity = "Informativ darakchi"
        informativity_level = "Yuqori"
    elif q > 0.3:
        informativity = "Foydali darakchi"
        informativity_level = "O'rtacha"
    elif q > 0.2:
        informativity = "Noaniq darakchi"
        informativity_level = "Past"
    else:
        informativity = "Informativ emas"
        informativity_level = "Juda past"

    logging.info(
        f"Natija: T={T}, t={total_t} (anom={t_anom}), n={n}, m={total_m}, "
        f"t/T={t_T:.4f}, m/n={m_n:.4f}, Φ(ξ)={phi_xi:.4f}, q={q:.4f}"
    )

    return {
        'T': T,
        't': total_t,
        't_anom': t_anom,
        'n': n,
        'm': total_m,
        't_T': t_T,
        'm_n': m_n,
        'xi': xi,
        'phi_xi': phi_xi,
        'q': q,
        'delta': delta,
        'mu': mu,
        'reliability': reliability,
        'reliability_level': reliability_level,
        'informativity': informativity,
        'informativity_level': informativity_level,
        'segment_results': segment_results,
        'anomaly_intervals': [
            (st.strftime("%Y-%m-%d"), en.strftime("%Y-%m-%d")) for st, en in intervals
        ],
        'captured_earthquakes': captured_earthquake_indices,
        'used_earthquakes': list(used.index),
        'all_anomalies': flags,
    }
