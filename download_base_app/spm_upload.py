"""
SPM_fayldan_serverga_yuklash.py desktop skriptining server (web) versiyasi.

Bo'sh katak ham, 0 ham "ma'lumot yo'q" deb olinadi va bazaga yozilmaydi
(Excel yuklash va hisob-kitob sahifalaridagi bilan bir xil qoida). Nechta 0
yozilmagani hisobotda ko'rsatiladi.

  1. `alldata` jadvalida yetishmayotgan sanalar bugungacha to'ldiriladi
  2. Fayl nomidan skvajina nomi ajratiladi:
     "Gidrogeoseysmologiya-" prefiksi olib tashlanadi, oxirgi _timestamp
     kesiladi, '_' -> bo'sh joy, "'" -> "ʻ"
  3. Excel o'qiladi, birinchi qator ustun nomlari sifatida olinadi
  4. Birorta ham o'lchovi yo'q (faqat bo'sh yoki 0) ustunlar tashlanadi
  5. Har parametr uchun `all_izmereniya`dan ssdi_id topiladi; `alldata`da
     bunday ustun bo'lmasa ALTER TABLE bilan qo'shiladi; ustunning oxirgi
     to'ldirilgan sanasidan keyingi qiymatlar yoziladi (alldata.write_values)
  6. all_izmereniya'da topilmagan skvajina+parametr — ogohlantirish bilan
     o'tkazib yuboriladi

Yozish MANZILI: geoseysmo bazasi (.env dagi NEW_DB_* — 3-bo'lim bilan bir xil).
"""

import logging
import os

import pandas as pd

from .alldata import write_values

logger = logging.getLogger(__name__)


def extract_skvajina_name(filename: str) -> str:
    """Fayl nomidan skvajina nomini ajratadi (desktop skript bilan bir xil)."""
    base = os.path.basename(filename)
    name = base.replace("Gidrogeoseysmologiya-", "")
    name = name.rsplit(".", 1)[0]          # .xlsx kengaytmasini olib tashlash
    name = name.rsplit("_", 1)[0]          # oxirgi _timestamp ni kesish
    name = name.replace("_", " ")
    name = name.replace("'", "ʻ")
    return name


def process_spm_file(file_obj, filename: str, cursor, conn, db_name: str) -> dict:
    """Bitta Gidrogeoseysmologiya faylini qayta ishlaydi.

    file_obj — ochiq fayl obyekti (yuklangan fayl yoki diskdagi yo'l).
    Natija: {file, skvajina, params: [...], warnings: [...]}
    """
    skvajina_name = extract_skvajina_name(filename)
    report = {"file": os.path.basename(filename), "skvajina": skvajina_name,
              "params": [], "warnings": []}

    df = pd.read_excel(file_obj)

    # Birinchi qator — ustun nomlari (desktop skript bilan bir xil tartib)
    name = df.iloc[0].to_list()[2:]
    name.insert(0, "T/r")
    name.insert(1, "Sana")
    df.columns = name
    df.drop(0, inplace=True)
    df = df.set_index("T/r")
    df["Sana"] = pd.to_datetime(df["Sana"], format="%d.%m.%Y", errors="coerce")

    columns_to_drop = [
        c for c in df.columns if c != "Sana" and (df[c].isna() | df[c].eq(0)).all()
    ]
    df = df.drop(columns=columns_to_drop)

    for column in df.columns:
        if column == "Sana":
            continue

        df_col = df.loc[1:, ["Sana", column]] if 1 in df.index else df[["Sana", column]]

        # ssdi_id ni topish
        cursor.execute(
            "SELECT ssdi_id FROM all_izmereniya WHERE skvajina=%s AND izmereniya=%s",
            (skvajina_name, column),
        )
        row = cursor.fetchone()
        if row is None:
            report["warnings"].append(
                f"all_izmereniya jadvalida '{skvajina_name}' skvajina va "
                f"'{column}' parametr topilmadi — o'tkazib yuborildi"
            )
            continue
        ssdi_id = row[0]

        # alldata'da ustun mavjudligini tekshirish, bo'lmasa qo'shish
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.columns "
            "WHERE table_name = 'alldata' AND table_schema = %s AND column_name = %s",
            (db_name, ssdi_id),
        )
        if cursor.fetchone()[0] == 0:
            cursor.execute(f"ALTER TABLE alldata ADD COLUMN `{ssdi_id}` FLOAT;")
            report["warnings"].append(f"'{ssdi_id}' ustuni alldata jadvaliga qo'shildi")
        conn.commit()

        stats = write_values(cursor, ssdi_id, df_col["Sana"], df_col[column])
        conn.commit()

        report["params"].append({
            "name": str(column),
            "ssdi_id": str(ssdi_id),
            "updated": stats["written"],
        })
        if stats["conflict"]:
            report["warnings"].append(
                f"{column}: {stats['conflict']} ta qiymat yozilmadi "
                "(shu kunda boshqa soatda boshqa qiymat bor)"
            )
        if stats["zeros"]:
            report["warnings"].append(
                f"{column}: {stats['zeros']} ta qiymat 0 bo'lgani uchun yozilmadi"
            )
        if stats["invalid"]:
            report["warnings"].append(
                f"{column}: {stats['invalid']} ta qiymat yozilmadi (sana yoki son noto'g'ri)"
            )

    return report
