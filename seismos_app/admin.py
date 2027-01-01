import base64

from django.contrib import admin
from .models import Skvajina, AllIzmereniya,Malumot
from django.utils.html import format_html

@admin.register(Skvajina)
class SkvajinaAdmin(admin.ModelAdmin):
    list_display = ("naim", "Latitude", "Longitude")
    search_fields = ("naim",)
    list_filter = ("naim",)
    ordering = ("naim",)


@admin.register(AllIzmereniya)
class AllIzmereniyaAdmin(admin.ModelAdmin):
    list_display = ("stansiya", "skvajina", "izmereniya", "ssdi_id")
    search_fields = ("stansiya", "skvajina", "izmereniya", "ssdi_id")
    list_filter = ("stansiya", "skvajina")
    ordering = ("stansiya", "skvajina")


@admin.register(Malumot)
class MalumotAdmin(admin.ModelAdmin):
    list_display = ('nomi', 'mineralizatsiya_preview')
    fields = ('nomi', 'mineralizatsiya_preview')
    readonly_fields = ('nomi', 'mineralizatsiya_preview')  # nomi o‘zgartirilmaydi!

    @admin.display(description="Rasm")
    def mineralizatsiya_preview(self, obj):
        # Rasm fayl emas, bazaning o'zida (MEDIUMBLOB, PNG) saqlanadi
        if not obj.mineralizatsiya:
            return "Rasm yo‘q"
        return format_html(
            '<img src="data:image/png;base64,{}" width="100" style="border-radius:6px;">',
            base64.b64encode(obj.mineralizatsiya).decode(),
        )
