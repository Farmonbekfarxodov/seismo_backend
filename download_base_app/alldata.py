"""
alldata jadvaliga fayldan (Excel / SPM) o'qilgan qiymatlarni yozish.

2-bo'lim (Excel) va 5-bo'lim (SPM) shu yerdagi bir xil qoidadan foydalanadi:
bitta o'lchov ko'pi bilan bitta bo'sh katakka yoziladi va hisobotga faqat
bazaga haqiqatan yozilgan qiymatlar kiradi.
"""

import datetime as dt
import math

import pandas as pd


def _to_datetime(value):
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return dt.datetime.combine(value, dt.time())
    return value


def fill_missing_dates(cursor, conn) -> int:
    """alldata'dagi oxirgi kundan bugungacha yetishmayotgan kunlarni qo'shadi.

    Yangi qatorlar doim 00:00 bilan ochiladi. Ilgari oxirgi yozuvning soati
    (masalan 08:30) ko'chib o'tardi va fayldagi sanalar ularga mos kelmasdi.
    """
    cursor.execute("SELECT MAX(date) FROM alldata")
    row = cursor.fetchone()
    if not row or not row[0]:
        return 0

    day = _to_datetime(row[0]).date() + dt.timedelta(days=1)
    today = dt.date.today()
    added = 0
    while day <= today:
        cursor.execute(
            "INSERT INTO alldata (date) VALUES (%s)", (dt.datetime.combine(day, dt.time()),)
        )
        added += 1
        day += dt.timedelta(days=1)
    conn.commit()
    return added


def _same(a, b):
    # FLOAT ustundan qiymat kichik xatolik bilan qaytadi
    return math.isclose(float(a), b, rel_tol=1e-6, abs_tol=1e-9)


def write_values(cursor, ssdi_id, dates, values, skip_zeros=False) -> dict:
    """Bitta parametr ustuniga qiymatlarni yozadi (commit chaqiruvchida).

    Ustunning oxirgi to'ldirilgan kunidan oldingi qiymatlar o'tkaziladi.
    Har bir o'lchov uchun:
      - shu vaqtda boshqa qiymat bo'lsa — almashtiriladi;
      - fayldagi sana soatsiz bo'lib, shu kunda boshqa soatda qiymat bo'lsa —
        tegilmaydi;
      - qator bor, katagi bo'sh bo'lsa — bitta qatorga yoziladi;
      - mos qator bo'lmasa — yangi qator qo'shiladi.

    Qaytaradi: written — haqiqatan yozilgan, existing — bazada xuddi shu qiymat
    bor, conflict — shu kunda boshqa soatda boshqa qiymat bor (tegilmagan),
    invalid — sanasi yoki qiymati o'qilmagan qiymatlar soni. Bo'sh kataklar
    hisobga kirmaydi. skip_zeros=True bo'lsa 0 "ma'lumot yo'q" deb olinadi va
    zeros da sanaladi.
    """
    stats = {"written": 0, "existing": 0, "conflict": 0, "invalid": 0, "zeros": 0}
    col = f"`{ssdi_id}`"

    items = []
    for when, value in zip(dates, values):
        if pd.isna(value):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = math.nan
        if pd.isna(when) or not math.isfinite(number):
            stats["invalid"] += 1
            continue
        items.append((pd.Timestamp(when).to_pydatetime(), number))

    cursor.execute(f"SELECT MAX(date) FROM alldata WHERE {col} IS NOT NULL")
    last_filled = cursor.fetchone()[0]
    if last_filled:
        last_day = _to_datetime(last_filled).date()
        items = [i for i in items if i[0].date() >= last_day]
    if skip_zeros:
        nonzero = [i for i in items if i[1] != 0]
        stats["zeros"] = len(items) - len(nonzero)
        items = nonzero
    if not items:
        return stats
    items.sort(key=lambda i: i[0])

    # Kerakli kunlardagi qatorlar: {kun: [[bazadagi vaqt, qiymat], ...]}
    start = dt.datetime.combine(items[0][0].date(), dt.time())
    end = dt.datetime.combine(items[-1][0].date(), dt.time()) + dt.timedelta(days=1)
    cursor.execute(
        f"SELECT date, {col} FROM alldata WHERE date >= %s AND date < %s ORDER BY date",
        (start, end),
    )
    days = {}
    for d, v in cursor.fetchall():
        # Ustun turi DATE bo'lsa bazada soat saqlanmaydi
        date_only = not isinstance(d, dt.datetime)
        d = _to_datetime(d)
        days.setdefault(d.date(), []).append([d, v, date_only])

    for when, number in items:
        rows = days.setdefault(when.date(), [])
        if rows and rows[0][2]:
            when = dt.datetime.combine(when.date(), dt.time())
        same_time = [r for r in rows if r[0] == when]
        filled = [r for r in same_time if r[1] is not None]

        if filled:
            if all(_same(r[1], number) for r in filled):
                stats["existing"] += 1
                continue
            cursor.execute(
                f"UPDATE alldata SET {col} = %s WHERE date = %s AND {col} IS NOT NULL",
                (number, when),
            )
            for r in filled:
                r[1] = number
            stats["written"] += 1
            continue

        candidates = same_time
        if when.time() == dt.time():
            day_values = [r[1] for r in rows if r[1] is not None]
            if day_values:
                same = any(_same(v, number) for v in day_values)
                stats["existing" if same else "conflict"] += 1
                continue
            candidates = same_time or rows

        if candidates:
            target = candidates[0]
            cursor.execute(
                f"UPDATE alldata SET {col} = %s WHERE date = %s AND {col} IS NULL LIMIT 1",
                (number, target[0]),
            )
            target[1] = number
        else:
            cursor.execute(
                f"INSERT INTO alldata (date, {col}) VALUES (%s, %s)", (when, number)
            )
            rows.append([when, number, False])
        stats["written"] += cursor.rowcount

    return stats
