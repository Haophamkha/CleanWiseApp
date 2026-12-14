"""Calendar-hour complaint deadlines, shared by both reporter roles.

The scheduler only reminds/escalates. Financial and disciplinary decisions stay
in the existing explicit resolution services.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Complaint, ComplaintEvent, ComplaintSLA, ComplaintSLAAlert, ComplaintSLAExtension

OPEN = (Complaint.Status.PENDING, Complaint.Status.IN_REVIEW)
LABELS = {'RESPONSE': 'Phản hồi đầu tiên', 'DECISION': 'Kết luận / phương án', 'COMPLETION': 'Thực hiện phương án', 'UPDATE': 'Cập nhật đã hẹn'}
FIELDS = {'RESPONSE': 'response_due_at', 'DECISION': 'decision_due_at', 'COMPLETION': 'completion_due_at'}


def initialize(complaint, *, now=None, legacy=False):
    cached = complaint._state.fields_cache.get('sla')
    if cached is not None:
        return cached
    start = now or complaint.created_at or timezone.now()
    sla = ComplaintSLA.objects.get_or_create(complaint=complaint, defaults={
        'started_at': start, 'legacy_grace': legacy,
        'response_due_at': start + timedelta(hours=24),
        'decision_due_at': start + timedelta(hours=72),
    })[0]
    complaint.sla = sla
    return sla


def event(complaint, actor, message, *, public=False):
    return ComplaintEvent.objects.create(complaint=complaint, actor=actor, kind='SLA', message=message, is_public=public)


def pending_deadlines(complaint, sla):
    if complaint.status not in OPEN:
        return []
    result = []
    if not sla.first_response_at:
        result.append(('RESPONSE', sla.started_at, sla.response_due_at))
    if not sla.decision_at:
        result.append(('DECISION', sla.started_at, sla.decision_due_at))
    if sla.completion_due_at:
        result.append(('COMPLETION', sla.completion_started_at or sla.started_at, sla.completion_due_at))
    if complaint.next_update_at and complaint.next_update_at >= sla.started_at:
        result.append(('UPDATE', sla.first_response_at or sla.started_at, complaint.next_update_at))
    return result


def remember_breaches(complaint, sla, now):
    breached = set(sla.breached_stages)
    breached.update(stage for stage, _, due in pending_deadlines(complaint, sla) if now > due)
    sla.breached_stages = sorted(breached)


def mark_response(complaint, *, now=None):
    now = now or timezone.now()
    sla = initialize(complaint)
    remember_breaches(complaint, sla, now)
    if not sla.first_response_at:
        sla.first_response_at = now
    sla.save()


def mark_decision(complaint, *, now=None):
    now = now or timezone.now()
    sla = initialize(complaint)
    remember_breaches(complaint, sla, now)
    sla.first_response_at = sla.first_response_at or now
    sla.decision_at = sla.decision_at or now
    sla.reporter_reply_started_at = now
    sla.save()


def mark_closed(complaint, *, now=None):
    now = now or timezone.now()
    sla = initialize(complaint)
    # Called before changing the business status so breached deadlines survive.
    remember_breaches(complaint, sla, now)
    sla.completed_at = now
    sla.save()


def accept_proposal(complaint, proposal, *, now=None):
    now = now or timezone.now()
    sla = initialize(complaint)
    sla.completion_started_at = now
    if proposal.service_action:
        duration = timedelta(hours=2)
        if complaint.schedule_id:
            duration = complaint.schedule.scheduled_end - complaint.schedule.scheduled_start
        sla.completion_due_at = proposal.scheduled_start + duration + timedelta(hours=24)
    else:
        sla.completion_due_at = now + timedelta(hours=24)
    sla.reporter_reply_started_at = None
    sla.save()


def serialize(complaint, *, now=None, admin=False):
    now = now or timezone.now()
    sla = getattr(complaint, 'sla', None)
    if not sla:
        return None
    deadlines = pending_deadlines(complaint, sla)
    active = min(deadlines, key=lambda item: item[2]) if deadlines else None
    if complaint.status not in OPEN:
        state = 'COMPLETED_LATE' if sla.breached_stages else 'COMPLETED'
    elif active:
        stage, start, due = active
        state = 'OVERDUE' if now > due else 'DUE_SOON' if now >= start + (due - start) * .8 else 'ON_TRACK'
    else:
        state = 'WAITING'
    result = {
        'policy_version': sla.policy_version, 'urgent': sla.urgent, 'legacy_grace': sla.legacy_grace,
        'status': state, 'stage': active[0] if active else None,
        'stage_label': LABELS[active[0]] if active else 'Chờ phản hồi' if state == 'WAITING' else 'Đã hoàn tất',
        'due_at': active[2] if active else None,
        'response_due_at': sla.response_due_at, 'decision_due_at': sla.decision_due_at,
        'completion_due_at': sla.completion_due_at, 'first_response_at': sla.first_response_at,
        'supplement_due_at': sla.supplement_due_at,
        'supplement_expired': bool(sla.supplement_due_at and now > sla.supplement_due_at),
        'decision_at': sla.decision_at, 'completed_at': sla.completed_at,
        'breached_stages': sla.breached_stages,
        'priority': {'OVERDUE': 0, 'DUE_SOON': 1, 'ON_TRACK': 3, 'WAITING': 4, 'COMPLETED': 5, 'COMPLETED_LATE': 5}[state],
    }
    if admin:
        result['extensions'] = list(complaint.sla_extensions.order_by('-pk').values(
            'id', 'stage', 'old_due_at', 'new_due_at', 'reason', 'status', 'created_at', 'reviewed_at'))
    if sla.urgent and state == 'ON_TRACK':
        result['priority'] = 2
    return result


def notify_users(complaint, users, title, message):
    from apps.notifications.models import Notification
    from apps.notifications.services import create_notification_with_push
    for user in users:
        create_notification_with_push(user, title, f'{complaint.code}: {message}',
            type=Notification.Type.COMPLAINT, related_booking=complaint.booking,
            related_schedule=complaint.schedule, target='complaint', related_complaint=complaint)


def managers():
    return get_user_model().objects.filter(is_active=True, is_superuser=True)


def admins():
    return get_user_model().objects.filter(Q(role='ADMIN') | Q(is_superuser=True), is_active=True)


def check_one(pk, *, now=None):
    now = now or timezone.now()
    with transaction.atomic():
        complaint = Complaint.objects.select_for_update(of=('self',)).select_related('sla', 'assigned_to', 'reporter', 'booking', 'schedule', 'worker_statement').get(pk=pk)
        if complaint.status not in OPEN:
            return 0
        sla = initialize(complaint)
        before = list(sla.breached_stages)
        remember_breaches(complaint, sla, now)
        if before != sla.breached_stages:
            sla.save(update_fields=['breached_stages'])
        sent = 0

        def send_once(key, users, title, message, public=False):
            nonlocal sent
            # A new deadline gets its own reminder; repeat worker/beat runs do not.
            if not ComplaintSLAAlert.objects.get_or_create(complaint=complaint, key=key)[1]:
                return
            notify_users(complaint, list(users), title, message)
            event(complaint, None, message, public=public)
            sent += 1

        owners = list(admins())
        deadlines = pending_deadlines(complaint, sla)
        overdue = [item for item in deadlines if now > item[2]]
        if overdue:
            stage, _, due = min(overdue, key=lambda item: item[2])
            latest = complaint.sla_alerts.filter(key__startswith='admin-overdue:').order_by('-created_at', '-pk').first()
            if latest is None or now >= latest.created_at + timedelta(hours=12):
                key = f'admin-overdue:{now.isoformat()}'
                when = timezone.localtime(due).strftime('%H:%M %d/%m/%Y')
                send_once(key, owners, 'Khiếu nại quá hạn xử lý',
                          f'{LABELS[stage]} đã quá hạn {when}. Cần ưu tiên xử lý.')
                complaint.sla_alerts.filter(key=key).update(created_at=now)
        else:
            for stage, start, due in deadlines:
                if now >= start + (due - start) * .8:
                    when = timezone.localtime(due).strftime('%H:%M %d/%m/%Y')
                    send_once(f'{stage}:{due.isoformat()}:soon', owners,
                              'Khiếu nại sắp đến hạn', f'{LABELS[stage]} sắp đến hạn; cần xử lý trước {when}.')
        if sla.supplement_due_at and now > sla.supplement_due_at:
            send_once(f'supplement:{sla.supplement_due_at.isoformat()}', owners, 'Hết hạn bổ sung thông tin', 'Chưa nhận đủ thông tin trong hạn 24 giờ. Cần đánh giá chứng cứ hiện có; hồ sơ vẫn mở.')
        statement = getattr(complaint, 'worker_statement', None)
        if statement and not statement.submitted_at and statement.due_at >= sla.started_at and now > statement.due_at:
            send_once(f'statement:{statement.pk}:{statement.due_at.isoformat()}', owners, 'Hết hạn nhân viên giải trình', 'Cần đánh giá chứng cứ hiện có; hết hạn giải trình không đồng nghĩa nhân viên có lỗi.')
        return sent


def check_all(*, now=None):
    # Materialize IDs before opening per-case transactions. A named/server cursor
    # cannot survive transaction-pooler connection changes (Neon/PgBouncer).
    ids = list(Complaint.objects.filter(status__in=OPEN).values_list('pk', flat=True))
    return sum(check_one(pk, now=now) for pk in ids)


def manage(complaint, actor, data):
    raise ValidationError('Thời hạn xử lý cố định; không hỗ trợ phân công, chuyển cấp hoặc gia hạn.')
