from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.vouchers.models import UserVoucher, Voucher


VOUCHERS = [
    {
        'code': 'CWNEW50',
        'name': 'Giảm 50K cho khách mới',
        'description': 'Giảm 50.000đ cho đơn dọn dẹp lần đầu từ 300.000đ.',
        'distribution_type': Voucher.DistributionType.PUBLIC,
        'discount_type': Voucher.DiscountType.FIXED,
        'discount_value': Decimal('50000'),
        'max_discount_amount': None,
        'min_order_amount': Decimal('300000'),
        'issuance_limit': 500,
    },
    {
        'code': 'CWHOME10',
        'name': 'Ưu đãi dọn nhà 10%',
        'description': 'Giảm 10% tối đa 100.000đ cho đơn dọn nhà từ 500.000đ.',
        'distribution_type': Voucher.DistributionType.PUBLIC,
        'discount_type': Voucher.DiscountType.PERCENT,
        'discount_value': Decimal('10'),
        'max_discount_amount': Decimal('100000'),
        'min_order_amount': Decimal('500000'),
        'issuance_limit': 1000,
    },
    {
        'code': 'CWDEEP150',
        'name': 'Giảm 150K dịch vụ sâu',
        'description': 'Giảm 150.000đ cho đơn từ 1.500.000đ.',
        'distribution_type': Voucher.DistributionType.PUBLIC,
        'discount_type': Voucher.DiscountType.FIXED,
        'discount_value': Decimal('150000'),
        'max_discount_amount': None,
        'min_order_amount': Decimal('1500000'),
        'issuance_limit': 300,
    },
    {
        'code': 'CWVIP20',
        'name': 'Ưu đãi VIP 20%',
        'description': 'Giảm 20% tối đa 300.000đ cho đơn từ 2.000.000đ.',
        'distribution_type': Voucher.DistributionType.PUBLIC,
        'discount_type': Voucher.DiscountType.PERCENT,
        'discount_value': Decimal('20'),
        'max_discount_amount': Decimal('300000'),
        'min_order_amount': Decimal('2000000'),
        'issuance_limit': 200,
    },
    {
        'code': 'CWSEPT80',
        'name': 'Khuyến mãi tháng',
        'description': 'Giảm 80.000đ cho đơn bất kỳ từ 800.000đ.',
        'distribution_type': Voucher.DistributionType.PUBLIC,
        'discount_type': Voucher.DiscountType.FIXED,
        'discount_value': Decimal('80000'),
        'max_discount_amount': None,
        'min_order_amount': Decimal('800000'),
        'issuance_limit': 500,
    },
    {
        'code': 'CWCODE25',
        'name': 'Voucher nhập mã giảm 25%',
        'description': 'Nhận bằng mã, giảm 25% tối đa 200.000đ cho đơn từ 1.000.000đ.',
        'distribution_type': Voucher.DistributionType.CODE_ONLY,
        'discount_type': Voucher.DiscountType.PERCENT,
        'discount_value': Decimal('25'),
        'max_discount_amount': Decimal('200000'),
        'min_order_amount': Decimal('1000000'),
        'issuance_limit': 300,
    },
    {
        'code': 'CWCODE200',
        'name': 'Voucher nhập mã giảm 200K',
        'description': 'Nhận bằng mã, giảm 200.000đ cho đơn từ 2.500.000đ.',
        'distribution_type': Voucher.DistributionType.CODE_ONLY,
        'discount_type': Voucher.DiscountType.FIXED,
        'discount_value': Decimal('200000'),
        'max_discount_amount': None,
        'min_order_amount': Decimal('2500000'),
        'issuance_limit': 150,
    },
    {
        'code': 'CWAPPASSIGNED',
        'name': 'Ưu đãi riêng dành cho khách',
        'description': 'Voucher do quản trị viên cấp riêng, giảm 100.000đ cho đơn từ 600.000đ.',
        'distribution_type': Voucher.DistributionType.ASSIGNED,
        'discount_type': Voucher.DiscountType.FIXED,
        'discount_value': Decimal('100000'),
        'max_discount_amount': None,
        'min_order_amount': Decimal('600000'),
        'issuance_limit': 100,
    },
]


class Command(BaseCommand):
    help = 'Seed voucher mẫu công khai, nhận bằng mã và cấp riêng.'

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            '--commit',
            action='store_true',
            help='Ghi voucher vào database.',
        )
        mode.add_argument(
            '--dry-run',
            action='store_true',
            help='Chạy seed rồi rollback (mặc định).',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        commit = options['commit']
        now = timezone.now()
        start_at = now - timezone.timedelta(days=1)
        end_at = now + timezone.timedelta(days=90)

        if not commit:
            self.stdout.write(self.style.WARNING(
                'Dry-run: mọi thay đổi sẽ rollback.'
            ))

        created_count = 0
        updated_count = 0

        for seed in VOUCHERS:
            voucher, created = Voucher.objects.update_or_create(
                code=seed['code'],
                defaults={
                    **seed,
                    'start_at': start_at,
                    'end_at': end_at,
                    'is_active': True,
                },
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

        assigned = Voucher.objects.get(code='CWAPPASSIGNED')
        demo_customer_ids = list(
            get_user_model().objects.filter(
                role='CUSTOMER',
                is_active=True,
            ).order_by('id').values_list('id', flat=True)[:8]
        )

        assigned_count = 0
        for customer_id in demo_customer_ids:
            _, created = UserVoucher.objects.get_or_create(
                user_id=customer_id,
                voucher=assigned,
                defaults={
                    'source': UserVoucher.Source.ADMIN,
                    'status': UserVoucher.Status.AVAILABLE,
                    'note': 'Voucher seed demo cấp riêng.',
                },
            )
            if created:
                assigned.issued_count += 1
                assigned_count += 1

        if assigned_count:
            assigned.save(update_fields=['issued_count', 'updated_at'])

        if not commit:
            transaction.set_rollback(True)

        self.stdout.write(self.style.SUCCESS(
            f'Voucher: {created_count} tạo mới, {updated_count} cập nhật.'
        ))
        self.stdout.write(self.style.SUCCESS(
            f'Voucher cấp riêng: {assigned_count} UserVoucher mới.'
        ))
        if commit:
            self.stdout.write(self.style.SUCCESS(
                'Đã ghi voucher vào database.'
            ))
