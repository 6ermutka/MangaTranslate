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
const chapterPages = document.getElementById('chapterPages');
const chapterScans = document.getElementById('chapterScans');
const chapterScanList = document.getElementById('chapterScanList');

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
let lastProject = null;  // { id, pages } of the last lab run, for the reader
const labActions = document.getElementById('labActions');
const labUsage = document.getElementById('labUsage');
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
    showNotice(t('err.imagesOnly'));
    return;
  }

  resetPipeline();
  setStageStatus(0, 'done');
  setStageMeta(0, t('stage.pages', { n: images.length }));

  try {
    showOriginal(await readAsDataURL(images[0]));

    const formData = new FormData();
    for (const f of images) formData.append('files', f);
    formData.append('title', '');
    formData.append('source_lang', 'auto'); // target language comes from the settings

    const createRes = await fetch(`${API_BASE}/api/projects`, { method: 'POST', body: formData });
    if (!createRes.ok) throw new Error(await errorText(createRes, t('err.createProject')));
    const project = await createRes.json();

    lastProject = { id: project.id, pages: project.pages.length, title: project.title };
    labActions.hidden = true;
    labUsage.textContent = '';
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
    if (!runRes.ok) throw new Error(await errorText(runRes, t('err.startRun')));

    run.started = true;
    setStageStatus(STAGE.detect, 'active');
  } catch (error) {
    console.error(error);
    showNotice(error.message || t('err.unknown'));
    finishRun(false);
  }
}

function watchPipeline(projectId) {
  const es = new EventSource(`${API_BASE}/api/projects/${projectId}/events`);
  run.es = es;
  run.timer = setTimeout(() => {
    showNotice(t('err.timeout'));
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
    if (data.type === 'usage' && data.usage) {
      labUsage.textContent = t('usage.project', {
        tokens: fmtTokens(data.usage.tokens), cost: fmtTokens(data.usage.cost),
      });
      return;
    }
    if (data.type === 'page') handlePage(data.page);
    if (data.type === 'project' && data.project && data.project.running === false && run.started) {
      if (run.completed.size + run.failed.size >= run.totalPages) finishRun(true);
      else finishRun(false);
    }
    if (data.type === 'error') {
      showNotice(data.message || t('err.processing'));
    }
  });

  es.addEventListener('error', () => {
    if (es.readyState === EventSource.CLOSED) {
      showNotice(t('err.connection'));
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
    setStageMeta(STAGE.detect, t('stage.regions', { n: regions.length }));
  }

  if (status === 'recognized') {
    setStageStatus(STAGE.recognize, 'done');
    setStageImage(STAGE.recognize, `/api/projects/${run.projectId}/pages/${index}/annotated`);
    setStageStatus(STAGE.clean, 'active');
    const regions = page.regions || [];
    const chars = regions.reduce((sum, r) => sum + (r.source ? r.source.length : 0), 0);
    run.chars += chars;
    statChars.textContent = run.chars;
    setStageMeta(STAGE.recognize, t('stage.fragments', { n: regions.filter((r) => r.source).length }));
  }

  if (status === 'cleaned') {
    setStageStatus(STAGE.clean, 'done');
    setStageImage(STAGE.clean, `/api/projects/${run.projectId}/pages/${index}/clean`);
    setStageStatus(STAGE.translate, 'active');
    setStageMeta(STAGE.clean, t('stage.ready'));
  }

  if (status === 'translated') {
    labActions.hidden = false;
    setStageStatus(STAGE.translate, 'done');
    setStageImage(STAGE.translate, `/api/projects/${run.projectId}/pages/${index}/translated?t=${Date.now()}`);
    statTime.textContent = ((Date.now() - run.startTime) / 1000).toFixed(1);
    setStageMeta(STAGE.translate, t('stage.ready'));
    run.completed.add(index);
    statPages.textContent = run.completed.size;
    checkFinished();
  }

  if (status === 'error') {
    showNotice(t('err.page', { n: index + 1, error: page.error || t('err.processing') }));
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
  labActions.hidden = true;
  labUsage.textContent = '';
}

function showOriginal(src) {
  stage0Frame.querySelectorAll(':scope > img').forEach((img) => img.remove());
  const img = new Image();
  img.alt = t('stage.altOriginal');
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
  img.alt = t('stage.alt');
  img.src = src;
  frame.replaceChildren(img);
}

const toast = document.getElementById('toast');
let toastTimer = null;

// The notice line lives in the lab; on other screens messages go to a toast.
function showNotice(text) {
  if (!VIEWS.lab.hidden) {
    notice.textContent = text;
    notice.hidden = !text;
    return;
  }
  clearTimeout(toastTimer);
  toast.textContent = text;
  toast.hidden = !text;
  if (text) toastTimer = setTimeout(() => { toast.hidden = true; }, 6000);
}

toast.addEventListener('click', () => { toast.hidden = true; });

function readAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = (e) => resolve(e.target.result);
    reader.onerror = () => reject(new Error(t('err.readFile')));
    reader.readAsDataURL(file);
  });
}

// FastAPI describes a bad request with `detail` as a list of field errors.
// Printed as is it shows up as "[object Object]", so flatten it to text.
function detailText(detail) {
  if (!detail) return '';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((e) => {
        const field = Array.isArray(e?.loc) ? e.loc.slice(1).join('.') : '';
        const msg = e?.msg || e?.type || '';
        return field ? `${field}: ${msg}` : msg;
      })
      .filter(Boolean)
      .join('; ');
  }
  return typeof detail === 'object' ? JSON.stringify(detail) : String(detail);
}

async function errorText(response, fallback) {
  try {
    const data = await response.json();
    return detailText(data.detail) || fallback;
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
    .toLocaleTimeString(uiLang === 'en' ? 'en-GB' : 'ru-RU', { hour12: false });

  const text = document.createElement('span');
  text.textContent = entry.text || '';

  line.append(time, text);

  const stick = logsBody.scrollTop + logsBody.clientHeight >= logsBody.scrollHeight - 24;
  logsBody.append(line);
  while (logsBody.childElementCount > MAX_LOG_LINES) logsBody.firstElementChild.remove();
  if (stick) logsBody.scrollTop = logsBody.scrollHeight;
}

logsClear.addEventListener('click', clearLogs);

document.getElementById('labOpenReader').addEventListener('click', () => {
  if (!lastProject) return;
  openReaderWith(projectSource(lastProject.id), lastProject.pages, lastProject.title);
});

// ── Fullscreen viewer ─────────────────────────────────────────────────────

document.querySelector('.pipeline__track').addEventListener('click', (e) => {
  const img = e.target.closest('.pipeline__frame img');
  if (img && img.src) openLightbox(img.src, img.alt);
});

function openLightbox(src, alt) {
  lightboxImage.src = src;
  lightboxImage.alt = alt || t('stage.alt');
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
    if (!res.ok) throw new Error(t('err.loadTitles'));
    renderTitles(await res.json());
  } catch (err) {
    console.error(err);
    titleEmpty.hidden = false;
    titleEmpty.textContent = t('err.loadTitles');
  }
}

function renderTitles(titles) {
  titleGrid.replaceChildren();
  titleEmpty.hidden = titles.length > 0;

  for (const item of titles) {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'title-card';
    card.addEventListener('click', () => openTitle(item.id));

    const cover = document.createElement('span');
    cover.className = 'title-card__cover';
    if (item.cover) {
      const img = new Image();
      img.src = `${API_BASE}/api/titles/${item.id}/cover`;
      img.alt = item.name;
      img.loading = 'lazy';
      cover.append(img);
    }

    const body = document.createElement('span');
    body.className = 'title-card__body';

    const name = document.createElement('span');
    name.className = 'title-card__name';
    name.textContent = item.name;

    const meta = document.createElement('span');
    meta.className = 'title-card__meta';
    meta.textContent = [item.author, t('library.chapters', { n: item.chapters })].filter(Boolean).join(' · ');

    body.append(name, meta);
    card.append(cover, body);
    titleGrid.append(card);
  }
}

async function openTitle(id) {
  try {
    const res = await fetch(`${API_BASE}/api/titles/${id}`);
    if (!res.ok) throw new Error(t('err.titleNotFound'));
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

  langBar.hidden = true;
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

      const pages = ch.pages || [];
      const done = pages.filter((p) => p.status === 'translated').length;
      const total = ch.total_pages || pages.length;

      if (pages.length) {
        const badge = document.createElement('span');
        badge.className = 'chapter__status';
        badge.dataset.state = ch.status === 'error' ? 'error' : ch.status === 'translated' ? 'done' : 'new';
        badge.textContent = ch.status === 'error' ? t('chapter.error')
          : ch.status === 'translating' ? t('chapter.progress', { done, total: total || '…' })
            : ch.status === 'translated' ? t('chapter.translated')
              : done > 0 ? t('chapter.progress', { done, total: total || '…' }) : t('chapter.new');
        li.append(badge);

        const translate = document.createElement('button');
        translate.type = 'button';
        translate.className = 'btn btn--accent btn--small';
        translate.disabled = ch.status === 'translating';
        translate.textContent = ch.status === 'translating' ? `${done}/${total || '…'}`
          : done > 0 ? t('chapter.continue') : t('chapter.translate');
        translate.addEventListener('click', async () => {
          translate.disabled = true;
          try {
            const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.id}/translate`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ force: ch.status === 'translated' }),
            });
            if (!res.ok) throw new Error(await errorText(res, t('err.startChapter')));
            openTitle(title.id);
          } catch (err) {
            showNotice(err.message);
            translate.disabled = false;
          }
        });
        actions.append(translate);

        const read = document.createElement('button');
        read.type = 'button';
        read.className = 'btn btn--ghost btn--small';
        read.textContent = t('chapter.read');
        read.disabled = done === 0;
        read.addEventListener('click', () => {
          openReaderWith(chapterSource(title.id, ch.id), total, ch.name, 0, title.id);
        });
        actions.append(read);
      }

      if (ch.project_id) {
        const open = document.createElement('a');
        open.className = 'btn btn--ghost btn--small';
        open.href = `${API_BASE}/api/projects/${ch.project_id}/pages/0/translated`;
        open.target = '_blank';
        open.rel = 'noopener';
        open.textContent = t('chapter.open');
        actions.append(open);
      }

      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'btn btn--ghost btn--small';
      del.textContent = t('chapter.delete');
      del.addEventListener('click', async () => {
        if (!(await askConfirm({
          title: t('chapter.confirmDelete'),
          text: t('chapter.confirmDeleteText', { name: ch.name }),
        }))) return;
        del.disabled = true;
        try {
          const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.id}`, { method: 'DELETE' });
          if (!res.ok) throw new Error(await errorText(res, t('err.deleteChapter')));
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

const langBar = document.getElementById('langBar');
const langChips = document.getElementById('langChips');
let mdRequest = 0; // drops answers that arrive after the user picked another language

async function renderMangaDexChapters(title, list, empty, { lang = null, refresh = false } = {}) {
  const request = ++mdRequest;
  list.replaceChildren();
  const loading = document.createElement('li');
  loading.className = 'chapter chapter--muted';
  loading.textContent = t('title.loading');
  list.append(loading);
  empty.hidden = true;

  try {
    const params = new URLSearchParams();
    if (lang) params.set('lang', lang);
    if (refresh) params.set('refresh', '1');
    const res = await fetch(`${API_BASE}/api/titles/${title.id}/md-chapters?${params}`);
    if (!res.ok) throw new Error(await errorText(res, t('err.mangadex')));
    const data = await res.json();
    if (request !== mdRequest) return;

    renderLangBar(title, data.languages, data.language);
    const chapters = data.chapters;
    list.replaceChildren();
    if (!chapters.length) {
      empty.hidden = false;
      empty.textContent = t('title.noMdChapters');
    } else if (chapters.every((ch) => ch.external)) {
      empty.hidden = false;
      empty.textContent = t('title.onlyExternal');
    }
    chapters.forEach((ch, i) => list.append(mdChapterRow(title, ch, i)));
  } catch (err) {
    if (request !== mdRequest) return;
    list.replaceChildren();
    empty.hidden = false;
    empty.textContent = err.message;
  }
}

function renderLangBar(title, languages, active) {
  langChips.replaceChildren();
  langBar.hidden = !languages.length;
  for (const lang of languages) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'langbar__chip';
    chip.setAttribute('role', 'radio');
    chip.setAttribute('aria-checked', lang.code === active ? 'true' : 'false');
    chip.dataset.external = lang.chapters ? 'false' : 'true';

    const name = document.createElement('span');
    name.textContent = langName(lang.code);
    const count = document.createElement('span');
    count.className = 'langbar__count num';
    count.textContent = lang.chapters ? String(lang.chapters) : t('title.externalCount');
    chip.append(name, count);
    chip.title = lang.code;

    chip.addEventListener('click', () => {
      if (lang.code === active) return;
      stopChapterTimers();
      renderMangaDexChapters(title, document.getElementById('chapterList'),
        document.getElementById('chapterEmpty'), { lang: lang.code });
    });
    langChips.append(chip);
  }
  langBar.dataset.lang = active;
}

document.getElementById('langRefresh').addEventListener('click', () => {
  if (!currentTitle || !currentTitle.mangadex_id) return;
  stopChapterTimers();
  renderMangaDexChapters(currentTitle, document.getElementById('chapterList'),
    document.getElementById('chapterEmpty'), { lang: langBar.dataset.lang || null, refresh: true });
});

function mdChapterRow(title, ch, i) {
  const li = document.createElement('li');
  li.className = 'chapter';

  const num = document.createElement('span');
  num.className = 'chapter__num num';
  num.textContent = ch.number || String(i + 1).padStart(2, '0');

  const name = document.createElement('span');
  name.className = 'chapter__name';
  const label = document.createElement('span');
  label.textContent = chapterLabel(ch);
  const sub = document.createElement('span');
  sub.className = 'chapter__sub';
  name.append(label, sub);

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
  stopBtn.textContent = t('chapter.stop');
  stopBtn.hidden = true;

  const readBtn = document.createElement('button');
  readBtn.type = 'button';
  readBtn.className = 'btn btn--ghost btn--small';
  readBtn.textContent = t('chapter.read');

  const delBtn = document.createElement('button');
  delBtn.type = 'button';
  delBtn.className = 'btn btn--ghost btn--small btn--danger';
  delBtn.textContent = t('chapter.delete');
  delBtn.hidden = true;

  const pdfBtn = document.createElement('button');
  pdfBtn.type = 'button';
  pdfBtn.className = 'btn btn--ghost btn--small';
  pdfBtn.textContent = t('chapter.pdf');
  pdfBtn.hidden = true;

  const openLink = document.createElement('a');
  openLink.className = 'btn btn--ghost btn--small';
  openLink.textContent = t('chapter.open');
  openLink.target = '_blank';
  openLink.rel = 'noopener';
  openLink.hidden = true;

  const refs = {
    title, ch, badge, sub, translateBtn, stopBtn, readBtn, delBtn, pdfBtn, openLink,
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
  if (ch.number && ch.title) return t('chapter.labelTitled', { n: ch.number, title: ch.title });
  if (ch.number) return t('chapter.label', { n: ch.number });
  return ch.title || t('chapter.noNumber');
}

function paintChapterRow(refs) {
  const { ch, badge, sub, translateBtn, stopBtn, readBtn, delBtn, pdfBtn, openLink } = refs;
  const details = [];
  const released = fmtDate(ch.publish_at);
  if (released) details.push(t('chapter.published', { date: released }));
  if (ch.group) details.push(t('chapter.group', { group: ch.group }));
  if (ch.local_id && ch.target_lang && (ch.translated_pages || ch.status === 'translating')) {
    details.push(t('chapter.translatedTo', { lang: langName(ch.target_lang) }));
  }
  if (ch.usage && ch.usage.tokens) {
    details.push(t('usage.chapter', { tokens: fmtTokens(ch.usage.tokens), cost: fmtTokens(ch.usage.cost) }));
  } else if (ch.estimate && ch.status !== 'translated' && !ch.external) {
    details.push(t('usage.estimate', { tokens: fmtTokens(ch.estimate.tokens), cost: fmtTokens(ch.estimate.cost) }));
  }
  sub.textContent = details.join(' · ');
  sub.hidden = !details.length;
  const done = ch.translated_pages || 0;
  const total = ch.total_pages || ch.pages || 0;
  const busy = ch.status === 'translating';

  // A chapter that only exists as an external link (Manga Plus etc.) cannot be
  // downloaded, so it gets an "open" link instead of translation controls.
  if (ch.external) {
    badge.dataset.state = 'new';
    badge.textContent = t('chapter.external');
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
    badge.textContent = t('chapter.progress', { done, total: total || '…' });
    translateBtn.textContent = `${done}/${total || '…'}`;
    translateBtn.disabled = true;
    readBtn.disabled = done === 0 || !ch.local_id;
  } else if (ch.status === 'translated') {
    badge.dataset.state = 'done';
    badge.textContent = t('chapter.translated');
    translateBtn.textContent = t('chapter.redo');
    translateBtn.disabled = false;
    readBtn.disabled = !ch.local_id;
  } else if (ch.status === 'error') {
    badge.dataset.state = 'error';
    badge.textContent = t('chapter.error');
    badge.title = ch.error || '';
    translateBtn.textContent = t('chapter.retry');
    translateBtn.disabled = false;
    readBtn.disabled = done === 0 || !ch.local_id;
  } else {
    badge.dataset.state = 'new';
    badge.textContent = done > 0 ? t('chapter.progress', { done, total: total || '…' }) : t('chapter.new');
    translateBtn.textContent = done > 0 ? t('chapter.continue') : t('chapter.translate');
    translateBtn.disabled = false;
    readBtn.disabled = done === 0 || !ch.local_id;
  }
}

async function startChapter(refs) {
  const { title, ch, translateBtn } = refs;
  const target = appSettings?.prefs.target_lang;
  const otherLang = ch.local_id && ch.target_lang && target && ch.target_lang !== target
    && (ch.translated_pages || 0) > 0;
  if (otherLang && !(await askConfirm({
    title: t('chapter.redoOtherLangTitle'),
    text: t('chapter.redoOtherLang', { from: langName(ch.target_lang), to: langName(target) }),
    okText: t('chapter.redoOk'),
  }))) return;
  translateBtn.disabled = true;
  const name = ch.number ? t('chapter.label', { n: ch.number }) : '';
  // `otherLang` is `null` for a chapter that was never translated (the `&&`
  // chain stops at `ch.local_id`): the API wants a real boolean.
  const force = ch.status === 'translated' || Boolean(otherLang);
  const res = await fetch(`${API_BASE}/api/titles/${title.id}/md-chapters/${ch.id}/translate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, number: ch.number || '', language: ch.language || '', force }),
  });
  if (!res.ok) {
    showNotice(await errorText(res, t('err.startChapter')));
    translateBtn.disabled = false;
    return;
  }
  const data = await res.json();
  ch.local_id = data.chapter_id;
  ch.status = 'translating';
  if (force || !ch.translated_pages) ch.target_lang = target || ch.target_lang;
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
    showNotice(t('chapter.nothingToDelete'));
    return;
  }
  if (!(await askConfirm({
    title: t('chapter.confirmDeleteTr'),
    text: t('chapter.confirmDeleteTrText', { name: chapterLabel(ch) }),
  }))) return;
  try {
    const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(await errorText(res, t('err.deleteChapter')));
    ch.local_id = null;
    ch.status = 'new';
    ch.translated_pages = 0;
    paintChapterRow(refs);
    showNotice(t('chapter.deleted', { name: chapterLabel(ch) }));
  } catch (err) {
    showNotice(err.message);
  }
}

// ── PDF of a finished chapter ─────────────────────────────────────────────

async function downloadPdf(refs) {
  const { title, ch, pdfBtn } = refs;
  if (!ch.local_id || refs.pdfTimer) return;
  pdfBtn.disabled = true;
  pdfBtn.textContent = t('chapter.pdfBuilding');
  try {
    const res = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/pdf`, { method: 'POST' });
    if (!res.ok) throw new Error(await errorText(res, t('err.pdf')));
    const { job_id: jobId } = await res.json();
    refs.pdfTimer = setInterval(async () => {
      try {
        const r = await fetch(`${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/pdf/${jobId}`);
        if (!r.ok) return;
        const job = await r.json();
        if (job.status === 'building') {
          pdfBtn.textContent = t('chapter.pdfProgress', { done: job.done, total: job.total || '…' });
          return;
        }
        clearInterval(refs.pdfTimer);
        refs.pdfTimer = null;
        pdfBtn.disabled = false;
        if (job.status === 'error') {
          pdfBtn.textContent = t('chapter.pdf');
          showNotice(job.error || t('err.pdf'));
          return;
        }
        pdfBtn.textContent = t('chapter.pdf');
        const link = document.createElement('a');
        link.href = `${API_BASE}/api/titles/${title.id}/chapters/${ch.local_id}/pdf/${jobId}/file`;
        link.download = job.filename || 'chapter.pdf';
        document.body.append(link);
        link.click();
        link.remove();
        showNotice(t('chapter.pdfReady'));
      } catch (err) {
        /* transient network error: keep polling */
      }
    }, 1200);
    chapterTimers.add(refs.pdfTimer);
  } catch (err) {
    pdfBtn.disabled = false;
    pdfBtn.textContent = t('chapter.pdf');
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
        if (p.status === 'error') showNotice(t('err.chapter', { n: ch.number, error: p.error || t('err.translation') }));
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
//
// One reader for chapters and lab projects. A "source" knows the URLs; the
// reader adds paging or a webtoon strip, zoom, the original for comparison,
// and editing of a bubble's translation.

let readerState = null;
const ZOOM_MAX = 6;
const ZOOM_STEP = 1.25;
const readerPage = document.getElementById('readerPage');
const readerBoxes = document.getElementById('readerBoxes');
const readerBadge = document.getElementById('readerBadge');
const readerStrip = document.getElementById('readerStrip');
const readerModeBtn = document.getElementById('readerMode');
const readerCompareBtn = document.getElementById('readerCompare');
const readerEditBtn = document.getElementById('readerEdit');
const regionEditor = document.getElementById('regionEditor');
const editorSource = document.getElementById('editorSource');
const editorText = document.getElementById('editorText');
const editorError = document.getElementById('editorError');
const editorSave = document.getElementById('editorSave');
const editorDelete = document.getElementById('editorDelete');
const readerAddBubble = document.getElementById('readerAddBubble');
const readerFont = document.getElementById('readerFont');
const readerFontWrap = document.getElementById('readerFontWrap');

// ── Font of the title's lettering ────────────────────────────────────────

let fontsLoaded = null;

async function loadFonts() {
  if (!fontsLoaded) {
    fontsLoaded = fetch(`${API_BASE}/api/titles/fonts`)
      .then((r) => (r.ok ? r.json() : []))
      .catch(() => []);
  }
  return fontsLoaded;
}

async function paintFontPicker(titleId) {
  const [fonts, title] = await Promise.all([
    loadFonts(),
    fetch(`${API_BASE}/api/titles/${titleId}`).then((r) => (r.ok ? r.json() : null)).catch(() => null),
  ]);
  if (readerState?.titleId !== titleId) return; // another title opened meanwhile
  readerFont.replaceChildren();
  const auto = document.createElement('option');
  auto.value = '';
  auto.textContent = t('reader.autoFont');
  readerFont.append(auto);
  for (const font of fonts) {
    const option = document.createElement('option');
    option.value = font.id;
    option.textContent = font.name;
    readerFont.append(option);
  }
  readerFont.value = title?.font || '';
}

readerFont.addEventListener('change', async () => {
  const s = readerState;
  if (!s?.titleId) return;
  try {
    const res = await fetch(`${API_BASE}/api/titles/${s.titleId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ font: readerFont.value }),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.editor')));
    s.version = Date.now();
    readerImage.src = pageSrc(s.index); // the whole title is re-lettered
  } catch (err) {
    showReaderNotice(err.message);
  }
});

function chapterSource(titleId, chapterId) {
  const base = `${API_BASE}/api/titles/${titleId}/chapters/${chapterId}/pages`;
  return {
    key: `chapter:${chapterId}`,
    page: (i, variant) => `${base}/${i}/${variant}`,
    regions: (i) => `${base}/${i}/regions`,
    region: (i, rid) => `${base}/${i}/regions/${rid}`,
  };
}

function projectSource(projectId) {
  const base = `${API_BASE}/api/projects/${projectId}/pages`;
  return {
    key: `project:${projectId}`,
    page: (i, variant) => `${base}/${i}/${variant}`,
    regions: (i) => `${base}/${i}/regions`,
    region: (i, rid) => `${base}/${i}/regions/${rid}`,
  };
}

function savedReaderMode() {
  try { return localStorage.getItem('reader_mode') === 'webtoon' ? 'webtoon' : 'paged'; } catch { return 'paged'; }
}

function openReader(titleId, ch) {
  if (!ch.local_id) return;
  const total = ch.total_pages || ch.pages || 0;
  if (!total) return;
  openReaderWith(chapterSource(titleId, ch.local_id), total, chapterLabel(ch), 0, titleId);
}

function openReaderWith(source, total, label, index = 0, titleId = null) {
  readerState = {
    source, total, label, index, zoom: 1, titleId,
    mode: savedReaderMode(), compare: false, edit: false, draw: false,
    regions: null, version: Date.now(), // version busts the cache after an edit
  };
  reader.hidden = false;
  readerTitle.textContent = label;
  readerFontWrap.hidden = !titleId;
  if (titleId) paintFontPicker(titleId);
  document.body.classList.add('reader-open');
  renderReaderMode();
}

function pageSrc(i) {
  const s = readerState;
  return `${s.source.page(i, s.compare ? 'original' : 'translated')}?v=${s.version}`;
}

function renderReaderMode() {
  const s = readerState;
  const webtoon = s.mode === 'webtoon';
  readerModeBtn.setAttribute('aria-pressed', webtoon ? 'true' : 'false');
  readerEditBtn.disabled = webtoon;
  readerEditBtn.title = webtoon ? t('reader.editPaged') : t('reader.editHint');
  if (webtoon && s.edit) setEdit(false);
  readerPage.hidden = webtoon;
  readerStrip.hidden = !webtoon;
  readerPrev.hidden = webtoon;
  readerNext.hidden = webtoon;
  if (webtoon) buildStrip();
  else {
    readerStrip.replaceChildren();
    showReaderPage();
  }
}

function showReaderPage() {
  if (!readerState) return;
  const { index } = readerState;
  readerViewport.scrollTop = 0;
  readerViewport.scrollLeft = 0;
  closeEditor();
  readerState.regions = null;
  readerImage.src = pageSrc(index);
  readerImage.alt = t('reader.page', { n: index + 1 });
  readerCount.textContent = `${index + 1} / ${readerState.total}`;
  readerPrev.disabled = index === 0;
  readerNext.disabled = index >= readerState.total - 1;
  readerBadge.hidden = !readerState.compare;
  applyReaderZoom();
  if (readerState.edit) loadRegions();
}

// ── Webtoon strip ──

let stripObserver = null;

function buildStrip() {
  const s = readerState;
  stripObserver?.disconnect();
  readerStrip.replaceChildren();
  stripObserver = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting && readerState) {
        readerState.index = Number(entry.target.dataset.index);
        readerCount.textContent = `${readerState.index + 1} / ${readerState.total}`;
      }
    }
  }, { root: readerViewport, rootMargin: '-45% 0px -45% 0px' });
  for (let i = 0; i < s.total; i++) {
    const img = new Image();
    img.className = 'reader__strip-image';
    img.loading = 'lazy';
    img.decoding = 'async';
    img.alt = t('reader.page', { n: i + 1 });
    img.dataset.index = String(i);
    img.src = pageSrc(i);
    readerStrip.append(img);
    stripObserver.observe(img);
  }
  applyReaderZoom();
  // Keep the page the reader was on.
  const current = readerStrip.children[s.index];
  if (current) requestAnimationFrame(() => current.scrollIntoView({ block: 'start' }));
  readerCount.textContent = `${s.index + 1} / ${s.total}`;
}

function refreshStripSources() {
  readerStrip.querySelectorAll('img').forEach((img) => { img.src = pageSrc(Number(img.dataset.index)); });
}

// ── Zoom ──

function applyReaderZoom() {
  if (!readerState) return;
  const zoom = readerState.zoom;
  readerZoomPct.textContent = `${Math.round(zoom * 100)}%`;
  readerZoomOut.disabled = zoom <= 1.001;
  readerZoomIn.disabled = zoom >= ZOOM_MAX - 0.001;
  readerViewport.classList.toggle('is-zoomed', zoom > 1.001);

  if (readerState.mode === 'webtoon') {
    // A strip fills a comfortable column; zoom widens it.
    const base = Math.min(readerViewport.clientWidth - 32, 820);
    readerStrip.style.width = `${Math.round(base * zoom)}px`;
    return;
  }
  const nw = readerImage.naturalWidth;
  const nh = readerImage.naturalHeight;
  if (!nw || !nh) return;
  // Fit the page into the viewport, then multiply by the user zoom.
  const vw = readerViewport.clientWidth - 32;
  const vh = readerViewport.clientHeight - 32;
  const fit = Math.min(vw / nw, vh / nh);
  const scale = Math.max(0.01, fit * zoom);
  readerImage.style.maxWidth = 'none';
  readerImage.style.maxHeight = 'none';
  readerImage.style.width = `${Math.round(nw * scale)}px`;
  readerImage.style.height = 'auto';
}

function setReaderZoom(next) {
  if (!readerState) return;
  const zoom = Math.min(ZOOM_MAX, Math.max(1, next));
  if (Math.abs(zoom - readerState.zoom) < 0.001) return;
  // Keep the point in the middle of the viewport where it was.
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
  stripObserver?.disconnect();
  readerStrip.replaceChildren();
  closeEditor();
  readerBoxes.hidden = true;
  readerState = null;
  document.body.classList.remove('reader-open');
}

readerImage.addEventListener('load', applyReaderZoom);
readerImage.addEventListener('dblclick', () => {
  if (readerState && !readerState.edit) setReaderZoom(readerState.zoom > 1.001 ? 1 : 2.5);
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

// Drag to pan while zoomed (not while editing: clicks pick bubbles then).
let panDrag = null;
readerViewport.addEventListener('pointerdown', (e) => {
  if (!readerState || readerState.edit || readerState.zoom <= 1.001 || e.button !== 0) return;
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

function goToPage(index) {
  if (!readerState || index < 0 || index >= readerState.total) return;
  readerState.index = index;
  if (readerState.mode === 'webtoon') readerStrip.children[index]?.scrollIntoView({ block: 'start' });
  else showReaderPage();
}

readerPrev.addEventListener('click', () => readerState && goToPage(readerState.index - 1));
readerNext.addEventListener('click', () => readerState && goToPage(readerState.index + 1));
document.getElementById('readerClose').addEventListener('click', closeReader);

// ── Modes: webtoon strip, original for comparison ──

function toggleMode() {
  if (!readerState) return;
  readerState.mode = readerState.mode === 'webtoon' ? 'paged' : 'webtoon';
  readerState.zoom = 1;
  try { localStorage.setItem('reader_mode', readerState.mode); } catch { /* ignore */ }
  renderReaderMode();
}

function setCompare(on) {
  if (!readerState || readerState.compare === on) return;
  readerState.compare = on;
  readerCompareBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
  if (readerState.mode === 'webtoon') {
    refreshStripSources();
  } else {
    readerImage.src = pageSrc(readerState.index);
    readerBadge.hidden = !on;
  }
}

readerModeBtn.addEventListener('click', toggleMode);
readerCompareBtn.addEventListener('click', () => readerState && setCompare(!readerState.compare));

// ── Editing a bubble ──

function setEdit(on) {
  if (!readerState) return;
  readerState.edit = on;
  readerEditBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
  readerViewport.classList.toggle('is-editing', on);
  readerAddBubble.hidden = !on;
  if (on) {
    setReaderZoom(1);
    loadRegions();
  } else {
    setDrawing(false);
    readerBoxes.hidden = true;
    closeEditor();
  }
}

readerEditBtn.addEventListener('click', () => {
  if (!readerState) return;
  if (readerState.mode === 'webtoon') return;
  setEdit(!readerState.edit);
});

async function loadRegions() {
  const s = readerState;
  const index = s.index;
  readerBoxes.replaceChildren();
  readerBoxes.hidden = true;
  try {
    const res = await fetch(s.source.regions(index));
    if (!res.ok) throw new Error(await errorText(res, t('err.editor')));
    const data = await res.json();
    if (readerState !== s || s.index !== index || !s.edit) return;
    s.regions = data;
    drawBoxes();
  } catch (err) {
    showReaderNotice(err.message);
  }
}

// ── Editing a bubble ─────────────────────────────────────────────────────

let editing = null; // { region, box }

const HANDLE_DIRS = {
  nw: [0, 0], n: [0.5, 0], ne: [1, 0], e: [1, 0.5],
  se: [1, 1], s: [0.5, 1], sw: [0, 1], w: [0, 0.5],
};

function pageMetrics() {
  const rect = readerImage.getBoundingClientRect();
  const data = readerState?.regions;
  const w = data?.width || readerImage.naturalWidth;
  const h = data?.height || readerImage.naturalHeight;
  return { rect, w, h };
}

function toPage(clientX, clientY) {
  const { rect, w, h } = pageMetrics();
  return {
    x: ((clientX - rect.left) / rect.width) * w,
    y: ((clientY - rect.top) / rect.height) * h,
  };
}

function setBoxRect(el, box, w, h) {
  el.style.left = `${(box[0] / w) * 100}%`;
  el.style.top = `${(box[1] / h) * 100}%`;
  el.style.width = `${((box[2] - box[0]) / w) * 100}%`;
  el.style.height = `${((box[3] - box[1]) / h) * 100}%`;
}

function drawBoxes() {
  const s = readerState;
  const data = s.regions;
  readerBoxes.replaceChildren();
  if (!data) return;
  const w = data.width || readerImage.naturalWidth;
  const h = data.height || readerImage.naturalHeight;
  const editable = data.regions.filter((r) => (r.source || r.translation));
  if (!w || !h) {
    readerBoxes.hidden = true;
    return;
  }
  if (!editable.length) {
    showReaderNotice(t('editor.noRegions'));
    // The overlay stays up so a bubble can still be drawn by hand.
    readerBoxes.hidden = false;
    return;
  }
  for (const r of editable) {
    const box = document.createElement('button');
    box.type = 'button';
    box.className = 'reader__box';
    setBoxRect(box, r.bubble || r.box, w, h);
    box.style.transform = `rotate(${r.rotation || 0}deg)`;
    box.title = r.translation || r.source;
    box.addEventListener('click', (e) => {
      e.stopPropagation();
      openEditor(r, box);
    });
    box.dataset.rid = String(r.id);
    readerBoxes.append(box);
  }
  readerBoxes.hidden = false;
  if (editing) {
    const again = readerBoxes.querySelector(`.reader__box[data-rid="${editing.region.id}"]`);
    if (again) activateBox(again, editing.region);
    else closeEditor();
  }
}

function activateBox(box, region) {
  readerBoxes.querySelectorAll('.reader__box').forEach((el) => el.classList.remove('is-active'));
  box.classList.add('is-active');
  box.replaceChildren();
  for (const dir of Object.keys(HANDLE_DIRS)) {
    const handle = document.createElement('span');
    handle.className = 'reader__handle';
    handle.dataset.dir = dir;
    handle.style.left = `${HANDLE_DIRS[dir][0] * 100}%`;
    handle.style.top = `${HANDLE_DIRS[dir][1] * 100}%`;
    handle.addEventListener('pointerdown', (e) => startResize(e, box, region, dir));
    box.append(handle);
  }
  const turn = document.createElement('span');
  turn.className = 'reader__handle reader__handle--rotate';
  turn.title = t('editor.rotated', { deg: Math.round(region.rotation || 0) });
  turn.addEventListener('pointerdown', (e) => startRotate(e, box, region));
  box.append(turn);
  editing = { region, box };
}

async function saveGeometry(region, patch) {
  const s = readerState;
  if (!s) return;
  try {
    const res = await fetch(s.source.region(s.index, region.id), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.editor')));
    Object.assign(region, await res.json());
    s.version = Date.now();
    readerImage.src = pageSrc(s.index); // the page is redrawn with the new text
  } catch (err) {
    showReaderNotice(err.message);
  }
}

function startResize(e, boxEl, region, dir) {
  e.preventDefault();
  e.stopPropagation();
  const { w, h } = pageMetrics();
  const start = toPage(e.clientX, e.clientY);
  const orig = [...(region.bubble || region.box)];
  const angle = ((region.rotation || 0) * Math.PI) / 180;
  const cos = Math.cos(angle), sin = Math.sin(angle);
  const minSide = 12;
  let rect = orig;

  const anchor = (b) => {
    const [x1, y1, x2, y2] = b;
    const ax = dir.includes('w') ? x2 : x1;
    const ay = dir.includes('n') ? y2 : y1;
    return { x: dir.includes('e') || dir.includes('w') ? ax : (x1 + x2) / 2,
             y: dir.includes('n') || dir.includes('s') ? ay : (y1 + y2) / 2 };
  };
  const q = anchor(orig);

  const move = (ev) => {
    const p = toPage(ev.clientX, ev.clientY);
    const dx = p.x - start.x, dy = p.y - start.y;
    // Pointer delta in the box's own (rotated) frame.
    const lx = dx * cos + dy * sin;
    const ly = -dx * sin + dy * cos;
    let [x1, y1, x2, y2] = orig;
    if (dir.includes('w')) x1 = Math.min(orig[2] - minSide, orig[0] + lx);
    if (dir.includes('e')) x2 = Math.max(orig[0] + minSide, orig[2] + lx);
    if (dir.includes('n')) y1 = Math.min(orig[3] - minSide, orig[1] + ly);
    if (dir.includes('s')) y2 = Math.max(orig[1] + minSide, orig[3] + ly);
    rect = [x1, y1, x2, y2];
    // Turning happens about the centre, so keep the anchored corner still.
    if (angle) {
      const c0 = { x: (orig[0] + orig[2]) / 2, y: (orig[1] + orig[3]) / 2 };
      const c1 = { x: (x1 + x2) / 2, y: (y1 + y2) / 2 };
      const rot = (p, c) => ({
        x: c.x + (p.x - c.x) * cos - (p.y - c.y) * sin,
        y: c.y + (p.x - c.x) * sin + (p.y - c.y) * cos,
      });
      const s0 = rot(q, c0), s1 = rot(q, c1);
      const tx = s0.x - s1.x, ty = s0.y - s1.y;
      rect = [x1 + tx, y1 + ty, x2 + tx, y2 + ty];
    }
    setBoxRect(boxEl, rect, w, h);
  };

  const up = () => {
    window.removeEventListener('pointermove', move);
    window.removeEventListener('pointerup', up);
    const rounded = rect.map((v) => Math.round(v));
    const field = region.bubble ? 'bubble' : 'box';
    region[field] = rounded;
    saveGeometry(region, { [field]: rounded });
  };

  window.addEventListener('pointermove', move);
  window.addEventListener('pointerup', up, { once: true });
}

function startRotate(e, boxEl, region) {
  e.preventDefault();
  e.stopPropagation();
  const { w, h } = pageMetrics();
  const b = region.bubble || region.box;
  const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2;
  let angle = region.rotation || 0;

  const move = (ev) => {
    const p = toPage(ev.clientX, ev.clientY);
    angle = Math.round((Math.atan2(p.y - cy, p.x - cx) * 180) / Math.PI + 90);
    if (angle < 0) angle += 360;
    region.rotation = angle % 360;
    boxEl.style.transform = `rotate(${region.rotation}deg)`;
    const handle = boxEl.querySelector('.reader__handle--rotate');
    if (handle) handle.title = t('editor.rotated', { deg: region.rotation });
    boxEl.style.setProperty('--deg', region.rotation);
    showReaderNotice(t('editor.rotated', { deg: region.rotation }));
  };

  const up = () => {
    window.removeEventListener('pointermove', move);
    window.removeEventListener('pointerup', up);
    saveGeometry(region, { rotation: region.rotation });
  };

  window.addEventListener('pointermove', move);
  window.addEventListener('pointerup', up, { once: true });
}

function openEditor(region, box) {
  activateBox(box, region);
  editorSource.value = region.source || '';
  editorText.value = region.translation || '';
  editorError.hidden = true;
  editorDelete.hidden = !region.id;
  regionEditor.hidden = false;
  editorText.focus();
  editorText.select();
}

function closeEditor() {
  editing = null;
  regionEditor.hidden = true;
  readerBoxes.querySelectorAll('.reader__box').forEach((el) => {
    el.classList.remove('is-active');
    el.replaceChildren();
  });
}

document.getElementById('editorClose').addEventListener('click', closeEditor);

// ── Drawing a new bubble ─────────────────────────────────────────────────

let drawing = null; // { x, y, draft }

function startDrawing(e) {
  if (!readerState?.draw || !readerState.regions) return;
  if (e.target !== readerBoxes && e.target !== readerPage) return;
  e.preventDefault();
  const start = toPage(e.clientX, e.clientY);
  const draft = document.createElement('div');
  draft.className = 'reader__draft';
  readerBoxes.append(draft);
  drawing = { start, draft, end: start };
  draft.style.left = `${(start.x / readerState.regions.width) * 100}%`;
  draft.style.top = `${(start.y / readerState.regions.height) * 100}%`;
}

function moveDrawing(e) {
  if (!drawing) return;
  const p = toPage(e.clientX, e.clientY);
  const { width: w, height: h } = readerState.regions;
  const x1 = Math.min(drawing.start.x, p.x), x2 = Math.max(drawing.start.x, p.x);
  const y1 = Math.min(drawing.start.y, p.y), y2 = Math.max(drawing.start.y, p.y);
  drawing.end = { x1, y1, x2, y2 };
  drawing.draft.style.left = `${(x1 / w) * 100}%`;
  drawing.draft.style.top = `${(y1 / h) * 100}%`;
  drawing.draft.style.width = `${((x2 - x1) / w) * 100}%`;
  drawing.draft.style.height = `${((y2 - y1) / h) * 100}%`;
}

async function finishDrawing() {
  if (!drawing) return;
  const { end, draft } = drawing;
  drawing = null;
  draft.remove();
  setDrawing(false);
  if (!end || end.x2 - end.x1 < 12 || end.y2 - end.y1 < 12) return;
  const s = readerState;
  const box = [end.x1, end.y1, end.x2, end.y2].map((v) => Math.round(v));
  try {
    const res = await fetch(s.source.regions(s.index), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ box }),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.drawBubble')));
    const created = await res.json();
    s.version = Date.now();
    await loadRegions();
    const el = readerBoxes.querySelector(`.reader__box[data-rid="${created.id}"]`);
    if (el) openEditor(created, el);
    showReaderNotice(t('editor.added'));
  } catch (err) {
    showReaderNotice(err.message);
  }
}

function setDrawing(on) {
  if (!readerState) return;
  readerState.draw = on;
  readerBoxes.classList.toggle('is-drawing', on);
  readerBoxes.querySelectorAll('.reader__box').forEach((el) => {
    el.style.pointerEvents = on ? 'none' : '';
  });
  if (on) {
    regionEditor.hidden = true;
    showReaderNotice(t('editor.drawHint'));
  }
}

readerBoxes.addEventListener('pointerdown', startDrawing);
window.addEventListener('pointermove', moveDrawing);
window.addEventListener('pointerup', finishDrawing);

readerAddBubble.addEventListener('click', () => {
  if (!readerState?.edit) setEdit(true);
  setDrawing(true);
});

document.getElementById('editorDelete').addEventListener('click', async () => {
  if (!editing || !readerState) return;
  const s = readerState;
  const { region } = editing;
  try {
    const res = await fetch(`${s.source.regions(s.index)}/${region.id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(await errorText(res, t('err.editor')));
    closeEditor();
    s.version = Date.now();
    await loadRegions();
    readerImage.src = pageSrc(s.index);
    showReaderNotice(t('editor.deleted'));
  } catch (err) {
    showReaderNotice(err.message);
  }
});

regionEditor.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!editing || !readerState) return;
  const { region } = editing;
  const s = readerState;
  editorSave.disabled = true;
  try {
    const res = await fetch(s.source.region(s.index, region.id), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ translation: editorText.value }),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.editor')));
    const saved = await res.json();
    Object.assign(region, saved);
    closeEditor();
    s.version = Date.now();
    if (s.compare) setCompare(false);
    readerImage.src = pageSrc(s.index); // the page is redrawn with the new text
    showReaderNotice(t('editor.saved'));
  } catch (err) {
    editorError.hidden = false;
    editorError.textContent = err.message;
  } finally {
    editorSave.disabled = false;
  }
});

editorText.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    regionEditor.requestSubmit();
  }
  if (e.key === 'Escape') {
    e.preventDefault();
    e.stopPropagation();
    closeEditor();
  }
});

// The toast sits above the reader, so it doubles as the reader's notice line.
function showReaderNotice(text) {
  clearTimeout(toastTimer);
  toast.textContent = text;
  toast.hidden = !text;
  if (text) toastTimer = setTimeout(() => { toast.hidden = true; }, 3000);
}

// ── Keyboard ──

document.addEventListener('keydown', (e) => {
  if (reader.hidden || !readerState) return;
  const typing = e.target.closest?.('textarea, input');
  if (typing) return;
  if (e.key === 'Escape') {
    if (readerState.draw) setDrawing(false);
    else if (editing) closeEditor();
    else if (readerState.edit) setEdit(false);
    else closeReader();
    return;
  }
  if (e.key === 'ArrowLeft') readerPrev.click();
  if (e.key === 'ArrowRight') readerNext.click();
  if (e.key === '+' || e.key === '=') {
    e.preventDefault();
    setReaderZoom(readerState.zoom * ZOOM_STEP);
  }
  if (e.key === '-' || e.key === '_') {
    e.preventDefault();
    setReaderZoom(readerState.zoom / ZOOM_STEP);
  }
  if (e.key === '0') {
    e.preventDefault();
    setReaderZoom(1);
  }
  const key = e.key.toLowerCase();
  if ((key === 'o' || key === 'щ') && !e.repeat) setCompare(true); // hold to peek at the original
  if ((key === 'w' || key === 'ц') && !e.repeat) toggleMode();
  if ((key === 'e' || key === 'у') && !e.repeat && readerState.mode === 'paged') setEdit(!readerState.edit);
});

document.addEventListener('keyup', (e) => {
  const key = e.key.toLowerCase();
  if (!reader.hidden && readerState && (key === 'o' || key === 'щ')) setCompare(false);
});

document.getElementById('backToLibrary').addEventListener('click', () => showView('library'));
document.getElementById('deleteTitleBtn').addEventListener('click', async (e) => {
  if (!currentTitle) return;
  const btn = e.currentTarget;
  if (!(await askConfirm({
    title: t('title.confirmDelete'),
    text: t('title.confirmDeleteText', { name: currentTitle.name }),
  }))) return;
  btn.disabled = true;
  try {
    const res = await fetch(`${API_BASE}/api/titles/${currentTitle.id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(await errorText(res, t('err.deleteTitle')));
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

function askConfirm({ title, text, okText = null }) {
  confirmTitleEl.textContent = title;
  confirmTextEl.textContent = text;
  confirmOkEl.textContent = okText || t('common.delete');
  // Deleting is red; any other confirmation is the regular accent button.
  confirmOkEl.classList.toggle('btn--danger', !okText);
  confirmOkEl.classList.toggle('btn--accent', !!okText);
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
  showNotice(t('import.progress'));
  try {
    const res = await fetch(`${API_BASE}/api/titles/import`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.import')));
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
    showNotice(await errorText(res, t('err.createTitle')));
    return;
  }
  titleDialog.close();
  loadTitles();
});

document.getElementById('addChapterBtn').addEventListener('click', async () => {
  if (!currentTitle) return;
  chapterForm.reset();
  renderScanInputs(1);
  await fillProjectOptions();
  chapterDialog.showModal();
});

// One upload field per page: the count decides how many appear below it.
function renderScanInputs(count) {
  const n = Math.max(1, Math.min(300, Number(count) || 1));
  chapterScanList.replaceChildren();
  chapterScans.hidden = false;
  for (let i = 0; i < n; i++) {
    const row = document.createElement('label');
    row.className = 'chapter-uploads__row';
    const name = document.createElement('span');
    name.textContent = t('chapterForm.pageN', { n: i + 1 });
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/png,image/jpeg,image/webp';
    input.name = `page-${i}`;
    input.dataset.index = String(i);
    input.addEventListener('change', () => {
      row.classList.toggle('is-set', !!input.files?.length);
    });
    row.append(name, input);
    chapterScanList.append(row);
  }
}

chapterPages.addEventListener('input', () => renderScanInputs(chapterPages.value));

function scanFiles() {
  return [...chapterScanList.querySelectorAll('input[type="file"]')]
    .sort((a, b) => Number(a.dataset.index) - Number(b.dataset.index));
}

chapterForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!currentTitle) return;
  const fd = new FormData(chapterForm);
  const files = scanFiles();
  const filled = files.filter((input) => input.files?.length);
  const submit = chapterForm.querySelector('button[type="submit"]');

  try {
    if (filled.length) {
      // Scans uploaded by hand: they become a normal chapter of the title.
      if (files.some((input) => !input.files?.length)) {
        showNotice(t('chapterForm.needPages'));
        return;
      }
      const body = new FormData();
      body.append('name', fd.get('name') || '');
      body.append('number', (fd.get('name') || '').match(/\d+/)?.[0] || '');
      for (const input of files) body.append('files', input.files[0], input.files[0].name);
      submit.disabled = true;
      submit.textContent = t('chapterForm.uploading', { done: 0, total: files.length });
      const res = await fetch(`${API_BASE}/api/titles/${currentTitle.id}/chapters/upload`, {
        method: 'POST',
        body,
      });
      if (!res.ok) throw new Error(await errorText(res, t('err.uploadChapter')));
      chapterDialog.close();
      await openTitle(currentTitle.id);
      return;
    }

    const res = await fetch(`${API_BASE}/api/titles/${currentTitle.id}/chapters`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: fd.get('name') || '', project_id: fd.get('project_id') || null }),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.addChapter')));
    chapterDialog.close();
    openTitle(currentTitle.id);
  } catch (err) {
    showNotice(err.message);
  } finally {
    if (submit) {
      submit.disabled = false;
      submit.textContent = t('common.add');
    }
  }
});

async function fillProjectOptions() {
  chapterProject.replaceChildren();
  const none = document.createElement('option');
  none.value = '';
  none.textContent = t('chapterForm.noProject');
  chapterProject.append(none);
  try {
    const res = await fetch(`${API_BASE}/api/projects`);
    const projects = await res.json();
    for (const p of projects) {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = t('chapterForm.pages', { title: p.title, n: p.pages });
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
    showNotice(await errorText(res, t('err.addChapter')));
    return;
  }
  chapterDialog.close();
  openTitle(currentTitle.id);
});

// ── Glossary and characters of a title ───────────────────────────────────

const memoryDialog = document.getElementById('memoryDialog');
const memoryForm = document.getElementById('memoryForm');
const glossaryText = document.getElementById('glossaryText');
const peopleList = document.getElementById('peopleList');
const memoryError = document.getElementById('memoryError');
const GENDERS = ['unknown', 'female', 'male', 'neutral'];

function personRow(person = { name: '', gender: 'unknown', notes: '' }) {
  const row = document.createElement('div');
  row.className = 'person';

  const name = document.createElement('input');
  name.type = 'text';
  name.className = 'person__name';
  name.maxLength = 100;
  name.placeholder = t('memory.name');
  name.value = person.name;

  const gender = document.createElement('select');
  gender.className = 'person__gender';
  for (const g of GENDERS) {
    const opt = document.createElement('option');
    opt.value = g;
    opt.textContent = t(`gender.${g}`);
    opt.selected = g === person.gender;
    gender.append(opt);
  }

  const notes = document.createElement('input');
  notes.type = 'text';
  notes.className = 'person__notes';
  notes.maxLength = 300;
  notes.placeholder = t('memory.notes');
  notes.value = person.notes || '';

  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'person__remove';
  remove.textContent = '×';
  remove.title = t('memory.remove');
  remove.setAttribute('aria-label', t('memory.remove'));
  remove.addEventListener('click', () => {
    row.remove();
    paintPeopleEmpty();
  });

  row.append(name, gender, notes, remove);
  return row;
}

function paintPeopleEmpty() {
  const hint = peopleList.querySelector('.people__empty');
  const hasRows = peopleList.querySelector('.person');
  if (!hasRows && !hint) {
    const empty = document.createElement('p');
    empty.className = 'people__empty field__hint';
    empty.textContent = t('memory.empty');
    peopleList.append(empty);
  } else if (hasRows && hint) {
    hint.remove();
  }
}

function parseGlossary(text) {
  const out = {};
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const at = line.search(/\s*(=|→|->)\s*/);
    if (at <= 0) throw new Error(t('memory.badLine', { n: i + 1 }));
    const [, sep] = line.slice(at).match(/^\s*(=|→|->)\s*/);
    const source = line.slice(0, at).trim();
    const target = line.slice(at).replace(/^\s*(=|→|->)\s*/, '').trim();
    if (!source || !target || !sep) throw new Error(t('memory.badLine', { n: i + 1 }));
    out[source] = target;
  }
  return out;
}

document.getElementById('memoryBtn').addEventListener('click', async () => {
  if (!currentTitle) return;
  try {
    const res = await fetch(`${API_BASE}/api/titles/${currentTitle.id}`);
    if (res.ok) currentTitle = await res.json(); // pick up characters learned meanwhile
  } catch { /* show what we have */ }
  glossaryText.value = Object.entries(currentTitle.glossary || {}).map(([k, v]) => `${k} = ${v}`).join('\n');
  peopleList.replaceChildren(...(currentTitle.characters || []).map((c) => personRow(c)));
  paintPeopleEmpty();
  memoryError.hidden = true;
  memoryDialog.showModal();
});

document.getElementById('addPerson').addEventListener('click', () => {
  const row = personRow();
  peopleList.append(row);
  paintPeopleEmpty();
  row.querySelector('input').focus();
});

memoryForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!currentTitle) return;
  try {
    const glossary = parseGlossary(glossaryText.value);
    const people = [...peopleList.querySelectorAll('.person')]
      .map((row) => ({
        name: row.querySelector('.person__name').value.trim(),
        gender: row.querySelector('.person__gender').value,
        notes: row.querySelector('.person__notes').value.trim(),
      }))
      .filter((p) => p.name);
    const base = `${API_BASE}/api/titles/${currentTitle.id}`;
    let res = await fetch(base, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ glossary }),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.memory')));
    res = await fetch(`${base}/characters`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(people),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.memory')));
    currentTitle = await res.json();
    memoryDialog.close();
    showNotice(t('memory.saved'));
  } catch (err) {
    memoryError.hidden = false;
    memoryError.textContent = err.message;
  }
});

// ── Settings ──────────────────────────────────────────────────────────────

const settingsDialog = document.getElementById('settingsDialog');
const settingsForm = document.getElementById('settingsForm');
const settingsSummary = document.getElementById('settingsSummary');
const settingsError = document.getElementById('settingsError');
const modelList = document.getElementById('modelList');
const targetLangSelect = document.getElementById('targetLang');
const workersSelect = document.getElementById('chapterWorkers');
const checkAllBtn = document.getElementById('checkAllModels');
const checkAllStatus = document.getElementById('checkAllStatus');

let appSettings = null; // GET /api/settings
const CHECKS_KEY = 'model_checks';

function loadChecks() {
  try {
    return JSON.parse(localStorage.getItem(CHECKS_KEY) || '{}');
  } catch {
    return {};
  }
}

function saveCheck(model, result) {
  const checks = loadChecks();
  checks[model] = { ok: result.ok, seconds: result.seconds, error: result.error || '', at: Date.now() };
  try { localStorage.setItem(CHECKS_KEY, JSON.stringify(checks)); } catch { /* ignore */ }
}

async function loadSettings() {
  try {
    const res = await fetch(`${API_BASE}/api/settings`);
    if (!res.ok) return;
    applySettings(await res.json());
  } catch (err) {
    console.error(err);
  }
}

function applySettings(state) {
  appSettings = state;
  const langChanged = state.prefs.ui_lang !== uiLang;
  if (langChanged) {
    setUiLang(state.prefs.ui_lang);
    rerenderView();
  }
  const target = state.prefs.target_lang.toUpperCase();
  settingsSummary.textContent = `${state.effective.model} → ${target}`;
  settingsSummary.parentElement.dataset.warn = state.llm_configured ? 'false' : 'true';
}

function rerenderView() {
  if (!VIEWS.title.hidden && currentTitle) {
    stopChapterTimers();
    renderTitle(currentTitle);
  } else if (!VIEWS.library.hidden) {
    loadTitles();
  }
}

function renderModelList(selected) {
  const checks = loadChecks();
  modelList.replaceChildren();
  for (const m of appSettings.models) {
    const row = document.createElement('label');
    row.className = 'model';
    row.dataset.available = m.available ? 'true' : 'false';

    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'model';
    radio.value = m.id;
    radio.checked = m.id === selected;
    radio.disabled = !m.available;

    const info = document.createElement('span');
    info.className = 'model__info';
    const name = document.createElement('span');
    name.className = 'model__name';
    name.textContent = m.name;
    const id = document.createElement('span');
    id.className = 'model__id';
    id.textContent = m.note === '.env' ? `${m.id} · ${t('settings.envModel')}` : [m.id, m.note].filter(Boolean).join(' · ');
    info.append(name, id);

    const cost = document.createElement('span');
    cost.className = 'model__cost num';
    cost.textContent = m.cost ? `×${String(m.cost).replace('.', uiLang === 'ru' ? ',' : '.')}` : '';

    const status = document.createElement('span');
    status.className = 'model__status';
    paintModelStatus(status, m, checks[m.id]);

    const check = document.createElement('button');
    check.type = 'button';
    check.className = 'btn btn--ghost btn--small';
    check.textContent = t('settings.check');
    check.hidden = !m.available;
    check.addEventListener('click', async (e) => {
      e.preventDefault();
      await checkModel(m, status, check);
    });

    row.append(radio, info, cost, status, check);
    modelList.append(row);
  }
}

function paintModelStatus(el, model, check, busy = false) {
  el.title = '';
  if (busy) {
    el.dataset.state = 'busy';
    el.textContent = t('settings.checking');
  } else if (!model.available) {
    el.dataset.state = 'error';
    el.textContent = t('settings.retired');
  } else if (!check) {
    el.dataset.state = 'new';
    el.textContent = t('settings.unchecked');
  } else if (check.ok) {
    el.dataset.state = 'done';
    el.textContent = `✓ ${t('settings.vision')} · ${t('settings.seconds', { s: check.seconds })}`;
  } else {
    el.dataset.state = 'error';
    el.textContent = `✕ ${t('settings.visionFail')}`;
    el.title = check.error || '';
  }
}

async function checkModel(model, statusEl, button) {
  button.disabled = true;
  paintModelStatus(statusEl, model, null, true);
  let result;
  try {
    const res = await fetch(`${API_BASE}/api/settings/check-model`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: model.id }),
    });
    result = res.ok ? await res.json() : { ok: false, seconds: 0, error: await errorText(res, 'HTTP error') };
  } catch (err) {
    result = { ok: false, seconds: 0, error: err.message };
  }
  saveCheck(model.id, result);
  paintModelStatus(statusEl, model, loadChecks()[model.id]);
  button.disabled = false;
  return result.ok;
}

checkAllBtn.addEventListener('click', async () => {
  // One by one: the provider limits how many requests may run at once.
  const rows = [...modelList.querySelectorAll('.model')].filter((row) => row.dataset.available === 'true');
  const models = appSettings.models.filter((m) => m.available);
  checkAllBtn.disabled = true;
  let ok = 0;
  for (let i = 0; i < models.length; i++) {
    checkAllStatus.textContent = t('settings.checkProgress', { done: i, total: models.length });
    const row = rows[i];
    if (await checkModel(models[i], row.querySelector('.model__status'), row.querySelector('button'))) ok += 1;
  }
  checkAllStatus.textContent = t('settings.checkDone', { ok, total: models.length });
  checkAllBtn.disabled = false;
});

async function fillUsage() {
  const grid = document.getElementById('usageGrid');
  const models = document.getElementById('usageModels');
  grid.replaceChildren();
  models.replaceChildren();
  let data;
  try {
    const res = await fetch(`${API_BASE}/api/settings/usage`);
    if (!res.ok) return;
    data = await res.json();
  } catch {
    return;
  }
  if (!data.total.requests) {
    const empty = document.createElement('p');
    empty.className = 'field__hint';
    empty.textContent = t('usage.empty');
    grid.append(empty);
    return;
  }
  for (const key of ['today', 'month', 'total']) {
    const u = data[key];
    const cell = document.createElement('div');
    cell.className = 'usage__cell';
    const label = document.createElement('span');
    label.className = 'usage__label';
    label.textContent = t(`usage.${key}`);
    const value = document.createElement('span');
    value.className = 'usage__value num';
    value.textContent = fmtTokens(u.cost);
    const meta = document.createElement('span');
    meta.className = 'usage__meta';
    meta.textContent = `${t('usage.tokens', { n: fmtTokens(u.tokens) })} · ${t('usage.requests', { n: u.requests })}`;
    cell.append(label, value, meta);
    grid.append(cell);
  }
  for (const m of data.models) {
    const row = document.createElement('div');
    row.className = 'usage__model';
    const name = document.createElement('span');
    name.textContent = `${m.model} · ×${m.multiplier}`;
    const value = document.createElement('span');
    value.className = 'num';
    value.textContent = `${t('usage.tokens', { n: fmtTokens(m.tokens) })} → ${t('usage.cost', { n: fmtTokens(m.cost) })}`;
    row.append(name, value);
    models.append(row);
  }
}

function fillSettingsForm() {
  const { prefs, effective, defaults, target_langs: targets } = appSettings;
  renderModelList(effective.model);

  targetLangSelect.replaceChildren();
  for (const [code, native] of Object.entries(targets)) {
    const opt = document.createElement('option');
    opt.value = code;
    const local = langName(code);
    opt.textContent = local.toLowerCase() === native.toLowerCase() ? native : `${local} · ${native}`;
    opt.selected = code === prefs.target_lang;
    targetLangSelect.append(opt);
  }

  workersSelect.replaceChildren();
  for (let n = 0; n <= 8; n++) {
    const opt = document.createElement('option');
    opt.value = String(n);
    opt.textContent = n === 0 ? t('settings.workersDefault', { n: defaults.chapter_workers }) : String(n);
    opt.selected = n === prefs.chapter_workers;
    workersSelect.append(opt);
  }

  settingsForm.querySelectorAll('input[name="ui_lang"]').forEach((input) => {
    input.checked = input.value === prefs.ui_lang;
  });
  fillUsage();
  settingsError.hidden = appSettings.llm_configured;
  settingsError.textContent = appSettings.llm_configured ? '' : t('settings.noKey');
  checkAllStatus.textContent = '';
}

document.getElementById('settingsBtn').addEventListener('click', async () => {
  await loadSettings();
  if (!appSettings) return;
  fillSettingsForm();
  settingsDialog.showModal();
});

// Preview the interface language right away; Cancel puts the saved one back.
settingsForm.querySelectorAll('input[name="ui_lang"]').forEach((input) => {
  input.addEventListener('change', () => {
    setUiLang(input.value);
    fillSettingsForm();
    settingsForm.querySelector(`input[name="ui_lang"][value="${input.value}"]`).checked = true;
  });
});

settingsDialog.addEventListener('close', () => {
  if (appSettings && uiLang !== appSettings.prefs.ui_lang) setUiLang(appSettings.prefs.ui_lang);
});

settingsForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const fd = new FormData(settingsForm);
  const body = {
    model: fd.get('model') || appSettings.effective.model,
    target_lang: fd.get('target_lang'),
    ui_lang: fd.get('ui_lang') || uiLang,
    chapter_workers: Number(fd.get('chapter_workers') || 0),
  };
  // The .env model is the default: store it as "no override".
  if (body.model === appSettings.defaults.model) body.model = '';
  try {
    const res = await fetch(`${API_BASE}/api/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await errorText(res, t('err.settings')));
    const state = await res.json();
    appSettings = state; // before close(): the close handler compares languages
    settingsDialog.close();
    uiLang = '';  // force applySettings to re-render in the saved language
    applySettings(state);
    showNotice('');
  } catch (err) {
    settingsError.hidden = false;
    settingsError.textContent = err.message;
  }
});

// ── Boot ──────────────────────────────────────────────────────────────────

showView('lab');
loadSettings();
