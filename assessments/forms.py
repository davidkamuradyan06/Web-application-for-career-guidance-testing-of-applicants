from django import forms

from .models import Test
from .services import DIRECTIONS, OPTION_COUNT, valid_weight


class ReportFilters(forms.Form):
    test = forms.ChoiceField(label="Тест", required=False,
                             error_messages={"invalid_choice": "Выберите тест из списка."})
    date_from = forms.DateField(label="Дата начала", required=False, input_formats=["%Y-%m-%d"],
                                widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    date_to = forms.DateField(label="Дата окончания", required=False, input_formats=["%Y-%m-%d"],
                              widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))

    def __init__(self, data, tests):
        super().__init__(data, label_suffix="")
        self.fields["test"].choices = [("", "Все тесты")] + [
            (test.pk, f"{test.title} · № {test.pk}") for test in tests
        ]

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            self.add_error("date_to", "Конечная дата раньше начальной.")
        return data


class TestForm(forms.ModelForm):
    class Meta:
        model = Test
        fields = ["title", "description"]
        labels = {"title": "Название теста", "description": "Описание"}
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class QuestionForm(forms.Form):
    prompt = forms.CharField(label="Вопрос", widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, question=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = {choice.position: choice for choice in question.choices.all()} if question else {}
        if question:
            self.initial["prompt"] = question.prompt
        directions = list(DIRECTIONS)
        options = [(key, info[0]) for key, info in DIRECTIONS.items()]
        for i in range(1, OPTION_COUNT + 1):
            choice = choices.get(i)
            direction = directions[(i - 1) % len(directions)]
            if choice:
                direction = next(iter(choice.weights)) if valid_weight(choice.weights) else ""
            self.fields[f"text{i}"] = forms.CharField(label=f"Вариант {i}", max_length=400,
                                                     initial=choice.text if choice else "")
            self.fields[f"key{i}"] = forms.ChoiceField(
                label=f"Направление {i}", choices=[("", "Выберите направление"), *options],
                initial=direction,
            )

    def clean(self):
        data = super().clean()
        if not self.errors and len({data[f"text{i}"].casefold() for i in range(1, OPTION_COUNT + 1)}) < OPTION_COUNT:
            raise forms.ValidationError("Укажите четыре разных варианта.")
        return data

    def save_choices(self, question):
        for i in range(1, OPTION_COUNT + 1):
            question.choices.update_or_create(position=i, defaults={
                "text": self.cleaned_data[f"text{i}"], "weights": {self.cleaned_data[f"key{i}"]: 1},
            })


class BankQuestionForm(QuestionForm):
    topic = forms.CharField(label="Тема (необязательно)", max_length=100, required=False)
    is_shared = forms.BooleanField(label="Разрешить другим преподавателям копировать вопрос", required=False)

    def __init__(self, *args, question=None, **kwargs):
        super().__init__(*args, question=question, **kwargs)
        self.initial["topic"] = getattr(question, "topic", "")
        self.initial["is_shared"] = getattr(question, "is_shared", False)
        options = [name for i in range(1, OPTION_COUNT + 1) for name in (f"text{i}", f"key{i}")]
        self.order_fields(["prompt", *options, "topic", "is_shared"])
