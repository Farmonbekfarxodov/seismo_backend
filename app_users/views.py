from rest_framework import generics
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response


from .models import CustomUser
from .permissions import IsAdmin
from .serializers import UserSerializer, UserCreateSerializer

class UserListCreateView(generics.ListCreateAPIView):
    queryset = CustomUser.objects.all()
    permission_classes = [IsAdmin]

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return UserCreateSerializer
        return UserSerializer

    def perform_create(self, serializer):
        # Yangi foydalanuvchiga admin huquqini faqat superadmin bera oladi
        if self.request.user.is_superuser:
            serializer.save()
        else:
            serializer.save(is_admin=False)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def protected_data_view(request):
    """
    Faqa token bilan kirgan foydalanuvchilar kira oladigan endpoint.
    """
    return Response({
        "message": "Siz tizimga muvaffaqiyatli kirdingiz!",
        "username": request.user.username,
        "is_admin": request.user.is_admin,
        "is_superuser": request.user.is_superuser
    })