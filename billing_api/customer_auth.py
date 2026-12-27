from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .models import CustomerVisit


class CustomerVisitUser:
    """Lightweight request.user stand-in for public customer APIs."""

    def __init__(self, visit):
        self.visit = visit
        self.is_authenticated = True
        self.is_staff = False
        self.is_superuser = False
        self.pk = None
        self.id = None

    def __str__(self):
        return f'customer-visit:{self.visit.token}'


class CustomerVisitAuthentication(BaseAuthentication):
    """Authenticate shoppers with X-Customer-Session header (visit token)."""

    header_name = 'HTTP_X_CUSTOMER_SESSION'

    def authenticate(self, request):
        raw = request.META.get(self.header_name) or request.headers.get(
            'X-Customer-Session', ''
        )
        token = (raw or '').strip()
        if not token:
            return None
        try:
            visit = CustomerVisit.objects.select_related(
                'mart', 'mart__owner', 'order'
            ).get(token=token)
        except (CustomerVisit.DoesNotExist, ValueError):
            raise AuthenticationFailed('Invalid or expired store session.')
        if visit.status == CustomerVisit.Status.LEFT:
            raise AuthenticationFailed('You have already left this store.')
        return (CustomerVisitUser(visit), visit)


def get_active_visit(request):
    user = getattr(request, 'user', None)
    if isinstance(user, CustomerVisitUser):
        return user.visit
    auth = getattr(request, 'auth', None)
    if isinstance(auth, CustomerVisit):
        return auth
    raise AuthenticationFailed('Store session required. Scan the mart QR first.')
