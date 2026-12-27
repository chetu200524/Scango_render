from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import ShopOwner


class ShopOwnerTokenSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token['username'] = user.username
        token['shop_display_name'] = user.shop_display_name
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        user = self.user
        if not user.is_active:
            raise serializers.ValidationError('Account is disabled.')
        data['user'] = {
            'id': user.id,
            'username': user.username,
            'shop_display_name': user.shop_display_name,
            'owner_name': user.first_name,
            'email': user.email,
            'phone': user.phone,
            'must_change_password': user.must_change_password,
        }
        return data


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        user = self.context['request'].user
        if not user.check_password(attrs['current_password']):
            raise serializers.ValidationError(
                {'current_password': 'Current password is incorrect.'}
            )
        return attrs

    def save(self, **kwargs):
        user: ShopOwner = self.context['request'].user
        user.set_password(self.validated_data['new_password'])
        user.must_change_password = False
        user.save(update_fields=['password', 'must_change_password'])
        return user


class MeSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='first_name', read_only=True)

    class Meta:
        model = ShopOwner
        fields = (
            'id',
            'username',
            'shop_display_name',
            'owner_name',
            'email',
            'phone',
            'must_change_password',
        )
        read_only_fields = fields


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    shop_display_name = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=''
    )
    phone = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=''
    )
    email = serializers.EmailField(
        required=False, allow_blank=True, default=''
    )

    def validate_username(self, value):
        username = value.strip()
        if not username:
            raise serializers.ValidationError('Username is required.')
        if ShopOwner.objects.filter(username__iexact=username).exists():
            raise serializers.ValidationError('This login ID is already taken.')
        return username

    def create(self, validated_data):
        password = validated_data.pop('password')
        user = ShopOwner(
            is_shop_owner=True,
            is_staff=False,
            is_superuser=False,
            **validated_data,
        )
        user.set_password(password)
        user.save()

        from billing_api.models import ShopDetails, ensure_free_trial

        shop, _ = ShopDetails.objects.get_or_create(owner=user)
        shop.apply_owner_defaults(save=True)
        shop.ensure_default_mart()
        ensure_free_trial(user)
        return user


class GoogleLoginSerializer(serializers.Serializer):
    id_token = serializers.CharField(write_only=True, trim_whitespace=True)
    shop_name = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=''
    )
    owner_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=''
    )
