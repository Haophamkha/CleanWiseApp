from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import IsAdminRole, IsCustomerRole
from apps.notifications.realtime import push_complaint_changed
from apps.vouchers.models import Voucher

from . import workflow
from .attachments import validate_complaint_media
from .models import Complaint, ComplaintProposal as Proposal
from .serializers import ComplaintDetailSerializer


class AdminWorkflowSerializer(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=['CLAIM', 'ACK', 'REQUEST', 'REQUEST_WORKER', 'VERIFY', 'OFFER', 'SCHEDULE_REDO', 'COMPLETE', 'REJECT'],
    )
    message = serializers.CharField(max_length=2000, required=False)
    basis = serializers.CharField(max_length=1000, required=False)
    reopen_instructions = serializers.CharField(max_length=500, required=False)
    next_update_at = serializers.DateTimeField(required=False)
    worker_due_at = serializers.DateTimeField(required=False)
    recovery_basis = serializers.CharField(max_length=1000, required=False)
    proposal_id = serializers.IntegerField(min_value=1, required=False)
    service_action = serializers.ChoiceField(choices=Proposal.ServiceAction.choices, required=False)
    scheduled_start = serializers.DateTimeField(required=False)
    worker = serializers.PrimaryKeyRelatedField(queryset=get_user_model().objects.all(), required=False)
    voucher = serializers.PrimaryKeyRelatedField(queryset=Voucher.objects.all(), required=False)
    refund_scope = serializers.ChoiceField(choices=Proposal.RefundScope.choices, required=False)
    refund_amount = serializers.DecimalField(max_digits=12, decimal_places=0, min_value=Decimal(1), required=False)
    cash_reference = serializers.CharField(max_length=150, required=False)
    recover_worker_earning = serializers.BooleanField(required=False)

    def validate(self, data):
        action = data['action']
        required = {
            'CLAIM': (), 'ACK': ('message',), 'REQUEST': ('message',), 'VERIFY': ('message',), 'OFFER': ('message',),
            'SCHEDULE_REDO': ('proposal_id',), 'COMPLETE': ('message', 'proposal_id'),
            'REQUEST_WORKER': ('message', 'worker_due_at'),
            'REJECT': ('message', 'basis', 'reopen_instructions'),
        }
        for field in required[action]:
            if field not in data:
                raise serializers.ValidationError({field: 'Vui lòng nhập thông tin này.'})
        if action == 'SCHEDULE_REDO' and data.get('recover_worker_earning') and not data.get('recovery_basis'):
            raise serializers.ValidationError({'recovery_basis': 'Vui lòng nhập căn cứ thu hồi.'})
        return data


class CustomerWorkflowSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=['REPLY', 'ACCEPT', 'REVISE', 'REOPEN'])
    message = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    proposal_id = serializers.IntegerField(min_value=1, required=False)
    request_id = serializers.IntegerField(min_value=1, required=False)
    attachments = serializers.ListField(
        child=serializers.FileField(validators=[validate_complaint_media]),
        max_length=7, required=False,
    )

    def validate(self, data):
        action = data['action']
        if action == 'REPLY':
            if not data.get('request_id'):
                raise serializers.ValidationError({'request_id': 'Vui lòng tải lại yêu cầu bổ sung.'})
            if data.get('message') or data.get('attachments'):
                return data
            raise serializers.ValidationError({'message': 'Vui lòng nhập nội dung hoặc thêm ảnh minh chứng.'})
        if data.get('attachments') or data.get('request_id'):
            raise serializers.ValidationError('Chỉ gửi ảnh và mã yêu cầu khi bổ sung thông tin.')
        if action != 'ACCEPT' and not data.get('message'):
            raise serializers.ValidationError({'message': 'Vui lòng nhập nội dung phản hồi.'})
        return data


class AdminComplaintWorkflowView(APIView):
    permission_classes = [IsAdminRole]

    @transaction.atomic
    def post(self, request, pk):
        complaint = get_object_or_404(
            Complaint.objects.select_for_update(), pk=pk,
        )
        serializer = AdminWorkflowSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if complaint.reporter_role == 'WORKER' and serializer.validated_data['action'] not in ('CLAIM', 'ACK', 'VERIFY'):
            raise serializers.ValidationError('Thao tác này chỉ áp dụng cho quy trình khiếu nại khách hàng.')
        workflow.handle_admin(complaint, request.user, serializer.validated_data)
        push_complaint_changed(complaint.pk)
        return Response(ComplaintDetailSerializer(complaint, context={'request': request}).data)


class AdminSLASerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=['URGENT', 'REASSIGN', 'REQUEST_EXTENSION', 'APPROVE_EXTENSION', 'REJECT_EXTENSION'])
    reason = serializers.CharField(max_length=1000, required=False)
    stage = serializers.ChoiceField(choices=['RESPONSE', 'DECISION', 'COMPLETION'], required=False)
    new_due_at = serializers.DateTimeField(required=False)
    assigned_to = serializers.PrimaryKeyRelatedField(queryset=get_user_model().objects.all(), required=False)
    extension_id = serializers.IntegerField(min_value=1, required=False)

    def validate(self, data):
        required = {
            'URGENT': ('reason',), 'REASSIGN': ('reason', 'assigned_to'),
            'REQUEST_EXTENSION': ('reason', 'stage', 'new_due_at'),
            'APPROVE_EXTENSION': ('extension_id',), 'REJECT_EXTENSION': ('extension_id', 'reason'),
        }
        for key in required[data['action']]:
            if key not in data:
                raise serializers.ValidationError({key: 'Vui lòng nhập thông tin này.'})
        return data


class AdminComplaintSLAView(APIView):
    permission_classes = [IsAdminRole]

    @transaction.atomic
    def post(self, request, pk):
        from .sla import manage
        complaint = get_object_or_404(Complaint.objects.select_for_update(), pk=pk)
        body = AdminSLASerializer(data=request.data)
        body.is_valid(raise_exception=True)
        manage(complaint, request.user, body.validated_data)
        push_complaint_changed(complaint.pk)
        return Response(ComplaintDetailSerializer(complaint, context={'request': request}).data)


class AdminComplaintSLASummaryView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        from .sla import serialize
        counts = {'due_soon': 0, 'overdue': 0, 'completed_late': 0}
        today = timezone.localdate()
        counts['today_total'] = Complaint.objects.filter(created_at__date=today).count()
        counts['today_date'] = today.isoformat()
        keys = {'DUE_SOON': 'due_soon', 'OVERDUE': 'overdue', 'COMPLETED_LATE': 'completed_late'}
        for complaint in Complaint.objects.select_related('sla').only('id', 'status', 'next_update_at', 'sla').all():
            state = serialize(complaint)
            key = keys.get(state['status']) if state else None
            if key:
                counts[key] += 1
        return Response(counts)


class CustomerComplaintWorkflowView(APIView):
    permission_classes = [IsCustomerRole]

    @transaction.atomic
    def post(self, request, pk):
        complaint = get_object_or_404(
            Complaint.objects.select_for_update(), pk=pk, reporter=request.user,
            reporter_role=Complaint.ReporterRole.CUSTOMER,
        )
        serializer = CustomerWorkflowSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        workflow.handle_customer(complaint, request.user, serializer.validated_data)
        push_complaint_changed(complaint.pk)
        return Response(ComplaintDetailSerializer(complaint, context={'request': request}).data)
