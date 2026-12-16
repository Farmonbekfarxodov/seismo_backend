from rest_framework import serializers


class MagnitkaSyncRequestSerializer(serializers.Serializer):
    """POST /upload/magnitka/ — magnitka sinxronizatsiyasi.

    Sanalar YYYY-MM-DD (frontend date input formati).
    """

    date_start = serializers.DateField()
    date_end = serializers.DateField()
    station_code = serializers.CharField(required=False, allow_null=True, allow_blank=True, default=None)
    chunk_days = serializers.IntegerField(required=False, default=7, min_value=1, max_value=365)

    def validate(self, attrs):
        if attrs["date_end"] < attrs["date_start"]:
            raise serializers.ValidationError(
                "Yakuniy sana boshlang'ich sanadan keyin bo'lishi kerak."
            )
        return attrs


class ApiUploadRequestSerializer(serializers.Serializer):
    """POST /upload/api/ va /upload/transfer/ — sanalar DD.MM.YYYY formatida
    (eski sahifa va tashqi API shu formatni kutadi)."""

    station = serializers.CharField()
    well = serializers.CharField()
    start_date = serializers.CharField()
    end_date = serializers.CharField()

    def _check_ddmmyyyy(self, value, field):
        import re
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
            raise serializers.ValidationError(
                {field: "Sana DD.MM.YYYY formatida bo'lishi kerak."}
            )

    def validate(self, attrs):
        self._check_ddmmyyyy(attrs["start_date"], "start_date")
        self._check_ddmmyyyy(attrs["end_date"], "end_date")
        return attrs


class SpmFolderRequestSerializer(serializers.Serializer):
    """POST /upload/spm/folder/ — serverdagi papkadan o'qish."""

    folder_path = serializers.CharField()
    # Desktop skript fayllarni o'qigach O'CHIRIB yuborardi; serverda bu
    # xavfli bo'lgani uchun standart holatda o'chirilmaydi
    delete_after = serializers.BooleanField(required=False, default=False)


class CorrectionLookupSerializer(serializers.Serializer):
    """GET /upload/correct/value/ — bitta katakni topish uchun.

    stansiya / skvajina / parametr nomlari all_izmereniya jadvalidagi
    qiymatlar bilan aynan bir xil bo'lishi kerak (ro'yxat
    /upload/correct/options/ dan olinadi).
    """

    station = serializers.CharField()
    well = serializers.CharField()
    param = serializers.CharField()
    date = serializers.DateField()  # YYYY-MM-DD


class CorrectionUpdateSerializer(CorrectionLookupSerializer):
    """POST /upload/correct/ — katakdagi qiymatni almashtirish.

    `datetime` — GET javobidagi aniq vaqt ("YYYY-MM-DD HH:MM:SS"); o'sha kunda
    hali yozuv bo'lmasa yuborilmaydi va kun boshi (00:00) olinadi.
    `old_value` — foydalanuvchi ekranda ko'rgan eski qiymat. Bazadagi qiymat
    shu orada boshqa birov tomonidan o'zgartirilgan bo'lsa saqlash rad etiladi.
    """

    datetime = serializers.CharField(required=False, allow_blank=True, allow_null=True, default=None)
    new_value = serializers.FloatField()
    old_value = serializers.FloatField(required=False, allow_null=True, default=None)

    def validate_new_value(self, value):
        import math
        if not math.isfinite(value):
            raise serializers.ValidationError("Yangi qiymat son bo'lishi kerak.")
        return value

    def validate(self, attrs):
        import datetime as _dt
        raw = attrs.get("datetime")
        if raw:
            try:
                parsed = _dt.datetime.fromisoformat(raw.replace("T", " "))
            except ValueError:
                raise serializers.ValidationError(
                    {"datetime": "Vaqt YYYY-MM-DD HH:MM:SS formatida bo'lishi kerak."}
                )
            if parsed.tzinfo is not None:
                parsed = parsed.replace(tzinfo=None)
            if parsed.date() != attrs["date"]:
                raise serializers.ValidationError(
                    {"datetime": "Vaqt tanlangan sanaga tegishli emas."}
                )
            attrs["datetime"] = parsed
        else:
            attrs["datetime"] = _dt.datetime.combine(attrs["date"], _dt.time())
        return attrs
