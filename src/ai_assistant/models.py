from django.db import models


class WriteExecution(models.Model):
    """Durable record of a confirmed write and its reconciliation state."""

    PENDING = "PENDING"
    CLAIMED = "CLAIMED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"
    STATES = (
        (PENDING, PENDING),
        (CLAIMED, CLAIMED),
        (COMPLETED, COMPLETED),
        (FAILED, FAILED),
        (RECONCILIATION_REQUIRED, RECONCILIATION_REQUIRED),
    )

    execution_id = models.CharField(max_length=64, primary_key=True)
    operation_type = models.CharField(max_length=32)
    project_id = models.IntegerField()
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=32, choices=STATES, default=PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_write_execution"
        indexes = [
            models.Index(fields=["project_id", "status"]),
            models.Index(fields=["created_at"]),
        ]


class AiProviderConfiguration(models.Model):
    """The single active Anthropic configuration for this deployment."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    provider = models.CharField(max_length=32, default="anthropic")
    encrypted_api_key = models.TextField()
    model = models.CharField(max_length=128)
    masked_key = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_provider_configuration"
