import logging

from django.shortcuts import get_object_or_404
from django.utils import timezone
from payos import WebhookError
from rest_framework import generics, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework.exceptions import ValidationError
from apps.common.permissions import IsCustomerRole, IsWorkerRole

from . import history_service, webhook_service
from .bank_catalog import get_bank_catalog
from .models import UserPaymentMethod
from .payment_method_service import set_default_payment_method, soft_delete_payment_method
from .serializers import (
    BankPaymentMethodCreateSerializer,
    UserPaymentMethodSerializer,
    UserPaymentMethodUpdateSerializer,
)

logger = logging.getLogger(__name__)


class PaymentWriteThrottleMixin:
    def get_throttles(self):
        throttles = super().get_throttles()
        if self.request.method in ('POST', 'PATCH', 'PUT', 'DELETE'):
            self.throttle_scope = 'payment'
            throttles.append(ScopedRateThrottle())
        return throttles


class CustomerPaymentMethodListCreateView(PaymentWriteThrottleMixin, generics.GenericAPIView):
    permission_classes = [IsCustomerRole]
    usage_type = UserPaymentMethod.UsageType.PAYMENT

    def get_queryset(self):
        return UserPaymentMethod.objects.filter(
            user=self.request.user,
            usage_type=self.usage_type,
            is_active=True,
        ).order_by('-is_default', '-created_at')

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return BankPaymentMethodCreateSerializer
        return UserPaymentMethodSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['usage_type'] = self.usage_type
        return context

    def get(self, request, *args, **kwargs):
        data = UserPaymentMethodSerializer(self.get_queryset(), many=True).data
        return Response({'message': 'Lấy danh sách phương thức thanh toán thành công.', 'data': data})

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        method = serializer.save()
        data = UserPaymentMethodSerializer(method).data
        return Response(
            {'message': 'Thêm tài khoản ngân hàng thành công.', 'data': data},
            status=status.HTTP_201_CREATED,
        )


class CustomerPaymentMethodDetailView(PaymentWriteThrottleMixin, generics.GenericAPIView):
    permission_classes = [IsCustomerRole]
    usage_type = UserPaymentMethod.UsageType.PAYMENT

    def get_object(self):
        return get_object_or_404(
            UserPaymentMethod.objects,
            pk=self.kwargs['pk'],
            user=self.request.user,
            usage_type=self.usage_type,
            is_active=True,
        )

    def get(self, request, *args, **kwargs):
        return Response({
            'message': 'Lấy phương thức thanh toán thành công.',
            'data': UserPaymentMethodSerializer(self.get_object()).data,
        })

    def patch(self, request, *args, **kwargs):
        method = self.get_object()
        serializer = UserPaymentMethodUpdateSerializer(method, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({
            'message': 'Cập nhật phương thức thanh toán thành công.',
            'data': UserPaymentMethodSerializer(method).data,
        })

    def delete(self, request, *args, **kwargs):
        soft_delete_payment_method(self.get_object())
        return Response({'message': 'Xóa phương thức thanh toán thành công.'})


class CustomerPaymentMethodSetDefaultView(PaymentWriteThrottleMixin, generics.GenericAPIView):
    permission_classes = [IsCustomerRole]
    usage_type = UserPaymentMethod.UsageType.PAYMENT

    def patch(self, request, *args, **kwargs):
        method = get_object_or_404(
            UserPaymentMethod.objects,
            pk=self.kwargs['pk'],
            user=request.user,
            usage_type=self.usage_type,
            is_active=True,
        )
        set_default_payment_method(method)
        return Response({
            'message': 'Đặt phương thức mặc định thành công.',
            'data': UserPaymentMethodSerializer(method).data,
        })


class CustomerPaymentMethodOptionsView(generics.GenericAPIView):
    permission_classes = [IsCustomerRole]

    def get(self, request, *args, **kwargs):
        options = [
            {'code': 'MOMO', 'name': 'Ví MoMo', 'status': 'COMING_SOON'},
            {'code': 'VNPAY', 'name': 'VNPAY', 'status': 'COMING_SOON'},
            {'code': 'BANK_ACCOUNT', 'name': 'Tài khoản ngân hàng', 'status': 'AVAILABLE'},
        ]
        return Response({'message': 'Lấy danh sách lựa chọn thành công.', 'data': options})


class CustomerBankCatalogView(generics.GenericAPIView):
    permission_classes = [IsCustomerRole]

    def get(self, request, *args, **kwargs):
        return Response({
            'message': 'Lấy danh sách ngân hàng thành công.',
            'data': get_bank_catalog(),
        })


class WorkerPaymentMethodListCreateView(CustomerPaymentMethodListCreateView):
    permission_classes = [IsWorkerRole]
    usage_type = UserPaymentMethod.UsageType.PAYOUT


class WorkerPaymentMethodDetailView(CustomerPaymentMethodDetailView):
    permission_classes = [IsWorkerRole]
    usage_type = UserPaymentMethod.UsageType.PAYOUT


class WorkerPaymentMethodSetDefaultView(CustomerPaymentMethodSetDefaultView):
    permission_classes = [IsWorkerRole]
    usage_type = UserPaymentMethod.UsageType.PAYOUT


class WorkerPaymentMethodOptionsView(CustomerPaymentMethodOptionsView):
    permission_classes = [IsWorkerRole]


class WorkerBankCatalogView(CustomerBankCatalogView):
    permission_classes = [IsWorkerRole]


class PaymentMethodVerificationView(PaymentWriteThrottleMixin, generics.GenericAPIView):
    """Compatibility endpoint for app versions that still request TINGEE verification."""
    throttle_scope = 'payment'

    def post(self, request, *args, **kwargs):
        return Response({
            'message': 'Không cần xác minh TINGEE để lưu tài khoản nhận tiền. Vui lòng cập nhật ứng dụng và kiểm tra tài khoản trong ví.',
            'error_code': 'BANK_VERIFICATION_RETIRED',
        }, status=status.HTTP_410_GONE)


class PaymentMethodVerificationConfirmView(PaymentMethodVerificationView):
    pass


class CustomerPaymentMethodVerificationView(PaymentMethodVerificationView):
    permission_classes = [IsCustomerRole]
    usage_type = UserPaymentMethod.UsageType.PAYMENT


class WorkerPaymentMethodVerificationView(PaymentMethodVerificationView):
    permission_classes = [IsWorkerRole]
    usage_type = UserPaymentMethod.UsageType.PAYOUT


class CustomerPaymentMethodVerificationConfirmView(PaymentMethodVerificationConfirmView):
    permission_classes = [IsCustomerRole]
    usage_type = UserPaymentMethod.UsageType.PAYMENT


class WorkerPaymentMethodVerificationConfirmView(PaymentMethodVerificationConfirmView):
    permission_classes = [IsWorkerRole]
    usage_type = UserPaymentMethod.UsageType.PAYOUT


class PayOSWebhookView(APIView):
    authentication_classes = []  # header Authorization lạ không được làm webhook trả 401
    permission_classes = [AllowAny]
    throttle_classes = []

    def post(self, request, *args, **kwargs):
        try:
            webhook_data = webhook_service.verify_and_parse_payos_webhook(request.body)
        except WebhookError:
            return Response(
                {'success': False, 'message': 'Chữ ký không hợp lệ.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            logger.exception('Webhook payOS parse lỗi')
            return Response({'success': False}, status=status.HTTP_400_BAD_REQUEST)

        # Lỗi xử lý nghiệp vụ -> để nổ 500 để payOS tự gửi lại webhook (các hàm xử lý đều idempotent).
        payment = webhook_service.handle_payos_webhook(webhook_data)
        return Response({'success': True, 'payment_status': payment.status if payment else None})
    
    
def _positive_int(raw, default, maximum):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return min(max(value, 1), maximum)


class CustomerPaymentHistoryView(APIView):
    """GET lịch sử thanh toán đơn (online / ví) và hoàn tiền. ?source=all|wallet|online&page=&page_size="""
    permission_classes = [IsCustomerRole]

    def get(self, request, *args, **kwargs):
        source = request.query_params.get('source', 'all')
        if source not in history_service.SOURCES:
            raise ValidationError({'source': 'Giá trị không hợp lệ.'})
        status_filter = request.query_params.get('status', 'all')
        if status_filter not in history_service.STATUSES:
            raise ValidationError({'status': 'Giá trị không hợp lệ.'})
        data = history_service.get_payment_history(
            user=request.user,
            source=source,
            status=status_filter,
            page=_positive_int(request.query_params.get('page'), 1, 1000),
            page_size=_positive_int(request.query_params.get('page_size'), 20, 50),
        )
        return Response({'message': 'Lấy lịch sử thanh toán thành công.', 'data': data})
