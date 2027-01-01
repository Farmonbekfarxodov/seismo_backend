from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from .models import CustomUser

class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ('id', 'username', 'email', 'first_name', 'last_name', 'is_active', 'is_admin')
        read_only_fields = ('is_active', 'is_admin','last_visit')

class UserCreateSerializer(serializers.ModelSerializer):
    is_admin = serializers.BooleanField(required=False, default=False)

    class Meta:
        model = CustomUser
        fields = ('username', 'password', 'email', 'first_name', 'last_name', 'is_admin')
        extra_kwargs = {'password': {'write_only': True}}

    def validate(self, attrs):
        # settings.AUTH_PASSWORD_VALIDATORS qoidalari (uzunlik, oddiy parollar, ...)
        profile = {k: v for k, v in attrs.items() if k != 'password'}
        try:
            validate_password(attrs['password'], user=CustomUser(**profile))
        except DjangoValidationError as e:
            raise serializers.ValidationError({'password': list(e.messages)})
        return attrs

    def create(self, validated_data):
        user = CustomUser.objects.create_user(**validated_data)
        return user