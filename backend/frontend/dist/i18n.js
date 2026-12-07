// Interface strings. `t(key, vars)` looks a key up in the current language,
// falls back to Russian, and fills {placeholders} from `vars`.
// Static markup is translated through data-i18n* attributes (see applyI18n).

const I18N = {
  ru: {
    'nav.lab': 'Лаборатория',
    'nav.titles': 'Тайтлы',
    'settings.open': 'Настройки',

    'lab.heading': 'Пайплайн перевода манги',
    'lab.lead': 'Загрузите страницы и наблюдайте процесс обработки в реальном времени.',
    'lab.upload': 'Загрузить страницы',
    'lab.uploadHint': 'PNG, JPG, WEBP · можно перетащить в окно',
    'stage.upload': 'Загрузка',
    'stage.detect': 'Детекция баблов',
    'stage.recognize': 'Распознавание текста',
    'stage.clean': 'Очистка',
    'stage.translate': 'Перевод',
    'stage.pages': '{n} стр.',
    'stage.regions': '{n} регионов',
    'stage.fragments': '{n} фрагм.',
    'stage.ready': 'готово',
    'stage.alt': 'Страница манги',
    'stage.altOriginal': 'Исходная страница манги',
    'logs.title': 'Лог обработки',
    'logs.clear': 'Очистить',
    'stats.pages': 'страниц обработано',
    'stats.bubbles': 'баблов обнаружено',
    'stats.chars': 'символов распознано',
    'stats.time': 'секунд обработки',

    'err.imagesOnly': 'Нужны изображения: PNG, JPG или WEBP',
    'err.createProject': 'Ошибка создания проекта',
    'err.startRun': 'Ошибка запуска перевода',
    'err.unknown': 'Неизвестная ошибка',
    'err.timeout': 'Превышено время ожидания — перевод продолжается в фоне',
    'err.processing': 'Ошибка обработки',
    'err.connection': 'Соединение потеряно',
    'err.page': 'Страница {n}: {error}',
    'err.readFile': 'Не удалось прочитать файл',
    'err.loadTitles': 'Не удалось загрузить список тайтлов.',
    'err.titleNotFound': 'Тайтл не найден',
    'err.deleteChapter': 'Не удалось удалить главу',
    'err.deleteTitle': 'Не удалось удалить тайтл',
    'err.mangadex': 'MangaDex недоступен',
    'err.startChapter': 'Не удалось запустить перевод',
    'err.pdf': 'Не удалось создать PDF',
    'err.chapter': 'Глава {n}: {error}',
    'err.translation': 'ошибка перевода',
    'err.import': 'Не удалось импортировать тайтл',
    'err.createTitle': 'Не удалось создать тайтл',
    'err.addChapter': 'Не удалось добавить главу',
    'err.settings': 'Не удалось сохранить настройки',

    'library.heading': 'Тайтлы',
    'library.lead': 'Библиотека обработанных глав. Откройте обложку, чтобы выбрать главу.',
    'library.import': 'Импорт из MangaDex',
    'library.add': 'Добавить тайтл',
    'library.empty': 'Пока пусто. Добавьте тайтл — обложку и название, — затем привяжите к нему главы.',
    'library.chapters': '{n} гл.',

    'title.back': '← Все тайтлы',
    'title.addChapter': 'Добавить главу',
    'title.delete': 'Удалить тайтл',
    'title.noChapters': 'Глав пока нет.',
    'title.scanLang': 'Язык сканов',
    'title.refresh': 'Обновить список с MangaDex',
    'title.loading': 'Загружаю главы с MangaDex…',
    'title.onlyExternal': 'В этом языке у тайтла только внешние ссылки (официальные издания) — перевести такие главы нельзя. Выберите другой язык выше.',
    'title.noMdChapters': 'У тайтла нет глав на MangaDex.',
    'title.externalCount': 'только ссылки',
    'title.confirmDelete': 'Удалить тайтл?',
    'title.confirmDeleteText': '«{name}» и все его главы будут удалены из библиотеки. Действие необратимо.',

    'chapter.label': 'Глава {n}',
    'chapter.labelTitled': 'Глава {n} — {title}',
    'chapter.noNumber': 'Без номера',
    'chapter.open': 'Открыть',
    'chapter.delete': 'Удалить',
    'chapter.stop': 'Стоп',
    'chapter.read': 'Читать',
    'chapter.pdf': 'Скачать PDF',
    'chapter.pdfBuilding': 'Готовлю PDF…',
    'chapter.pdfProgress': 'PDF {done}/{total}',
    'chapter.pdfReady': 'PDF готов — файл доступен 5 минут, затем удаляется.',
    'chapter.external': 'внешняя ссылка',
    'chapter.progress': 'перевод {done}/{total}',
    'chapter.translated': 'переведена',
    'chapter.error': 'ошибка',
    'chapter.new': 'не переведена',
    'chapter.translate': 'Перевести',
    'chapter.continue': 'Продолжить',
    'chapter.retry': 'Повторить',
    'chapter.redo': 'Обновить',
    'chapter.translatedTo': 'Перевод на: {lang}',
    'chapter.group': 'Группа: {group}',
    'chapter.confirmDelete': 'Удалить главу?',
    'chapter.confirmDeleteText': 'Глава «{name}» будет удалена из этой библиотеки.',
    'chapter.confirmDeleteTr': 'Удалить перевод?',
    'chapter.confirmDeleteTrText': '«{name}» исчезнет из библиотеки, переведённые данные главы будут потеряны. Саму главу на MangaDex это не трогает.',
    'chapter.nothingToDelete': 'У этой главы нет сохранённого перевода — удалять нечего.',
    'chapter.deleted': 'Перевод «{name}» удалён.',
    'chapter.redoOtherLang': 'Глава переведена на {from}. Перевести заново на {to}?',
    'chapter.redoOtherLangTitle': 'Сменить язык перевода?',
    'chapter.redoOk': 'Перевести',

    'import.heading': 'Импорт из MangaDex',
    'import.url': 'Ссылка на тайтл',
    'import.hint': 'Название, автор, описание и обложка загрузятся автоматически.',
    'import.submit': 'Импортировать',
    'import.progress': 'Импортирую тайтл с MangaDex…',

    'titleForm.heading': 'Новый тайтл',
    'titleForm.name': 'Название',
    'titleForm.namePh': 'Например, «Лабиринт Макумбы»',
    'titleForm.author': 'Автор',
    'titleForm.description': 'Описание',
    'titleForm.cover': 'Обложка',
    'chapterForm.heading': 'Новая глава',
    'chapterForm.namePh': 'Глава 1',
    'chapterForm.project': 'Обработанный проект',
    'chapterForm.noProject': '— без проекта —',
    'chapterForm.pages': '{title} · {n} стр.',

    'common.cancel': 'Отмена',
    'common.save': 'Сохранить',
    'common.create': 'Создать',
    'common.add': 'Добавить',
    'common.delete': 'Удалить',
    'common.close': 'Закрыть',
    'common.optional': 'Необязательно',

    'lightbox.label': 'Просмотр страницы',
    'reader.label': 'Чтение главы',
    'reader.zoom': 'Масштаб',
    'reader.zoomIn': 'Увеличить',
    'reader.zoomOut': 'Уменьшить',
    'reader.zoomInHint': 'Увеличить (Ctrl++)',
    'reader.zoomOutHint': 'Уменьшить (Ctrl+−)',
    'reader.zoomReset': 'Сбросить масштаб (0)',
    'reader.prev': 'Предыдущая страница',
    'reader.next': 'Следующая страница',
    'reader.page': 'Страница {n}',

    'settings.title': 'Настройки',
    'settings.globalHint': 'Действуют сразу на всё: лабораторию, перевод глав и читалку. Уже переведённые главы сохраняют свой язык, пока их не переведут заново.',
    'settings.model': 'Модель перевода',
    'settings.modelHint': 'Модель должна видеть картинки: текст со страницы читается по изображению. Множитель — расход баланса относительно ×1.',
    'settings.checkAll': 'Проверить все модели',
    'settings.check': 'Проверить',
    'settings.checking': 'Проверяю…',
    'settings.checkProgress': 'Проверено {done} из {total}',
    'settings.checkDone': 'Готово: видят картинки {ok} из {total}',
    'settings.vision': 'видит картинки',
    'settings.visionFail': 'не прошла проверку',
    'settings.unchecked': 'не проверялась',
    'settings.retired': 'недоступна',
    'settings.seconds': '{s} с',
    'settings.target': 'Язык перевода',
    'settings.workers': 'Страниц параллельно',
    'settings.workersDefault': '{n} (по умолчанию)',
    'settings.ui': 'Язык интерфейса',
    'settings.saved': 'Настройки сохранены',
    'settings.noKey': 'Ключ LLM не задан в backend/.env — перевод не запустится.',
    'settings.envModel': 'из .env',

    'reader.webtoon': 'Лента',
    'reader.webtoonHint': 'Все страницы одной лентой — удобно для вебтунов (W)',
    'reader.compare': 'Оригинал',
    'reader.compareHint': 'Показать оригинал страницы (удерживайте O или нажмите кнопку)',
    'reader.edit': 'Правка',
    'reader.editHint': 'Кликните по баблу, чтобы исправить перевод (E)',
    'reader.original': 'оригинал',
    'reader.editPaged': 'Правка работает в постраничном режиме',
    'editor.title': 'Правка бабла',
    'editor.source': 'Оригинал',
    'editor.translation': 'Перевод',
    'editor.hint': 'Ctrl+Enter — сохранить',
    'editor.saved': 'Перевод сохранён',
    'editor.noRegions': 'На этой странице нет распознанного текста',
    'err.editor': 'Не удалось сохранить перевод',
    'lab.openReader': 'Открыть в читалке и править',
    'usage.title': 'Расход',
    'usage.hint': 'Токены всех запросов к модели. «С множителем» — сколько это стоит в балансе провайдера: токены × множитель модели.',
    'usage.today': 'Сегодня',
    'usage.month': 'За месяц',
    'usage.total': 'Всего',
    'usage.tokens': '{n} токенов',
    'usage.cost': '{n} с множителем',
    'usage.requests': '{n} запросов',
    'usage.empty': 'Пока ничего не потрачено.',
    'usage.chapter': 'потрачено {tokens} ток. · {cost} с множ.',
    'usage.estimate': '≈ {tokens} ток. · {cost} с множ.',
    'usage.project': 'Расход проекта: {tokens} токенов · {cost} с множителем',
    'chapter.published': 'вышла {date}',
    'memory.open': 'Глоссарий и персонажи',
    'memory.hint': 'Общие для всех глав тайтла: модель переводит термины из глоссария всегда одинаково и помнит пол персонажей между главами.',
    'memory.glossary': 'Глоссарий',
    'memory.glossaryPh': 'Guild = Гильдия\nMacumba = Макумба',
    'memory.glossaryHint': 'Одна строка — один термин: «оригинал = перевод».',
    'memory.characters': 'Персонажи',
    'memory.charactersHint': 'Модель добавляет их сама по ходу перевода. Поправьте пол, если она ошиблась, — от него зависят окончания.',
    'memory.addPerson': 'Добавить персонажа',
    'memory.name': 'Имя',
    'memory.notes': 'Заметка',
    'memory.remove': 'Убрать',
    'memory.empty': 'Пока никого — персонажи появятся после первой переведённой главы.',
    'memory.saved': 'Глоссарий и персонажи сохранены',
    'memory.badLine': 'Строка {n}: нужен формат «оригинал = перевод»',
    'gender.unknown': 'пол неизвестен',
    'gender.female': 'женский',
    'gender.male': 'мужской',
    'gender.neutral': 'средний',
    'err.memory': 'Не удалось сохранить',
  },

  en: {
    'nav.lab': 'Lab',
    'nav.titles': 'Titles',
    'settings.open': 'Settings',

    'lab.heading': 'Manga translation pipeline',
    'lab.lead': 'Upload pages and watch them being processed in real time.',
    'lab.upload': 'Upload pages',
    'lab.uploadHint': 'PNG, JPG, WEBP · or drop them into the window',
    'stage.upload': 'Upload',
    'stage.detect': 'Bubble detection',
    'stage.recognize': 'Text recognition',
    'stage.clean': 'Cleaning',
    'stage.translate': 'Translation',
    'stage.pages': '{n} pp.',
    'stage.regions': '{n} regions',
    'stage.fragments': '{n} lines',
    'stage.ready': 'done',
    'stage.alt': 'Manga page',
    'stage.altOriginal': 'Original manga page',
    'logs.title': 'Processing log',
    'logs.clear': 'Clear',
    'stats.pages': 'pages processed',
    'stats.bubbles': 'bubbles found',
    'stats.chars': 'characters read',
    'stats.time': 'seconds of processing',

    'err.imagesOnly': 'Images only: PNG, JPG or WEBP',
    'err.createProject': 'Could not create the project',
    'err.startRun': 'Could not start the translation',
    'err.unknown': 'Unknown error',
    'err.timeout': 'Timed out waiting — the translation keeps running in the background',
    'err.processing': 'Processing error',
    'err.connection': 'Connection lost',
    'err.page': 'Page {n}: {error}',
    'err.readFile': 'Could not read the file',
    'err.loadTitles': 'Could not load the titles.',
    'err.titleNotFound': 'Title not found',
    'err.deleteChapter': 'Could not delete the chapter',
    'err.deleteTitle': 'Could not delete the title',
    'err.mangadex': 'MangaDex is unavailable',
    'err.startChapter': 'Could not start the translation',
    'err.pdf': 'Could not build the PDF',
    'err.chapter': 'Chapter {n}: {error}',
    'err.translation': 'translation failed',
    'err.import': 'Could not import the title',
    'err.createTitle': 'Could not create the title',
    'err.addChapter': 'Could not add the chapter',
    'err.settings': 'Could not save the settings',

    'library.heading': 'Titles',
    'library.lead': 'Your library of processed chapters. Open a cover to pick a chapter.',
    'library.import': 'Import from MangaDex',
    'library.add': 'Add title',
    'library.empty': 'Nothing here yet. Add a title — a cover and a name — then attach chapters to it.',
    'library.chapters': '{n} ch.',

    'title.back': '← All titles',
    'title.addChapter': 'Add chapter',
    'title.delete': 'Delete title',
    'title.noChapters': 'No chapters yet.',
    'title.scanLang': 'Scan language',
    'title.refresh': 'Reload the list from MangaDex',
    'title.loading': 'Loading chapters from MangaDex…',
    'title.onlyExternal': 'In this language the title only has external links (official releases), which cannot be translated. Pick another language above.',
    'title.noMdChapters': 'This title has no chapters on MangaDex.',
    'title.externalCount': 'links only',
    'title.confirmDelete': 'Delete the title?',
    'title.confirmDeleteText': '“{name}” and all of its chapters will be removed from the library. This cannot be undone.',

    'chapter.label': 'Chapter {n}',
    'chapter.labelTitled': 'Chapter {n} — {title}',
    'chapter.noNumber': 'No number',
    'chapter.open': 'Open',
    'chapter.delete': 'Delete',
    'chapter.stop': 'Stop',
    'chapter.read': 'Read',
    'chapter.pdf': 'Download PDF',
    'chapter.pdfBuilding': 'Building PDF…',
    'chapter.pdfProgress': 'PDF {done}/{total}',
    'chapter.pdfReady': 'The PDF is ready — the file is kept for 5 minutes, then deleted.',
    'chapter.external': 'external link',
    'chapter.progress': 'translating {done}/{total}',
    'chapter.translated': 'translated',
    'chapter.error': 'error',
    'chapter.new': 'not translated',
    'chapter.translate': 'Translate',
    'chapter.continue': 'Continue',
    'chapter.retry': 'Retry',
    'chapter.redo': 'Redo',
    'chapter.translatedTo': 'Translated to: {lang}',
    'chapter.group': 'Group: {group}',
    'chapter.confirmDelete': 'Delete the chapter?',
    'chapter.confirmDeleteText': 'Chapter “{name}” will be removed from this library.',
    'chapter.confirmDeleteTr': 'Delete the translation?',
    'chapter.confirmDeleteTrText': '“{name}” will disappear from the library and its translation data will be lost. The chapter on MangaDex is not affected.',
    'chapter.nothingToDelete': 'This chapter has no saved translation — nothing to delete.',
    'chapter.deleted': 'Translation of “{name}” deleted.',
    'chapter.redoOtherLang': 'This chapter is translated to {from}. Translate it again to {to}?',
    'chapter.redoOtherLangTitle': 'Change the translation language?',
    'chapter.redoOk': 'Translate',

    'import.heading': 'Import from MangaDex',
    'import.url': 'Title link',
    'import.hint': 'Name, author, description and cover are fetched automatically.',
    'import.submit': 'Import',
    'import.progress': 'Importing the title from MangaDex…',

    'titleForm.heading': 'New title',
    'titleForm.name': 'Name',
    'titleForm.namePh': 'For example, “Makumba Labyrinth”',
    'titleForm.author': 'Author',
    'titleForm.description': 'Description',
    'titleForm.cover': 'Cover',
    'chapterForm.heading': 'New chapter',
    'chapterForm.namePh': 'Chapter 1',
    'chapterForm.project': 'Processed project',
    'chapterForm.noProject': '— no project —',
    'chapterForm.pages': '{title} · {n} pp.',

    'common.cancel': 'Cancel',
    'common.save': 'Save',
    'common.create': 'Create',
    'common.add': 'Add',
    'common.delete': 'Delete',
    'common.close': 'Close',
    'common.optional': 'Optional',

    'lightbox.label': 'Page preview',
    'reader.label': 'Chapter reader',
    'reader.zoom': 'Zoom',
    'reader.zoomIn': 'Zoom in',
    'reader.zoomOut': 'Zoom out',
    'reader.zoomInHint': 'Zoom in (Ctrl++)',
    'reader.zoomOutHint': 'Zoom out (Ctrl+−)',
    'reader.zoomReset': 'Reset zoom (0)',
    'reader.prev': 'Previous page',
    'reader.next': 'Next page',
    'reader.page': 'Page {n}',

    'settings.title': 'Settings',
    'settings.globalHint': 'They apply to everything at once: the lab, chapter translation and the reader. Chapters already translated keep their language until they are translated again.',
    'settings.model': 'Translation model',
    'settings.modelHint': 'The model must see images: page text is read from the picture. The multiplier is balance usage relative to ×1.',
    'settings.checkAll': 'Check all models',
    'settings.check': 'Check',
    'settings.checking': 'Checking…',
    'settings.checkProgress': 'Checked {done} of {total}',
    'settings.checkDone': 'Done: {ok} of {total} can see images',
    'settings.vision': 'sees images',
    'settings.visionFail': 'failed the check',
    'settings.unchecked': 'not checked',
    'settings.retired': 'unavailable',
    'settings.seconds': '{s} s',
    'settings.target': 'Translate to',
    'settings.workers': 'Pages in parallel',
    'settings.workersDefault': '{n} (default)',
    'settings.ui': 'Interface language',
    'settings.saved': 'Settings saved',
    'settings.noKey': 'No LLM key in backend/.env — translation will not start.',
    'settings.envModel': 'from .env',

    'reader.webtoon': 'Strip',
    'reader.webtoonHint': 'All pages as one scroll — handy for webtoons (W)',
    'reader.compare': 'Original',
    'reader.compareHint': 'Show the original page (hold O or press the button)',
    'reader.edit': 'Edit',
    'reader.editHint': 'Click a bubble to fix its translation (E)',
    'reader.original': 'original',
    'reader.editPaged': 'Editing works in page-by-page mode',
    'editor.title': 'Edit bubble',
    'editor.source': 'Original',
    'editor.translation': 'Translation',
    'editor.hint': 'Ctrl+Enter — save',
    'editor.saved': 'Translation saved',
    'editor.noRegions': 'No recognized text on this page',
    'err.editor': 'Could not save the translation',
    'lab.openReader': 'Open in reader and edit',
    'usage.title': 'Usage',
    'usage.hint': 'Tokens of every model request. “Weighted” is what it costs in the provider balance: tokens × the model multiplier.',
    'usage.today': 'Today',
    'usage.month': 'This month',
    'usage.total': 'All time',
    'usage.tokens': '{n} tokens',
    'usage.cost': '{n} weighted',
    'usage.requests': '{n} requests',
    'usage.empty': 'Nothing spent yet.',
    'usage.chapter': 'spent {tokens} tok. · {cost} weighted',
    'usage.estimate': '≈ {tokens} tok. · {cost} weighted',
    'usage.project': 'Project usage: {tokens} tokens · {cost} weighted',
    'chapter.published': 'released {date}',
    'memory.open': 'Glossary & characters',
    'memory.hint': 'Shared by every chapter of the title: glossary terms are always translated the same way, and characters\' genders are remembered between chapters.',
    'memory.glossary': 'Glossary',
    'memory.glossaryPh': 'Guild = Гильдия\nMacumba = Макумба',
    'memory.glossaryHint': 'One term per line: “original = translation”.',
    'memory.characters': 'Characters',
    'memory.charactersHint': 'The model adds them while translating. Fix a gender if it got one wrong — word endings depend on it.',
    'memory.addPerson': 'Add character',
    'memory.name': 'Name',
    'memory.notes': 'Note',
    'memory.remove': 'Remove',
    'memory.empty': 'Nobody yet — characters appear after the first translated chapter.',
    'memory.saved': 'Glossary and characters saved',
    'memory.badLine': 'Line {n}: use “original = translation”',
    'gender.unknown': 'gender unknown',
    'gender.female': 'female',
    'gender.male': 'male',
    'gender.neutral': 'neutral',
    'err.memory': 'Could not save',
  },
};

let uiLang = 'ru';
try {
  uiLang = localStorage.getItem('ui_lang') || 'ru'; // instant first paint; the server copy wins after load
} catch { /* storage blocked: keep the default */ }

function t(key, vars) {
  const table = I18N[uiLang] || I18N.ru;
  let text = table[key] ?? I18N.ru[key] ?? key;
  if (vars) {
    for (const [name, value] of Object.entries(vars)) text = text.replaceAll(`{${name}}`, String(value));
  }
  return text;
}

function applyI18n(root = document) {
  document.documentElement.lang = uiLang;
  root.querySelectorAll('[data-i18n]').forEach((el) => { el.textContent = t(el.dataset.i18n); });
  root.querySelectorAll('[data-i18n-placeholder]').forEach((el) => { el.placeholder = t(el.dataset.i18nPlaceholder); });
  root.querySelectorAll('[data-i18n-title]').forEach((el) => { el.title = t(el.dataset.i18nTitle); });
  root.querySelectorAll('[data-i18n-aria]').forEach((el) => { el.setAttribute('aria-label', t(el.dataset.i18nAria)); });
}

function setUiLang(lang) {
  uiLang = I18N[lang] ? lang : 'ru';
  try { localStorage.setItem('ui_lang', uiLang); } catch { /* ignore */ }
  // Compact numbers: 12 345 → "12K", 1 234 567 → "1.2M".
function fmtTokens(n) {
  return new Intl.NumberFormat(uiLang, { notation: 'compact', maximumFractionDigits: 1 }).format(n || 0);
}

function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(uiLang === 'en' ? 'en-GB' : 'ru-RU', { day: 'numeric', month: 'short', year: 'numeric' });
}

applyI18n();
}

// Language names in the current UI language. MangaDex uses a few codes that
// are not BCP 47 (es-la, ja-ro …): map them before asking Intl.
const LANG_ALIASES = { 'es-la': 'es-419', 'pt-br': 'pt-BR', 'zh-hk': 'zh-Hant-HK' };
const ROMANIZED = {
  ru: { 'ja-ro': 'Японский (латиница)', 'ko-ro': 'Корейский (латиница)', 'zh-ro': 'Китайский (латиница)' },
  en: { 'ja-ro': 'Japanese (romanized)', 'ko-ro': 'Korean (romanized)', 'zh-ro': 'Chinese (romanized)' },
};

function langName(code) {
  if (!code) return '';
  const romanized = (ROMANIZED[uiLang] || ROMANIZED.en)[code];
  if (romanized) return romanized;
  try {
    const name = new Intl.DisplayNames([uiLang], { type: 'language' }).of(LANG_ALIASES[code] || code);
    if (name && name !== code) return name.charAt(0).toUpperCase() + name.slice(1);
  } catch { /* unknown code */ }
  return code.toUpperCase();
}

// Compact numbers: 12 345 → "12K", 1 234 567 → "1.2M".
function fmtTokens(n) {
  return new Intl.NumberFormat(uiLang, { notation: 'compact', maximumFractionDigits: 1 }).format(n || 0);
}

function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(uiLang === 'en' ? 'en-GB' : 'ru-RU', { day: 'numeric', month: 'short', year: 'numeric' });
}

applyI18n();
