# Generated manually for CustomerQuestion.work_date

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0030_alter_customerquestion_options'),
    ]

    operations = [
        migrations.AddField(
            model_name='customerquestion',
            name='work_date',
            field=models.DateField(
                blank=True,
                help_text='管理员为该条目设置的期望完成日期（年月日）。',
                null=True,
                verbose_name='工作时间',
            ),
        ),
    ]
