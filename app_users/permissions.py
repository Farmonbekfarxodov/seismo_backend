from rest_framework.permissions import BasePermission


class IsAdmin(BasePermission):
    """Faqat admin (is_admin) yoki superadmin (is_superuser) uchun."""

    message = "Bu amal faqat adminlar uchun."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user and user.is_authenticated and (user.is_admin or user.is_superuser)
        )
