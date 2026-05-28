from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0040_publish_platform'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='phone',
            field=models.CharField(blank=True, default='', max_length=20, verbose_name='手机号'),
        ),
    ]
