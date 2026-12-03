const $ = (selector) => document.querySelector(selector);
const loginView = $('#login-view');
const appView = $('#app-view');
const taskList = $('#task-list');
const emptyState = $('#empty-state');
const dialog = $('#task-dialog');
const form = $('#task-form');
const state = { status: 'all', category: '', search: '', tasks: [] };
let searchTimer;

async function api(url, options = {}) {
  const response = await fetch(url, {
    credentials: 'same-origin',
    ...options,
    headers: { ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...(options.headers || {}) },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && url !== '/api/login') showLogin();
    throw new Error(data.error || 'Не удалось выполнить запрос');
  }
  return data;
}

function applyTheme(theme) {
  const activeTheme = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = activeTheme;
  const dark = activeTheme === 'dark';
  document.querySelectorAll('[data-theme-toggle]').forEach((button) => {
    button.textContent = dark ? '☀' : '☾';
    const label = dark ? 'Включить светлую тему' : 'Включить тёмную тему';
    button.setAttribute('aria-label', label);
    button.setAttribute('title', label);
    button.setAttribute('aria-pressed', String(dark));
  });
  document.querySelector('meta[name="theme-color"]').content = dark ? '#11141d' : '#f4f6fb';
}

document.querySelectorAll('[data-theme-toggle]').forEach((button) => {
  button.addEventListener('click', () => {
    const nextTheme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    applyTheme(nextTheme);
    try { localStorage.setItem('task-theme', nextTheme); } catch (_) { /* Theme remains active for this page. */ }
  });
});
applyTheme(document.documentElement.dataset.theme || 'light');

function showLogin() {
  appView.hidden = true;
  loginView.hidden = false;
}

function showApp(username) {
  loginView.hidden = true;
  appView.hidden = false;
  $('#user-name').textContent = username;
  $('#user-avatar').textContent = username.slice(0, 1).toUpperCase();
  const now = new Date();
  $('#today-label').textContent = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', weekday: 'short' }).format(now);
  $('.page-heading .eyebrow').textContent = new Intl.DateTimeFormat('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' }).format(now).toUpperCase();
  refresh();
}

async function refresh() {
  const params = new URLSearchParams({ status: state.status });
  if (state.category) params.set('category', state.category);
  if (state.search) params.set('q', state.search);
  try {
    const [tasks, stats] = await Promise.all([
      api(`/api/tasks?${params}`),
      api('/api/stats'),
    ]);
    state.tasks = tasks;
    renderTasks();
    renderStats(stats);
  } catch (error) {
    if (!loginView.hidden) return;
    showToast(error.message);
  }
}

function renderStats(stats) {
  $('#stat-total').textContent = stats.total;
  $('#stat-active').textContent = stats.active;
  $('#stat-overdue').textContent = stats.overdue;
  $('#stat-completed').textContent = stats.completed;
  $('#nav-total').textContent = stats.total;
  $('#nav-active').textContent = stats.active;
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[char]);
}

function formatDate(value) {
  if (!value) return '';
  const date = new Date(`${value}T00:00:00`);
  return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short' }).format(date);
}

function renderTasks() {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  taskList.innerHTML = state.tasks.map((task) => {
    const overdue = !task.completed && task.due_date && new Date(`${task.due_date}T00:00:00`) < today;
    const categoryClass = task.category === 'Личное' ? 'personal' : task.category === 'Учёба' ? 'study' : 'work';
    const priorityClass = task.priority === 'высокий' ? 'high' : task.priority === 'низкий' ? 'low' : '';
    return `<article class="task-card ${overdue ? 'is-overdue' : ''} ${task.completed ? 'is-completed' : ''}" data-id="${task.id}">
      <input class="task-check" type="checkbox" aria-label="Отметить выполненной" ${task.completed ? 'checked' : ''}>
      <div class="task-main"><div class="task-title-row"><h3 class="task-title">${escapeHtml(task.title)}</h3>${task.completed ? '<span class="tag done">Готово</span>' : ''}</div>
      ${task.description ? `<p class="task-description">${escapeHtml(task.description)}</p>` : ''}
      <div class="task-meta"><span class="tag ${categoryClass}">${escapeHtml(task.category)}</span><span class="priority ${priorityClass}">${escapeHtml(task.priority[0].toUpperCase() + task.priority.slice(1))} приоритет</span>${task.due_date ? `<span class="due-date ${overdue ? 'overdue' : ''}">${overdue ? 'Просрочено · ' : 'Срок · '}${formatDate(task.due_date)}</span>` : ''}</div></div>
      <div class="task-actions"><button type="button" class="edit-task" aria-label="Редактировать задачу" title="Редактировать">✎</button><button type="button" class="delete delete-task" aria-label="Удалить задачу" title="Удалить">×</button></div>
    </article>`;
  }).join('');
  const isEmpty = state.tasks.length === 0;
  taskList.hidden = isEmpty;
  emptyState.hidden = !isEmpty;
}

function openDialog(task = null) {
  form.reset();
  $('#task-error').textContent = '';
  $('#dialog-title').textContent = task ? 'Редактировать задачу' : 'Новая задача';
  form.elements.id.value = task?.id || '';
  form.elements.title.value = task?.title || '';
  form.elements.description.value = task?.description || '';
  form.elements.category.value = task?.category || 'Личное';
  form.elements.priority.value = task?.priority || 'обычный';
  form.elements.due_date.value = task?.due_date || '';
  dialog.showModal();
  form.elements.title.focus();
}

function showToast(message) {
  let toast = $('#toast');
  if (!toast) {
    toast = document.createElement('div');
    toast.id = 'toast';
    toast.className = 'toast';
    document.body.append(toast);
  }
  toast.textContent = message;
  toast.classList.add('visible');
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.remove('visible'), 2600);
}

$('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.currentTarget));
  $('#login-error').textContent = '';
  const button = event.currentTarget.querySelector('button[type="submit"]');
  button.disabled = true;
  try {
    const user = await api('/api/login', { method: 'POST', body: JSON.stringify(data) });
    showApp(user.username);
  } catch (error) {
    $('#login-error').textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

$('#logout-button').addEventListener('click', async () => {
  await api('/api/logout', { method: 'POST' }).catch(() => {});
  showLogin();
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(form));
  const id = data.id;
  delete data.id;
  $('#task-error').textContent = '';
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  try {
    await api(id ? `/api/tasks/${id}` : '/api/tasks', {
      method: id ? 'PATCH' : 'POST', body: JSON.stringify(data),
    });
    dialog.close();
    await refresh();
  } catch (error) {
    $('#task-error').textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

$('#task-list').addEventListener('click', async (event) => {
  const card = event.target.closest('.task-card');
  if (!card) return;
  const task = state.tasks.find((item) => String(item.id) === card.dataset.id);
  if (event.target.closest('.edit-task')) openDialog(task);
  if (event.target.closest('.delete-task')) {
    if (!confirm(`Удалить задачу «${task.title}»?`)) return;
    try {
      await api(`/api/tasks/${task.id}`, { method: 'DELETE' });
      await refresh();
    } catch (error) { showToast(error.message); }
  }
});

$('#task-list').addEventListener('change', async (event) => {
  if (!event.target.matches('.task-check')) return;
  const card = event.target.closest('.task-card');
  try {
    await api(`/api/tasks/${card.dataset.id}`, { method: 'PATCH', body: JSON.stringify({ completed: event.target.checked }) });
    await refresh();
  } catch (error) {
    event.target.checked = !event.target.checked;
    showToast(error.message);
  }
});

document.querySelectorAll('.add-button').forEach((button) => button.addEventListener('click', () => openDialog()));
document.querySelectorAll('.close-dialog').forEach((button) => button.addEventListener('click', () => dialog.close()));
document.querySelectorAll('.nav-item').forEach((button) => button.addEventListener('click', () => {
  state.status = button.dataset.status;
  $('#status-filter').value = state.status;
  document.querySelectorAll('.nav-item').forEach((item) => item.classList.toggle('active', item === button));
  refresh();
}));
document.querySelectorAll('.category-link').forEach((button) => button.addEventListener('click', () => {
  state.category = state.category === button.dataset.category ? '' : button.dataset.category;
  $('#category-filter').value = state.category;
  document.querySelectorAll('.category-link').forEach((item) => item.classList.toggle('active', item.dataset.category === state.category));
  refresh();
}));
$('#status-filter').addEventListener('change', (event) => {
  state.status = event.target.value;
  document.querySelectorAll('.nav-item').forEach((item) => item.classList.toggle('active', item.dataset.status === state.status));
  refresh();
});
$('#category-filter').addEventListener('change', (event) => {
  state.category = event.target.value;
  document.querySelectorAll('.category-link').forEach((item) => item.classList.toggle('active', item.dataset.category === state.category));
  refresh();
});
$('#search-input').addEventListener('input', (event) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.search = event.target.value.trim(); refresh(); }, 180);
});
dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
document.addEventListener('keydown', (event) => {
  if (event.key === '/' && loginView.hidden && !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)) {
    event.preventDefault(); $('#search-input').focus();
  }
});

api('/api/me').then((user) => showApp(user.username)).catch(() => showLogin());
