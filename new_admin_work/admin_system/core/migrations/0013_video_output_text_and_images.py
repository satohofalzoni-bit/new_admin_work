# Related images for each VideoOutput row

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0012_video_output_columns'),
    ]

    operations = [
        migrations.CreateModel(
            name='VideoOutputImage',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                (
                    'file',
                    models.FileField(
                        upload_to='video_output_images/%Y/%m/', verbose_name='图片'
                    ),
                ),
                (
                    'order',
                    models.PositiveSmallIntegerField(default=0, verbose_name='顺序'),
                ),
                (
                    'video_output',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='images',
                        to='core.videooutput',
                        verbose_name='产出条目',
                    ),
                ),
            ],
        ),
    ]
