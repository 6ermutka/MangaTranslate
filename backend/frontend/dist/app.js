const API_BASE = ''; // same origin: the page is served by the API itself

// ── Elements ──────────────────────────────────────────────────────────────

const uploadZone = document.getElementById('uploadZone');
const fileInput = document.getElementById('fileInput');
const pickFiles = document.getElementById('pickFiles');
const stage0Frame = document.querySelector('[data-stage="0"] .pipeline__frame');
const viewLab = document.getElementById('view-lab');
const statPages = document.getElementById('statPages');
const statBubbles = document.getElementById('statBubbles');
const statChars = document.getElementById('statChars');
const statTime = document.getElementById('statTime');
const notice = document.getElementById('notice');
const logs = document.getElementById('logs');
const logsBody = document.getElementById('logsBody');
const logsClear = document.getElementById('logsClear');
const lightbox = document.getElementById('lightbox');
const lightboxImage = document.getElementById('lightboxImage');

const titleGrid = document.getElementById('titleGrid');
const titleEmpty = document.getElementById('titleEmpty');
const addTitleBtn = document.getElementById('addTitleBtn');
const importBtn = document.getElementById('importBtn');
const titleDialog = document.getElementById('titleDialog');
const titleForm = document.getElementById('titleForm');
const importDialog = document.getElementById('importDialog');
const importForm = document.getElementById('importForm');
const chapterDialog = document.getElementById('chapterDialog');
const chapterForm = document.getElementById('chapterForm');
const chapterProject = document.getElementById('chapterProject');

const reader = document.getElementById('reader');
const readerImage = document.getElementById('readerImage');
const readerTitle = document.getElementById('readerTitle');
const readerCount = document.getElementById('readerCount');
const readerPrev = document.getElementById('readerPrev');
const readerNext = document.getElementById('readerNext');
const readerViewport = document.getElementById('readerViewport');
const readerZoomIn = document.getElementById('readerZoomIn');
const readerZoomOut = document.getElementById('readerZoomOut');
const readerZoomPct = document.getElementById('readerZoomPct');

const STAGE = { detect: 1, recognize: 2, clean: 3, translate: 4 };
const MAX_LOG_LINES = 500;

let run = null;          // active pipeline run
let currentTitle = null; // title shown in the detail view
const chapterTimers = new Set(); // progress pollers alive in the title view

function stopChapterTimers() {
  for (const timer of chapterTimers) clearInterval(timer);
  chapterTimers.clear();
}

// ── Navigation ────────────────────────────────────────────────────────────

const VIEWS = {
  lab: document.getElementById('view-lab'),
  library: document.getElementById('view-library'),
  title: document.getElementById('view-title'),
};

function showView(name) {
  stopChapterTimers();
  for (const [key, el] of Object.entries(VIEWS)) el.hidden = key !== name;
  document.querySelectorAll('.nav__tab').forEach((tab) => {
    const active = tab.dataset.view === name || (name === 'title' && tab.dataset.view === 'library');
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  if (name === 'library') loadTitles();
}

document.querySelectorAll('.nav__tab, .nav__mark').forEach((el) => {
  el.addEventListener('click', (e) => {
    e.preventDefault();
    showView(el.dataset.view || 'lab');
  });
});

// ── Upload ────────────────────────────────────────────────────────────────

pickFiles.addEventListener('click', () => {
  if (!run) fileInput.click();
});

uploadZone.addEventListener('click', () => {
  if (!run) fileInput.click();
});

fileInput.addEventListener('change', (e) => {
  const files = Array.from(e.target.files || []);
  fileInput.value = ''; // allow picking the same file again
  if (files.length && !run) processFiles(files);
});

// Drop anywhere in the laboratory view
['dragenter', 'dragover'].forEach((type) => {
  viewLab.addEventListener(type, (e) => {
    e.preventDefault();
    if (!run) uploadZone.classList.add('is-dragging');
  });
});

viewLab.addEventListener('dragleave', (e) => {
  if (e.target === viewLab) uploadZone.classList.remove('is-dragging');
});

viewLab.addEventListener('drop', (e) => {
  e.preventDefault();
  uploadZone.classList.remove('is-dragging');
  if (run) return;
  const files = Array.from(e.dataTransfer.files || []).filter((f) => f.type.startsWith('image/'));
  if (files.length) processFiles(files);
});

// ── Pipeline run ──────────────────────────────────────────────────────────

async function processFiles(files) {
  const images = files.filter((f) => f.type.startsWith('image/'));
  if (!images.length) {
    showNotice('Нужны изображения: PNG, JPG или WEBP');
    return;
  }

  resetPipeline();
  setStageStatus(0, 'done');
  setStageMeta(0, `${images.length} стр.`);

  try {
    showOriginal(await readAsDataURL(images[0]));

    const formData = new FormData();
    for (const f of images) formData.append('files', f);
    formData.append('title', '');
    formData.append('source_lang', 'auto');
    formData.append('target_lang', 'ru');

    const createRes = await fetch(`${API_BASE}/api/projects`, { method: 'POST', body: formData });
    if (!createRes.ok) throw new Error(await errorText(createRes, 'Ошибка создания проекта'));
    const project = await createRes.json();

    run = {
      projectId: project.id,
      totalPages: project.pages.length,
      completed: new Set(),
      failed: new Set(),
      es: null,
      timer: null,
      startTime: Date.now(),
      started: false,
      chars: 0,
      bubbles: 0,
    };

    // Subscribe first: the pipeline emits its very first log line immediately.
    watchPipeline(project.id);

    const runRes = await fetch(`${API_BASE}/api/projects/${project.id}/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pages: null, force: false }),
    });
    if (!runRes.ok) throw new Error(await errorText(runRes, 'Ошибка запуска перевода'));

    run.started = true;
    setStageStatus(STAGE.detect, 'active');
  } catch (error) {
    console.error(error);
    showNotice(error.message || 'Неизвестная ошибка');
    finishRun(false);
  }
}

function watchPipeline(projectId) {
  const es = new EventSource(`${API_BASE}/api/projects/${projectId}/events`);
  run.es = es;
  run.timer = setTimeout(() => {
    showNotice('Превышено время ожидания — перевод продолжается в фоне');
    finishRun(false);
  }, 20 * 60 * 1000);

  es.addEventListener('message', (e) => {
    let data;
    try {
      data = JSON.parse(e.data);
    } catch (err) {
      console.error('Event parse error:', err);
      return;
    }
    if (!run) return;

    if (data.type === 'log') {
      appendLog(data);
      return;
    }
    if (data.type === 'page') handlePage(data.page);
    if (data.type === 'project' && data.project && data.project.running === false && run.started) {
      if (run.completed.size + run.failed.size >= run.totalPages) finishRun(true);
      else finishRun(false);
    }
    if (data.type === 'error') {
      showNotice(data.message || 'Ошибка обработки');
    }
  });

  es.addEventListener('error', () => {
    if (es.readyState === EventSource.CLOSED) {
      showNotice('Соединение потеряно');
      finishRun(false);
    }
  });
}

function handlePage(page) {
  if (!run || !page) return;
  const index = page.index;
  const status = page.status;

  if (status === 'detected') {
    setStageStatus(STAGE.detect, 'done');
    setStageImage(STAGE.detect, `/api/projects/${run.projectId}/pages/${index}/detected`);
    setStageStatus(STAGE.recognize, 'active');
    const regions = page.regions || [];
    run.bubbles += regions.length;
    statBubbles.textContent = run.bubbles;
    setStageMeta(STAGE.detect, `${regions.length} регионов`);
  }

  if (status === 'recognized') {
    setStageStatus(STAGE.recognize, 'done');
    setStageImage(STAGE.recognize, `/api/projects/${run.projectId}/pages/${index}/annotated`);
    setStageStatus(STAGE.clean, 'active');
    const regions = page.regions || [];
    const chars = regions.reduce((sum, r) => sum + (r.source ? r.source.length : 0), 0);
    run.chars += chars;
    statChars.textContent = run.chars;
    setStageMeta(STAGE.recognize, `${regions.filter((r) => r.source).length} фрагм.`);
  }

  if (status === 'cleaned') {
    setStageStatus(STAGE.clean, 'done');
    setStageImage(STAGE.clean, `/api/projects/${run.projectId}/pages/${index}/clean`);
    setStageStatus(STAGE.translate, 'active');
    setStageMeta(STAGE.clean, 'готово');
  }

  if (status === 'translated') {
    setStageStatus(STAGE.translate, 'done');
    setStageImage(STAGE.translate, `/api/projects/${run.projectId}/pages/${index}/translated?t=${Date.now()}`);
    statTime.textContent = ((Date.now() - run.startTime) / 1000).toFixed(1);
    setStageMeta(STAGE.translate, 'готово');
    run.completed.add(index);
    statPages.textContent = run.completed.size;
    checkFinished();
  }

  if (status === 'error') {
    showNotice(`Страница ${index + 1}: ${page.error || 'ошибка обработки'}`);
    run.failed.add(index);
    if (run.failed.size < run.totalPages) setStageStatus(STAGE.translate, 'active');
    checkFinished();
  }
}

function checkFinished() {
  if (!run) return;
  if (run.completed.size + run.failed.size >= run.totalPages) {
    finishRun(run.failed.size === 0);
  }
}

function finishRun(success) {
  if (!run) return;
  clearTimeout(run.timer);
  if (run.es) run.es.close();
  statTime.textContent = ((Date.now() - run.startTime) / 1000).toFixed(1);
  if (success) showNotice('');
  run = null;
}

// ── UI helpers ────────────────────────────────────────────────────────────

function resetPipeline() {
  for (let i = 1; i <= 4; i++) {
    setStageStatus(i, 'pending');
    const frame = document.querySelector(`[data-stage="${i}"] .pipeline__frame`);
    if (frame) frame.innerHTML = '';
    setStageMeta(i, '');
  }
  setStageMeta(0, '');
  stage0Frame.querySelectorAll(':scope > img').forEach((img) => img.remove());
  statPages.textContent = '0';
  statBubbles.textContent = '0';
  statChars.textContent = '0';
  statTime.textContent = '0.0';
  showNotice('');
  clearLogs();
}

function showOriginal(src) {
  stage0Frame.querySelectorAll(':scope > img').forEach((img) => img.remove());
  const img = new Image();
  img.alt = stage0Frame.dataset.alt || 'Исходная страница манги';
  img.src = src;
  stage0Frame.prepend(img);
}

function setStageStatus(stageIndex, status) {
  const stage = document.querySelector(`[data-stage="${stageIndex}"]`);
  if (!stage) return;
  stage.dataset.status = status;
  if (status === 'active') {
    const frame = stage.querySelector('.pipeline__frame');
    if (frame) frame.innerHTML = '<div class="pipeline__loader"><div class="pipeline__spinner"></div></div>';
  }
}

function setStageMeta(stageIndex, text) {
  const meta = document.querySelector(`[data-meta="${stageIndex}"]`);
  if (meta) meta.textContent = text;
}

function setStageImage(stageIndex, src) {
  const frame = document.querySelector(`[data-stage="${stageIndex}"] .pipeline__frame`);
  if (!frame) return;
  const img = new Image();
  img.alt = frame.dataset.alt || 'Страница манги';
  img.src = src;
  frame.replaceChildren(img);
}

function showNotice(text) {
  if (!notice) return;
  notice.textContent = text;
  notice.hidden = !text;
}

function readAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = (e) => resolve(e.target.result);
    reader.onerror = () => reject(new Error('Не удалось прочитать файл'));
    reader.readAsDataURL(file);
  });
}

async function errorText(response, fallback) {
  try {
    const data = await response.json();
    return data.detail || fallback;
  } catch {
    return fallback;
  }
}

// ── Log console ───────────────────────────────────────────────────────────

function clearLogs() {
  if (logsBody) logsBody.replaceChildren();
}

function appendLog(entry) {
  if (!logsBody) return;
  logs.hidden = false;
  const line = document.createElement('div');
  line.className = 'logs__line';
  line.dataset.level = entry.level || 'info';

  const time = document.createElement('span');
  time.className = 'logs__time';
  time.textContent = new Date((entry.ts || Date.now() / 1000) * 1000)
    .toLocaleTimeString('ru-RU', { hour12: false });

  const text = document.createElement('span');
  text.textContent = entry.text || '';

  line.append(time, text);

  const stick = logsBody.scrollTop + logsBody.clientHeight >= logsBody.scrollHeight - 24;
  logsBody.append(line);
  while (logsBody.childElementCount > MAX_LOG_LINES) logsBody.firstElementChild.remove();
  if (stick) logsBody.scrollTop = logsBody.scrollHeight;
}

logsClear.addEventListener('click', clearLogs);

// ── Fullscreen viewer ─────────────────────────────────────────────────────

document.querySelector('.pipeline__track').addEventListener('click', (e) => {
  const img = e.target.closest('.pipeline__frame img');
  if (img && img.src) openLightbox(img.src, img.alt);
});

function openLightbox(src, alt) {
  lightboxImage.src = src;
  lightboxImage.alt = alt || 'Страница манги';
  lightbox.hidden = false;
  document.body.classList.add('lightbox-open');
}

function closeLightbox() {
  lightbox.hidden = true;
  lightboxImage.removeAttribute('src');
  document.body.classList.remove('lightbox-open');
}

lightbox.addEventListener('click', closeLightbox);

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !lightbox.hidden) closeLightbox();
});

// ── Titles library ────────────────────────────────────────────────────────

async function loadTitles() {
  try {
    const res = await fetch(`${API_BASE}/api/titles`);
    if (!res.ok) throw new Error('Не удалось загрузить тайтлы');
    renderTitles(await res.json());
  } catch (err) {
    console.error(err);
    titleEmpty.hidden = false;
    titleEmpty.textContent = 'Не удалось загрузить список тайтлов.';
  }
}

function renderTitles(titles) {
  titleGrid.replaceChildren();
  titleEmpty.hidden = titles.length > 0;

  for (const t of titles) {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'title-card';
    card.addEventListener('click', () => openTitle(t.id));

    const cover = document.createElement('span');
    cover.className = 'title-card__cover';
    if (t.cover) {
      const img = new Image();
      img.src = `${API_BASE}/api/titles/${t.id}/cover`;
      img.alt = t.name;
      img.loading = 'lazy';
      cover.append(img);
    }

    const body = document.createElement('span');
    body.className = 'title-card__body';

    const name = document.createElement('span');
    name.className = 'title-card__name';
    name.textContent = t.name;

    const meta = document.createElement('span');
    meta.className = 'title-card__meta';
    meta.textContent = [t.author, `${t.chapters} гл.`].filter(Boolean).join(' · ');

    body.append(name, meta);
    card.append(cover, body);
    titleGrid.append(card);
  }
}

async function openTitle(id) {
  try {
    const res = await fetch(`${API_BASE}/api/titles/${id}`);
    if (!res.ok) throw new Error('Тайтл не найден');
    currentTitle = await res.json();
    renderTitle(currentTitle);
    showView('title');
  } catch (err) {
    console.error(err);
    showNotice(err.message);
  }
}

function cleanDescription(text) {
  return (text || '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1') // [link](url)
    .replace(/^\s*[-*_#]{2,}\s*$/gm, '') // --- *** ###
    .replace(/\*\*|__|`/g, '')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function renderTitle(title) {
  document.getElementById('titleName').textContent = title.name;
  document.getElementById('titleAuthor').textContent = title.author || '';
  document.getElementById('titleDescription').textContent = cleanDescription(title.description);

  const cover = document.getElementById('titleCover');
  cover.replaceChildren();
  if (title.cover) {
    const img = new Image();
    img.src = `${API_BASE}/api/titles/${title.id}/cover?t=${Date.now()}`;
    img.alt = title.name;
    cover.append(img);
  }

  const list = document.getElementById('chapterList');
  const empty = document.getElementById('chapterEmpty');
  list.replaceChildren();

  if (title.mangadex_id) {
    renderMangaDexChapters(title, list, empty);
  } else {
    renderLocalChapters(title, list, empty);
  }
}

function renderLocalChapters(title, list, empty) {
  empty.hidden = title.chapters.length > 0;

  title.chapters
    .slice()
    .sort((a, b) => a.created_at - b.created_at)
    .forEach((ch, i) => {
      const li = document.createElement('li');
      li.className = 'chapter';

      const num = document.createElement('span');
      num.className = 'chapter__num num';
      num.textContent = String(i + 1).padStart(2, '0');

      const name = document.createElement('span');
      name.className = 'chapter__name';
      name.textContent = ch.name;

      const actions = document.createElement('span');
      actions.className = 'chapter__actions';

      if (ch.project_id) {
        const open = document.createElement('a');
        open.className = 'btn btn--ghost btn--small';
        open.href = `${API_BASE}/api/projects/${ch.project_id}/pages/0/translated`;
        open.target = '_blank';
        open.rel = 'noopener';
        open.textContent = 'Открыть';
        actions.append(open);
      }

      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'btn btn--ghost btn--small';
      del.textContent = 'Удалить';
      del.addEventListener('click', async () => {
        if (!(await askConfirm({
          title: 'Удалить главу?',
          text: `Глава «${ch.name}» будет удалена из этой библиотеки.`,
        }))) return;
        del.disabled = true;
        try {
          const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.id}`, { method: 'DELETE' });
          if (!res.ok) throw new Error(await errorText(res, 'Не удалось удалить главу'));
          openTitle(title.id);
        } catch (err) {
          showNotice(err.message);
          del.disabled = false;
        }
      });
      actions.append(del);

      li.append(num, name, actions);
      list.append(li);
    });
}

// ── MangaDex chapter list ─────────────────────────────────────────────────

async function renderMangaDexChapters(title, list, empty) {
  const loading = document.createElement('li');
  loading.className = 'chapter chapter--muted';
  loading.textContent = 'Загружаю главы с MangaDex…';
  list.append(loading);
  empty.hidden = true;

  try {
    const res = await fetch(`${API_BASE}/api/titles/${title.id}/md-chapters`);
    if (!res.ok) throw new Error(await errorText(res, 'MangaDex недоступен'));
    const chapters = await res.json();
    list.replaceChildren();
    empty.hidden = chapters.length > 0;
    const onlyExternal = chapters.length > 0 && chapters.every((ch) => ch.external);
    empty.textContent = chapters.length
      ? 'У этого тайтла на MangaDex есть только внешние ссылки (официальные издания) — перевести такие главы нельзя.'
      : 'На MangaDex нет глав, доступных для перевода: у тайтла нет страниц на языке перевода. Попробуйте сменить MANGADEX_LANG в .env.';
    if (onlyExternal) {
      empty.hidden = false;
      empty.textContent = 'У этого тайтла на MangaDex есть только внешние ссылки (официальные издания) — перевести такие главы нельзя.';
    }
    chapters.forEach((ch, i) => list.append(mdChapterRow(title, ch, i)));
  } catch (err) {
    list.replaceChildren();
    empty.hidden = false;
    empty.textContent = err.message;
  }
}

function mdChapterRow(title, ch, i) {
  const li = document.createElement('li');
  li.className = 'chapter';

  const num = document.createElement('span');
  num.className = 'chapter__num num';
  num.textContent = ch.number || String(i + 1).padStart(2, '0');

  const name = document.createElement('span');
  name.className = 'chapter__name';
  name.textContent = chapterLabel(ch);

  const badge = document.createElement('span');
  badge.className = 'chapter__status';

  const actions = document.createElement('span');
  actions.className = 'chapter__actions';

  const translateBtn = document.createElement('button');
  translateBtn.type = 'button';
  translateBtn.className = 'btn btn--accent btn--small';

  const stopBtn = document.createElement('button');
  stopBtn.type = 'button';
  stopBtn.className = 'btn btn--ghost btn--small';
  stopBtn.textContent = 'Стоп';
  stopBtn.hidden = true;

  const readBtn = document.createElement('button');
  readBtn.type = 'button';
  readBtn.className = 'btn btn--ghost btn--small';
  readBtn.textContent = 'Читать';

  const delBtn = document.createElement('button');
  delBtn.type = 'button';
  delBtn.className = 'btn btn--ghost btn--small btn--danger';
  delBtn.textContent = 'Удалить';
  delBtn.hidden = true;

  const pdfBtn = document.createElement('button');
  pdfBtn.type = 'button';
  pdfBtn.className = 'btn btn--ghost btn--small';
  pdfBtn.textContent = 'Скачать PDF';
  pdfBtn.hidden = true;

  const openLink = document.createElement('a');
  openLink.className = 'btn btn--ghost btn--small';
  openLink.textContent = 'Открыть';
  openLink.target = '_blank';
  openLink.rel = 'noopener';
  openLink.hidden = true;

  const refs = {
    title, ch, badge, translateBtn, stopBtn, readBtn, delBtn, pdfBtn, openLink,
    timer: null, pdfTimer: null,
  };
  translateBtn.addEventListener('click', () => startChapter(refs));
  stopBtn.addEventListener('click', () => stopChapter(refs));
  readBtn.addEventListener('click', () => openReader(title.id, ch));
  delBtn.addEventListener('click', () => deleteChapter(refs));
  pdfBtn.addEventListener('click', () => downloadPdf(refs));

  actions.append(translateBtn, stopBtn, readBtn, delBtn, pdfBtn, openLink);
  li.append(num, name, badge, actions);
  paintChapterRow(refs);
  // A chapter translated in an earlier visit must keep counting after the
  // title view is reopened: the row starts polling by itself.
  if (ch.status === 'translating') pollChapter(refs);
  return li;
}

function chapterLabel(ch) {
  if (ch.number && ch.title) return `Глава ${ch.number} — ${ch.title}`;
  if (ch.number) return `Глава ${ch.number}`;
  return ch.title || 'Без номера';
}

function paintChapterRow(refs) {
  const { ch, badge, translateBtn, stopBtn, readBtn, delBtn, pdfBtn, openLink } = refs;
  const done = ch.translated_pages || 0;
  const total = ch.total_pages || ch.pages || 0;
  const busy = ch.status === 'translating';

  // A chapter that only exists as an external link (Manga Plus etc.) cannot be
  // downloaded, so it gets an "open" link instead of translation controls.
  if (ch.external) {
    badge.dataset.state = 'new';
    badge.textContent = 'внешняя ссылка';
    badge.title = ch.external_url || '';
    translateBtn.hidden = true;
    stopBtn.hidden = true;
    readBtn.hidden = true;
    delBtn.hidden = true;
    pdfBtn.hidden = true;
    openLink.hidden = !ch.external_url;
    if (ch.external_url) openLink.href = ch.external_url;
    return;
  }
  openLink.hidden = true;
  translateBtn.hidden = false;
  readBtn.hidden = false;

  stopBtn.hidden = !busy;
  delBtn.hidden = !ch.local_id;
  const complete = ch.status === 'translated' && total > 0 && done >= total;
  pdfBtn.hidden = !complete || !!refs.pdfTimer;

  if (busy) {
    badge.dataset.state = 'busy';
    badge.textContent = `перевод ${done}/${total || '…'}`;
    translateBtn.textContent = `${done}/${total || '…'}`;
    translateBtn.disabled = true;
    readBtn.disabled = done === 0 || !ch.local_id;
  } else if (ch.status === 'translated') {
    badge.dataset.state = 'done';
    badge.textContent = 'переведена';
    translateBtn.textContent = 'Обновить';
    translateBtn.disabled = false;
    readBtn.disabled = !ch.local_id;
  } else if (ch.status === 'error') {
    badge.dataset.state = 'error';
    badge.textContent = 'ошибка';
    badge.title = ch.error || '';
    translateBtn.textContent = 'Повторить';
    translateBtn.disabled = false;
    readBtn.disabled = done === 0 || !ch.local_id;
  } else {
    badge.dataset.state = 'new';
    badge.textContent = done > 0 ? `перевод ${done}/${total || '…'}` : 'не переведена';
    translateBtn.textContent = done > 0 ? 'Продолжить' : 'Перевести';
    translateBtn.disabled = false;
    readBtn.disabled = done === 0 || !ch.local_id;
  }
}

async function startChapter(refs) {
  const { title, ch, translateBtn } = refs;
  translateBtn.disabled = true;
  const name = ch.number ? `Глава ${ch.number}` : '';
  const force = ch.status === 'translated';
  const res = await fetch(`${API_BASE}/api/titles/${title.id}/md-chapters/${ch.id}/translate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, number: ch.number || '', language: ch.language || '', force }),
  });
  if (!res.ok) {
    showNotice(await errorText(res, 'Не удалось запустить перевод'));
    translateBtn.disabled = false;
    return;
  }
  const data = await res.json();
  ch.local_id = data.chapter_id;
  ch.status = 'translating';
  paintChapterRow(refs);
  pollChapter(refs);
}

async function stopChapter(refs) {
  const { title, ch, stopBtn } = refs;
  if (!ch.local_id) return;
  stopBtn.disabled = true;
  try {
    await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/stop`, { method: 'POST' });
  } finally {
    stopBtn.disabled = false;
  }
}

async function deleteChapter(refs) {
  const { title, ch } = refs;
  // A MangaDex chapter has no local id until it is translated; nothing to delete then.
  if (!ch.local_id) {
    showNotice('У этой главы нет сохранённого перевода — удалять нечего.');
    return;
  }
  if (!(await askConfirm({
    title: 'Удалить перевод?',
    text: `«${chapterLabel(ch)}» исчезнет из библиотеки, переведённые данные главы будут потеряны. Саму главу на MangaDex это не трогает.`,
  }))) return;
  try {
    const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(await errorText(res, 'Не удалось удалить главу'));
    ch.local_id = null;
    ch.status = 'new';
    ch.translated_pages = 0;
    paintChapterRow(refs);
    showNotice(`Перевод «${chapterLabel(ch)}» удалён.`);
  } catch (err) {
    showNotice(err.message);
  }
}

// ── PDF of a finished chapter ─────────────────────────────────────────────

async function downloadPdf(refs) {
  const { title, ch, pdfBtn } = refs;
  if (!ch.local_id || refs.pdfTimer) return;
  pdfBtn.disabled = true;
  pdfBtn.textContent = 'Готовлю PDF…';
  try {
    const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/pdf`, { method: 'POST' });
    if (!res.ok) throw new Error(await errorText(res, 'Не удалось создать PDF'));
    const { job_id: jobId } = await res.json();
    refs.pdfTimer = setInterval(async () => {
      try {
        const r = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/pdf/${jobId}`);
        if (!r.ok) return;
        const job = await r.json();
        if (job.status === 'building') {
          pdfBtn.textContent = `PDF ${job.done}/${job.total || '…'}`;
          return;
        }
        clearInterval(refs.pdfTimer);
        refs.pdfTimer = null;
        pdfBtn.disabled = false;
        if (job.status === 'error') {
          pdfBtn.textContent = 'Скачать PDF';
          showNotice(job.error || 'Не удалось создать PDF');
          return;
        }
        pdfBtn.textContent = 'Скачать PDF';
        const link = document.createElement('a');
        link.href = `${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/pdf/${jobId}/file`;
        link.download = job.filename || 'chapter.pdf';
        document.body.append(link);
        link.click();
        link.remove();
        showNotice('PDF готов — файл доступен 5 минут, затем удаляется.', 'info');
      } catch (err) {
        /* transient network error: keep polling */
      }
    }, 1200);
    chapterTimers.add(refs.pdfTimer);
  } catch (err) {
    pdfBtn.disabled = false;
    pdfBtn.textContent = 'Скачать PDF';
    showNotice(err.message);
  }
}

function pollChapter(refs) {
  const { title, ch } = refs;
  clearInterval(refs.timer);
  refs.timer = setInterval(async () => {
    if (!ch.local_id) return stopPoll(refs);
    try {
      const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/progress`);
      if (!res.ok) return;
      const p = await res.json();
      ch.status = p.status;
      ch.translated_pages = p.done;
      ch.total_pages = p.total;
      ch.error = p.error;
      paintChapterRow(refs);
      if (p.status !== 'translating') {
        stopPoll(refs);
        if (p.status === 'error') showNotice(`Глава ${ch.number}: ${p.error || 'ошибка перевода'}`);
      }
    } catch (err) {
      /* transient network error: keep polling */
    }
  }, 1500);
  chapterTimers.add(refs.timer);
}

function stopPoll(refs) {
  if (refs.timer) {
    clearInterval(refs.timer);
    chapterTimers.delete(refs.timer);
    refs.timer = null;
  }
}

// ── Reader ────────────────────────────────────────────────────────────────

let readerState = null;
const ZOOM_MAX = 6;
const ZOOM_STEP = 1.25;

function openReader(titleId, ch) {
  if (!ch.local_id) return;
  const total = ch.total_pages || ch.pages || 0;
  if (!total) return;
  readerState = { titleId, chapterId: ch.local_id, index: 0, total, label: chapterLabel(ch), zoom: 1 };
  reader.hidden = false;
  readerTitle.textContent = readerState.label;
  document.body.classList.add('reader-open');
  showReaderPage();
}

function showReaderPage() {
  if (!readerState) return;
  const { titleId, chapterId, index } = readerState;
  readerViewport.scrollTop = 0;
  readerViewport.scrollLeft = 0;
  readerImage.src = `${API_BASE}/api/titles/${titleId}/chapters/${chapterId}/pages/${index}/translated?t=${Date.now()}`;
  readerImage.alt = `Страница ${index + 1}`;
  readerCount.textContent = `${index + 1} / ${readerState.total}`;
  readerPrev.disabled = index === 0;
  readerNext.disabled = index >= readerState.total - 1;
  applyReaderZoom();
}

function applyReaderZoom() {
  if (!readerState) return;
  const nw = readerImage.naturalWidth;
  const nh = readerImage.naturalHeight;
  if (!nw || !nh) return;
  // Fit the page into the viewport, then multiply by the user zoom.
  const vw = readerViewport.clientWidth - 32;
  const vh = readerViewport.clientHeight - 32;
  const fit = Math.min(vw / nw, vh / nh);
  const scale = Math.max(0.01, fit * readerState.zoom);
  readerImage.style.maxWidth = 'none';
  readerImage.style.maxHeight = 'none';
  readerImage.style.width = `${Math.round(nw * scale)}px`;
  readerImage.style.height = 'auto';
  readerZoomPct.textContent = `${Math.round(readerState.zoom * 100)}%`;
  readerZoomOut.disabled = readerState.zoom <= 1.001;
  readerZoomIn.disabled = readerState.zoom >= ZOOM_MAX - 0.001;
  readerViewport.classList.toggle('is-zoomed', readerState.zoom > 1.001);
}

function setReaderZoom(next) {
  if (!readerState) return;
  const zoom = Math.min(ZOOM_MAX, Math.max(1, next));
  if (Math.abs(zoom - readerState.zoom) < 0.001) return;
  // Keep the point in the middle of the viewport under the cursor area.
  const cx = (readerViewport.scrollLeft + readerViewport.clientWidth / 2) / Math.max(1, readerViewport.scrollWidth);
  const cy = (readerViewport.scrollTop + readerViewport.clientHeight / 2) / Math.max(1, readerViewport.scrollHeight);
  readerState.zoom = zoom;
  applyReaderZoom();
  readerViewport.scrollLeft = cx * readerViewport.scrollWidth - readerViewport.clientWidth / 2;
  readerViewport.scrollTop = cy * readerViewport.scrollHeight - readerViewport.clientHeight / 2;
}

function closeReader() {
  reader.hidden = true;
  readerImage.removeAttribute('src');
  readerState = null;
  document.body.classList.remove('reader-open');
}

readerImage.addEventListener('load', applyReaderZoom);
readerImage.addEventListener('dblclick', () => {
  if (readerState) setReaderZoom(readerState.zoom > 1.001 ? 1 : 2.5);
});

readerZoomIn.addEventListener('click', () => readerState && setReaderZoom(readerState.zoom * ZOOM_STEP));
readerZoomOut.addEventListener('click', () => readerState && setReaderZoom(readerState.zoom / ZOOM_STEP));
readerZoomPct.addEventListener('click', () => readerState && setReaderZoom(1));

// Ctrl/⌘ + wheel zooms, a plain wheel scrolls the page.
readerViewport.addEventListener('wheel', (e) => {
  if (!readerState || !(e.ctrlKey || e.metaKey)) return;
  e.preventDefault();
  setReaderZoom(readerState.zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15));
}, { passive: false });

// Drag to pan while zoomed.
let panDrag = null;
readerViewport.addEventListener('pointerdown', (e) => {
  if (!readerState || readerState.zoom <= 1.001 || e.button !== 0) return;
  panDrag = { x: e.clientX, y: e.clientY, left: readerViewport.scrollLeft, top: readerViewport.scrollTop };
  readerViewport.setPointerCapture(e.pointerId);
  readerViewport.classList.add('is-panning');
});
readerViewport.addEventListener('pointermove', (e) => {
  if (!panDrag) return;
  readerViewport.scrollLeft = panDrag.left - (e.clientX - panDrag.x);
  readerViewport.scrollTop = panDrag.top - (e.clientY - panDrag.y);
});
function endPan(e) {
  if (!panDrag) return;
  panDrag = null;
  readerViewport.classList.remove('is-panning');
  if (readerViewport.hasPointerCapture?.(e.pointerId)) readerViewport.releasePointerCapture(e.pointerId);
}
readerViewport.addEventListener('pointerup', endPan);
readerViewport.addEventListener('pointercancel', endPan);

window.addEventListener('resize', () => {
  if (!reader.hidden) applyReaderZoom();
});

readerPrev.addEventListener('click', () => {
  if (readerState && readerState.index > 0) {
    readerState.index -= 1;
    showReaderPage();
  }
});

readerNext.addEventListener('click', () => {
  if (readerState && readerState.index < readerState.total - 1) {
    readerState.index += 1;
    showReaderPage();
  }
});

document.getElementById('readerClose').addEventListener('click', closeReader);

document.addEventListener('keydown', (e) => {
  if (!reader.hidden) {
    if (e.key === 'Escape') closeReader();
    if (e.key === 'ArrowLeft') readerPrev.click();
    if (e.key === 'ArrowRight') readerNext.click();
    if (e.key === '+' || e.key === '=') {
      e.preventDefault();
      if (readerState) setReaderZoom(readerState.zoom * ZOOM_STEP);
    }
    if (e.key === '-' || e.key === '_') {
      e.preventDefault();
      if (readerState) setReaderZoom(readerState.zoom / ZOOM_STEP);
    }
    if (e.key === '0') {
      e.preventDefault();
      if (readerState) setReaderZoom(1);
    }
  }
});

document.getElementById('backToLibrary').addEventListener('click', () => showView('library'));
document.getElementById('deleteTitleBtn').addEventListener('click', async (e) => {
  if (!currentTitle) return;
  const btn = e.currentTarget;
  if (!(await askConfirm({
    title: 'Удалить тайтл?',
    text: `«${currentTitle.name}» и все его главы будут удалены из библиотеки. Действие необратимо.`,
  }))) return;
  btn.disabled = true;
  try {
    const res = await fetch(`${API_BASE}/api/titles/${currentTitle.id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(await errorText(res, 'Не удалось удалить тайтл'));
    currentTitle = null;
    showView('library');
  } catch (err) {
    showNotice(err.message);
  } finally {
    btn.disabled = false;
  }
});

// ── Styled confirmation dialog ────────────────────────────────────────────

const confirmDialog = document.getElementById('confirmDialog');
const confirmTitleEl = document.getElementById('confirmTitle');
const confirmTextEl = document.getElementById('confirmText');
const confirmOkEl = document.getElementById('confirmOk');
const confirmCancelEl = document.getElementById('confirmCancel');
let confirmResolve = null;

function askConfirm({ title, text, okText = 'Удалить' }) {
  confirmTitleEl.textContent = title;
  confirmTextEl.textContent = text;
  confirmOkEl.textContent = okText;
  if (confirmDialog.open) confirmDialog.close();
  confirmDialog.returnValue = '';
  confirmDialog.showModal();
  return new Promise((resolve) => {
    confirmResolve = resolve;
  });
}

function settleConfirm(ok) {
  if (!confirmDialog.open) return;
  confirmDialog.returnValue = ok ? 'ok' : 'cancel';
  confirmDialog.close();
}

confirmOkEl.addEventListener('click', () => settleConfirm(true));
confirmCancelEl.addEventListener('click', () => settleConfirm(false));
// Esc / backdrop: returnValue stays empty, so this counts as "cancel".
confirmDialog.addEventListener('close', () => {
  const ok = confirmDialog.returnValue === 'ok';
  const resolve = confirmResolve;
  confirmResolve = null;
  if (resolve) resolve(ok);
});

// Dialog helpers
document.querySelectorAll('dialog [data-close]').forEach((btn) => {
  btn.addEventListener('click', () => btn.closest('dialog').close());
});

addTitleBtn.addEventListener('click', () => {
  titleForm.reset();
  titleDialog.showModal();
});

importBtn.addEventListener('click', () => {
  importForm.reset();
  importDialog.showModal();
});

importForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const url = new FormData(importForm).get('url');
  importDialog.close();
  showNotice('Импортирую тайтл с MangaDex…');
  try {
    const res = await fetch(`${API_BASE}/api/titles/import`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    if (!res.ok) throw new Error(await errorText(res, 'Не удалось импортировать тайтл'));
    const title = await res.json();
    showNotice('');
    await loadTitles();
    openTitle(title.id);
  } catch (err) {
    showNotice(err.message);
  }
});

titleForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const formData = new FormData(titleForm);
  const res = await fetch(`${API_BASE}/api/titles`, { method: 'POST', body: formData });
  if (!res.ok) {
    showNotice(await errorText(res, 'Не удалось создать тайтл'));
    return;
  }
  titleDialog.close();
  loadTitles();
});

document.getElementById('addChapterBtn').addEventListener('click', async () => {
  if (!currentTitle) return;
  chapterForm.reset();
  await fillProjectOptions();
  chapterDialog.showModal();
});

async function fillProjectOptions() {
  chapterProject.replaceChildren();
  const none = document.createElement('option');
  none.value = '';
  none.textContent = '— без проекта —';
  chapterProject.append(none);
  try {
    const res = await fetch(`${API_BASE}/api/projects`);
    const projects = await res.json();
    for (const p of projects) {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = `${p.title} · ${p.pages} стр.`;
      chapterProject.append(opt);
    }
  } catch (err) {
    console.error(err);
  }
}

chapterForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!currentTitle) return;
  const fd = new FormData(chapterForm);
  const res = await fetch(`${API_BASE}/api/titles/${currentTitle.id}/chapters`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: fd.get('name') || '', project_id: fd.get('project_id') || null }),
  });
  if (!res.ok) {
    showNotice(await errorText(res, 'Не удалось добавить главу'));
    return;
  }
  chapterDialog.close();
  openTitle(currentTitle.id);
});

// ── Boot ──────────────────────────────────────────────────────────────────

showView('lab');
