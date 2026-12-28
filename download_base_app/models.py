from django.conf import settings
from django.db import models

class Station(models.Model):
    api_code = models.CharField(max_length=50, unique=True, help_text="API'dagi stansiya kodi (masalan, 'SMRM')")
    db_name = models.CharField(max_length=255, help_text="Bazada saqlanadigan to'liq nomi (masalan, 'Namangan KPS')")

    class Meta:
        indexes = [
            models.Index(fields=['api_code'], name='idx_station_api'),
            models.Index(fields=['db_name'], name='idx_station_db'),
        ]
    def __str__(self):
        return self.db_name

class Well(models.Model):
    station = models.ForeignKey(Station, on_delete=models.CASCADE, related_name='wells')
    api_name = models.CharField(max_length=255, help_text="API'dagi quduq nomi (masalan, 'Jumabozo'r 1')")
    db_name = models.CharField(max_length=255, help_text="Bazad a saqlanadigan quduq nomi (masalan, 'Jumabozor 1')")

    class Meta:
        indexes = [
            models.Index(fields=['station','api_name'], name='idx_well_station_api'),
            models.Index(fields=['station','db_name'], name='idx_well_station_db'),
            models.Index(fields=['api_name'], name='idx_well_api'),
            models.Index(fields=['db_name'], name='idx_well_db')
        ]
    def __str__(self):
        return f"{self.station.db_name} - {self.db_name}"

class HydrogenSeismology(models.Model):
    station_code = models.CharField(max_length=255, null=True, blank=True)
    well_code = models.CharField(max_length=255)
    date = models.DateTimeField(null=True, blank=True)
    he = models.FloatField(null=True, blank=True)
    h2 = models.FloatField(null=True, blank=True)
    o2 = models.FloatField(null=True, blank=True)
    n2 = models.FloatField(null=True, blank=True)
    ch4 = models.FloatField(null=True, blank=True)
    co2 = models.FloatField(null=True, blank=True)
    c2h6 = models.FloatField(null=True, blank=True)
    ph = models.FloatField(null=True, blank=True)
    eh = models.FloatField(null=True, blank=True)
    hco3 = models.FloatField(null=True, blank=True)
    ci2 = models.FloatField(null=True, blank=True)
    sio2 = models.FloatField(null=True, blank=True)
    f = models.FloatField(null=True, blank=True)
    i = models.FloatField(null=True, blank=True)
    b2o3 = models.FloatField(null=True, blank=True)
    dis_rn = models.FloatField(null=True, blank=True)
    nep_rn = models.FloatField(null=True, blank=True)
    he2 = models.FloatField(null=True, blank=True)
    t0 = models.FloatField(null=True, blank=True)
    q = models.FloatField(null=True, blank=True)
    p = models.FloatField(null=True, blank=True)
    eocc = models.FloatField(null=True, blank=True)
    nep_t0 = models.FloatField(null=True, blank=True)

    class Meta:
        db_table = 'hydrogen_seismologies'
        managed = False

    def __str__(self):
        return f"{self.station_code} - {self.well_code} ({self.date})"


class CorrectionLog(models.Model):
    """Saytda qo'lda tuzatilgan har bir qiymat: kim, qachon, nimani o'zgartirgan."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='+', verbose_name="Foydalanuvchi",
    )
    # Foydalanuvchi o'chirilsa ham ismi tarixda qoladi
    username = models.CharField("Login", max_length=150)
    created_at = models.DateTimeField("Tuzatilgan vaqt", auto_now_add=True, db_index=True)
    station = models.CharField("Stansiya", max_length=255)
    well = models.CharField("Quduq", max_length=255)
    param = models.CharField("Parametr", max_length=255)
    ssdi_id = models.CharField("alldata ustuni", max_length=64)
    # alldata.date dagi soat o'zgarmasin deb matn holida saqlanadi
    measured_at = models.CharField("O'lchov vaqti", max_length=19)
    old_value = models.FloatField("Eski qiymat", null=True)
    new_value = models.FloatField("Yangi qiymat")
    action = models.CharField("Amal", max_length=10)

    class Meta:
        ordering = ['-created_at', '-id']
        verbose_name = "Tuzatilgan qiymat"
        verbose_name_plural = "Tuzatilgan qiymatlar"

    def __str__(self):
        return f"{self.username}: {self.well} / {self.param} {self.old_value} -> {self.new_value}"
