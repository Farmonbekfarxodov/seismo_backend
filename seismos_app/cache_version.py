"""
Bazaga yozilgandan keyin eski kesh ishlatilmasligi uchun kesh versiyalari.

Kesh kalitiga get_version() qo'shiladi. Yozuvchi endpoint bump_version() ni
chaqirsa, eski kalitlar darhol ishlatilmay qoladi va muddati o'tib o'chadi.
"""

import logging
import time

from django.core.cache import cache

logger = logging.getLogger(__name__)

ALLDATA = "alldata"
CATALOG = "catalog"


def get_version(name):
    return cache.get(f"data_version_{name}", 0)


def bump_version(name):
    try:
        cache.set(f"data_version_{name}", time.time_ns(), None)
    except Exception as e:
        # Ma'lumot bazaga yozib bo'lingan — kesh xatosi javobni buzmasin
        logger.warning(f"Kesh versiyasini yangilab bo'lmadi ({name}): {e}")
