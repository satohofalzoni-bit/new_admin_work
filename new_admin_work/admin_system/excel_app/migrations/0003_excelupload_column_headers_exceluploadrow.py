from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('excel_app', '0002_localknowledgedocument_deepseekarticle'),
    ]

    operations = [
        migrations.AddField(
            model_name='excelupload',
            name='column_headers',
            field=models.JSONField(blank=True, default=list, verbose_name='表头列名'),
        ),
        migrations.CreateModel(
            name='ExcelUploadRow',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('row_order', models.PositiveIntegerField(default=1, verbose_name='行号')),
                ('data', models.JSONField(default=dict, verbose_name='行数据')),
                (
                    'excel_upload',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='table_rows',
                        to='excel_app.excelupload',
                    ),
                ),
            ],
            options={
                'verbose_name': 'Excel 表格行',
                'verbose_name_plural': 'Excel 表格行',
                'ordering': ['row_order', 'id'],
            },
        ),
    ]
