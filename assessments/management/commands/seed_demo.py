import secrets
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from accounts.demo import DEMO_PHONES
from accounts.models import Profile, User
from assessments.models import Answer, Attempt, BankQuestion, Choice, Question, Test
from assessments.services import finish
from awards.models import Award
from awards.services import issue_document


DEMO_KEYS = ("tech", "science", "design", "people")

TESTS = [
    ("Профессия по интересам", "Определи, какие занятия увлекают тебя больше всего.", [
        ("Какое занятие ты выберешь для школьного проекта?", "Собрать робота", "Провести эксперимент", "Создать дизайн презентации", "Организовать работу команды"),
        ("Что интереснее на экскурсии?", "Устройство приборов", "Необычные факты", "Архитектура зданий", "Знакомство с новыми людьми"),
        ("Чем займёшься в свободный вечер?", "Напишу небольшой скрипт", "Посмотрю лекцию о космосе", "Сниму короткий фильм", "Соберу друзей на игру"),
        ("Какой подарок тебя обрадует?", "Электронный конструктор", "Микроскоп", "Графический планшет", "Билеты на фестиваль для компании"),
        ("Чем ты поможешь школьной газете?", "Настрою сайт", "Проверю факты", "Нарисую обложку", "Возьму интервью"),
        ("Какой кружок тебе ближе?", "Робототехника", "Экология", "Фотография", "Дебаты"),
    ]),
    ("Твоя роль в команде", "Узнай, какие задачи тебе ближе в совместном проекте.", [
        ("С чего начнёшь работу над приложением?", "Выберу инструменты", "Изучу аналоги", "Нарисую экраны", "Спрошу о потребностях пользователей"),
        ("Какую часть проекта возьмёшь на себя?", "Разработку", "Анализ данных", "Оформление", "Координацию"),
        ("Что сделаешь перед выступлением?", "Проверю технику", "Уточню цифры", "Улучшу слайды", "Проведу репетицию с командой"),
        ("Что особенно важно в итоге?", "Всё работает", "Выводы обоснованы", "Работа запоминается", "У каждого была своя роль"),
    ]),
    ("Мир геотехнологий", "Примерь на себя задачи специалистов, которые изучают Землю.", [
        ("Что тебе интересно в экспедиции?", "Настроить навигатор", "Изучить рельеф", "Снять панораму", "Провести инструктаж"),
        ("Что выберешь для работы с картой?", "Создать сервис маршрутов", "Исследовать изменения лесов", "Подобрать условные знаки", "Узнать мнение жителей"),
        ("Чем займёшься при запуске дрона?", "Настрою полёт", "Изучу снимки", "Смонтирую ролик", "Организую выезд"),
        ("Как представишь результаты?", "Создам веб-карту", "Подготовлю исследование", "Сделаю инфографику", "Проведу экскурсию"),
        ("Какой предмет хочешь изучить глубже?", "Программирование", "География", "Композиция", "Коммуникации"),
    ]),
]


def matches_demo(test, prompts):
    return [
        (question.prompt, *(choice.text for choice in question.choices.all()))
        for question in test.questions.all()
    ] == prompts


class Command(BaseCommand):
    help = "Создать демонстрационные аккаунты, тесты и результаты для локального показа"

    @transaction.atomic
    def handle(self, **options):
        if not settings.DEBUG:
            raise CommandError("Демонстрация доступна только при DEBUG=True.")
        # Two simultaneous runs must not create two sets of demo records.
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended('proftest.seed_demo', 0))")
        users = {}
        for role, first, last in [("teacher", "Елена", "Волкова"), ("student", "Алексей", "Соколов")]:
            phone = DEMO_PHONES[role]
            user = User.objects.filter(phone=phone).first()
            if not user:
                user = User.objects.create_user(phone, secrets.token_urlsafe(32), role=role, is_demo=True,
                                                phone_verified_at=timezone.now())
                Profile.objects.create(user=user, first_name=first, last_name=last)
            if not user.is_demo or user.role != role or user.is_staff or user.is_superuser:
                raise CommandError("Конфликт с существующим аккаунтом.")
            users[role] = user
        demo_tests = []
        seed_bank = not users["teacher"].bank_questions.exists()
        for index, (title, description, prompts) in enumerate(TESTS):
            if seed_bank:
                for prompt, *options in prompts:
                    item = BankQuestion.objects.create(created_by=users["teacher"], prompt=prompt, topic=title)
                    for number, (key, text) in enumerate(zip(DEMO_KEYS, options, strict=True), 1):
                        item.choices.create(position=number, text=text, weights={key: 1})
            candidates = Test.objects.filter(
                created_by=users["teacher"], title=title, attempts__student=users["student"],
                attempts__result__isnull=False,
            ).distinct().prefetch_related("questions__choices")
            matches = [test for test in candidates if matches_demo(test, prompts)]
            if len(matches) > 1 or (not matches and candidates):
                self.stderr.write(self.style.WARNING(f"Неоднозначный набор «{title}». Оставлен без изменений."))
                continue
            if matches:
                demo_tests.append(matches[0])
                continue
            test = Test.objects.create(created_by=users["teacher"], title=title,
                                       description=description, is_published=True)
            demo_tests.append(test)
            end = timezone.now() - timedelta(days=index + 1)
            attempt = Attempt.objects.create(student=users["student"], test=test,
                                             started_at=end - timedelta(minutes=3))
            for number, (prompt, *options) in enumerate(prompts, 1):
                question = Question.objects.create(test=test, position=number, prompt=prompt)
                choices = [
                    Choice.objects.create(question=question, position=i, text=text, weights={key: 1})
                    for i, (key, text) in enumerate(zip(DEMO_KEYS, options, strict=True), 1)
                ]
                selected = (index + (number if number <= 2 else 0)) % 4
                Answer.objects.create(attempt=attempt, question=question, choice=choices[selected])
            issue_document(finish(attempt, end))
        sample = Attempt.objects.filter(student=users["student"], test__in=demo_tests,
                                        result__isnull=False).order_by("pk").first()
        if sample and not Award.objects.filter(result__attempt__student=users["student"],
                                               kind=Award.Kind.DIPLOMA).exists():
            issue_document(sample.result, Award.Kind.DIPLOMA)
        self.stdout.write(self.style.SUCCESS("Демонстрационные данные готовы."))
