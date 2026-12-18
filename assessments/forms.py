from django import forms

from .models import Test
from .services import DIRECTIONS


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
        for i, direction in enumerate(DIRECTIONS, 1):
            choice = choices.get(i)
            self.fields[f"text{i}"] = forms.CharField(label=f"Вариант {i}", max_length=400,
                                                     initial=choice.text if choice else "")
            self.fields[f"key{i}"] = forms.ChoiceField(
                label=f"Направление {i}", choices=[(key, info[0]) for key, info in DIRECTIONS.items()],
                initial=next(iter(choice.weights), direction) if choice else direction,
            )

    def clean(self):
        data = super().clean()
        if not self.errors and len({data[f"text{i}"].casefold() for i in range(1, 5)}) < 4:
            raise forms.ValidationError("Укажите четыре разных варианта.")
        return data
