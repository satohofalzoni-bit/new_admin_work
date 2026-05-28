# 管理员派发后锁定编辑；历史上已指派条目默认视为已锁定

from django.db import migrations, models


def forwards(apps, schema_editor):
    CustomerQuestion = apps.get_model('core', 'CustomerQuestion')
    CustomerQuestion.objects.filter(assigned_to_id__isnull=False).update(admin_dispatch_locked=True)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0034_backfill_customerquestion_assigned_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='customerquestion',
            name='admin_dispatch_locked',
            field=models.BooleanField(
                default=False,
                help_text='为 True 时管理员不可修改本条工作内容（含问法字段与发布文件等）；点击「修改工作内容」后可再编辑，再次「派发给员工」后锁定。',
                verbose_name='派发锁定（管理员编辑）',
            ),
        ),
        migrations.RunPython(forwards, noop_reverse),
    ]
