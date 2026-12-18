import uuid

from django.db import models
from django.db.models import Q


class Award(models.Model):
    class Kind(models.TextChoices):
        CERTIFICATE = "certificate", "Сертификат"
        DIPLOMA = "diploma", "Диплом"

    result = models.ForeignKey("assessments.Result", on_delete=models.PROTECT, related_name="awards")
    kind = models.CharField(max_length=12, choices=Kind)
    serial = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    recipient_name = models.CharField(max_length=300)
    issued_at = models.DateTimeField()
    pdf = models.BinaryField(editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["result", "kind"], name="award_result_kind_uniq"),
            models.CheckConstraint(condition=Q(kind__in=["certificate", "diploma"]), name="award_kind_valid"),
        ]
