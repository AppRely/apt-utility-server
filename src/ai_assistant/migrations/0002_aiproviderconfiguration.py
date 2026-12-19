from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ai_assistant", "0001_writeexecution")]

    operations = [
        migrations.CreateModel(
            name="AiProviderConfiguration",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ("provider", models.CharField(default="anthropic", max_length=32)),
                ("encrypted_api_key", models.TextField()),
                ("model", models.CharField(max_length=128)),
                ("masked_key", models.CharField(max_length=32)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"db_table": "ai_provider_configuration"},
        ),
    ]
