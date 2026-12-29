from django.urls import path
from .views import (
    CreateNotificationView,
    SendNotificationView,
    ValidateTokensView, 
    BroadcastNotificationView,
    UpdateNotificationView,
    DeleteNotificationView,
    SendWiraNotificationView,
)
from .views_location import EmployeeDeviceView, LastLocationView, LocationUpdateView

urlpatterns = [
    path('<str:domain>/notifications/create/', CreateNotificationView.as_view(), name='notification-create'),
    path('<str:domain>/notifications/validate-tokens/', ValidateTokensView.as_view(), name='notification-validate-tokens'),
    path('<str:domain>/notifications/send/', SendNotificationView.as_view(), name='notification-send'),
    path('<str:domain>/notifications/broadcast/', BroadcastNotificationView.as_view(), name='notification-broadcast'),
    path('<str:domain>/notifications/<int:pk>/update/', UpdateNotificationView.as_view(), name='notification-update'),
    path('<str:domain>/notifications/<int:pk>/delete/', DeleteNotificationView.as_view(), name='notification-delete'),
    path('<str:domain>/notifications/send-wira/', SendWiraNotificationView.as_view(), name='send-wira'),

    # Live employee location (attendance app) -- per-user JWT, see notifications/docs/ATTENDANCE_APP_INTEGRATION.md
    path('attendance/location/device/', EmployeeDeviceView.as_view(), name='location-device'),
    path('attendance/location/update/', LocationUpdateView.as_view(), name='location-update'),
    path('attendance/location/<str:employee_id>/last/', LastLocationView.as_view(), name='location-last'),
 ]