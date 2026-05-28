from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0042_customerquestion_staff_returns_submitted_at"),
    ]

    operations = [
        migrations.DeleteModel(
            name="CozeSyncLog",
        ),
        migrations.RemoveField(
            model_name="knowledgecategory",
            name="coze_knowledge_base_id",
        ),
    ]
