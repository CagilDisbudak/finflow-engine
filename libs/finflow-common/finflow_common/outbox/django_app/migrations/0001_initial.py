from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    initial = True
    dependencies: list = []

    operations = [
        migrations.CreateModel(
            name="OutboxMessage",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("event_id", models.UUIDField(unique=True)),
                ("topic", models.CharField(max_length=200)),
                ("message_key", models.CharField(max_length=200)),
                ("event_type", models.CharField(db_index=True, max_length=100)),
                ("payload", models.JSONField()),
                ("headers", models.JSONField(default=dict)),
                ("status", models.CharField(choices=[("PENDING", "Pending"), ("PUBLISHED", "Published"),
                                                     ("FAILED", "Failed")], default="PENDING", max_length=16)),
                ("attempts", models.IntegerField(default=0)),
                ("last_error", models.TextField(blank=True, null=True)),
                ("available_at", models.DateTimeField(auto_now_add=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("published_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={"db_table": "outbox_messages"},
        ),
        migrations.AddIndex(
            model_name="outboxmessage",
            index=models.Index(condition=Q(status="PENDING"), fields=["available_at", "id"], name="ix_outbox_pending"),
        ),
        migrations.CreateModel(
            name="ProcessedEvent",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("consumer", models.CharField(max_length=100)),
                ("event_id", models.UUIDField()),
                ("event_type", models.CharField(max_length=100)),
                ("processed_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"db_table": "processed_events"},
        ),
        migrations.AddConstraint(
            model_name="processedevent",
            constraint=models.UniqueConstraint(fields=("consumer", "event_id"), name="uq_processed_consumer_event"),
        ),
    ]
