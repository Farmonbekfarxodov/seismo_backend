import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.dispatch import receiver
from .models import LoginHistory

logger = logging.getLogger(__name__)


def get_client_ip(request):
    """Foydalanuvchi IP manzili.

    nginx haqiqiy manzilni X-Forwarded-For ning OXIRIGA qo'shadi. Undan
    oldingilarini brauzer o'zi yozib yuborishi mumkin, ularga ishonilmaydi.
    """
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[-1].strip()
    return request.META.get('REMOTE_ADDR')


def _save_history(request, user, success):
    # Xatolik bo'lsa ham login jarayoni to'xtamasin
    try:
        LoginHistory.objects.create(
            user=user,
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
            success=success,
        )
    except Exception as e:
        logger.warning(f"Login tarixini saqlashda xatolik: {e}")


@receiver(user_logged_in)
def log_user_login(sender, request, user, **kwargs):
    """Muvaffaqiyatli kirish (sayt va admin panel) tarixga yoziladi."""
    _save_history(request, user, True)


@receiver(user_login_failed)
def log_failed_login(sender, credentials, request=None, **kwargs):
    """Mavjud foydalanuvchi nomi bilan xato parol kiritilsa, tarixga yoziladi."""
    User = get_user_model()
    user = User.objects.filter(
        **{User.USERNAME_FIELD: credentials.get(User.USERNAME_FIELD)}
    ).first()
    if request is not None and user is not None:
        _save_history(request, user, False)
