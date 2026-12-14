from datetime import timedelta
from django.db import migrations
from django.utils import timezone


def transition(apps, schema_editor):
    Complaint = apps.get_model('complaints', 'Complaint')
    SLA = apps.get_model('complaints', 'ComplaintSLA')
    Event = apps.get_model('complaints', 'ComplaintEvent')
    Proposal = apps.get_model('complaints', 'ComplaintProposal')
    now = timezone.now()
    for complaint in Complaint.objects.using(schema_editor.connection.alias).all().iterator():
        if SLA.objects.filter(complaint_id=complaint.pk).exists():
            continue
        opened = complaint.status in ('PENDING', 'IN_REVIEW')
        ack = Event.objects.filter(complaint_id=complaint.pk, kind='ACK').order_by('pk').first()
        proposal = Proposal.objects.filter(complaint_id=complaint.pk).order_by('-pk').first()
        sla = SLA.objects.create(
            complaint_id=complaint.pk, started_at=now if opened else complaint.created_at,
            legacy_grace=True,
            response_due_at=now + timedelta(hours=24), decision_due_at=now + timedelta(hours=72),
            first_response_at=ack.created_at if ack else complaint.resolved_at,
            decision_at=proposal.created_at if proposal and proposal.status != 'DECLINED' else complaint.resolved_at,
            completed_at=complaint.resolved_at if not opened else None,
        )
        if opened:
            if proposal and proposal.status == 'SENT':
                sla.reporter_reply_started_at = now
            elif proposal and proposal.status == 'ACCEPTED':
                sla.completion_started_at = now
                sla.completion_due_at = max(now + timedelta(hours=24), (proposal.scheduled_start or now) + timedelta(hours=26))
            sla.save()
            Event.objects.create(complaint_id=complaint.pk, kind='SLA', is_public=True,
                message='Áp dụng quy định thời hạn mới: hồ sơ cũ có thời gian chuyển tiếp 24 giờ để phản hồi, 72 giờ để đưa phương án kể từ khi bật tính năng; không tính quá hạn hồi tố.')


class Migration(migrations.Migration):
    dependencies = [('complaints', '0018_complaint_sla')]
    operations = [migrations.RunPython(transition, migrations.RunPython.noop)]
