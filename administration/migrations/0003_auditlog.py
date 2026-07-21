# Generated for the LMS Administration Audit Log feature.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('administration', '0002_add_bank_model'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='AuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(choices=[('CREATE', 'Created'), ('UPDATE', 'Updated'), ('APPROVE', 'Approved'), ('REJECT', 'Rejected'), ('ACTIVATE', 'Activated'), ('DEACTIVATE', 'Deactivated'), ('DISBURSE', 'Disbursed'), ('VERIFY', 'Verified'), ('COMPLETE', 'Completed'), ('UPLOAD', 'Uploaded')], max_length=20)),
                ('module', models.CharField(max_length=50)),
                ('object_type', models.CharField(blank=True, max_length=50)),
                ('object_id', models.CharField(blank=True, max_length=100)),
                ('description', models.TextField()),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'AuditLog',
                'ordering': ['-created_at'],
            },
        ),
    ]
