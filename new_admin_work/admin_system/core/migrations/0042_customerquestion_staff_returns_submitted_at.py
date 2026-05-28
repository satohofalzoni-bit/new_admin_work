from django.db import migrations, models
from django.utils import timezone


def backfill_staff_returns_submitted_at(apps, schema_editor):
    CustomerQuestion = apps.get_model('core', 'CustomerQuestion')
    for q in CustomerQuestion.objects.all().iterator():
        if q.staff_returns_submitted_to_admin_at is not None:
            continue
        has_snapshot = bool((getattr(q, 'staff_return_link_for_admin', '') or '').strip())
        has_img = bool(getattr(q, 'staff_return_sample_image_for_admin_id', None))
        if q.staff_returns_locked_for_edit or has_snapshot or has_img:
            when = q.assigned_at or q.created_at or timezone.now()
            CustomerQuestion.objects.filter(pk=q.pk).update(
                staff_returns_submitted_to_admin_at=when
            )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0041_userprofile_phone'),
    ]

    operations = [
        migrations.AddField(
            model_name='customerquestion',
            name='staff_returns_submitted_to_admin_at',
            field=models.DateTimeField(
                blank=True,
                help_text='员工在「内容发布」中点击「上传」同步给管理员的时间；从未上传则为空。',
                null=True,
                verbose_name='员工返回已上传时间',
            ),
        ),
        migrations.RunPython(backfill_staff_returns_submitted_at, migrations.RunPython.noop),
    ]
