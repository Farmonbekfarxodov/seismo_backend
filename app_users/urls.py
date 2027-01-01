from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView
from .login import LoginView
from .views import UserListCreateView, protected_data_view

app_name = 'users'

urlpatterns = [
    
    path('token/', LoginView.as_view(), name='token_obtain_pair'),
    path('token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('users/', UserListCreateView.as_view(), name='user-list-create'),
    path('protected-data/', protected_data_view, name='protected-data'),
]