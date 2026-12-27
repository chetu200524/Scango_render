import re
import uuid

from django.conf import settings
from rest_framework import generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import ShopOwner
from .serializers import (
    ChangePasswordSerializer,
    GoogleLoginSerializer,
    MeSerializer,
    RegisterSerializer,
    ShopOwnerTokenSerializer,
)


class LoginView(TokenObtainPairView):
    """Shop owner login with username (ID) + password."""

    permission_classes = [permissions.AllowAny]
    serializer_class = ShopOwnerTokenSerializer


class RegisterView(APIView):
    """Public self-registration for new shop owners."""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        refresh = ShopOwnerTokenSerializer.get_token(user)
        return Response(
            {
                'access': str(refresh.access_token),
                'refresh': str(refresh),
                'user': MeSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


def _generate_unique_username(email, name=''):
    base = (email.split('@')[0] if email else '') or name or 'google_user'
    cleaned = re.sub(r'[^a-zA-Z0-9._-]', '_', base).strip('_')[:120]
    if not cleaned:
        cleaned = 'google_user'
    if not ShopOwner.objects.filter(username__iexact=cleaned).exists():
        return cleaned
    for _ in range(10):
        candidate = f'{cleaned}_{uuid.uuid4().hex[:6]}'
        if not ShopOwner.objects.filter(username__iexact=candidate).exists():
            return candidate
    return f'google_{uuid.uuid4().hex[:10]}'


class GoogleLoginView(APIView):
    """Verify a Google ID token and sign in or create a ShopOwner account."""

    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = GoogleLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_token = serializer.validated_data['id_token']

        client_ids = getattr(settings, 'GOOGLE_CLIENT_IDS', [])
        if not client_ids:
            return Response(
                {
                    'detail': (
                        'Google login is not configured on the server yet. '
                        'Set GOOGLE_CLIENT_IDS in backend environment.'
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            from google.auth.transport import requests as google_requests
            from google.oauth2 import id_token as google_id_token

            # Try verifying against any configured client ID (Web/Android/iOS).
            id_info = None
            last_error = None
            req = google_requests.Request()
            for cid in client_ids:
                try:
                    id_info = google_id_token.verify_oauth2_token(
                        raw_token, req, audience=cid
                    )
                    break
                except Exception as exc:
                    last_error = exc
            if id_info is None:
                raise last_error or ValueError('Invalid Google token audience.')
        except Exception:
            return Response(
                {'detail': 'Invalid or expired Google sign-in token.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        email = (id_info.get('email') or '').strip().lower()
        email_verified = id_info.get('email_verified') is True
        if not email or not email_verified:
            return Response(
                {'detail': 'Google account email must be verified.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        full_name = (id_info.get('name') or '').strip()
        shop_name = (serializer.validated_data.get('shop_name') or '').strip()
        owner_name = (serializer.validated_data.get('owner_name') or '').strip()

        user = ShopOwner.objects.filter(email__iexact=email).first()
        is_new_user = False

        if user is None:
            # Wait to create the account until the new user enters Shop Name & Owner's Name.
            if not shop_name or not owner_name:
                return Response(
                    {
                        'needs_profile': True,
                        'email': email,
                        'name': full_name,
                    },
                    status=status.HTTP_200_OK,
                )

            is_new_user = True
            username = _generate_unique_username(email, shop_name or owner_name)
            user = ShopOwner(
                username=username,
                email=email,
                shop_display_name=shop_name[:200],
                first_name=owner_name[:150],
                is_shop_owner=True,
                is_staff=False,
                is_superuser=False,
            )
            user.set_unusable_password()
            user.save()

            from billing_api.models import ShopDetails, ensure_free_trial

            shop, _ = ShopDetails.objects.get_or_create(owner=user)
            shop.name = shop_name[:200]
            shop.apply_owner_defaults(save=True)
            shop.ensure_default_mart()
            ensure_free_trial(user)
        elif not user.is_active:
            return Response(
                {'detail': 'Account is disabled.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        refresh = ShopOwnerTokenSerializer.get_token(user)
        return Response(
            {
                'access': str(refresh.access_token),
                'refresh': str(refresh),
                'user': MeSerializer(user).data,
                'is_new_user': is_new_user,
            },
            status=status.HTTP_201_CREATED if is_new_user else status.HTTP_200_OK,
        )


class MeView(generics.RetrieveAPIView):
    serializer_class = MeSerializer

    def get_object(self):
        return self.request.user


class ChangePasswordView(APIView):
    def post(self, request):
        serializer = ChangePasswordSerializer(
            data=request.data, context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {'detail': 'Password changed successfully.'},
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    """
    Client-side logout: discard tokens on device.
    Endpoint exists so the app has a clear logout contract.
    """

    def post(self, request):
        return Response({'detail': 'Logged out.'}, status=status.HTTP_200_OK)
