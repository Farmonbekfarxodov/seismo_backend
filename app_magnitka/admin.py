from django.contrib import admin
from .models import Station, Measurement, Catalog


@admin.register(Station)
class StationAdmin(admin.ModelAdmin):
    list_display  = ("name", "code", "location", "is_active", "created_at")
    list_filter   = ("is_active",)
    search_fields = ("name", "code", "location")
    list_editable = ("is_active",)


@admin.register(Measurement)
class MeasurementAdmin(admin.ModelAdmin):
    list_display   = ("station", "measured_at", "value")
    list_filter    = ("station", "measured_at")
    search_fields  = ("station__name",)
    # date_hierarchy ishlatilmaydi: MySQL'da vaqt zonalari jadvali to'ldirilmagan bo'lsa,
    # DateTimeField uchun u xato beradi
    # Millionlab qatorni har safar ikki marta sanamaslik uchun
    show_full_result_count = False
    ordering       = ("-measured_at",)
    raw_id_fields  = ("station",)


@admin.register(Catalog)
class CatalogAdmin(admin.ModelAdmin):
    list_display   = ("event_date", "event_time", "mb", "depth", "epicenter", "latitude", "longitude")
    list_filter    = ("epicenter",)
    search_fields  = ("epicenter",)
    date_hierarchy = "event_date"
    ordering       = ("-event_date", "-event_time")