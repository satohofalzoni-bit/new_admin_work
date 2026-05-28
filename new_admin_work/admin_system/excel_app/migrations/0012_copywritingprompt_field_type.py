from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("excel_app", "0011_deepseekarticle_prompt"),
    ]

    operations = [
        migrations.AddField(
            model_name="copywritingprompt",
            name="field_type",
            field=models.CharField(
                choices=[("原创", "原创"), ("仿写", "仿写")],
                default="原创",
                max_length=20,
                verbose_name="字段类型",
            ),
        ),
    ]
