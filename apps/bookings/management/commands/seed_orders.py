from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError

from apps.addresses.models import CustomerAddress
from apps.authentication.models import WorkerProfile
from apps.bookings.booking_service import build_booking_schedules, calculate_booking_price
from apps.bookings.duplicate_service import DuplicateBookingConfirmation, require_duplicate_confirmation
from apps.bookings.serializers import BookingCreateSerializer
from apps.services.models import Service, ServiceGroup
from apps.wallets.models import Wallet
from apps.worker import assignment_service, discipline_service
from apps.worker.models import BookingAssignment
from apps.worker.serializers import ClaimBookingPackageSerializer


User = get_user_model()
SERVICE_CODE = 'HOME_CLEANING_HOURLY'
SERVICE_DATA_TEMPLATE = {
    'duration': '2_HOURS',
    'additional_services': [],
}
BOOKING_PAIRS = (
    ('0961439551', '0961439559', ('08:00', '10:00')),
    ('0961439552', '0961439560', ('08:30', '10:30')),
    ('0961439553', '0961439561', ('09:00', '11:00')),
)


class Command(BaseCommand):
    help = 'Tạo 6 đơn dọn dẹp ca lẻ bằng luồng API hiện hành.'

    def add_arguments(self, parser):
        parser.add_argument('--date', required=True, help='Ngày làm theo định dạng YYYY-MM-DD.')
        parser.add_argument('--dry-run', action='store_true', help='Chỉ kiểm tra, không ghi dữ liệu.')
        parser.add_argument('--yes', action='store_true', help='Xác nhận ghi sau khi in DB đích và kết quả kiểm tra.')

    def handle(self, *args, **options):
        raw_date = options['date']
        order_date = parse_date(raw_date)
        if order_date is None or order_date.isoformat() != raw_date:
            raise CommandError('--date phải có định dạng YYYY-MM-DD.')

        self._report_database()
        plan, issues = self._prepare_plan(order_date)
        self._report_preflight(plan, issues)
        if issues:
            raise CommandError('Thiếu điều kiện hoặc dữ liệu không hợp lệ; không tạo đơn nào.')

        if options['dry_run']:
            self.stdout.write(self.style.SUCCESS('Dry-run hoàn tất: không ghi dữ liệu.'))
            return

        if not options['yes'] and not self._confirm():
            self.stdout.write('Đã hủy; không ghi dữ liệu.')
            return

        results = []
        with transaction.atomic(using='default'):
            for item in plan:
                wallet_before = Wallet.objects.get(user=item['customer']).balance
                booking = self._create_booking(item)
                assignments = self._claim_booking(item, booking)
                booking.refresh_from_db(fields=['status', 'payment_status'])
                wallet_after = Wallet.objects.get(user=item['customer']).balance
                results.append({
                    'booking': booking,
                    'worker': item['worker'],
                    'schedule_start': item['schedule_start'],
                    'wallet_before': wallet_before,
                    'wallet_after': wallet_after,
                    'assignments': assignments,
                })

        self.stdout.write(self.style.SUCCESS('Đã tạo đơn và chuyển cho đúng nhân viên:'))
        for result in results:
            self.stdout.write(
                f"{result['booking'].booking_code} | "
                f"{result['booking'].status} | "
                f"thanh toán={result['booking'].payment_status} | "
                f"{result['schedule_start']:%Y-%m-%d %H:%M} | "
                f"worker={result['worker'].username} | "
                f"assignment={result['assignments'][0].pk} | "
                f"ví trước={result['wallet_before']} | ví sau={result['wallet_after']}"
            )

    def _report_database(self):
        config = connections['default'].settings_dict
        self.stdout.write(
            'DB đích [default]: '
            f"engine={config.get('ENGINE')} | "
            f"name={config.get('NAME')} | "
            f"host={config.get('HOST') or '(local)'} | "
            f"port={config.get('PORT') or '(default)'}"
        )

    def _prepare_plan(self, order_date):
        issues = []
        plan = []
        service = Service.objects.filter(code=SERVICE_CODE).first()
        if service is None:
            issues.append(f'Không tìm thấy dịch vụ {SERVICE_CODE}.')
        elif not service.is_active:
            issues.append(f'Dịch vụ {SERVICE_CODE} đang bị tắt.')
        elif (service.form_schema or {}).get('schedule_type', 'ONCE') != 'ONCE':
            issues.append(f'Dịch vụ {SERVICE_CODE} không còn là ca lẻ (schedule_type phải là ONCE).')
        elif (service.form_schema or {}).get('address_count', 1) != 1:
            issues.append(f'Dịch vụ {SERVICE_CODE} cần số địa chỉ khác 1; không thể dùng địa chỉ khách mặc định.')

        group = None
        if service is not None:
            group = ServiceGroup.objects.filter(
                code__iexact=service.section_code,
                is_active=True,
            ).first()
            if group is None:
                issues.append(
                    f'Không có nhóm dịch vụ đang hoạt động cho section_code={service.section_code}.'
                )

        users = {
            user.username: user
            for user in User.objects.filter(
                username__in={
                    username
                    for pair in BOOKING_PAIRS
                    for username in pair[:2]
                }
            ).select_related('worker_profile', 'worker_profile__registered_service')
        }

        customers = {}
        workers = {}
        addresses = {}
        wallets = {}
        for customer_name, worker_name, _ in BOOKING_PAIRS:
            customer = users.get(customer_name)
            worker = users.get(worker_name)
            customers[customer_name] = customer
            workers[worker_name] = worker

            if customer is None:
                issues.append(f'Không tìm thấy khách username={customer_name}.')
            else:
                if customer.role != User.Role.CUSTOMER or not customer.is_active:
                    issues.append(
                        f'Khách {customer_name}: role={customer.role}, active={customer.is_active}; '
                        'cần tài khoản khách đang hoạt động.'
                    )

                wallet = Wallet.objects.filter(user=customer).first()
                wallets[customer_name] = wallet
                if wallet is None:
                    issues.append(f'Khách {customer_name}: chưa có ví.')

                saved_addresses = list(
                    CustomerAddress.objects.filter(customer=customer, is_active=True)
                    .order_by('-is_default', '-created_at', '-id')
                )
                defaults = [address for address in saved_addresses if address.is_default]
                if len(defaults) == 1:
                    addresses[customer_name] = defaults[0]
                elif len(defaults) > 1:
                    issues.append(f'Khách {customer_name}: có nhiều địa chỉ mặc định đang hoạt động.')
                elif len(saved_addresses) == 1:
                    addresses[customer_name] = saved_addresses[0]
                elif not saved_addresses:
                    issues.append(f'Khách {customer_name}: không có địa chỉ đã lưu đang hoạt động.')
                else:
                    issues.append(
                        f'Khách {customer_name}: có nhiều địa chỉ hoạt động nhưng không có địa chỉ mặc định; '
                        'không thể chọn an toàn.'
                    )

            if worker is None:
                issues.append(f'Không tìm thấy nhân viên username={worker_name}.')
                continue
            if worker.role != User.Role.WORKER or not worker.is_active:
                issues.append(
                    f'Nhân viên {worker_name}: role={worker.role}, active={worker.is_active}; '
                    'cần tài khoản nhân viên đang hoạt động.'
                )

            profile = getattr(worker, 'worker_profile', None)
            if profile is None:
                issues.append(f'Nhân viên {worker_name}: chưa có hồ sơ.')
            elif profile.status != WorkerProfile.Status.ACTIVE:
                issues.append(
                    f'Nhân viên {worker_name}: hồ sơ status={profile.status}, chưa được duyệt/kích hoạt.'
                )
            else:
                try:
                    discipline_service.ensure_can_claim(worker.pk)
                except ValidationError as exc:
                    issues.append(f'Nhân viên {worker_name}: không đủ điều kiện nhận việc ({exc.detail}).')

        for customer_name, worker_name, start_times in BOOKING_PAIRS:
            customer = customers.get(customer_name)
            worker = workers.get(worker_name)
            address = addresses.get(customer_name)
            for start_time in start_times:
                service_data = {
                    **SERVICE_DATA_TEMPLATE,
                    'date': order_date.isoformat(),
                    'start_time': start_time,
                }
                item = {
                    'customer': customer,
                    'worker': worker,
                    'address': address,
                    'service_id': service.pk if service else None,
                    'service_group': group,
                    'service_data': service_data,
                    'schedule_start': None,
                    'schedules': [],
                    'price': None,
                    'wallet': wallets.get(customer_name),
                }
                if service is not None and address is not None and customer is not None:
                    payload = {
                        'service_id': service.pk,
                        'address_id': address.pk,
                        'service_data': service_data,
                        'payment_method': 'WALLET',
                    }
                    serializer = BookingCreateSerializer(
                        data=payload,
                        context={'request': SimpleNamespace(user=customer)},
                    )
                    if not serializer.is_valid():
                        issues.append(
                            f'{customer_name} {order_date} {start_time}: dữ liệu request không hợp lệ '
                            f'({serializer.errors}).'
                        )
                    try:
                        item['schedules'] = build_booking_schedules(service, service_data)
                        if len(item['schedules']) != 1:
                            issues.append(
                                f'{customer_name} {order_date} {start_time}: '
                                'dịch vụ không sinh đúng một ca 2 giờ.'
                            )
                        else:
                            schedule = item['schedules'][0]
                            item['schedule_start'] = schedule['scheduled_start']
                            if schedule['scheduled_end'] - schedule['scheduled_start'] != timedelta(hours=2):
                                issues.append(
                                    f'{customer_name} {order_date} {start_time}: '
                                    'dịch vụ không sinh đúng một ca 2 giờ.'
                                )
                    except ValidationError as exc:
                        issues.append(
                            f'{customer_name} {order_date} {start_time}: lịch không hợp lệ ({exc.detail}).'
                        )

                    item['price'] = calculate_booking_price(service, service_data)
                    if item['price'] is None or item['price'] <= Decimal('0'):
                        issues.append(
                            f'{customer_name} {order_date} {start_time}: không tính được giá dương cho dịch vụ.'
                        )
                    try:
                        require_duplicate_confirmation(
                            customer=customer,
                            service=service,
                            schedules=item['schedules'],
                            intent={
                                'service_id': service.pk,
                                'address_id': address.pk,
                                'delivery_address_id': None,
                                'service_data': service_data,
                                'payment_method': 'WALLET',
                                'voucher_code': None,
                                'preferred_worker_id': None,
                                'note': None,
                            },
                        )
                    except DuplicateBookingConfirmation as exc:
                        issues.append(
                            f'{customer_name} {order_date} {start_time}: trùng đơn hiện có '
                            f'({exc.detail.get("conflicts")}).'
                        )

                if service is not None and worker is not None and address is not None:
                    profile = getattr(worker, 'worker_profile', None)
                    registered_service = profile.registered_service if profile else None
                    service_matches = bool(
                        service.is_active
                        and group is not None
                        and registered_service is not None
                        and registered_service.section_code == service.section_code
                    )
                    area_matches = assignment_service._covers(
                        assignment_service._worker_area_index(worker),
                        address,
                    )
                    item['service_matches'] = service_matches
                    item['area_matches'] = area_matches
                    if not service_matches:
                        issues.append(
                            f'{worker_name}: nhóm dịch vụ đăng ký không khớp {service.section_code}.'
                        )
                    if not area_matches:
                        issues.append(
                            f'{worker_name}: chưa đăng ký khu vực phủ địa chỉ của {customer_name}.'
                        )
                    if item['schedules'] and assignment_service.workers_with_schedule_conflicts(
                        [worker.pk], item['schedules'],
                    ):
                        item['schedule_conflict'] = True
                        issues.append(
                            f'{worker_name}: lịch {order_date} {start_time} bị trùng với việc đã nhận.'
                        )
                    else:
                        item['schedule_conflict'] = False

                plan.append(item)

        self._check_wallet_totals(plan, issues)
        return plan, issues

    def _check_wallet_totals(self, plan, issues):
        totals = {}
        for item in plan:
            customer = item['customer']
            if customer is not None and item['price'] is not None:
                totals[customer.username] = totals.get(customer.username, Decimal('0')) + item['price']
        for item in plan:
            wallet = item['wallet']
            customer = item['customer']
            if wallet is not None and customer is not None:
                required = totals.get(customer.username, Decimal('0'))
                if wallet.balance < required:
                    issues.append(
                        f'Khách {customer.username}: số dư ví {wallet.balance}, '
                        f'cần ít nhất {required} cho các đơn dự kiến.'
                    )

    def _report_preflight(self, plan, issues):
        self.stdout.write('Kiểm tra trước khi tạo:')
        for item in plan:
            customer = item['customer']
            worker = item['worker']
            address = item['address']
            wallet = item['wallet']
            date_time = item['schedule_start']
            slot = timezone.localtime(date_time).strftime('%Y-%m-%d %H:%M') if date_time else 'không hợp lệ'

            profile = getattr(worker, 'worker_profile', None) if worker else None
            registered = profile.registered_service if profile else None
            approval_detail = (
                f"{'ĐÃ DUYỆT' if profile.status == WorkerProfile.Status.ACTIVE else 'CHƯA DUYỆT'} "
                f"(status={profile.status}, approved_at={profile.approved_at}, "
                f"approved_by={profile.approved_by.username if profile.approved_by_id else None}"
                f")"
                if profile else 'không có hồ sơ'
            )
            service_match = item.get('service_matches', False)
            area_match = item.get('area_matches', False)
            conflict = item.get('schedule_conflict', False)
            group = item.get('service_group')
            self.stdout.write(
                f"- {customer.username if customer else '(thiếu khách)'} -> "
                f"{worker.username if worker else '(thiếu nhân viên)'} | {slot} | "
                f"ví={wallet.balance if wallet else 'KHÔNG CÓ'} | "
                f"địa chỉ={self._address_label(address)} | "
                f"hồ sơ={approval_detail} | "
                f"nhóm dịch vụ={group.code if group else 'KHÔNG CÓ'} | "
                f"đăng ký={registered.section_code if registered else 'KHÔNG CÓ'} | "
                f"khu vực={'khớp' if area_match else 'không khớp/chưa xác định'} | "
                f"khớp nhóm={'có' if service_match else 'không/chưa xác định'} | "
                f"trùng lịch={'CÓ' if conflict else 'không thấy'}"
            )
        if issues:
            self.stdout.write(self.style.ERROR('Không thể tiếp tục:'))
            for issue in dict.fromkeys(issues):
                self.stdout.write(f'  - {issue}')
        else:
            self.stdout.write(self.style.SUCCESS('Tất cả điều kiện tiền kiểm đều đạt.'))

    @staticmethod
    def _address_label(address):
        if address is None:
            return 'KHÔNG CÓ'
        return (
            f'{address.label} (id={address.pk}): {address.address_line}, '
            f'{address.ward or ""}, {address.city}'
        )

    def _confirm(self):
        self.stdout.write('DB đích đã được in ở trên. Nhập YES để ghi 6 đơn; giá trị khác sẽ hủy:')
        return self.stdin.readline().strip() == 'YES'

    def _create_booking(self, item):
        serializer = BookingCreateSerializer(
            data={
                'service_id': item['service_id'],
                'address_id': item['address'].pk,
                'service_data': item['service_data'],
                'payment_method': 'WALLET',
            },
            context={'request': SimpleNamespace(user=item['customer'])},
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def _claim_booking(self, item, booking):
        schedules = list(booking.schedules.order_by('scheduled_start'))
        if len(schedules) != 1:
            raise CommandError(
                f'{booking.booking_code}: mong đợi 1 ca, nhận được {len(schedules)}.'
            )
        claim_serializer = ClaimBookingPackageSerializer(
            data={'schedule_ids': [schedules[0].pk]},
        )
        claim_serializer.is_valid(raise_exception=True)
        result = assignment_service.claim_booking_package(
            booking_id=booking.pk,
            worker=item['worker'],
            schedule_ids=claim_serializer.validated_data['schedule_ids'],
        )
        assignments = result['claimed']
        if (
            result['skipped']
            or len(assignments) != 1
            or assignments[0].worker_id != item['worker'].pk
            or assignments[0].schedule_id != schedules[0].pk
            or assignments[0].status != BookingAssignment.Status.ACCEPTED
        ):
            raise CommandError(
                f'{booking.booking_code}: không xác nhận được nhân viên nhận đúng ca; '
                f'kết quả={result}.'
            )
        return assignments
