from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="WriteExecution",
            fields=[
                ("execution_id", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("operation_type", models.CharField(max_length=32)),
                ("project_id", models.IntegerField()),
                ("payload", models.JSONField(default=dict)),
                ("status", models.CharField(choices=[("PENDING", "PENDING"), ("CLAIMED", "CLAIMED"), ("COMPLETED", "COMPLETED"), ("FAILED", "FAILED"), ("RECONCILIATION_REQUIRED", "RECONCILIATION_REQUIRED")], default="PENDING", max_length=32)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("claimed_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "ai_write_execution",
                "indexes": [
                    models.Index(fields=["project_id", "status"], name="ai_write_ex_project_1d3b8e_idx"),
                    models.Index(fields=["created_at"], name="ai_write_ex_created_6b4e8c_idx"),
                ],
            },
        ),
    ]
