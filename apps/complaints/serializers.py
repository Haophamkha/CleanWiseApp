# apps/complaints/serializers.py

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers

from apps.bookings.activity_service import record_booking_activity
from apps.bookings.models import Booking, BookingActivity, BookingSchedule
from apps.common.permissions import get_user_role
from apps.worker.constants import AUTO_CANCEL_NOTE, WORKED_AUTO_CANCELLED_CODE
from apps.worker.models import BookingAssignment
from apps.worker import discipline_service
from apps.worker.models import WorkerDisciplineCase

from . import resolution_service
from .attachments import validate_complaint_media, IMAGE_TYPES, VIDEO_TYPES, validate_attachment_limits
from .policy import complaint_stage, issue_policy, validate_customer_policy
from .models import (
    Complaint,
    ComplaintAttachment,
    ComplaintIssueType,
    ComplaintEvent,
    ComplaintProposal,
)

AUTO_CANCEL_COMPLAINT_HOURS = getattr(settings, 'AUTO_CANCEL_COMPLAINT_HOURS', 72)


class ComplaintIssueTypeSerializer(serializers.ModelSerializer):
    stage_label = serializers.CharField(source='get_stage_display', read_only=True)
    policy = serializers.SerializerMethodField()

    def get_policy(self, obj):
        request = self.context.get('request')
        return issue_policy(obj, booking=self.context.get('policy_booking'),
                            schedule=self.context.get('policy_schedule'),
                            reporter_role=get_user_role(request.user) if request else 'CUSTOMER')

    class Meta:
        model = ComplaintIssueType
        fields = [
            'id', 'code', 'name', 'description', 'stage', 'stage_label',
            'applies_to', 'is_active',
            'policy_kind', 'complaint_hours', 'sort_order', 'policy',
        ]
        read_only_fields = ['id', 'stage_label']


class ComplaintAttachmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = ComplaintAttachment
        fields = ['id', 'file', 'file_type', 'created_at']
        read_only_fields = ['id', 'file', 'file_type', 'created_at']

    def validate_file(self, value):
        return validate_complaint_media(value)


class ComplaintCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Complaint
        fields = ['id', 'code', 'booking', 'schedule', 'issue_type', 'content', 'discipline_case',
                  'requested_resolution', 'occurred_at']
        read_only_fields = ['id', 'code']

    def validate_booking(self, booking):
        request = self.context['request']
        role = get_user_role(request.user)

        if role == 'CUSTOMER':
            if booking.customer_id != request.user.id:
                raise serializers.ValidationError('Booking không thuộc về bạn.')
        elif role == 'WORKER':
            had = BookingAssignment.objects.filter(
                schedule__booking=booking, worker=request.user,
            ).filter(
                Q(status=BookingAssignment.Status.ACCEPTED)
                | Q(status=BookingAssignment.Status.CANCELLED, response_note=AUTO_CANCEL_NOTE)
            ).exists()
            if not had and not discipline_service.worker_cases(request.user.pk).filter(
                assignment__schedule__booking=booking,
            ).exists():
                raise serializers.ValidationError('Bạn chưa từng nhận buổi làm nào thuộc đơn này.')
        else:
            raise serializers.ValidationError('Vai trò của bạn không được phép tạo khiếu nại.')

        # Kiểm tra đơn CANCELLED/FAILED nằm ở validate() vì phụ thuộc loại sự cố.
        return booking

    def validate_issue_type(self, issue_type):
        if not issue_type.is_active:
            raise serializers.ValidationError('Loại sự cố này hiện không còn được sử dụng.')

        role = get_user_role(self.context['request'].user)
        if issue_type.applies_to not in (role, ComplaintIssueType.AppliesTo.ANY):
            raise serializers.ValidationError('Loại sự cố này không áp dụng cho vai trò của bạn.')
        return issue_type

    @staticmethod
    def _validate_worked_claim(*, user, role, schedule):
        """Nhân viên đã làm nhưng buổi bị hệ thống tự hủy vì không check-in."""
        if role != 'WORKER':
            raise serializers.ValidationError({'issue_type': 'Loại sự cố này chỉ dành cho nhân viên.'})
        if schedule is None:
            raise serializers.ValidationError({'schedule': 'Vui lòng chọn buổi làm việc cụ thể.'})
        if schedule.status != BookingSchedule.Status.MISSED:
            raise serializers.ValidationError({'schedule': 'Chỉ áp dụng cho buổi bị hệ thống tự hủy.'})
        if schedule.scheduled_end < timezone.now() - timedelta(hours=AUTO_CANCEL_COMPLAINT_HOURS):
            raise serializers.ValidationError({
                'schedule': f'Đã quá {AUTO_CANCEL_COMPLAINT_HOURS} giờ, không thể khiếu nại buổi này.'
            })
        if not BookingAssignment.objects.filter(
            schedule=schedule, worker=user,
            status=BookingAssignment.Status.CANCELLED, response_note=AUTO_CANCEL_NOTE,
        ).exists():
            raise serializers.ValidationError({
                'schedule': 'Buổi này không bị tự hủy do bạn không check-in.'
            })

    def validate(self, attrs):
        request = self.context['request']
        user = request.user
        role = get_user_role(user)
        booking = attrs['booking']
        schedule = attrs.get('schedule')
        issue_type = attrs['issue_type']
        worked_claim = issue_type.code == WORKED_AUTO_CANCELLED_CODE
        if attrs.get('requested_resolution') and role != 'CUSTOMER':
            raise serializers.ValidationError({'requested_resolution': 'Chỉ áp dụng cho khiếu nại của khách.'})
        discipline_case = attrs.get('discipline_case')

        if schedule and schedule.booking_id != booking.id:
            raise serializers.ValidationError({'schedule': 'Buổi làm việc không khớp với booking.'})

        if issue_type.code == discipline_service.APPEAL_CODE:
            if not discipline_case or role != 'WORKER':
                raise serializers.ValidationError({'discipline_case': 'Vui lòng chọn vi phạm cần xem xét.'})
            if discipline_case.assignment.worker_id != user.pk or discipline_case.assignment.schedule_id != getattr(schedule, 'pk', None):
                raise serializers.ValidationError({'discipline_case': 'Vi phạm không thuộc buổi làm của bạn.'})
            case = discipline_service.lock_case(discipline_case.pk)
            if case.status == WorkerDisciplineCase.Status.WAIVED or not attrs.get('content', '').strip():
                raise serializers.ValidationError({'content': 'Cần một vi phạm còn hiệu lực và nội dung khiếu nại.'})
            previous = case.appeals.exclude(status=Complaint.Status.CANCELLED).order_by('-created_at', '-pk').first()
            if not discipline_service.can_appeal(case, previous):
                raise serializers.ValidationError({'discipline_case': 'Bạn đã gửi khiếu nại cho quyết định này.'})
            return attrs
        if discipline_case:
            raise serializers.ValidationError({'discipline_case': 'Loại khiếu nại không phù hợp.'})

        if worked_claim:
            self._validate_worked_claim(user=user, role=role, schedule=schedule)
        elif booking.status in (Booking.Status.CANCELLED, Booking.Status.FAILED):
            raise serializers.ValidationError(
                'Không thể tạo khiếu nại cho booking đã bị hủy hoặc thất bại.'
            )
        elif role == 'WORKER':
            # Nhân viên bắt buộc gắn đúng buổi mình đang nhận để suy ra `worker`.
            if not schedule:
                raise serializers.ValidationError({'schedule': 'Vui lòng chọn buổi làm việc cụ thể.'})
            if not BookingAssignment.objects.filter(
                schedule=schedule, worker=user, status=BookingAssignment.Status.ACCEPTED,
            ).exists():
                raise serializers.ValidationError({'schedule': 'Buổi làm việc này không thuộc về bạn.'})

        if role == 'CUSTOMER':
            if not attrs.get('requested_resolution'):
                raise serializers.ValidationError({'requested_resolution': 'Vui lòng chọn một mong muốn xử lý.'})
            if not attrs.get('content', '').strip():
                raise serializers.ValidationError({'content': 'Vui lòng mô tả chi tiết vấn đề.'})
            self._policy_snapshot = validate_customer_policy(
                issue=issue_type, booking=booking, schedule=schedule, occurred_at=attrs.get('occurred_at'),
            )
            files = getattr(request, 'FILES', {}).getlist('attachments') if hasattr(getattr(request, 'FILES', None), 'getlist') else []
            validate_attachment_limits(files)
            has_image = any(f.content_type in IMAGE_TYPES for f in files)
            has_video = any(f.content_type in VIDEO_TYPES for f in files)
            if not has_image or not has_video:
                raise serializers.ValidationError({'attachments': 'Vui lòng đính kèm ít nhất 1 ảnh và 1 video minh chứng.'})
        stage = complaint_stage(booking, schedule) if role == 'CUSTOMER' else self._stage_for(booking, issue_type)
        if issue_type.stage != ComplaintIssueType.Stage.ANY and issue_type.stage != stage:
            raise serializers.ValidationError({
                'issue_type': 'Loại sự cố này không phù hợp với trạng thái hiện tại của booking.'
            })

        # Khóa schedule trước khi check trùng để 2 request song song bị serialize.
        # Bọc atomic riêng để chạy được cả khi gọi ngoài transaction (chatbot);
        # trong view (đã có atomic) thì thành savepoint, vẫn giữ khóa đến hết transaction.
        if schedule:
            with transaction.atomic():
                BookingSchedule.objects.select_for_update(of=('self',)).get(pk=schedule.pk)
                if Complaint.objects.filter(
                    schedule=schedule, reporter=user, discipline_case__isnull=True,
                ).exclude(status=Complaint.Status.CANCELLED).exists():
                    raise serializers.ValidationError({
                        'schedule': 'Bạn đã tạo khiếu nại cho buổi làm việc này rồi.'
                    })

        return attrs

    @staticmethod
    def _get_booking_stage(booking):
        if booking.status in [booking.Status.PENDING, booking.Status.ASSIGNED]:
            return Complaint.Stage.BEFORE_SERVICE
        if booking.status == booking.Status.IN_PROGRESS:
            return Complaint.Stage.IN_SERVICE
        if booking.status == booking.Status.COMPLETED:
            return Complaint.Stage.AFTER_SERVICE
        raise serializers.ValidationError('Booking hiện tại không cho phép tạo khiếu nại.')

    def _stage_for(self, booking, issue_type):
        if issue_type.code in (WORKED_AUTO_CANCELLED_CODE, discipline_service.APPEAL_CODE):
            return Complaint.Stage.AFTER_SERVICE
        return self._get_booking_stage(booking)

    def _infer_worker(self, *, role, user, schedule):
        if role == 'WORKER':
            return user
        if schedule:
            assignment = BookingAssignment.objects.filter(
                schedule=schedule, status=BookingAssignment.Status.ACCEPTED,
            ).select_related('worker').first()
            if assignment:
                return assignment.worker
        return None

    def create(self, validated_data):
        request = self.context['request']
        role = get_user_role(request.user)
        booking = validated_data['booking']
        schedule = validated_data.get('schedule')
        stage = (complaint_stage(booking, schedule) if role == 'CUSTOMER'
                 else self._stage_for(booking, validated_data['issue_type']))
        worker = self._infer_worker(role=role, user=request.user, schedule=schedule)

        # complaint.code được Complaint.save() tự sinh.
        complaint = Complaint.objects.create(
            reporter=request.user,
            reporter_role=role,
            worker=worker,
            stage=stage,
            policy_snapshot=getattr(self, '_policy_snapshot', {}),
            **validated_data,
        )
        record_booking_activity(
            booking=booking,
            schedule=complaint.schedule,
            actor=request.user,
            event_type=BookingActivity.EventType.COMPLAINT_CREATED,
            message=f'{"Nhân viên" if role == "WORKER" else "Khách hàng"} tạo khiếu nại {complaint.code}.',
            new_data={'complaint_id': complaint.id, 'code': complaint.code, 'stage': complaint.stage},
        )
        return complaint
    
class ComplaintListSerializer(serializers.ModelSerializer):
    sla = serializers.SerializerMethodField()

    def get_sla(self, obj):
        from .sla import serialize
        return serialize(obj)

    booking_code = serializers.CharField(source='booking.booking_code', read_only=True)
    schedule_sequence_no = serializers.IntegerField(
        source='schedule.sequence_no', read_only=True, default=None,
    )
    issue_type_name = serializers.CharField(source='issue_type.name', read_only=True)
    issue_type_code = serializers.CharField(source='issue_type.code', read_only=True)
    stage_label = serializers.CharField(source='get_stage_display', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    reporter_name = serializers.CharField(source='reporter.get_full_name', read_only=True)
    worker_name = serializers.CharField(source='worker.get_full_name', read_only=True, default=None)
    workflow_status = serializers.CharField(read_only=True, default=None)

    class Meta:
        model = Complaint
        fields = [
            'id', 'code', 'booking', 'booking_code', 'schedule', 'schedule_sequence_no',
            'reporter_role', 'issue_type', 'issue_type_code', 'issue_type_name',
            'stage', 'stage_label', 'status',
            'reporter_name', 'worker', 'worker_name',
            'status_label', 'created_at', 'workflow_status', 'sla',
        ]
        
        
class ComplaintEventSerializer(serializers.ModelSerializer):
    label = serializers.CharField(source='get_kind_display')
    actor_name = serializers.SerializerMethodField()

    def get_actor_name(self, obj):
        return (obj.actor.get_full_name() or obj.actor.username) if obj.actor_id else 'Hệ thống'

    class Meta:
        model = ComplaintEvent
        fields = ['id', 'kind', 'label', 'message', 'is_public', 'created_at', 'actor_name']


class ComplaintProposalSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source='get_status_display')
    service_action_label = serializers.CharField(source='get_service_action_display')
    refund_scope_label = serializers.CharField(source='get_refund_scope_display')
    worker_name = serializers.CharField(source='worker.get_full_name', default=None)
    voucher_code = serializers.CharField(source='voucher.code', default=None)
    refund_transaction_code = serializers.CharField(source='refund_transaction.code', default=None)
    fulfillment_booking = serializers.IntegerField(source='fulfilled_schedule.booking_id', default=None)
    fulfillment_booking_code = serializers.CharField(source='fulfilled_schedule.booking.booking_code', default=None)

    class Meta:
        model = ComplaintProposal
        fields = [
            'id', 'status', 'status_label', 'message', 'service_action', 'service_action_label',
            'scheduled_start', 'worker', 'worker_name', 'fulfilled_schedule', 'refund_scope',
            'refund_scope_label', 'refund_amount', 'refund_transaction_code', 'voucher_code',
            'fulfillment_booking', 'fulfillment_booking_code',
        ]


class ComplaintDetailSerializer(serializers.ModelSerializer):
    sla = serializers.SerializerMethodField()
    can_supervise_sla = serializers.SerializerMethodField()

    def get_sla(self, obj):
        from .sla import serialize
        request = self.context.get('request')
        return serialize(obj, admin=bool(request and (get_user_role(request.user) == 'ADMIN' or request.user.is_superuser)))

    def get_can_supervise_sla(self, obj):
        request = self.context.get('request')
        return bool(request and request.user.is_superuser)

    booking_code = serializers.CharField(source='booking.booking_code', read_only=True)
    customer_id = serializers.IntegerField(source='booking.customer_id', read_only=True)
    customer_name = serializers.CharField(source='booking.customer.get_full_name', read_only=True)
    schedule_sequence_no = serializers.IntegerField(
        source='schedule.sequence_no', read_only=True, default=None,
    )
    attachments = ComplaintAttachmentSerializer(many=True, read_only=True)
    reporter_name = serializers.CharField(source='reporter.get_full_name', read_only=True)
    worker_name = serializers.CharField(source='worker.get_full_name', read_only=True, default=None)
    resolved_by_name = serializers.CharField(
        source='resolved_by.get_full_name', read_only=True, default=None,
    )
    issue_type_name = serializers.CharField(source='issue_type.name', read_only=True)
    issue_type_code = serializers.CharField(source='issue_type.code', read_only=True)
    stage_label = serializers.CharField(source='get_stage_display', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    my_amount = serializers.SerializerMethodField()
    booking_is_cash = serializers.SerializerMethodField()
    service_used = serializers.SerializerMethodField()
    events = serializers.SerializerMethodField()
    supplement = serializers.SerializerMethodField()
    worker_statement = serializers.SerializerMethodField()
    redo_earnings = serializers.SerializerMethodField()
    proposal = serializers.SerializerMethodField()
    assigned_to_name = serializers.SerializerMethodField()
    can_manage_workflow = serializers.SerializerMethodField()
    requested_resolution_label = serializers.CharField(source='get_requested_resolution_display')
    scheduled_start = serializers.DateTimeField(source='schedule.scheduled_start', default=None)
    actual_start = serializers.DateTimeField(source='schedule.actual_start', default=None)
    schedule_status = serializers.CharField(source='schedule.status', default=None)

    class Meta:
        model = Complaint
        fields = [
            'id', 'code', 'reporter', 'reporter_role', 'reporter_name', 'customer_id', 'customer_name',
            'worker', 'worker_name',
            'booking', 'booking_code', 'booking_is_cash', 'service_used', 'schedule', 'schedule_sequence_no',
            'issue_type', 'issue_type_code', 'issue_type_name',
            'stage', 'stage_label',
            'content',
            'status', 'status_label',
            'resolved_by', 'resolved_by_name', 'resolution_note', 'resolved_at',
            'outcome', 'refund_amount', 'my_amount',
            'customer_delta', 'worker_delta', 'shortfall',
            'created_at', 'attachments', 'discipline_case',
            'requested_resolution', 'requested_resolution_label', 'assigned_to', 'assigned_to_name', 'assigned_at',
            'next_update_at', 'events', 'proposal', 'scheduled_start', 'actual_start', 'can_manage_workflow',
            'schedule_status', 'supplement', 'worker_statement', 'redo_earnings',
            'policy_snapshot', 'occurred_at', 'sla', 'can_supervise_sla',
        ]
        read_only_fields = fields

    def get_events(self, obj):
        request = self.context.get('request')
        events = obj.events.select_related('actor').all()
        if not (request and (get_user_role(request.user) == 'ADMIN' or request.user.is_superuser)):
            events = events.filter(is_public=True)
        return ComplaintEventSerializer(events, many=True).data

    def get_supplement(self, obj):
        from .workflow import supplement_status

        return supplement_status(obj) if obj.reporter_role == Complaint.ReporterRole.CUSTOMER else None

    def get_worker_statement(self, obj):
        request = self.context.get('request')
        if not request or not (get_user_role(request.user) == 'ADMIN' or request.user.is_superuser):
            return None
        from .worker_statement import WorkerStatementSerializer

        statement = getattr(obj, 'worker_statement', None)
        return WorkerStatementSerializer(statement).data if statement else None

    def get_redo_earnings(self, obj):
        request = self.context.get('request')
        if not request or not (get_user_role(request.user) == 'ADMIN' or request.user.is_superuser):
            return None
        from .workflow import redo_earnings

        return redo_earnings(obj)

    def get_proposal(self, obj):
        proposal = obj.proposals.select_related(
            'worker', 'voucher', 'refund_transaction', 'fulfilled_schedule__booking',
        ).first()
        return ComplaintProposalSerializer(proposal).data if proposal else None

    def get_assigned_to_name(self, obj):
        return (obj.assigned_to.get_full_name() or obj.assigned_to.username) if obj.assigned_to_id else None

    def get_can_manage_workflow(self, obj):
        request = self.context.get('request')
        return bool(request and (get_user_role(request.user) == 'ADMIN' or request.user.is_superuser))

    def get_booking_is_cash(self, obj):
        return any(p.method == 'CASH' for p in obj.booking.payments.all())

    def get_service_used(self, obj) -> bool:
        return resolution_service.has_used_service(obj.schedule)

    def get_my_amount(self, obj):
        """Số tiền đã cộng (+) / trừ (-) vào ví của CHÍNH người gửi khiếu nại."""
        request = self.context.get('request')
        if not request or obj.reporter_id != request.user.id:
            return None
        delta = obj.worker_delta if obj.reporter_role == Complaint.ReporterRole.WORKER else obj.customer_delta
        return str(delta)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if not (request and get_user_role(request.user) == 'ADMIN'):
            for key in ('customer_delta', 'worker_delta', 'shortfall'):
                data.pop(key, None)
        if not (request and (get_user_role(request.user) == 'ADMIN' or request.user.is_superuser)):
            data.pop('customer_id', None)
            data.pop('customer_name', None)
        return data
    
    
    
    
class ComplaintResolveSerializer(serializers.ModelSerializer):
    status = serializers.ChoiceField(choices=[
        Complaint.Status.IN_REVIEW.value,
        Complaint.Status.RESOLVED.value,
        Complaint.Status.REJECTED.value,
    ])
    outcome = serializers.ChoiceField(
        choices=[value for value in Complaint.Outcome.values if value],
        required=False,
    )
    # Chỉ dùng với REFUND_CUSTOMER: True = hủy/thu hồi thu nhập buổi đó của nhân viên.
    charge_worker = serializers.BooleanField(default=True)

    class Meta:
        model = Complaint
        fields = ['status', 'resolution_note', 'outcome', 'charge_worker']

    def validate(self, attrs):
        c = self.instance
        if c.reporter_role == Complaint.ReporterRole.CUSTOMER and (c.assigned_to_id or c.proposals.exists()):
            raise serializers.ValidationError('Hãy xử lý hồ sơ khách hàng qua quy trình CSKH.')
        if c.status in (
            Complaint.Status.RESOLVED, Complaint.Status.REJECTED, Complaint.Status.CANCELLED,
        ):
            raise serializers.ValidationError('Khiếu nại đã đóng, không thể xử lý lại.')

        outcome = attrs.get('outcome')
        if attrs['status'] in (Complaint.Status.RESOLVED, Complaint.Status.REJECTED) and not (attrs.get('resolution_note') or '').strip():
            raise serializers.ValidationError({'resolution_note': 'Vui lòng nhập căn cứ xử lý khiếu nại.'})
        if c.discipline_case_id:
            if outcome:
                raise serializers.ValidationError({'outcome': 'Khiếu nại điểm tín nhiệm chỉ xử lý điểm và hồ sơ.'})
            if attrs['status'] != Complaint.Status.IN_REVIEW and not (attrs.get('resolution_note') or '').strip():
                raise serializers.ValidationError({'resolution_note': 'Vui lòng nhập căn cứ xử lý khiếu nại.'})
        if outcome:
            if attrs['status'] != Complaint.Status.RESOLVED:
                raise serializers.ValidationError({'outcome': 'Chỉ xử lý tiền khi trạng thái là RESOLVED.'})
            if outcome == Complaint.Outcome.REFUND_CUSTOMER and c.reporter_role != Complaint.ReporterRole.CUSTOMER:
                raise serializers.ValidationError({'outcome': 'Chỉ hoàn tiền khách cho khiếu nại của khách.'})
            if outcome == Complaint.Outcome.PAY_WORKER and c.reporter_role != Complaint.ReporterRole.WORKER:
                raise serializers.ValidationError({'outcome': 'Chỉ trả tiền nhân viên cho khiếu nại của nhân viên.'})
            if outcome == Complaint.Outcome.RECOVER_WORKER_EARNING and not (attrs.get('resolution_note') or '').strip():
                raise serializers.ValidationError({'resolution_note': 'Vui lòng nhập căn cứ thu hồi tiền công.'})
        return attrs

    def update(self, instance, validated_data):
        request = self.context['request']
        from . import sla
        if validated_data['status'] in (Complaint.Status.RESOLVED, Complaint.Status.REJECTED):
            sla.mark_decision(instance)
            sla.mark_closed(instance)
        instance.status = validated_data['status']
        instance.resolution_note = validated_data.get('resolution_note', instance.resolution_note)

        if instance.status in (Complaint.Status.RESOLVED, Complaint.Status.REJECTED):
            instance.resolved_by = request.user
            instance.resolved_at = timezone.now()
        else:
            instance.resolved_by = None
            instance.resolved_at = None

        outcome = validated_data.get('outcome')
        if instance.status == Complaint.Status.RESOLVED and outcome:
            resolution_service.apply_outcome(
                complaint=instance,
                admin=request.user,
                outcome=outcome,
                charge_worker=validated_data.get('charge_worker', True),
            )

        if instance.discipline_case_id and instance.status in (Complaint.Status.RESOLVED, Complaint.Status.REJECTED):
            case = discipline_service.lock_case(instance.discipline_case_id)
            if case.status != WorkerDisciplineCase.Status.WAIVED:
                discipline_service.review(
                    case, actor=request.user, waive=instance.status == Complaint.Status.RESOLVED,
                    note=instance.resolution_note, now=timezone.now(),
                )
        elif outcome == Complaint.Outcome.PAY_WORKER and instance.issue_type.code == WORKED_AUTO_CANCELLED_CODE:
            case_id = discipline_service.worker_cases(instance.reporter_id).filter(
                assignment__schedule_id=instance.schedule_id, kind=WorkerDisciplineCase.Kind.NO_SHOW,
            ).values_list('pk', flat=True).first()
            if case_id:
                case = discipline_service.lock_case(case_id)
                if case.status != WorkerDisciplineCase.Status.WAIVED:
                    discipline_service.review(case, actor=request.user, waive=True,
                                              note='Đã xác nhận nhân viên thực hiện buổi làm.', now=timezone.now())

        instance.save()
        if instance.status in (Complaint.Status.RESOLVED, Complaint.Status.REJECTED):
            ComplaintEvent.objects.create(complaint=instance, actor=request.user,
                kind='CLOSE' if instance.status == Complaint.Status.RESOLVED else 'REJECT',
                message=instance.resolution_note or '', is_public=True)
        return instance


class ComplaintCancelSerializer(serializers.Serializer):
    def save(self):
        complaint = self.context['complaint']
        request = self.context.get('request')

        if request and complaint.reporter_id != request.user.id:
            raise serializers.ValidationError('Bạn không thể hủy khiếu nại của người khác.')
        if complaint.status != Complaint.Status.PENDING:
            raise serializers.ValidationError('Chỉ có thể hủy khiếu nại đang chờ xử lý.')

        from .sla import mark_closed
        mark_closed(complaint)
        complaint.status = Complaint.Status.CANCELLED
        complaint.save(update_fields=['status'])
        return complaint
