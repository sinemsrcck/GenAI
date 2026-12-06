const STORAGE_KEY = 'todo.tasks';
let tasks = [];

function loadTasks() {
  return JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
}

function saveTasks() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks));
}

function addTask(text) {
  const trimmed = text.trim();
  if (!trimmed) {
    return;
  }
  tasks.push({ id: Date.now().toString(), text: trimmed, completed: false });
  saveTasks();
  renderTasks();
}

function renderTasks() {
  const list = document.getElementById('todo-list');
  list.replaceChildren();
  tasks.forEach((task) => {
    const li = document.createElement('li');
    li.setAttribute('data-testid', 'todo-item');
    li.className = task.completed ? 'done' : '';

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = task.completed;
    checkbox.setAttribute('data-testid', 'todo-checkbox');
    checkbox.addEventListener('change', () => {
      task.completed = checkbox.checked;
      saveTasks();
      renderTasks();
    });

    const span = document.createElement('span');
    span.textContent = task.text;

    const del = document.createElement('button');
    del.textContent = 'Delete';
    del.setAttribute('data-testid', 'delete-btn');
    del.addEventListener('click', () => {
      tasks = tasks.filter((t) => t.id !== task.id);
      saveTasks();
      renderTasks();
    });

    li.append(checkbox, span, del);
    list.appendChild(li);
  });
}

document.getElementById('todo-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const input = document.getElementById('todo-input');
  addTask(input.value);
  input.value = '';
});

document.addEventListener('DOMContentLoaded', () => {
  tasks = loadTasks();
  renderTasks();
});
