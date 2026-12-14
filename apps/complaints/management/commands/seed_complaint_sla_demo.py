from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.addresses.models import CustomerAddress
from apps.authentication.models import User, WorkerProfile
from apps.bookings.models import Booking, BookingSchedule
from apps.services.models import Service
from apps.worker.models import BookingAssignment
from apps.complaints.models import Complaint, ComplaintEvent, ComplaintIssueType
from apps.complaints.sla import check_one, initialize


class Command(BaseCommand):
    help = 'Create six clearly marked TEST complaints: three due soon and three overdue. Existing records are left intact.'

    def handle(self, *args, **options):
        now = timezone.now()
        created = []
        with transaction.atomic():
            customer, _ = User.objects.get_or_create(username='test_sla_customer', defaults={
                'email': 'test-sla-customer@cleanwise.invalid', 'role': 'CUSTOMER',
                'first_name': '[TEST] Khách hàng', 'last_name': 'SLA', 'password': make_password(None),
            })
            worker, _ = User.objects.get_or_create(username='test_sla_worker', defaults={
                'email': 'test-sla-worker@cleanwise.invalid', 'role': 'WORKER',
                'first_name': '[TEST] Nhân viên', 'last_name': 'SLA', 'password': make_password(None),
            })
            service, _ = Service.objects.get_or_create(code='TEST_SLA_DEMO', defaults={
                'section_code': 'TEST', 'name': '[TEST] Dịch vụ kiểm thử SLA',
                'description': 'Dữ liệu mẫu để kiểm tra khiếu nại, không nhận đặt dịch vụ.',
                'form_schema': {}, 'pricing_config': {}, 'is_active': False,
            })
            WorkerProfile.objects.get_or_create(user=worker, defaults={
                'status': 'ACTIVE', 'registered_service': service, 'bio': '[TEST] Hồ sơ mẫu kiểm thử khiếu nại.',
            })
            address, _ = CustomerAddress.objects.get_or_create(customer=customer, address_line='[TEST] Địa chỉ kiểm thử SLA', defaults={
                'city': 'TP. Hồ Chí Minh', 'receiver_name': '[TEST] Khách hàng SLA', 'receiver_phone': '0900000000',
            })
            issue, _ = ComplaintIssueType.objects.get_or_create(code='TEST_SLA_DEMO', defaults={
                'name': '[TEST] Kiểm thử hạn xử lý', 'stage': 'ANY', 'applies_to': 'ANY',
                'is_active': False, 'description': 'Chỉ dùng cho dữ liệu mẫu do admin tạo.',
            })
            # Each reporter has a separate booking/session so no duplicate complaint
            # is attached to the same reporter/session pair.
            scenarios = [('CUSTOMER', 19.5), ('WORKER', 20.5), ('CUSTOMER', 21.5),
                         ('CUSTOMER', 26), ('WORKER', 28), ('WORKER', 30)]
            for index, (role, age) in enumerate(scenarios, 1):
                code = f'KN-TEST-SLA-{index:02d}'
                if Complaint.objects.filter(code=code).exists():
                    continue
                start = now - timedelta(hours=age)
                booking = Booking.objects.create(booking_code=f'CW-TEST-SLA-{index:02d}', customer=customer,
                    service=service, address=address, service_data={}, total_amount=0, status='COMPLETED',
                    note='[TEST] Đơn mẫu kiểm tra khiếu nại SLA. Không phát sinh thanh toán.')
                Booking.objects.filter(pk=booking.pk).update(created_at=start-timedelta(hours=4))
                schedule = BookingSchedule.objects.create(booking=booking, sequence_no=1,
                    scheduled_start=start-timedelta(hours=3), scheduled_end=start-timedelta(hours=1),
                    actual_start=start-timedelta(hours=3), actual_end=start-timedelta(hours=1), status='COMPLETED')
                assignment = BookingAssignment.objects.create(schedule=schedule, worker=worker, status='ACCEPTED',
                    responded_at=start-timedelta(hours=4), response_note='[TEST] Phân công mẫu.')
                BookingAssignment.objects.filter(pk=assignment.pk).update(assigned_at=start-timedelta(hours=4))
                state = 'Sắp đến hạn' if age < 24 else 'Quá hạn'
                complaint = Complaint.objects.create(code=code, booking=booking, schedule=schedule, worker=worker,
                    reporter=customer if role == 'CUSTOMER' else worker, reporter_role=role, issue_type=issue,
                    stage='AFTER_SERVICE', status='PENDING',
                    requested_resolution='SUPPORT' if role == 'CUSTOMER' else '',
                    policy_snapshot={'label': '[TEST] Dữ liệu mẫu để admin kiểm tra thời hạn.', 'deadline': None, 'video_required': False},
                    content=f'[TEST] {state} — khiếu nại mẫu của {"khách hàng" if role == "CUSTOMER" else "nhân viên"}. Bạn có thể nhận và xử lý hồ sơ này để thử luồng SLA.')
                Complaint.objects.filter(pk=complaint.pk).update(created_at=start)
                sla = initialize(complaint)
                sla.started_at = start
                sla.response_due_at = start+timedelta(hours=24)
                sla.decision_due_at = start+timedelta(hours=72)
                sla.save()
                ComplaintEvent.objects.create(complaint=complaint, kind='SLA', is_public=False,
                    message='[TEST] Hồ sơ mẫu: thời gian đã được điều chỉnh để xem trạng thái SLA. Không có giao dịch tài chính.')
                created.append(complaint.pk)
                self.stdout.write(f'{code}: {role}, {"DUE_SOON" if age < 24 else "OVERDUE"}')
        for pk in created:
            check_one(pk, now=now)
        self.stdout.write(self.style.SUCCESS(f'Created {len(created)} TEST complaints. Search KN-TEST-SLA in the admin complaint list.'))
