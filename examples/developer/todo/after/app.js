const STORAGE_KEY = 'todo.tasks';
let tasks = [];

function loadTasks() {
  return JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
}

function saveTasks() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks));
}

// Date.now() alone repeats when two tasks are added in the same millisecond.
// Ids stay strings, so tasks saved by earlier versions still load.
function createTaskId() {
  const base = Date.now().toString();
  let id = base;
  for (let n = 1; tasks.some((t) => t.id === id); n += 1) {
    id = base + '-' + n;
  }
  return id;
}

function addTask(text) {
  const trimmed = text.trim();
  if (!trimmed) {
    return;
  }
  tasks.push({ id: createTaskId(), text: trimmed, completed: false });
  saveTasks();
  renderTasks();
}

function updateStats() {
  const total = tasks.length;
  const completed = tasks.filter((t) => t.completed).length;
  const percent = total === 0 ? 0 : Math.round((completed / total) * 100);
  document.getElementById('stat-total').textContent = String(total);
  document.getElementById('stat-completed').textContent = String(completed);
  document.getElementById('stat-remaining').textContent = String(total - completed);
  document.getElementById('progress-value').textContent = percent + '%';
  document.getElementById('progress-fill').style.strokeDashoffset = String(100 - percent);
  document.getElementById('progress-ring').setAttribute('aria-valuenow', String(percent));
  document.getElementById('progress-note').textContent = completed + ' of ' + total + ' tasks done';
}

function showToday() {
  const today = new Date().toLocaleDateString('en-US', {
    weekday: 'long', month: 'long', day: 'numeric', year: 'numeric',
  });
  document.getElementById('today-date').textContent = today;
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
    checkbox.setAttribute('aria-label', 'Mark task as done');
    checkbox.addEventListener('change', () => {
      task.completed = checkbox.checked;
      saveTasks();
      renderTasks();
    });

    const span = document.createElement('span');
    span.setAttribute('data-testid', 'todo-text');
    span.textContent = task.text;

    const del = document.createElement('button');
    del.textContent = 'Delete';
    del.setAttribute('data-testid', 'delete-btn');
    del.addEventListener('click', () => {
      // Remove this task object only, even if older saved data has duplicate ids.
      tasks = tasks.filter((t) => t !== task);
      saveTasks();
      renderTasks();
    });

    li.append(checkbox, span, del);
    list.appendChild(li);
  });
  updateStats();
}

document.getElementById('todo-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const input = document.getElementById('todo-input');
  addTask(input.value);
  input.value = '';
});

showToday();

document.addEventListener('DOMContentLoaded', () => {
  tasks = loadTasks();
  renderTasks();
});
