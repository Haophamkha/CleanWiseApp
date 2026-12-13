from datetime import timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.db import transaction
from django.urls import include, path
from django.utils import timezone
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.addresses.models import CustomerAddress
from apps.bookings.models import Booking, BookingSchedule
from apps.bookings.duplicate_service import require_duplicate_confirmation, DuplicateBookingConfirmation
from apps.complaints.models import Complaint, ComplaintIssueType, ComplaintEvent
from apps.complaints.policy import issue_policy
from apps.services.models import Service
from apps.payments.models import Payment
from apps.wallets.models import Wallet, WalletTransaction
from apps.complaints.attachments import validate_complaint_media, uploaded_complaint_images
from rest_framework import serializers

urlpatterns = [path('api/customer/', include('apps.bookings.urls')),
               path('api/customer/', include('apps.complaints.urls'))]


def video(name='evidence.mp4'):
    return SimpleUploadedFile(name, b'\x00\x00\x00\x20ftypisom' + b'\x00' * 32, content_type='video/mp4')


def image(name='evidence.png'):
    return SimpleUploadedFile(name, b'\x89PNG\r\n\x1a\n' + b'\x00' * 32, content_type='image/png')


class CustomerPolicyTests(TestCase):
    def setUp(self):
        for target in ['apps.common.idempotency.get_redis_client',
                       'apps.common.distributed_lock.get_redis_client']:
            stub = patch(target, return_value=None)
            stub.start()
            self.addCleanup(stub.stop)
        stub = patch('apps.complaints.attachments.upload_file', side_effect=lambda f, **kw: {
            'url': 'https://example.invalid/' + f.name, 'public_id': f.name,
        })
        stub.start()
        self.addCleanup(stub.stop)
        self.customer = User.objects.create_user(username='policy_customer', email='policy@test.invalid')
        self.service = Service.objects.create(code='POLICY_CLEAN', section_code='HOME', name='Dọn dẹp',
            description='QA', form_schema={'fields': [], 'complaint_quality_hours': 24}, pricing_config={})
        self.address = CustomerAddress.objects.create(customer=self.customer, address_line='Địa chỉ thử',
            city='QA', receiver_name='QA', receiver_phone='0900000000')
        self.booking = Booking.objects.create(booking_code='POLICY-001', customer=self.customer,
            service=self.service, address=self.address, service_data={}, total_amount=150000, status='COMPLETED')
        self.now = timezone.now()
        Booking.objects.filter(pk=self.booking.pk).update(created_at=self.now-timedelta(days=5))
        self.schedule = BookingSchedule.objects.create(booking=self.booking, sequence_no=1,
            scheduled_start=self.now-timedelta(hours=3), scheduled_end=self.now-timedelta(hours=1),
            actual_end=self.now-timedelta(hours=1), status='COMPLETED')
        self.quality = ComplaintIssueType.objects.create(code='QUALITY', name='Chất lượng',
            policy_kind='QUALITY', stage='AFTER_SERVICE', applies_to='CUSTOMER')
        self.other = ComplaintIssueType.objects.create(code='OTHER', name='Vấn đề khác',
            policy_kind='OTHER', stage='ANY', sort_order=999)
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    def payload(self, **extra):
        return {'booking': self.booking.pk, 'schedule': self.schedule.pk, 'issue_type': self.quality.pk,
                'content': 'Khu vực bếp chưa sạch', 'requested_resolution': 'REDO', **extra}

    def create(self, **extra):
        return self.client.post('/api/customer/complaints/', self.payload(**extra), format='multipart')

    def test_quality_requires_evidence_and_no_partial_complaint_is_saved(self):
        response = self.create()
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(Complaint.objects.count(), 0)

    def test_quality_image_and_video_saved_with_resolution_and_policy_snapshot(self):
        response = self.create(attachments=[image(), video()])
        self.assertEqual(response.status_code, 201, response.data)
        complaint = Complaint.objects.get()
        self.assertEqual(complaint.requested_resolution, 'REDO')
        self.assertEqual(complaint.policy_snapshot['hours'], 24)
        self.assertTrue(complaint.policy_snapshot['video_required'])
        self.assertTrue(complaint.policy_snapshot['image_required'])
        self.assertEqual(complaint.attachments.count(), 2)
        self.assertEqual(complaint.attachments.get(file_type='video/mp4').file_type, 'video/mp4')

    def test_resolution_is_required_and_multiple_values_are_not_an_option(self):
        for value in ['', 'REDO,REFUND']:
            self.assertEqual(self.create(requested_resolution=value, attachments=[image(), video()]).status_code, 400)

    def test_expired_quality_rejected_on_direct_post(self):
        self.schedule.actual_end = self.now-timedelta(hours=25)
        self.schedule.actual_start = self.now-timedelta(hours=27)
        self.schedule.save()
        self.assertEqual(self.create(attachments=[image(), video()]).status_code, 400)
        self.assertFalse(Complaint.objects.exists())

    def test_deadline_boundary_uses_completed_session_not_whole_package(self):
        self.booking.status = 'ASSIGNED'
        self.booking.save()
        result = issue_policy(self.quality, booking=self.booking, schedule=self.schedule,
                              now=self.schedule.actual_end+timedelta(hours=24))
        self.assertTrue(result['eligible'])
        self.assertFalse(issue_policy(self.quality, booking=self.booking, schedule=self.schedule,
            now=self.schedule.actual_end+timedelta(hours=24, microseconds=1))['eligible'])
        self.assertEqual(self.create(attachments=[image(), video()]).status_code, 201)

    def test_other_last_and_schedule_must_belong_to_customer(self):
        response = self.client.get('/api/customer/complaint-issue-types/', {'schedule': self.schedule.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[-1]['code'], 'OTHER')
        self.assertEqual(response.data[0]['policy']['hours'], 24)
        other = User.objects.create_user(username='outsider', email='outsider@test.invalid')
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get('/api/customer/complaint-issue-types/', {'schedule': self.schedule.pk}).status_code, 404)

    def test_reject_wrong_type_too_many_videos_and_upload_failure(self):
        fake = SimpleUploadedFile('fake.mp4', b'not video', content_type='video/mp4')
        self.assertEqual(self.create(attachments=[fake]).status_code, 400)
        self.assertEqual(self.create(attachments=[video(str(i)+'.mp4') for i in range(3)]).status_code, 400)
        with patch('apps.complaints.attachments.upload_file', side_effect=ValueError('storage unavailable')):
            with self.assertLogs('apps.common.exceptions', level='ERROR'):
                self.assertEqual(self.create(attachments=[image(), video()]).status_code, 500)
        self.assertFalse(Complaint.objects.exists())

    def test_supplement_video_can_be_added_after_initial_deadline_and_only_once(self):
        self.assertEqual(self.create(attachments=[image(), video()]).status_code, 201)
        complaint = Complaint.objects.get()
        complaint.status = 'IN_REVIEW'
        complaint.save()
        request = ComplaintEvent.objects.create(complaint=complaint, actor=self.customer, kind='REQUEST', message='Bổ sung clip')
        self.schedule.actual_end = self.now-timedelta(days=10)
        self.schedule.save()
        url = f'/api/customer/complaints/{complaint.pk}/workflow/'
        response = self.client.post(url, {'action': 'REPLY', 'request_id': request.pk,
            'attachments': [video('supplement.mp4')]}, format='multipart')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(complaint.attachments.count(), 3)
        self.assertEqual(self.client.post(url, {'action': 'REPLY', 'request_id': request.pk,
            'message': 'again'}, format='multipart').status_code, 400)

    def test_app_issue_uses_incident_time(self):
        app = ComplaintIssueType.objects.create(code='APP', name='Ứng dụng', policy_kind='APP')
        response = self.create(issue_type=app.pk)
        self.assertEqual(response.status_code, 400)
        response = self.create(issue_type=app.pk, occurred_at=(self.now-timedelta(minutes=1)).isoformat(),
                               attachments=[image(), video()])
        self.assertEqual(response.status_code, 201, response.data)

    def test_all_customer_issue_kinds_require_both_image_and_video(self):
        for kind in ['QUALITY', 'LOSS', 'DAMAGE', 'WORKER', 'PAYMENT', 'APP', 'OTHER']:
            issue = ComplaintIssueType.objects.create(code='EVIDENCE_'+kind, name=kind,
                policy_kind=kind, stage='ANY', applies_to='CUSTOMER')
            for media in ['none', 'image', 'video', 'both']:
                with self.subTest(kind=kind, media=media), transaction.atomic():
                    files = ([image()] if media in ('image', 'both') else [])
                    files += [video()] if media in ('video', 'both') else []
                    response = self.create(issue_type=issue.pk, attachments=files,
                        **({'occurred_at': self.now.isoformat()} if kind == 'APP' else {}))
                    if media == 'both':
                        self.assertEqual(response.status_code, 201, response.data)
                        self.assertEqual(Complaint.objects.get().attachments.count(), 2)
                    else:
                        self.assertEqual(response.status_code, 400, response.data)
                        self.assertIn('1 ảnh và 1 video', str(response.data['errors']['attachments']))
                        self.assertFalse(Complaint.objects.exists())
                    transaction.set_rollback(True)

    def test_policy_declares_both_required_for_customers_only(self):
        response = self.client.get('/api/customer/complaint-issue-types/', {'schedule': self.schedule.pk})
        self.assertEqual(response.status_code, 200, response.data)
        for issue in response.data:
            self.assertTrue(issue['policy']['image_required'])
            self.assertTrue(issue['policy']['video_required'])
        self.assertFalse(issue_policy(self.other, reporter_role='WORKER')['image_required'])
        self.assertFalse(issue_policy(self.other, reporter_role='WORKER')['video_required'])

    def prepare_overlap(self):
        self.booking.status = 'PENDING'
        self.booking.save()
        self.schedule.status = 'PENDING'
        self.schedule.save()
        return {'customer': self.customer, 'service': self.service, 'schedules': [{
            'scheduled_start': self.schedule.scheduled_start+timedelta(minutes=30),
            'scheduled_end': self.schedule.scheduled_end+timedelta(minutes=30),
        }], 'intent': {'address_id': self.address.pk}}

    def test_overlap_requires_bound_confirmation_and_changed_intent_prompts_again(self):
        args = self.prepare_overlap()
        with self.assertRaises(DuplicateBookingConfirmation) as error:
            require_duplicate_confirmation(**args)
        token = error.exception.detail['confirmation_token']
        require_duplicate_confirmation(**args, token=token)
        with self.assertRaises(DuplicateBookingConfirmation):
            require_duplicate_confirmation(**{**args, 'intent': {'address_id': 999}}, token=token)
        with patch('django.core.signing.time.time', return_value=timezone.now().timestamp()+601):
            with self.assertRaises(DuplicateBookingConfirmation): require_duplicate_confirmation(**args, token=token)

    def test_adjacent_cancelled_and_different_services_do_not_conflict(self):
        args = self.prepare_overlap()
        adjacent = [{'scheduled_start': self.schedule.scheduled_end, 'scheduled_end': self.schedule.scheduled_end+timedelta(hours=2)}]
        require_duplicate_confirmation(**{**args, 'schedules': adjacent})
        self.schedule.status = 'CANCELLED'
        self.schedule.save()
        require_duplicate_confirmation(**args)

    def test_any_recurring_session_overlap_is_detected(self):
        args = self.prepare_overlap()
        later = {'scheduled_start': self.now+timedelta(days=5), 'scheduled_end': self.now+timedelta(days=5, hours=2)}
        with self.assertRaises(DuplicateBookingConfirmation):
            require_duplicate_confirmation(**{**args, 'schedules': [later, *args['schedules']]})

    def booking_payload(self, method='CASH'):
        fields = [
            {'key': 'date', 'type': 'DATE', 'required': True},
            {'key': 'start_time', 'type': 'TIME', 'required': True},
            {'key': 'duration', 'type': 'SINGLE_SELECT', 'required': True,
             'options': [{'value': '2_HOURS', 'label': '2 giờ'}]},
        ]
        self.service.form_schema = {'schedule_type': 'ONCE', 'fields': fields}
        self.service.pricing_config = {'base_prices': {'2_HOURS': 150000}}
        self.service.save()
        start = timezone.make_aware(timezone.datetime.combine(timezone.localdate()+timedelta(days=2),
                                       timezone.datetime.min.time())).replace(hour=9)
        self.booking.status = 'PENDING'
        self.booking.save()
        self.schedule.status = 'PENDING'
        self.schedule.actual_start = self.schedule.actual_end = None
        self.schedule.scheduled_start, self.schedule.scheduled_end = start, start+timedelta(hours=2)
        self.schedule.save()
        return {'service_id': self.service.pk, 'address_id': self.address.pk, 'payment_method': method,
                'service_data': {'date': start.date().isoformat(), 'start_time': '09:30', 'duration': '2_HOURS'}}

    def test_real_booking_api_does_not_create_or_charge_until_customer_confirms(self):
        wallet, _ = Wallet.objects.get_or_create(user=self.customer)
        wallet.balance = 500000
        wallet.save()
        payload = self.booking_payload('WALLET')
        before = (Booking.objects.count(), Payment.objects.count(), WalletTransaction.objects.count())
        response = self.client.post('/api/customer/bookings/', payload, format='json')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data['error_code'], 'BOOKING_CONFIRMATION_REQUIRED')
        self.assertEqual(before, (Booking.objects.count(), Payment.objects.count(), WalletTransaction.objects.count()))
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance, 500000)
        payload['duplicate_confirmation_token'] = response.data['errors']['confirmation_token']
        response = self.client.post('/api/customer/bookings/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance, 350000)
        self.assertEqual(Booking.objects.count(), before[0]+1)
        self.assertEqual(Payment.objects.count(), before[1]+1)

    def test_duplicate_token_cannot_be_replayed_to_create_another_booking(self):
        payload = self.booking_payload()
        response = self.client.post('/api/customer/bookings/', payload, format='json')
        payload['duplicate_confirmation_token'] = response.data['errors']['confirmation_token']
        self.assertEqual(self.client.post('/api/customer/bookings/', payload, format='json').status_code, 201)
        self.assertEqual(self.client.post('/api/customer/bookings/', payload, format='json').status_code, 409)
        self.assertEqual(Booking.objects.count(), 2)

    def test_expired_unpaid_bank_transfer_does_not_warn(self):
        args = self.prepare_overlap()
        Payment.objects.create(customer=self.customer, booking=self.booking, method='BANK_TRANSFER', amount=150000)
        Booking.objects.filter(pk=self.booking.pk).update(created_at=self.now-timedelta(hours=2))
        require_duplicate_confirmation(**args)

    def test_other_service_same_time_does_not_warn(self):
        args = self.prepare_overlap()
        other = Service.objects.create(code='OTHER_SERVICE', section_code='QA', name='Other',
                                       description='QA', form_schema={}, pricing_config={})
        require_duplicate_confirmation(**{**args, 'service': other})

    def test_service_quality_24_48_168_hours_and_issue_override(self):
        for hours in (24, 48, 168):
            self.service.form_schema = {'complaint_quality_hours': hours}
            self.assertEqual(issue_policy(self.quality, booking=self.booking, schedule=self.schedule)['hours'], hours)
        self.quality.complaint_hours = 12
        self.assertEqual(issue_policy(self.quality, booking=self.booking, schedule=self.schedule)['hours'], 12)

    def test_loss_and_damage_anchor_on_session_start(self):
        for kind, hours in [('LOSS', 120), ('DAMAGE', 72), ('WORKER', 72)]:
            issue = ComplaintIssueType(code=kind, policy_kind=kind, stage='ANY')
            result = issue_policy(issue, booking=self.booking, schedule=self.schedule)
            self.assertEqual(result['deadline'], (self.schedule.scheduled_start+timedelta(hours=hours)).isoformat())

    def test_oversized_video_and_spoofed_media_rejected(self):
        file = video()
        file.size = 50*1024*1024+1
        with self.assertRaises(serializers.ValidationError): validate_complaint_media(file)

    def test_failed_second_upload_cleans_first_video_as_video_resource(self):
        with patch('apps.complaints.attachments.upload_file', side_effect=[
            {'url':'https://example.invalid/a.mp4','public_id':'first'}, ValueError('failed')
        ]), patch('apps.complaints.attachments.delete_uploaded_file') as delete:
            with self.assertRaises(ValueError):
                with uploaded_complaint_images([video(), video('b.mp4')]): pass
            delete.assert_called_once_with('first', resource_type='video')

    def test_migration_classifies_existing_incomplete_work_and_preserves_other_last(self):
        import importlib
        from django.apps import apps
        incomplete = ComplaintIssueType.objects.create(code='SERVICE_INCOMPLETE',
            name='Công việc chưa hoàn thành', stage='AFTER_SERVICE', applies_to='CUSTOMER')
        migration = importlib.import_module('apps.complaints.migrations.0017_seed_customer_policy')
        migration.seed(apps, None)
        incomplete.refresh_from_db()
        self.assertEqual(incomplete.policy_kind, 'QUALITY')
        self.assertEqual(ComplaintIssueType.objects.order_by('sort_order', 'name').last().name, 'Vấn đề khác')
