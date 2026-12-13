"""One source of truth for customer complaint deadlines and evidence requirements."""
from datetime import timedelta

from django.utils import timezone


def complaint_stage(booking, schedule=None):
    status = schedule.status if schedule else booking.status
    if status == 'COMPLETED':
        return 'AFTER_SERVICE'
    if status == 'IN_PROGRESS':
        return 'IN_SERVICE'
    if status in ('PENDING', 'ASSIGNED'):
        return 'BEFORE_SERVICE'
    return None


def issue_policy(issue, *, booking=None, schedule=None, now=None, reporter_role='CUSTOMER'):
    now = now or timezone.now()
    kind = issue.policy_kind
    hours = issue.complaint_hours or {
        'LOSS': 120, 'PAYMENT': 168, 'APP': 168,
    }.get(kind, 72)
    evidence_required = reporter_role == 'CUSTOMER'
    if kind == 'QUALITY' and booking:
        hours = issue.complaint_hours or (booking.service.form_schema or {}).get('complaint_quality_hours', 72)
    anchor_label = 'khi hoàn thành buổi dịch vụ'
    anchor = None
    if schedule:
        anchor = schedule.actual_end or schedule.scheduled_end
    if kind in ('LOSS', 'DAMAGE', 'WORKER'):
        anchor_label = 'ngày thực hiện buổi dịch vụ'
        anchor = schedule.scheduled_start if schedule else None
    elif kind == 'PAYMENT':
        anchor_label = 'thời điểm giao dịch'
        payment = booking.payments.order_by('-created_at', '-pk').first() if booking else None
        anchor = (payment.paid_at or payment.created_at) if payment else anchor
    elif kind == 'APP':
        anchor_label = 'thời điểm phát sinh sự cố'
        # An incident timestamp is supplied by the customer; never use submission time.
        anchor = None
    amount = f'{hours // 24} ngày' if hours % 24 == 0 and hours not in (24, 48) else f'{hours} giờ'
    deadline = anchor + timedelta(hours=hours) if anchor else None
    reason = ''
    if booking:
        stage = complaint_stage(booking, schedule)
        if not stage or booking.status in ('CANCELLED', 'FAILED'):
            reason = 'Trạng thái buổi dịch vụ không cho phép gửi khiếu nại.'
        elif issue.stage not in ('ANY', stage):
            reason = 'Loại vấn đề không phù hợp với trạng thái buổi dịch vụ.'
        elif deadline and now > deadline:
            reason = 'Đã quá thời hạn tiếp nhận khiếu nại này.'
    return {
        'hours': hours, 'anchor_label': anchor_label,
        'label': f'Trong vòng {amount} kể từ {anchor_label}.',
        'deadline': deadline.isoformat() if deadline else None,
        'eligible': not bool(reason), 'reason': reason,
        'image_required': evidence_required, 'video_required': evidence_required,
    }


def validate_customer_policy(*, issue, booking, schedule, occurred_at=None):
    from rest_framework import serializers

    if schedule is None:
        raise serializers.ValidationError({'schedule': 'Vui lòng chọn buổi dịch vụ cần khiếu nại.'})
    result = issue_policy(issue, booking=booking, schedule=schedule)
    if not result['eligible']:
        raise serializers.ValidationError({'issue_type': result['reason']})
    if issue.policy_kind == 'APP':
        if occurred_at is None:
            raise serializers.ValidationError({'occurred_at': 'Vui lòng nhập thời điểm phát sinh sự cố.'})
        now = timezone.now()
        if occurred_at > now or occurred_at < booking.created_at:
            raise serializers.ValidationError({'occurred_at': 'Thời điểm sự cố phải từ lúc tạo đơn đến hiện tại.'})
        deadline = occurred_at + timedelta(hours=result['hours'])
        if now > deadline:
            raise serializers.ValidationError({'occurred_at': 'Đã quá thời hạn 7 ngày từ khi phát sinh sự cố.'})
        result['deadline'] = deadline.isoformat()
    return {**result, 'policy_kind': issue.policy_kind,
            'schedule_id': schedule.pk, 'occurred_at': occurred_at.isoformat() if occurred_at else None}
