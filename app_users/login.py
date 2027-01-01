"""Sayt orqali kirish: xato urinishlarni cheklash va kirish tarixini yozish."""

import hashlib

from django.contrib.auth.signals import user_logged_in
from django.core.cache import cache
from rest_framework.exceptions import AuthenticationFailed, Throttled
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView

from .signals import get_client_ip

MAX_FAILURES = 5
LOCK_SECONDS = 5 * 60


def _failures_key(request):
    # IP ham qo'shiladi: birov boshqaning loginini atayin bloklab qo'ymasin
    data = request.data if isinstance(request.data, dict) else {}
    username = str(data.get("username", "")).strip().lower()
    raw = f"{username}|{get_client_ip(request)}"
    return "login_failures_" + hashlib.sha256(raw.encode()).hexdigest()


def _add_failure(key):
    cache.add(key, 0, LOCK_SECONDS)
    try:
        cache.incr(key)
    except ValueError:
        pass  # kalit muddati aynan shu orada tugagan


class LoginSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        request = self.context["request"]
        # Muvaffaqiyatli kirish LoginHistory'ga shu signal orqali yoziladi;
        # xatosini Django'ning user_login_failed signali beradi
        user_logged_in.send(sender=type(self.user), request=request, user=self.user)
        return data


class LoginView(TokenObtainPairView):
    """5 marta xato parol kiritilsa, 5 daqiqaga to'xtatadi."""

    serializer_class = LoginSerializer

    def post(self, request, *args, **kwargs):
        key = _failures_key(request)
        if (cache.get(key) or 0) >= MAX_FAILURES:
            raise Throttled(detail="Juda ko'p xato urinish. 5 daqiqadan keyin qayta urinib ko'ring.")
        try:
            response = super().post(request, *args, **kwargs)
        except AuthenticationFailed:
            _add_failure(key)
            raise
        cache.delete(key)
        return response
