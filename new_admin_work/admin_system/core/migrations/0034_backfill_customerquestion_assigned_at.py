# Generated manually: 已指派员工但 assigned_at 为空的条目无法按「任务时间段」筛选，员工端派发时间列也为「—」

from django.db import migrations


def forwards(apps, schema_editor):
    CustomerQuestion = apps.get_model('core', 'CustomerQuestion')
    qs = CustomerQuestion.objects.filter(assigned_to_id__isnull=False, assigned_at__isnull=True).only(
        'pk', 'created_at'
    )
    for cq in qs.iterator(chunk_size=300):
        CustomerQuestion.objects.filter(pk=cq.pk).update(assigned_at=cq.created_at)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0033_alter_customerquestion_work_date_staff_hint'),
    ]

    operations = [
        migrations.RunPython(forwards, noop_reverse),
    ]
