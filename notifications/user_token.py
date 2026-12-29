"""
Per-user identity for the live-location feature (attendance app).

The shared X-API-KEY only proves "this is one of our apps" -- it says
nothing about WHO is calling, so it can't stop one user watching another
user's location. For location, every app call carries a short-lived JWT
that the attendance backend signs with ATTENDANCE_JWT_SECRET:

    {
        "sub": "42",                    # this user's id (employee/manager id)
        "role": "employee",             # "employee" | "manager" | "admin"
        "company_id": "7",
        "name": "Rahul Sharma",         # optional, shown to the manager
        "employee_ids": ["42", "43"],   # manager only: who they may track
        "exp": 1767225600               # required
    }

An "admin" may track every employee of their own company_id. Company
scoping is enforced by the room names (see location.py), so a token for
company 7 can never see company 8's employees.
"""

import logging
from dataclasses import dataclass, field

import jwt
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

logger = logging.getLogger('notifications')

VALID_ROLES = ('employee', 'manager', 'admin')


class InvalidUserToken(Exception):
    pass


@dataclass
class UserIdentity:
    user_id: str
    role: str
    company_id: str
    name: str = ''
    employee_ids: set = field(default_factory=set)

    # So DRF's IsAuthenticated accepts this as request.user.
    is_authenticated = True

    def can_track(self, employee_id: str) -> bool:
        if self.role == 'admin':
            return True
        if self.role == 'manager':
            return str(employee_id) in self.employee_ids
        return False

    def __str__(self):
        return f"{self.role}:{self.company_id}:{self.user_id}"


def verify_user_token(token: str) -> UserIdentity:
    secret = getattr(settings, 'ATTENDANCE_JWT_SECRET', '')
    if not secret:
        logger.error("ATTENDANCE_JWT_SECRET is not set; rejecting all location tokens.")
        raise InvalidUserToken("server not configured for user tokens")
    try:
        claims = jwt.decode(
            token, secret,
            algorithms=[getattr(settings, 'ATTENDANCE_JWT_ALGORITHM', 'HS256')],
            options={'require': ['exp', 'sub']},
            leeway=30,
        )
    except jwt.ExpiredSignatureError:
        raise InvalidUserToken("token expired")
    except jwt.InvalidTokenError as exc:
        raise InvalidUserToken(f"invalid token: {exc}")

    role = claims.get('role')
    company_id = claims.get('company_id')
    if role not in VALID_ROLES or company_id in (None, ''):
        raise InvalidUserToken("token must carry a valid role and company_id")

    return UserIdentity(
        user_id=str(claims['sub']),
        role=role,
        company_id=str(company_id),
        name=str(claims.get('name') or ''),
        employee_ids={str(e) for e in (claims.get('employee_ids') or [])},
    )


class UserTokenAuthentication(BaseAuthentication):
    """DRF auth for the location REST endpoints: Authorization: Bearer <jwt>."""

    def authenticate(self, request):
        header = request.META.get('HTTP_AUTHORIZATION', '')
        if not header.startswith('Bearer '):
            return None
        try:
            identity = verify_user_token(header[7:].strip())
        except InvalidUserToken as exc:
            raise AuthenticationFailed(str(exc))
        return (identity, None)

    def authenticate_header(self, request):
        return 'Bearer'
