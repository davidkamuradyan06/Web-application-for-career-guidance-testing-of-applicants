import re

from django.core.exceptions import ValidationError

PHONE_PATTERN = r"^\+[1-9][0-9]{1,14}$"


def normalize_phone(value):
    if not isinstance(value, str):
        raise ValidationError("Введите номер в международном формате с +.")
    phone = re.sub(r"[\s()-]", "", value)
    if not re.fullmatch(PHONE_PATTERN, phone):
        raise ValidationError("Введите номер в международном формате с +.")
    return phone
