"""Add the DISCARDED outbox status (choices only, no schema change). / DISCARDED durumu (yalnızca seçenek)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("finflow_outbox", "0001_initial")]

    operations = [
        migrations.AlterField(
            model_name="outboxmessage",
            name="status",
            field=models.CharField(
                choices=[("PENDING", "Pending"), ("PUBLISHED", "Published"), ("FAILED", "Failed"),
                         ("DISCARDED", "Discarded")],
                default="PENDING",
                max_length=16,
            ),
        ),
    ]
