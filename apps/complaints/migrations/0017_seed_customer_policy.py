import unicodedata
from django.db import migrations


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFD', value.lower().replace('đ', 'd'))
                   if unicodedata.category(c) != 'Mn')


def seed(apps, schema_editor):
    Issue = apps.get_model('complaints', 'ComplaintIssueType')
    Service = apps.get_model('services', 'Service')
    for issue in Issue.objects.all():
        text = normalized(f'{issue.code} {issue.name}')
        kind = 'OTHER'
        if any(word in text for word in ('quality', 'chat luong', 'chua dat', 'khong sach',
                'incomplete', 'not_completed', 'not_done', 'chua hoan thanh', 'con hang muc')):
            kind = 'QUALITY'
        elif any(word in text for word in ('lost', 'theft', 'that lac', 'mat tai san')):
            kind = 'LOSS'
        elif any(word in text for word in ('damage', 'hu hong')):
            kind = 'DAMAGE'
        elif any(word in text for word in ('payment', 'thanh toan')):
            kind = 'PAYMENT'
        elif any(word in text for word in ('ung dung', 'app_issue', 'app_error')):
            kind = 'APP'
        elif any(word in text for word in ('nhan vien', 'worker', 'tasker')):
            kind = 'WORKER'
        issue.policy_kind = kind
        issue.sort_order = 999 if normalized(issue.name).strip() == 'van de khac' else 100
        issue.save(update_fields=['policy_kind', 'sort_order'])
    defaults = [
        ('LOSS', 'Mất, thất lạc tài sản', 'AFTER_SERVICE'),
        ('DAMAGE', 'Tài sản bị hư hỏng', 'AFTER_SERVICE'),
        ('QUALITY', 'Chất lượng dịch vụ chưa đạt', 'AFTER_SERVICE'),
        ('WORKER', 'Vấn đề liên quan đến nhân viên', 'ANY'),
        ('PAYMENT', 'Vấn đề thanh toán', 'ANY'),
        ('APP', 'Vấn đề ứng dụng', 'ANY'),
        ('OTHER', 'Vấn đề khác', 'ANY'),
    ]
    for position, (kind, name, stage) in enumerate(defaults):
        candidates = Issue.objects.filter(policy_kind=kind, applies_to__in=['CUSTOMER', 'ANY'], is_active=True)
        if kind == 'OTHER':
            candidates = candidates.filter(name__iexact='Vấn đề khác')
        if not candidates.exists():
            Issue.objects.get_or_create(code=f'CUSTOMER_{kind}', defaults={
                'name': name, 'stage': stage, 'applies_to': 'CUSTOMER',
                'policy_kind': kind, 'sort_order': 999 if kind == 'OTHER' else 10 + position,
            })
    for service in Service.objects.all():
        text = normalized(f'{service.code} {service.name}')
        hours = 72
        if any(term in text for term in ('air_condition', 'may lanh', 'may giat', 'binh nong lanh', 'water_heater', 'washing_machine')):
            hours = 168
        elif any(term in text for term in ('giat ui', 'laundry')):
            hours = 48
        elif any(term in text for term in ('upholstery', 'sofa', 'nem', 'rem', 'tham')):
            hours = 24
        schema = dict(service.form_schema or {})
        schema.setdefault('complaint_quality_hours', hours)
        service.form_schema = schema
        service.save(update_fields=['form_schema'])


class Migration(migrations.Migration):
    dependencies = [('complaints', '0016_customer_policy')]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
