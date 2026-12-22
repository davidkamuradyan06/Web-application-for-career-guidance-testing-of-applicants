import logging
from io import BytesIO

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.pdfgen.canvas import Canvas

from assessments.models import Result
from .models import Award

logger = logging.getLogger(__name__)


def try_issue_certificate(result):
    try:
        return issue_document(result)
    except (TTFError, OSError, ValueError):
        logger.warning("Certificate generation failed for result %s", result.pk)
        return None


@transaction.atomic
def issue_document(result, kind=Award.Kind.CERTIFICATE):
    # Serialize first issuance and retries even when there is no award row yet.
    result = Result.objects.select_for_update().get(pk=result.pk)
    student = result.attempt.student
    if kind == Award.Kind.DIPLOMA and not (settings.DEBUG and student.is_demo):
        raise ValueError("Диплом доступен только как демонстрационный образец.")
    existing = result.awards.filter(kind=kind).first()
    if existing:
        return existing
    profile = getattr(student, "profile", None)
    recipient = str(profile) if profile else "Участник тестирования"
    title = "Диплом" if kind == Award.Kind.DIPLOMA else "Сертификат участника"
    award = Award(result=result, kind=kind, recipient_name=recipient,
                  issued_at=timezone.now())
    pdfmetrics.registerFont(TTFont("Certificate", settings.PDF_FONT))
    output = BytesIO()
    width, height = landscape(A4)
    pdf = Canvas(output, pagesize=(width, height))
    pdf.setTitle(f"ПрофТест · {title}")
    pdf.setStrokeColorRGB(0.1, 0.58, 0.91)
    pdf.setLineWidth(3)
    pdf.roundRect(22, 22, width - 44, height - 44, 16)

    def line(y, text, size, color="#172e56"):
        size = min(size, (width - 120) / max(1, pdfmetrics.stringWidth(text, "Certificate", 1)))
        pdf.setFillColor(color)
        pdf.setFont("Certificate", size)
        pdf.drawCentredString(width / 2, y, text)

    line(495, "ПрофТест   /   СГУГиТ", 20, "#007ac6")
    line(405, title, 43)
    line(310, recipient, 31, "#7044b0")
    line(250, "за прохождение профориентационного теста", 17)
    line(210, result.attempt.test.title, 24)
    if student.is_demo:
        line(145, "Демонстрационный образец", 15, "#ad440e")
    line(85, f"{award.issued_at:%d.%m.%Y}     № {award.serial}", 12)
    pdf.save()
    award.pdf = output.getvalue()
    award.save()
    return award
