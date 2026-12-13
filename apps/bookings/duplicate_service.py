"""Require an explicit, short-lived confirmation before creating overlapping work."""
import hashlib
import json

from django.core import signing
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta
from rest_framework.exceptions import APIException

from .models import BookingSchedule


class DuplicateBookingConfirmation(APIException):
    status_code = 409
    default_code = 'BOOKING_CONFIRMATION_REQUIRED'

    def __init__(self, conflicts, token):
        self.detail = {
            'detail': 'Bạn đang có lịch dịch vụ trùng thời gian. Vui lòng xác nhận trước khi đặt tiếp.',
            'conflicts': conflicts,
            'confirmation_token': token,
        }


def require_duplicate_confirmation(*, customer, service, schedules, intent, token=None):
    windows = Q(pk__in=[])
    for row in schedules:
        windows |= Q(scheduled_start__lt=row['scheduled_end'], scheduled_end__gt=row['scheduled_start'])
    from .expiry_service import UNPAID_BOOKING_TTL_MINUTES
    rows = list(BookingSchedule.objects.filter(
        windows, booking__customer=customer, booking__service=service,
        booking__status__in=['PENDING', 'ASSIGNED', 'IN_PROGRESS'],
        status__in=['PENDING', 'IN_PROGRESS'],
    ).exclude(
        booking__payment_status='UNPAID', booking__payments__method='BANK_TRANSFER',
        booking__created_at__lt=timezone.now()-timedelta(minutes=UNPAID_BOOKING_TTL_MINUTES),
    ).select_related('booking__address', 'booking__service').order_by('scheduled_start', 'pk'))
    if not rows:
        return
    fingerprint = hashlib.sha256(json.dumps({
        'customer': customer.pk, 'intent': intent,
        'schedules': schedules,
        'conflicts': [(row.pk, row.scheduled_start, row.scheduled_end) for row in rows],
    }, sort_keys=True, default=str).encode()).hexdigest()
    if token:
        try:
            if signing.loads(token, salt='booking-overlap', max_age=600) == fingerprint:
                return
        except signing.BadSignature:
            pass
    conflicts = [{
        'booking_id': row.booking_id, 'booking_code': row.booking.booking_code,
        'service_name': row.booking.service.name,
        'address': row.booking.address.address_line,
        'scheduled_start': row.scheduled_start.isoformat(),
        'scheduled_end': row.scheduled_end.isoformat(),
    } for row in rows]
    raise DuplicateBookingConfirmation(conflicts, signing.dumps(fingerprint, salt='booking-overlap'))
