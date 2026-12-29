"""
REST side of the live-location feature (attendance app). The live stream
itself is Socket.IO (location.py); these cover what a socket can't:

    POST   /api/attendance/location/device/               register this phone's FCM token
    DELETE /api/attendance/location/device/               unregister it (logout)
    POST   /api/attendance/location/update/               send a fix without a socket
    GET    /api/attendance/location/<employee_id>/last/   manager: last known position

All authenticated with the per-user JWT: Authorization: Bearer <token>.
"""

import logging

from asgiref.sync import async_to_sync
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .location import record_location, relay_location_result
from .models import EmployeeDevice, EmployeeLastLocation
from .throttles import LocationApiThrottle
from .user_token import UserTokenAuthentication

logger = logging.getLogger('notifications')


class _LocationApiView(APIView):
    authentication_classes = [UserTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [LocationApiThrottle]


class EmployeeDeviceView(_LocationApiView):
    """
    POST   {"fcm_token": "...", "platform": "android"}
    DELETE {"fcm_token": "..."}

    The token is stored against the caller's own user id (from the JWT),
    so a phone can only ever register itself. Call POST after login and
    whenever FCM issues a new token (onNewToken); DELETE on logout.
    """

    def post(self, request):
        identity = request.user
        fcm_token = str(request.data.get('fcm_token') or '').strip()
        if not fcm_token or len(fcm_token) > 512:
            return Response({"error": "fcm_token is required."}, status=status.HTTP_400_BAD_REQUEST)

        # A token belongs to one install; if another user logs in on the
        # same phone, it moves to them.
        EmployeeDevice.objects.update_or_create(
            fcm_token=fcm_token,
            defaults={
                'company_id': identity.company_id,
                'employee_id': identity.user_id,
                'platform': str(request.data.get('platform') or 'android')[:20],
            },
        )
        logger.info("Location device registered | %s", identity)
        return Response({"message": "Device registered."}, status=status.HTTP_200_OK)

    def delete(self, request):
        identity = request.user
        fcm_token = str(request.data.get('fcm_token') or '').strip()
        deleted, _ = EmployeeDevice.objects.filter(
            fcm_token=fcm_token, company_id=identity.company_id, employee_id=identity.user_id,
        ).delete()
        return Response({"message": "Device unregistered.", "removed": deleted}, status=status.HTTP_200_OK)


class LocationUpdateView(_LocationApiView):
    """
    POST {"lat": 28.61, "lng": 77.20, "accuracy": 12, "speed": 0.5,
          "heading": 90, "battery": 64, "ts": 1767000000000}

    Same as the socket's location_update, for when the socket can't stay
    connected (app in background on aggressive OEM ROMs). keep_sharing
    false means nobody is watching any more: stop the location service.
    """

    def post(self, request):
        identity = request.user
        try:
            result = record_location(identity, request.data)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        async_to_sync(relay_location_result)(identity, result)
        return Response(
            {
                "accepted": result['accepted'],
                "reason": result['reason'],
                "keep_sharing": result['watchers'] > 0,
            },
            status=status.HTTP_200_OK,
        )


class LastLocationView(_LocationApiView):
    """GET -> the employee's last known position, if the caller may track them."""

    def get(self, request, employee_id):
        identity = request.user
        if not identity.can_track(employee_id):
            return Response({"error": "Not allowed to view this employee."}, status=status.HTTP_403_FORBIDDEN)

        last = EmployeeLastLocation.objects.filter(
            company_id=identity.company_id, employee_id=str(employee_id),
        ).first()
        if not last:
            return Response({"error": "No location recorded yet."}, status=status.HTTP_404_NOT_FOUND)
        return Response(last.as_payload(), status=status.HTTP_200_OK)
