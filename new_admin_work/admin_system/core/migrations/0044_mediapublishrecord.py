from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0043_remove_sidebar_knowledge_base_management'),
    ]

    operations = [
        migrations.CreateModel(
            name='MediaPublishRecord',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('publish_date', models.DateField(verbose_name='发布日期')),
                ('publish_media', models.CharField(max_length=200, verbose_name='发布媒体')),
                ('price', models.DecimalField(decimal_places=2, default=0, max_digits=12, verbose_name='价格')),
                ('backlink', models.URLField(blank=True, default='', max_length=500, verbose_name='反链')),
                ('remark', models.TextField(blank=True, default='', verbose_name='备注')),
                ('check_status', models.CharField(
                    choices=[('unchecked', '未检测'), ('ok', '正常'), ('fail', '失效')],
                    default='unchecked',
                    max_length=20,
                    verbose_name='检测状态',
                )),
                ('check_message', models.CharField(blank=True, default='', max_length=500, verbose_name='检测说明')),
                ('checked_at', models.DateTimeField(blank=True, null=True, verbose_name='检测时间')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('client', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='media_publish_records',
                    to='core.knowledgecategory',
                    verbose_name='客户',
                )),
                ('created_by', models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    to=settings.AUTH_USER_MODEL,
                    verbose_name='创建人',
                )),
            ],
            options={
                'verbose_name': '媒体发布记录',
                'verbose_name_plural': '媒体发布记录',
                'ordering': ['-publish_date', '-id'],
            },
        ),
    ]
