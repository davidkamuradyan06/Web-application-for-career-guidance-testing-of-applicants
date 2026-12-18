const menu = document.querySelector('#menu');
menu.addEventListener('click', () => {
  const opened = document.querySelector('#nav').classList.toggle('open');
  menu.setAttribute('aria-expanded', String(opened));
});

const demo = document.querySelector('#demo');
document.querySelectorAll('[data-demo]').forEach(button => {
  button.addEventListener('click', () => demo.showModal());
});
demo?.querySelector('.close-dialog').addEventListener('click', () => demo.close());

document.querySelectorAll('.password button').forEach(button => {
  button.addEventListener('click', () => {
    const input = button.previousElementSibling;
    const visible = input.type === 'password';
    input.type = visible ? 'text' : 'password';
    button.setAttribute('aria-label', visible ? 'Скрыть пароль' : 'Показать пароль');
    button.querySelector('i').className = visible ? 'bi bi-eye-slash' : 'bi bi-eye';
  });
});

const chat = document.querySelector('#chat');
if (chat) {
  const input = chat.querySelector('input');
  document.querySelectorAll('.suggestions button').forEach(button => {
    button.addEventListener('click', () => {
      input.value = button.textContent;
      input.focus();
    });
  });
  chat.addEventListener('submit', event => {
    event.preventDefault();
    chat.nextElementSibling.textContent = 'Вопрос остался в браузере. Отправка станет доступна после подключения GigaChat.';
  });
}
