# ПрофТест СГУГиТ

Прототип профориентационной платформы на Django и PostgreSQL. Откройте [главную](http://127.0.0.1:8000/), нажмите **Демо-вход** и выберите роль.

- **Ученик** — Алексей Соколов. Выберите тест, ответьте на вопросы, посмотрите график направлений и скачайте сертификат. Ответ сохраняется при переходе между вопросами.
- **Преподаватель** — Елена Волкова. Создайте тест, добавьте вопрос с четырьмя ответами и опубликуйте его. Для изменения теста с историей создайте копию. Внизу кабинета доступны результаты по вашим тестам.

Для смены роли выйдите кнопкой в шапке. Демо-аккаунты общие, используйте вымышленные данные. Вход выполняется через кнопки при `DJANGO_DEBUG=true`. Случайные пароли генерируются при первом заполнении базы. Реальные кабинеты и демонстрационные тесты разделены. В обычном кабинете появятся тесты, опубликованные обычным преподавателем.

Демонстрационная шкала начисляет один балл по выбранному направлению и показывает рекомендации по всем лидирующим направлениям. Для итоговой версии методику и условия выдачи дипломов предстоит согласовать. Ассистент показывает интерфейс будущего чата. Текст вопроса остаётся в браузере.

## Запуск в PowerShell

Для подготовленной рабочей копии используйте локальный PostgreSQL 19 и существующий файл `.env`.

```powershell
Set-Location C:\projects\tests
$pgBin = 'C:\Program Files\PostgreSQL\19\bin'
& "$pgBin\pg_isready.exe" -h 127.0.0.1 -p 55432
if ($LASTEXITCODE -eq 2) {
    & "$pgBin\pg_ctl.exe" -D "$PWD\.local\pgdata" -l "$PWD\.local\postgresql.log" -o '-h 127.0.0.1 -p 55432' -w start
}
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Повторный запуск `seed_demo` сохраняет существующие тесты и попытки. Чтобы проверить регистрацию и восстановление пароля ученика, используйте локальный режим `SMS_BACKEND=console`. Код из шести цифр появится в окне сервера. Действуют ограничения в пять минут, пять ошибок ввода, одна отправка за минуту и пять отправок на номер в час. Реальный SMS-шлюз пока не подключён. При выключенном DEBUG консольная выдача кода и демо-вход отключены.

## Настройка новой копии

Для новой копии нужны Git for Windows, Python 3.13 и доступная база PostgreSQL. Когда проект опубликован в GitHub, можно использовать следующие команды.

```powershell
git clone https://github.com/davidkamuradyan06/Web-application-for-career-guidance-testing-of-applicants.git
Set-Location Web-application-for-career-guidance-testing-of-applicants
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

В `.env` задайте параметры подключения к PostgreSQL и отдельные значения `DJANGO_SECRET_KEY` и `SMS_CODE_SECRET`. Для каждого секрета выполните `.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"`. Укажите `SMS_BACKEND=console` для локальной проверки регистрации. Для PDF используется Arial из Windows. Другой TTF с кириллицей можно указать в `PDF_FONT`.

```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py check --database default
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver
```

Откройте [Django Admin](http://127.0.0.1:8000/admin/) и войдите номером созданного администратора. Служебный суперпользователь, созданный через CLI, может войти до подключения SMS. Обычная учётная запись должна иметь подтверждённый номер.

## Проверки

```powershell
.\.venv\Scripts\python.exe manage.py showmigrations
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py test
```

Тесты создают отдельную БД PostgreSQL с именем из `POSTGRES_TEST_DB`. Локальной тестовой роли требуется `CREATEDB`. Для уже работающего PostgreSQL параметры приложения ищите в `.env.example`.

Локальные снимки страниц для отчёта лежат в `artifacts/screenshots`. Для будущего клиента GigaChat зарезервированы `GIGACHAT_AUTH_KEY` и `GIGACHAT_SYSTEM_PROMPT`.

## Git в Windows

Клонирование по HTTPS автоматически записывает адрес репозитория как `origin`. Проверяйте его командой `git remote -v` из корня проекта. Для записи в GitHub используйте Git for Windows с Git Credential Manager и входом через браузер. PowerShell работает с тем же GitHub-репозиторием напрямую, без WSL.

```powershell
git status
git add .
git diff --cached --stat
git commit -m "Initialize Django project with PostgreSQL"
git push -u origin main
```

Перед первым коммитом задайте `git config user.name "Ваше имя"` и `git config user.email "Ваш email"`, если Git их запросит. `.env`, виртуальное окружение и локальный кластер исключены из Git.
