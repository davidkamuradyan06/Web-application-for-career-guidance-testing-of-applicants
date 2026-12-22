from io import BytesIO

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .reports import leading_directions
from .services import DIRECTIONS, usable_scores


def text_cell(sheet, value):
    cell = WriteOnlyCell(sheet, value=ILLEGAL_CHARACTERS_RE.sub("", value))
    # A name or title beginning with "=" must remain plain text in Excel.
    cell.data_type = "s"
    return cell


def results_workbook(results):
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Результаты")
    sheet.freeze_panes = "C2"
    sheet.sheet_view.showGridLines = False
    sheet.row_dimensions[1].height = 30
    headers = [
        f"Дата ({timezone.get_current_timezone_name()})", "Ученик", "№ теста", "Тест",
        *(label for label, _ in DIRECTIONS.values()), "Ведущие направления",
    ]
    widths = [24, 32, 13, 46, *([24] * len(DIRECTIONS)), 42]
    header = []
    for index, (title, width) in enumerate(zip(headers, widths, strict=True), 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
        cell = text_cell(sheet, title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="17355B")
        cell.alignment = Alignment(vertical="center", horizontal="center")
        header.append(cell)
    sheet.append(header)

    last_row = 1
    for last_row, result in enumerate(results.iterator(), 2):
        test = result.attempt.test
        profile = getattr(result.attempt.student, "profile", None)
        scores = result.scores if usable_scores(result.scores) else None
        date = WriteOnlyCell(sheet, value=timezone.localtime(result.calculated_at).replace(tzinfo=None))
        date.number_format = "dd.mm.yyyy hh:mm"
        cells = [
            date, text_cell(sheet, str(profile) if profile else "Участник"),
            WriteOnlyCell(sheet, value=test.pk), text_cell(sheet, test.title),
            *(WriteOnlyCell(sheet, value=scores.get(key, 0) if scores else None) for key in DIRECTIONS),
            text_cell(sheet, leading_directions(result)),
        ]
        for cell in cells:
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if last_row % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="ECF5FF")
        sheet.append(cells)
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{last_row}"
    output = BytesIO()
    book.save(output)
    output.seek(0)
    return output
