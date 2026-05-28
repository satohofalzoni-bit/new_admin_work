# Generated for migration graph repair: old title/video_file/status -> subject, business, copy_text

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0011_video_output'),
    ]

    operations = [
        migrations.RenameField(
            model_name='videooutput',
            old_name='title',
            new_name='subject',
        ),
        migrations.AddField(
            model_name='videooutput',
            name='business',
            field=models.CharField(blank=True, default='', max_length=500, verbose_name='业务'),
        ),
        migrations.AddField(
            model_name='videooutput',
            name='copy_text',
            field=models.TextField(blank=True, default='', verbose_name='文案'),
        ),
        migrations.RemoveField(
            model_name='videooutput',
            name='status',
        ),
        migrations.RemoveField(
            model_name='videooutput',
            name='video_file',
        ),
    ]
