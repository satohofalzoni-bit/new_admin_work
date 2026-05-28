from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0038_publish_assets_per_customer_question'),
    ]

    operations = [
        migrations.AddField(
            model_name='knowledgecategory',
            name='staff_access_users',
            field=models.ManyToManyField(
                blank=True,
                help_text='有权在「内容发布」中查看并操作该客户条目的普通用户；与客户为多对多。',
                related_name='staff_accessible_clients',
                to=settings.AUTH_USER_MODEL,
                verbose_name='分发权限用户',
            ),
        ),
    ]
