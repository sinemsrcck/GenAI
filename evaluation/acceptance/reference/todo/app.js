const STORAGE_KEY = 'todo.tasks';

function loadTasks() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
    return Array.isArray(saved) ? saved : [];
  } catch (error) {
    return [];
  }
}

let tasks = loadTasks();

function saveTasks() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks));
}

function render() {
  const list = document.getElementById('todo-list');
  list.replaceChildren();
  tasks.forEach((task) => {
    const item = document.createElement('li');
    item.dataset.testid = 'todo-item';
    item.classList.toggle('done', task.completed);

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = task.completed;
    checkbox.dataset.testid = 'todo-checkbox';
    checkbox.setAttribute('aria-label', 'Completed');
    checkbox.addEventListener('change', () => {
      task.completed = checkbox.checked;
      saveTasks();
      render();
    });

    const text = document.createElement('span');
    text.dataset.testid = 'todo-text';
    text.textContent = task.text;

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.dataset.testid = 'delete-btn';
    remove.textContent = 'Delete';
    remove.addEventListener('click', () => {
      tasks = tasks.filter((t) => t.id !== task.id);
      saveTasks();
      render();
    });

    item.append(checkbox, text, remove);
    list.appendChild(item);
  });
}

document.getElementById('todo-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const input = document.getElementById('todo-input');
  const text = input.value.trim();
  if (!text) return;
  tasks.push({ id: `${Date.now()}-${tasks.length}`, text, completed: false });
  saveTasks();
  render();
  input.value = '';
});

render();
