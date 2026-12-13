from django.db import migrations, models
from django.db.models.functions import Upper


def import_groups(apps, schema_editor):
    Service = apps.get_model('services', 'Service')
    Group = apps.get_model('services', 'ServiceGroup')
    alias = schema_editor.connection.alias
    names = {
        'HOME_CLEANING': 'Dọn dẹp nhà', 'APPLIANCE_CLEANING': 'Vệ sinh thiết bị',
        'MOVING': 'Chuyển nhà', 'UPHOLSTERY_CLEANING': 'Sofa, nệm, rèm, thảm',
        'CLEANING': 'Dọn dẹp',
    }
    seen = set()
    for code in Service.objects.using(alias).order_by('id').values_list('section_code', flat=True).distinct():
        # Preserve legacy codes verbatim; do not rewrite identifiers in existing services.
        if code.upper() not in seen:
            Group.objects.using(alias).create(code=code, name=names.get(code, code))
            seen.add(code.upper())


class Migration(migrations.Migration):
    dependencies = [('services', '0004_service_icon')]
    operations = [
        migrations.CreateModel(
            name='ServiceGroup',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=150, unique=True)),
                ('name', models.CharField(max_length=255)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={'db_table': 'service_groups', 'ordering': ['name', 'code'],
                     'constraints': [models.UniqueConstraint(Upper('code'), name='service_group_code_ci_unique')]},
        ),
        migrations.RunPython(import_groups, migrations.RunPython.noop),
    ]
