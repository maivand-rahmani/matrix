"use strict";
(() => {
const tg = (window.Telegram && window.Telegram.WebApp) || null;
const since = (v) => !!tg && !!tg.isVersionAtLeast && tg.isVersionAtLeast(v);
const $ = (id) => document.getElementById(id);
const view = $("view"), tabsBar = $("tabs"), fab = $("fab"), layer = $("layer"), toastBox = $("toast");
const API = location.pathname.replace(/\/+$/, "") + "/api";

/* ---------- words ---------- */
const WORDS = {
  ru: {
    tab_today: "Сегодня", tab_plan: "Дела", tab_weather: "Погода", tab_speaker: "Колонка", tab_more: "Ещё",
    morning: "Доброе утро", day: "Добрый день", evening: "Добрый вечер", night: "Доброй ночи",
    server: "Сервер", memory: "Память", settings: "Настройки", chat: "Открыть чат",
    attention_jobs: "Не получилось задач: {n}", attention_approvals: "Ждут разрешения: {n}",
    attention_questions: "Есть вопросы по целям: {n}", attention_server: "Серверу нужно внимание",
    attention_speaker: "Алиса не принимает запросы", attention_speaker_sub: "В настройках сервера нет ID навыка",
    tap_to_open: "Нажми, чтобы посмотреть",
    done_of: "{done} из {all} дел сделано", all_done: "Все дела сделаны", no_tasks: "Дел пока нет",
    left: "Осталось: {n}", add_first: "Добавь первое, это пара секунд", great_day: "Отличная работа",
    timeline: "Расписание", free_day: "На сегодня ничего не запланировано", calendar_failed: "Календарь не ответил",
    q_task: "Дело", q_reminder: "Напомнить", q_pause: "Пауза", q_chat: "Новый чат",
    no_weather: "Погода пока недоступна", set_city: "Выбрать город",
    tasks: "Задачи", reminders: "Напоминания", goals: "Цели", work: "Работа",
    done_today: "Сделано сегодня", empty_tasks: "Список пуст", empty_tasks_sub: "Всё, что надо не забыть, можно записать сюда.",
    empty_reminders: "Напоминаний нет", empty_reminders_sub: "Напиши «завтра в 9 позвонить маме», и я напомню.",
    empty_goals: "Долгих целей нет", empty_goals_sub: "Дай цель, и я разложу её на шаги и буду вести.",
    empty_work: "Сейчас тихо", empty_work_sub: "Здесь видно, над чем работает агент.",
    today: "Сегодня", tomorrow: "Завтра", later: "Позже", by_agent: "выполнит агент",
    add_task: "Новое дело", add_task_ph: "Что нужно сделать?", add: "Добавить",
    add_reminder: "Новое напоминание", add_reminder_ph: "О чём напомнить?",
    in_hour: "Через час", tonight: "Сегодня в 20:00", tomorrow9: "Завтра в 9:00", pick_time: "Выбрать время",
    time_hint: "Время можно написать прямо в тексте.",
    add_goal: "Новая цель", add_goal_ph: "Чего хочешь добиться?",
    added: "Добавлено", saved: "Сохранено", snoozed: "Отложено на час", done: "Готово", undo: "Вернуть",
    remove: "Удалить", cancel: "Отмена", close: "Закрыть", mark_done: "Отметить сделанным", plus_hour: "+1 час",
    sure_task: "Удалить это дело?", sure_reminder: "Удалить это напоминание?",
    approvals: "Ждут твоего разрешения", allow: "Разрешить", deny: "Не надо", destructive: "Этот шаг что-то меняет или удаляет.",
    sure_step: "Разрешить этот шаг?", questions: "Вопросы от агента", answer_ph: "Твой ответ", skip: "Пропустить", send: "Отправить",
    steps: "Шаги", deadline: "Срок", paused: "на паузе", active: "в работе",
    pause: "Пауза", resume: "Продолжить", finish: "Достигнута", drop_goal: "Отменить цель", sure_goal: "Отменить эту цель?",
    sessions: "Сейчас в работе", stop_all: "Остановить всё", sure_stop: "Остановить всю текущую работу?",
    running: "Выполняется", failed: "Не получилось", finished: "Недавние", retry: "Повторить", dismiss: "Убрать",
    sure_dismiss: "Убрать эту задачу из списка?", result: "Результат", goal_added: "Цель записана",
    sent: "Отправлено агенту, ответ придёт в чат", stopping: "Останавливаю",
    feels: "Ощущается {t}", humidity: "Влажность", wind: "Ветер", ms: "м/с", sunrise: "Восход", sunset: "Закат",
    hourly: "Ближайшие часы", week: "Неделя", now: "Сейчас", change_city: "Другой город", city_ph: "Название города", save: "Сохранить",
    weather_off: "Не удалось получить прогноз", weather_off_sub: "Попробуй обновить чуть позже или выбери другой город.",
    speaker_ready: "Колонка на связи", speaker_off: "Колонка не подключена", speaker_off_sub: "Нужен токен Яндекса на сервере.",
    station: "Яндекс Станция", mood: "Настроение", wave: "Моя волна", calm: "Спокойное", upbeat: "Бодрое",
    cmd: "Команда Алисе", say: "Сказать вслух", cmd_ph: "Например: поставь таймер на 10 минут", say_ph: "Что произнести колонке?",
    cmd_chips: "какая сейчас погода|включи джаз|который час|поставь таймер на 10 минут",
    speaker_sent: "Отправлено на колонку", speaker_failed: "Колонка не ответила",
    ok_title: "Всё в порядке", bad_title: "Нужно внимание", no_data: "Нет данных о сервере",
    up: "Работает {t}", disk: "Диск", ram: "Память", load: "Нагрузка", cert: "Сертификат", days: "дн.", units: "Сбои служб",
    p_disk: "заканчивается диск", p_memory: "мало памяти", p_units: "есть упавшие службы", p_cert: "скоро истечёт сертификат",
    watch: "Фоновые проверки", watch_on: "Включены", watch_paused: "На паузе", watch_off: "Выключены в настройках сервера",
    watch_last: "Последняя в {t}", watch_now: "Проверить сейчас", checking: "Проверяю, итог придёт в чат",
    memory_search: "Найти в памяти", empty_memory: "Память пуста", empty_memory_sub: "Добавь факт о себе, и я буду его учитывать.",
    nothing_found: "Ничего не нашлось", add_fact: "Запомнить", add_fact_ph: "Например: не ем рыбу",
    remembered: "Запомнено", forget: "Забыть", sure_forget: "Забыть этот факт?", facts: "Фактов: {n}",
    voice: "Голосовые ответы", voice_off: "Текстом", voice_auto: "На голос голосом", voice_on: "Голосом",
    style: "Длина ответов", style_short: "Коротко", style_normal: "Обычно", style_detailed: "Подробно",
    city: "Город", keyboard: "Кнопки под чатом", show: "Показать", hide: "Убрать",
    new_chat: "Начать новый разговор", new_chat_done: "Начат новый разговор",
    retry_load: "Повторить", err_net: "Нет связи с сервером", err_net_sub: "Проверь интернет и попробуй ещё раз.",
    err_expired: "Сессия устарела", err_expired_sub: "Закрой приложение и открой снова из чата.",
    err_owner: "Это личное приложение", err_owner_sub: "Оно отвечает только владельцу бота.",
    err_auth: "Открой из Telegram", err_auth_sub: "Приложение работает по кнопке в чате с ботом.",
    err_failed: "Что-то пошло не так", err_failed_sub: "Сервер не смог это сделать.",
    gone: "Этого уже нет", stale: "Кнопка устарела", off: "Эта часть выключена на сервере", empty: "Напиши хоть что-нибудь",
    no_time: "Не понятно, когда напомнить. Выбери время.", past: "Это время уже прошло", no_city: "Такой город не нашёлся",
    more_sub: "Всё остальное",
  },
  en: {
    tab_today: "Today", tab_plan: "Plan", tab_weather: "Weather", tab_speaker: "Speaker", tab_more: "More",
    morning: "Good morning", day: "Good afternoon", evening: "Good evening", night: "Good night",
    server: "Server", memory: "Memory", settings: "Settings", chat: "Open the chat",
    attention_jobs: "Tasks that failed: {n}", attention_approvals: "Waiting for your OK: {n}",
    attention_questions: "Questions about your goals: {n}", attention_server: "The server needs a look",
    attention_speaker: "Alice requests are refused", attention_speaker_sub: "The server has no skill ID",
    tap_to_open: "Tap to see",
    done_of: "{done} of {all} tasks done", all_done: "All tasks done", no_tasks: "No tasks yet",
    left: "Left: {n}", add_first: "Add the first one, it takes seconds", great_day: "Great work",
    timeline: "Schedule", free_day: "Nothing planned for today", calendar_failed: "The calendar did not answer",
    q_task: "Task", q_reminder: "Remind me", q_pause: "Pause", q_chat: "New chat",
    no_weather: "Weather is not available", set_city: "Choose a city",
    tasks: "Tasks", reminders: "Reminders", goals: "Goals", work: "Work",
    done_today: "Done today", empty_tasks: "The list is empty", empty_tasks_sub: "Write down whatever you need to remember.",
    empty_reminders: "No reminders", empty_reminders_sub: "Write “tomorrow at 9 call mum” and I will remind you.",
    empty_goals: "No long goals", empty_goals_sub: "Give me a goal, I will split it into steps and follow it.",
    empty_work: "All quiet", empty_work_sub: "This shows what the agent is working on.",
    today: "Today", tomorrow: "Tomorrow", later: "Later", by_agent: "the agent will run it",
    add_task: "New task", add_task_ph: "What needs doing?", add: "Add",
    add_reminder: "New reminder", add_reminder_ph: "What should I remind you of?",
    in_hour: "In an hour", tonight: "Tonight 20:00", tomorrow9: "Tomorrow 9:00", pick_time: "Pick a time",
    time_hint: "You can also write the time in the text.",
    add_goal: "New goal", add_goal_ph: "What do you want to achieve?",
    added: "Added", saved: "Saved", snoozed: "Moved by an hour", done: "Done", undo: "Undo",
    remove: "Delete", cancel: "Cancel", close: "Close", mark_done: "Mark as done", plus_hour: "+1 h",
    sure_task: "Delete this task?", sure_reminder: "Delete this reminder?",
    approvals: "Waiting for your OK", allow: "Allow", deny: "Don't", destructive: "This step changes or deletes something.",
    sure_step: "Allow this step?", questions: "Questions from the agent", answer_ph: "Your answer", skip: "Skip", send: "Send",
    steps: "Steps", deadline: "Deadline", paused: "paused", active: "active",
    pause: "Pause", resume: "Resume", finish: "Reached", drop_goal: "Cancel the goal", sure_goal: "Cancel this goal?",
    sessions: "In progress", stop_all: "Stop everything", sure_stop: "Stop all current work?",
    running: "Running", failed: "Failed", finished: "Recent", retry: "Retry", dismiss: "Dismiss",
    sure_dismiss: "Remove this task from the list?", result: "Result", goal_added: "Goal saved",
    sent: "Sent to the agent, the answer comes to the chat", stopping: "Stopping",
    feels: "Feels like {t}", humidity: "Humidity", wind: "Wind", ms: "m/s", sunrise: "Sunrise", sunset: "Sunset",
    hourly: "Next hours", week: "Week", now: "Now", change_city: "Another city", city_ph: "City name", save: "Save",
    weather_off: "No forecast right now", weather_off_sub: "Try again a bit later or choose another city.",
    speaker_ready: "Speaker connected", speaker_off: "Speaker not connected", speaker_off_sub: "The server needs a Yandex token.",
    station: "Yandex Station", mood: "Mood", wave: "My Wave", calm: "Calm", upbeat: "Upbeat",
    cmd: "Command Alice", say: "Say aloud", cmd_ph: "For example: set a timer for 10 minutes", say_ph: "What should the speaker say?",
    cmd_chips: "какая сейчас погода|включи джаз|который час|поставь таймер на 10 минут",
    speaker_sent: "Sent to the speaker", speaker_failed: "The speaker did not answer",
    ok_title: "All good", bad_title: "Needs a look", no_data: "No server data",
    up: "Up {t}", disk: "Disk", ram: "Memory", load: "Load", cert: "Certificate", days: "d", units: "Failed services",
    p_disk: "disk is filling up", p_memory: "memory is low", p_units: "services have failed", p_cert: "certificate expires soon",
    watch: "Background checks", watch_on: "On", watch_paused: "Paused", watch_off: "Off in the server settings",
    watch_last: "Last at {t}", watch_now: "Check now", checking: "Checking, the result comes to the chat",
    memory_search: "Search memory", empty_memory: "Memory is empty", empty_memory_sub: "Add a fact about you and I will use it.",
    nothing_found: "Nothing found", add_fact: "Remember", add_fact_ph: "For example: I don't eat fish",
    remembered: "Remembered", forget: "Forget", sure_forget: "Forget this fact?", facts: "Facts: {n}",
    voice: "Voice replies", voice_off: "Text", voice_auto: "Voice to voice", voice_on: "Voice",
    style: "Answer length", style_short: "Short", style_normal: "Normal", style_detailed: "Detailed",
    city: "City", keyboard: "Buttons under the chat", show: "Show", hide: "Hide",
    new_chat: "Start a new conversation", new_chat_done: "New conversation started",
    retry_load: "Retry", err_net: "Can't reach the server", err_net_sub: "Check your connection and try again.",
    err_expired: "The session has expired", err_expired_sub: "Close the app and open it again from the chat.",
    err_owner: "This app is private", err_owner_sub: "It answers only the bot's owner.",
    err_auth: "Open it from Telegram", err_auth_sub: "The app opens from a button in the bot's chat.",
    err_failed: "Something went wrong", err_failed_sub: "The server could not do that.",
    gone: "It is already gone", stale: "That button is out of date", off: "This part is off on the server", empty: "Write something first",
    no_time: "I can't tell when. Pick a time.", past: "That time has passed", no_city: "No such city found",
    more_sub: "Everything else",
  },
};
let lang = tg && tg.initDataUnsafe && tg.initDataUnsafe.user && !/^ru|^uk|^be|^kk/.test(tg.initDataUnsafe.user.language_code || "ru") ? "en" : "ru";
const t = (key, vars) => {
  let text = (WORDS[lang] || WORDS.ru)[key] || key;
  for (const name in vars || {}) text = text.replace("{" + name + "}", vars[name]);
  return text;
};
const locale = () => (lang === "en" ? "en-GB" : "ru-RU");

/* ---------- icons (drawn for this app) ---------- */
const ICONS = {
  today: '<path d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M6 18l1.4-1.4M16.6 7.4 18 6"/><circle cx="12" cy="12" r="3.8"/>',
  plan: '<rect x="4" y="4" width="16" height="16" rx="5"/><path d="m8.5 12 2.4 2.4 4.8-5"/>',
  weather: '<path d="M7.5 18.5h9a4 4 0 0 0 .5-7.97A5.5 5.5 0 0 0 6.3 11.6 3.5 3.5 0 0 0 7.500 18.500Z"/>',
  speaker: '<rect x="6" y="3" width="12" height="18" rx="5"/><circle cx="12" cy="14" r="3"/><path d="M10 7h4"/>',
  more: '<circle cx="5.500" cy="12" r="1.600"/><circle cx="12" cy="12" r="1.600"/><circle cx="18.500" cy="12" r="1.600"/>',
  server: '<rect x="4" y="4" width="16" height="7" rx="2.500"/><rect x="4" y="13" width="16" height="7" rx="2.500"/><path d="M8 7.500h.01M8 16.500h.01"/>',
  memory: '<path d="M7 4h10a2 2 0 0 1 2 2v14l-7-3.800L5 20V6a2 2 0 0 1 2-2Z"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  chat: '<path d="M4 12c0-4.400 3.600-7.500 8-7.500s8 3.100 8 7.500-3.600 7.500-8 7.500a9 9 0 0 1-2.800-.44L5 20.500l.9-3.400A7 7 0 0 1 4 12Z"/>',
  bell: '<path d="M6.500 10a5.500 5.500 0 0 1 11 0c0 4 1.500 5.500 2 6h-15c.5-.5 2-2 2-6ZM10 19.500a2.200 2.200 0 0 0 4 0"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  check: '<path d="m5 12.500 4.500 4.500L19 7.500"/>',
  alert: '<path d="M12 4 2.800 19.500h18.400ZM12 10v4M12 17h.01"/>',
  key: '<circle cx="8" cy="12" r="4"/><path d="M12 12h9M17 12v3"/>',
  question: '<path d="M9 9a3 3 0 1 1 4.500 2.600c-1 .6-1.500 1.200-1.500 2.400M12 18h.01"/><circle cx="12" cy="12" r="9.500"/>',
  target: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.500"/>',
  bolt: '<path d="M13 3 5 13.500h6L11 21l8-10.500h-6Z"/>',
  chevron: '<path d="m9 5 7 7-7 7"/>',
  refresh: '<path d="M19 12a7 7 0 1 1-2.100-5M19 4v4h-4"/>',
  send: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  trash: '<path d="M5 7h14M10 7V4.500h4V7M7 7l1 12.500h8L17 7"/>',
  prev: '<path d="M18 6v12l-8.500-6ZM6.500 6v12" fill="currentColor"/>',
  next: '<path d="M6 6v12l8.500-6ZM17.500 6v12" fill="currentColor"/>',
  play: '<path d="M8 5.500v13l11-6.500Z" fill="currentColor"/>',
  pause: '<path d="M8.500 5.500v13M15.500 5.500v13" stroke-width="3.200"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor"/>',
  minus: '<path d="M5 12h14"/>',
  wave: '<path d="M4 12h.01M8 8v8M12 5v14M16 8v8M20 12h.01"/>',
  moon: '<path d="M19 14.500A8 8 0 0 1 9.500 5a8 8 0 1 0 9.500 9.500Z"/>',
  pin: '<path d="M12 21c4-4.500 6-7.800 6-11a6 6 0 0 0-12 0c0 3.200 2 6.500 6 11Z"/><circle cx="12" cy="10" r="2"/>',
  drop: '<path d="M12 3.500c3.500 4.200 5.500 7.200 5.500 10a5.500 5.500 0 0 1-11 0c0-2.800 2-5.800 5.500-10Z"/>',
  wind: '<path d="M3 9h11a2.500 2.500 0 1 0-2.500-2.500M3 13h15a2.500 2.500 0 1 1-2.500 2.500M3 17h7"/>',
  lock: '<rect x="5" y="10" width="14" height="10" rx="3"/><path d="M8.500 10V8a3.500 3.500 0 0 1 7 0v2"/>',
};
const svg = (markup, box, cls) => {
  const holder = document.createElement("div");
  holder.innerHTML = '<svg viewBox="' + box + '"' + (cls ? ' class="' + cls + '"' : "") + ' fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + markup + "</svg>";
  return holder.firstChild;
};
const icon = (name) => { const el = svg(ICONS[name] || "", "0 0 24 24"); el.setAttribute("width", "22"); el.setAttribute("height", "22"); return el; };

/* ---------- weather drawings ---------- */
const CLOUD = (x, y, k, fill) => '<path transform="translate(' + x + " " + y + ") scale(" + k + ')" d="M14 40h42a14 14 0 0 0 1-27.9A19 19 0 0 0 20.500 15 13 13 0 0 0 14 40Z" fill="' + fill + '" stroke="none"/>';
const SUN = (x, y, r) => {
  let rays = "";
  for (let i = 0; i < 8; i++) {
    const a = (i * Math.PI) / 4, c = Math.cos(a), s = Math.sin(a);
    rays += "M" + (x + c * r * 1.45) + " " + (y + s * r * 1.45) + "L" + (x + c * r * 1.9) + " " + (y + s * r * 1.9);
  }
  return '<g class="sun-rays"><circle cx="' + x + '" cy="' + y + '" r="' + r * 2 + '" fill="none" stroke="none"/><path d="' + rays + '" stroke="#ffd84d" stroke-width="' + r * .22 + '"/></g><circle cx="' + x + '" cy="' + y + '" r="' + r + '" fill="#ffd84d" stroke="none"/>';
};
const MOON = (x, y, r) => '<path d="M' + (x + r) + " " + (y + r * .45) + "a" + r + " " + r + " 0 1 1-" + r * 1.2 + "-" + r * 1.5 + "a" + r * .82 + " " + r * .82 + " 0 0 0 " + r * 1.2 + " " + r * 1.5 + 'Z" fill="#ffe9a8" stroke="none"/>';
const FALL = (kind, xs, y) => xs.map((x, i) => kind === "drop"
  ? '<path class="drop" style="animation-delay:-' + (i * .37) + 's" d="M' + x + " " + y + 'l-3 10" stroke="#bfe3ff" stroke-width="3"/>'
  : '<circle class="flake" style="animation-delay:-' + (i * .73) + 's" cx="' + x + '" cy="' + y + '" r="2.800" fill="#fff" stroke="none"/>').join("");
function weatherArt(sky, night, big, onCard) {
  let out = "";
  // On a card the clouds take a colour that shows on white and on dark.
  const light = onCard ? "#93a7c4" : night ? "#dbe1f6" : "#ffffff";
  const dim = onCard ? "#a9b4c8" : night ? "#b9c1e0" : "#dfe7f2";
  const orb = (x, y, r) => (night ? MOON(x, y, r) : SUN(x, y, r));
  if (!big) {
    if (sky === "clear") out = orb(32, 32, night ? 20 : 13);
    else if (sky === "partly") out = orb(40, 22, night ? 13 : 9) + CLOUD(2, 12, .82, light);
    else if (sky === "cloud") out = CLOUD(0, 8, .9, dim);
    else if (sky === "fog") out = CLOUD(2, -2, .82, dim) + '<path d="M10 46h44M16 55h36" stroke="' + dim + '" stroke-width="4"/>';
    else if (sky === "rain" || sky === "drizzle") out = CLOUD(2, -2, .84, light) + FALL("drop", [22, 34, 46], 40);
    else if (sky === "snow") out = CLOUD(2, -2, .84, light) + FALL("flake", [20, 33, 46], 42);
    else out = CLOUD(2, -2, .84, dim) + '<path class="bolt" d="m34 30-10 17h8l-3 14 13-20h-8l4-11Z" fill="#ffd84d" stroke="none"/>';
    const el = svg(out, "0 0 64 64", "wx");
    return el;
  }
  if (night) out += [[20, 26], [60, 16], [40, 62], [96, 22], [150, 96]].map((p, i) => '<circle class="twinkle" style="animation-delay:-' + i * .6 + 's" cx="' + p[0] + '" cy="' + p[1] + '" r="1.600" fill="#fff" stroke="none"/>').join("");
  if (sky === "clear") out += orb(112, 58, night ? 30 : 24);
  else if (sky === "partly") out += orb(122, 46, night ? 24 : 20) + '<g class="drift">' + CLOUD(52, 48, 1.35, light) + "</g>";
  else {
    out += '<g class="drift slow" opacity=".65">' + CLOUD(30, 14, 1.05, dim) + "</g>" + '<g class="drift">' + CLOUD(68, 30, 1.35, sky === "storm" ? dim : light) + "</g>";
    if (sky === "rain" || sky === "drizzle") out += FALL("drop", sky === "rain" ? [92, 106, 120, 134, 148] : [100, 122, 144], 92);
    if (sky === "snow") out += FALL("flake", [90, 108, 126, 144], 92);
    if (sky === "storm") out += '<path class="bolt" d="m118 78-18 30h14l-5 24 22-34h-14l7-20Z" fill="#ffd84d" stroke="none"/>';
    if (sky === "fog") out += '<g class="drift"><path d="M66 100h84M80 114h66M70 128h60" stroke="#fff" stroke-opacity=".55" stroke-width="6"/></g>';
  }
  return svg(out, "0 0 170 150", "art");
}

/* ---------- DOM ---------- */
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const key in props || {}) {
    const value = props[key];
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "style") el.setAttribute("style", value);
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const kid of kids.flat(3)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const haptic = (kind) => {
  if (!since("6.1")) return;
  const hf = tg.HapticFeedback;
  if (kind === "ok") hf.notificationOccurred("success");
  else if (kind === "bad") hf.notificationOccurred("error");
  else if (kind === "pick") hf.selectionChanged();
  else hf.impactOccurred(kind || "light");
};
const button = (label, onclick, cls, extra) => h("button", { type: "button", class: "btn tap " + (cls || ""), onclick: (e) => { haptic(); onclick(e); }, ...(extra || {}) }, label);
const tile = (name, color) => h("span", { class: "tile c-" + color }, icon(name));
const empty = (name, color, title, sub, action) => h("div", { class: "empty" }, h("div", { class: "art c-" + color }, icon(name)), h("b", null, title), sub, action ? h("div", null, action) : null);
const degrees = (n) => (n > 0 ? "+" : "") + n + "°";

/* ---------- state ---------- */
const PAGES = ["today", "plan", "weather", "speaker", "more", "server", "memory", "settings"];
const TABS = ["today", "plan", "weather", "speaker", "more"];
const parents = { server: "more", memory: "more", settings: "more" };
const store = { screen: "today", cache: {}, name: "", segment: "tasks", mode: "command", draft: "", filter: "", problem: "" };
let loading = 0;

async function call(screen, verb, args) {
  const control = new AbortController();
  const timer = setTimeout(() => control.abort(), 20000);
  try {
    const response = await fetch(API, {
      method: "POST", signal: control.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ init: tg ? tg.initData : "", screen, verb, args }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || "failed");
    return body;
  } catch (error) {
    const known = ["auth", "expired", "owner", "failed"];
    throw new Error(known.includes(error.message) ? error.message : "net");
  } finally {
    clearTimeout(timer);
  }
}

function accept(body) {
  if (body.lang && body.lang !== lang) { lang = body.lang; drawTabs(); }
  store.name = body.name || store.name;
  store.cache[body.screen] = { data: body.data, json: JSON.stringify(body.data) };
}

async function load(screen, quiet) {
  const ticket = ++loading;
  const before = store.cache[screen] && store.cache[screen].json;
  try {
    const body = await call(screen);
    accept(body);
    if (ticket !== loading || store.screen !== screen) return;
    store.problem = "";
    if (before !== store.cache[screen].json || view.dataset.kind !== "page") draw("");
  } catch (error) {
    if (ticket !== loading || store.screen !== screen) return;
    const fatal = ["auth", "expired", "owner"].includes(error.message);
    if (fatal || !store.cache[screen]) { store.problem = error.message; draw(""); }
    else if (!quiet) toast(t("err_" + error.message));
  }
}

/* Run a button; the answer carries the page as it is now. */
async function run(verb, args, options) {
  const screen = store.screen, opts = options || {};
  try {
    const body = await call(screen, verb, args || {});
    accept(body);
    if (body.ok) {
      haptic(opts.quiet ? "light" : "ok");
      if (body.say && !opts.quiet) toast(t(body.say));
    } else {
      haptic("bad");
      toast(body.text || t(body.say || "failed"));
    }
    if (store.screen === screen) draw("");
    return body;
  } catch (error) {
    haptic("bad");
    toast(t("err_" + error.message));
    if (store.screen === screen) draw("");
    return { ok: false };
  }
}

/* ---------- toast and sheets ---------- */
let toastTimer = 0;
function toast(text, action, label) {
  toastBox.replaceChildren(h("span", null, text), action ? h("button", { type: "button", onclick: () => { toastBox.classList.remove("show"); action(); } }, label) : "");
  toastBox.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastBox.classList.remove("show"), action ? 4500 : 2400);
}

let sheetOpen = null;
function closeSheet(now) {
  const open = sheetOpen;
  if (!open) return;
  sheetOpen = null;
  if (now) open.nodes.forEach((n) => n.remove());
  else {
    open.nodes.forEach((n) => n.classList.add("closing"));
    setTimeout(() => open.nodes.forEach((n) => n.remove()), 210);
  }
  if (open.done) open.done();
  backButton();
}
function sheet(title, content, done) {
  closeSheet(true);
  const shade = h("div", { class: "shade", onclick: () => closeSheet() });
  const grab = h("div", { class: "grab" });
  const box = h("div", { class: "sheet", role: "dialog" }, grab, title ? h("h3", null, title) : null, content);
  let from = null;
  box.addEventListener("touchstart", (e) => { from = box.scrollTop <= 0 && !/INPUT|TEXTAREA/.test(e.target.tagName) ? e.touches[0].clientY : null; }, { passive: true });
  box.addEventListener("touchmove", (e) => {
    if (from === null) return;
    const dy = Math.max(0, e.touches[0].clientY - from);
    box.classList.add("drag");
    box.style.transform = "translate(-50%," + dy + "px)";
  }, { passive: true });
  box.addEventListener("touchend", (e) => {
    if (from === null) return;
    const dy = e.changedTouches[0].clientY - from;
    from = null;
    if (dy > 90) closeSheet();
    else box.style.transform = "";
  });
  layer.append(shade, box);
  sheetOpen = { nodes: [shade, box], done };
  backButton();
  return box;
}
function confirmSheet(question, label, detail) {
  return new Promise((resolve) => {
    let answer = false;
    sheet(question, [
      detail ? h("p", { class: "pre muted" }, detail) : null,
      h("div", { class: "btns" }, button(t("cancel"), () => closeSheet()), button(label, () => { answer = true; closeSheet(); }, "danger")),
    ], () => resolve(answer));
  });
}

function addSheet(kind) {
  const spec = {
    task: ["add_task", "add_task_ph", "task.add", "add"],
    reminder: ["add_reminder", "add_reminder_ph", "reminder.add", "add"],
    goal: ["add_goal", "add_goal_ph", "goal.add", "add"],
    fact: ["add_fact", "add_fact_ph", "memory.add", "add_fact"],
    city: ["change_city", "city_ph", "weather.city", "save"],
  }[kind];
  const input = h("input", { type: "text", placeholder: t(spec[1]), maxlength: kind === "city" ? 60 : 500, enterkeyhint: "done", autocomplete: "off" });
  let choice = "", when = null;
  const picker = h("input", { type: "datetime-local", hidden: true });
  const chips = kind === "reminder" ? h("div", { class: "chips" }, ["in_hour", "tonight", "tomorrow9", "pick_time"].map((key) =>
    h("button", { type: "button", class: "chip tap", onclick: (e) => {
      haptic("pick");
      choice = choice === key ? "" : key;
      [...chips.children].forEach((c) => c.classList.toggle("on", c === e.currentTarget && !!choice));
      picker.hidden = choice !== "pick_time";
    } }, t(key)))) : null;
  const moment = () => {
    const date = new Date();
    if (choice === "in_hour") return Date.now() / 1000 + 3600;
    if (choice === "tonight") date.setHours(20, 0, 0, 0);
    else if (choice === "tomorrow9") { date.setDate(date.getDate() + 1); date.setHours(9, 0, 0, 0); }
    else if (choice === "pick_time" && picker.value) return new Date(picker.value).getTime() / 1000;
    else return null;
    return date.getTime() / 1000;
  };
  let busy = false;
  const submit = async () => {
    if (busy || !input.value.trim()) { input.focus(); return; }
    busy = true;
    when = moment();
    const args = { text: input.value.trim() };
    if (when !== null) args.at = when;
    const body = await run(spec[2], args);
    busy = false;
    if (body.ok) closeSheet();
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  sheet(t(spec[0]), [
    h("div", { class: "field" }, input),
    chips, picker,
    kind === "reminder" ? h("p", { class: "muted", style: "margin-top:10px" }, t("time_hint")) : null,
    h("div", { class: "btns" }, button(t(spec[3]), submit, "primary")),
  ]);
  setTimeout(() => input.focus(), 60);
}

/* ---------- shared pieces ---------- */
const head = (title, sub, action) => h("header", { class: "head" }, h("div", null, sub ? h("p", null, sub) : null, h("h1", null, title)), action || null);
const refreshButton = () => h("button", { type: "button", class: "round tap", "aria-label": t("retry_load"), onclick: async (e) => { haptic(); const b = e.currentTarget; b.classList.add("spin"); await load(store.screen); b.classList.remove("spin"); } }, icon("refresh"));

function swipeRow(row, onDelete) {
  const behind = h("button", { type: "button", class: "behind", "aria-label": t("remove"), onclick: () => { haptic("medium"); onDelete(); } }, icon("trash"));
  const box = h("div", { class: "swipe" }, behind, row);
  let x = null, y = 0, open = false, moved = false;
  row.addEventListener("touchstart", (e) => { x = e.touches[0].clientX; y = e.touches[0].clientY; moved = false; }, { passive: true });
  row.addEventListener("touchmove", (e) => {
    if (x === null) return;
    const dx = e.touches[0].clientX - x;
    if (!moved && Math.abs(e.touches[0].clientY - y) > Math.abs(dx)) { x = null; return; }
    if (Math.abs(dx) < 8 && !moved) return;
    moved = true;
    box.classList.add("drag");
    row.style.transform = "translateX(" + Math.max(-110, Math.min(0, dx + (open ? -82 : 0))) + "px)";
  }, { passive: true });
  row.addEventListener("touchend", (e) => {
    if (x === null || !moved) { x = null; return; }
    open = e.changedTouches[0].clientX - x + (open ? -82 : 0) < -44;
    if (open) haptic("pick");
    box.classList.remove("drag");
    row.style.transform = open ? "translateX(-82px)" : "";
    x = null;
  });
  row.addEventListener("click", (e) => { if (moved) { e.stopPropagation(); e.preventDefault(); moved = false; } }, true);
  return box;
}
const collapse = (el) => new Promise((resolve) => {
  el.style.height = el.offsetHeight + "px";
  el.offsetHeight;
  el.classList.add("gone");
  setTimeout(resolve, 280);
});

async function finishTask(task, row) {
  if (row.classList.contains("on")) return;
  row.classList.add("on");
  haptic("medium");
  await new Promise((r) => setTimeout(r, 380));
  await collapse(row.closest(".swipe") || row);
  const body = await run("task.done", { id: task.id }, { quiet: true });
  if (body.ok) toast(t("done"), () => run("task.reopen", { id: task.id }, { quiet: true }), t("undo"));
}
async function dropTask(task) {
  if (await confirmSheet(t("sure_task"), t("remove"), task.text)) run("task.delete", { id: task.id }, { quiet: true });
}
function taskRow(task) {
  const row = h("div", { class: "row" },
    h("button", { type: "button", class: "check", "aria-label": t("mark_done"), onclick: (e) => { e.stopPropagation(); finishTask(task, row); } }, icon("check")),
    h("button", { type: "button", class: "main", style: "text-align:left", onclick: () => {
      haptic();
      sheet(task.text, h("div", { class: "btns" },
        button(t("remove"), () => { closeSheet(true); dropTask(task); }, "danger"),
        button(t("mark_done"), () => { closeSheet(); finishTask(task, row); }, "primary")));
    } }, h("div", { class: "title" }, task.text)));
  return swipeRow(row, () => dropTask(task));
}

const ring = (percent, label, color, size) => {
  const r = 27, length = 2 * Math.PI * r;
  const el = svg('<circle class="track" cx="32" cy="32" r="27"/><circle class="value" cx="32" cy="32" r="27" stroke="' + color + '" stroke-dasharray="' + length + '" stroke-dashoffset="' + length + '"/>', "0 0 64 64");
  el.setAttribute("width", size); el.setAttribute("height", size);
  const value = el.querySelector(".value");
  requestAnimationFrame(() => requestAnimationFrame(() => value.setAttribute("stroke-dashoffset", length * (1 - Math.max(0, Math.min(100, percent)) / 100))));
  return h("div", { class: "ring" }, el, h("span", null, label));
};

const hoursStrip = (hours) => h("div", { class: "glass" }, hours.map((item, i) =>
  h("div", { class: "hour" }, i === 0 ? t("now") : item.at.slice(0, 5), weatherArt(item.sky, item.night), h("b", null, item.temp + "°"))));
const skyClass = (w) => "sk-" + w.sky + (w.night ? " sk-night" : "");

const go = (screen) => () => { haptic("pick"); show(screen); };

function segmented(options, current, onPick, counts) {
  const thumb = h("span", { class: "thumb", style: "width:calc((100% - 6px) / " + options.length + ");transform:translateX(" + Math.max(0, options.findIndex((o) => o[0] === current)) * 100 + "%)" });
  const bar = h("div", { class: "seg", role: "tablist" }, thumb, options.map(([value, label], i) =>
    h("button", { type: "button", role: "tab", "aria-selected": value === current ? "true" : "false", onclick: () => {
      haptic("pick");
      thumb.style.transform = "translateX(" + i * 100 + "%)";
      setTimeout(() => onPick(value), 140);
    } }, label, counts && counts[value] ? h("em", null, counts[value]) : null)));
  return bar;
}

/* ---------- pages ---------- */
const RENDER = {};

RENDER.today = (d) => {
  const part = d.hour < 5 ? "night" : d.hour < 12 ? "morning" : d.hour < 18 ? "day" : d.hour < 23 ? "evening" : "night";
  const w = d.weather;
  const greeting = t(part) + (store.name ? ", " + store.name : "");
  const hero = h("button", { type: "button", class: "hero tap " + (w ? skyClass(w) : part === "night" ? "sk-night" : "sk-violet"), onclick: go("weather") },
    w ? weatherArt(w.sky, w.night, true) : null,
    h("div", { class: "small" }, d.date),
    h("div", { class: "title", style: "max-width:" + (w ? "60%" : "100%") }, greeting),
    w ? [h("div", { class: "big" }, w.temp + "°"), h("div", { class: "small" }, w.city + " · " + w.words + " · ↑" + w.high + "° ↓" + w.low + "°"), hoursStrip(w.hours.slice(0, 6))]
      : h("div", { class: "small", style: "margin-top:10px" }, d.city ? t("no_weather") : t("set_city")));

  const alerts = d.attention.map((a) => {
    const map = {
      approvals: ["key", "orange", () => { store.segment = "goals"; show("plan"); }],
      questions: ["question", "violet", () => { store.segment = "goals"; show("plan"); }],
      jobs: ["alert", "red", () => { store.segment = "work"; show("plan"); }],
      server: ["server", "red", () => show("server")],
      speaker: ["speaker", "orange", () => show("speaker")],
    }[a.kind];
    if (!map) return null;
    const sub = a.kind === "server" ? a.problems.map((p) => t("p_" + p)).join(", ") : a.kind === "speaker" ? t("attention_speaker_sub") : t("tap_to_open");
    return h("button", { type: "button", class: "alert tap", onclick: () => { haptic(); map[2](); } }, tile(map[0], map[1]),
      h("span", { class: "main" }, t("attention_" + a.kind, { n: a.count }), h("small", null, sub)), icon("chevron"));
  });

  const all = d.open + d.done;
  const tasks = h("section", { class: "card" },
    h("div", { class: "progress" },
      ring(all ? (d.done / all) * 100 : 0, all ? d.done + "/" + all : "0", "var(--green)", 64),
      h("div", null,
        h("b", null, !all ? t("no_tasks") : !d.open ? t("all_done") : t("done_of", { done: d.done, all })),
        h("small", null, !all ? t("add_first") : !d.open ? t("great_day") : t("left", { n: d.open })))),
    d.tasks.length ? h("div", { class: "inner" }, d.tasks.map(taskRow)) : null);

  const timeline = h("section", { class: "card" }, h("h2", null, t("timeline")),
    d.timeline.length ? d.timeline.map((item) => h("div", { class: "timeline " + item.kind }, h("time", null, item.time), h("i"), h("div", null, item.title)))
      : h("div", { class: "muted" }, t("free_day")),
    d.calendar_failed ? h("div", { class: "muted" }, t("calendar_failed")) : null);

  const quick = h("div", { class: "quick" }, [
    ["q_task", "plus", "green", () => addSheet("task")],
    ["q_reminder", "bell", "violet", () => addSheet("reminder")],
    ["q_pause", "pause", "orange", () => run("speaker.key", { key: "pause" })],
    ["q_chat", "chat", "blue", () => run("settings.new")],
  ].map(([label, name, color, action]) => h("button", { type: "button", class: "tap", onclick: () => { haptic(); action(); } }, tile(name, color), t(label))));

  return [hero, alerts.length ? h("div", null, alerts) : null, quick, tasks, timeline];
};

RENDER.plan = (d) => {
  const segments = [["tasks", t("tasks")], ["reminders", t("reminders")]];
  if (d.goals) segments.push(["goals", t("goals")]);
  segments.push(["work", t("work")]);
  if (!segments.some((s) => s[0] === store.segment)) store.segment = "tasks";
  // Only what waits for you carries a number; the lists show their own size.
  const counts = {
    goals: d.goals ? d.goals.approvals.length + d.goals.questions.length : 0,
    work: d.work.failed.length,
  };
  return [
    head(t("tab_plan"), null, refreshButton()),
    segmented(segments, store.segment, (value) => { store.segment = value; draw("fade"); }, counts),
    ...PLAN[store.segment](d),
  ];
};

const PLAN = {
  tasks: (d) => [
    d.tasks.length ? h("section", { class: "card flush" }, d.tasks.map(taskRow))
      : h("section", { class: "card" }, empty("check", "green", t("empty_tasks"), t("empty_tasks_sub"), button(t("add_task"), () => addSheet("task"), "primary"))),
    d.done.length ? [h("div", { class: "section" }, t("done_today")), h("section", { class: "card flush" }, d.done.map((task) =>
      h("button", { type: "button", class: "row on", onclick: () => { haptic(); run("task.reopen", { id: task.id }, { quiet: true }); } },
        h("span", { class: "check on" }, icon("check")), h("div", { class: "main" }, h("div", { class: "title" }, task.text)))))] : null,
  ],
  reminders: (d) => {
    if (!d.reminders.length) return [h("section", { class: "card" }, empty("bell", "violet", t("empty_reminders"), t("empty_reminders_sub"), button(t("add_reminder"), () => addSheet("reminder"), "primary")))];
    const remove = async (item) => { if (await confirmSheet(t("sure_reminder"), t("remove"), item.text)) run("reminder.delete", { id: item.id }, { quiet: true }); };
    return ["today", "tomorrow", "later"].map((group) => {
      const items = d.reminders.filter((r) => r.group === group);
      if (!items.length) return null;
      return [h("div", { class: "section" }, t(group)), h("section", { class: "card flush" }, items.map((item) => swipeRow(
        h("div", { class: "row" }, tile(item.agent ? "bolt" : "bell", item.agent ? "orange" : "violet"),
          h("button", { type: "button", class: "main", style: "text-align:left", onclick: () => {
            haptic();
            sheet(item.text, [h("p", { class: "muted" }, item.when), h("div", { class: "btns" },
              button(t("remove"), () => { closeSheet(true); remove(item); }, "danger"),
              button(t("plus_hour"), () => { closeSheet(); run("reminder.snooze", { id: item.id }); }, "primary"))]);
          } }, h("div", { class: "title" }, item.text), h("div", { class: "sub" }, item.when + (item.agent ? " · " + t("by_agent") : ""))),
          item.repeat ? null : button(t("plus_hour"), () => run("reminder.snooze", { id: item.id }), "small")),
        () => remove(item))))];
    });
  },
  goals: (d) => {
    const g = d.goals;
    const approvals = g.approvals.map((a) => h("section", { class: "card" },
      h("div", { class: "muted" }, a.goal), h("b", null, a.title),
      h("p", { class: "pre muted", style: "margin-top:6px" }, a.what),
      a.destructive ? h("div", { class: "pill red", style: "margin-top:8px" }, t("destructive")) : null,
      h("div", { class: "btns", style: "margin-top:12px" },
        button(t("deny"), () => run("step.no", { id: a.id })),
        button(t("allow"), async () => { if (!a.destructive || await confirmSheet(t("sure_step"), t("allow"), a.what)) run("step.ok", { id: a.id }); }, "primary"))));
    const questions = g.questions.map((q) => {
      const input = h("input", { type: "text", placeholder: t("answer_ph"), maxlength: 1500, enterkeyhint: "send" });
      const send = () => { if (input.value.trim()) run("step.answer", { id: q.id, text: input.value.trim() }); };
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
      return h("section", { class: "card" }, h("div", { class: "muted" }, q.goal), h("p", { class: "pre", style: "margin:4px 0 12px" }, q.question),
        h("div", { class: "field" }, input, h("button", { type: "button", class: "send tap", "aria-label": t("send"), onclick: send }, icon("send"))),
        h("div", { style: "margin-top:10px" }, button(t("skip"), () => run("step.skip", { id: q.id }), "small")));
    });
    const openGoal = (goal) => () => {
      haptic();
      const marks = { done: "✓", running: "●", waiting: "…", approval: "?", failed: "✕", skipped: "−", pending: "○" };
      sheet(goal.title, [
        goal.about ? h("p", { class: "pre muted" }, goal.about) : null,
        goal.deadline ? h("p", { class: "muted" }, t("deadline") + ": " + goal.deadline) : null,
        goal.summary ? h("p", { class: "pre", style: "margin-top:8px" }, goal.summary) : null,
        goal.steps.length ? [h("div", { class: "section", style: "padding-left:0;margin-top:10px" }, t("steps")), goal.steps.map((s) => h("div", { class: "timeline" }, h("time", { style: "width:18px" }, marks[s.status] || "○"), h("div", null, s.title)))] : null,
        h("div", { class: "btns" },
          goal.status === "paused" ? button(t("resume"), () => { closeSheet(); run("goal.resume", { id: goal.id }); }) : button(t("pause"), () => { closeSheet(); run("goal.pause", { id: goal.id }); }),
          button(t("finish"), () => { closeSheet(); run("goal.done", { id: goal.id }); }, "primary")),
        h("div", { style: "margin-top:8px" }, button(t("drop_goal"), async () => { closeSheet(true); if (await confirmSheet(t("sure_goal"), t("drop_goal"), goal.title)) run("goal.cancel", { id: goal.id }); }, "danger wide")),
      ]);
    };
    return [
      approvals.length ? [h("div", { class: "section" }, t("approvals")), approvals] : null,
      questions.length ? [h("div", { class: "section" }, t("questions")), questions] : null,
      g.items.length ? g.items.map((goal) => h("button", { type: "button", class: "card block tap", onclick: openGoal(goal) },
        h("div", { class: "between" }, h("b", { style: "overflow-wrap:anywhere" }, goal.title), h("span", { class: "pill " + (goal.status === "paused" ? "orange" : "green") }, t(goal.status === "paused" ? "paused" : "active"))),
        h("div", { class: "bar" }, h("i", { style: "width:" + (goal.total ? Math.round((goal.done / goal.total) * 100) : 0) + "%" })),
        h("div", { class: "between muted", style: "margin-top:8px" }, h("span", null, t("steps") + " " + goal.done + "/" + goal.total), h("span", null, goal.deadline))))
        : h("section", { class: "card" }, empty("target", "orange", t("empty_goals"), t("empty_goals_sub"), button(t("add_goal"), () => addSheet("goal"), "primary"))),
    ];
  },
  work: (d) => {
    const w = d.work;
    if (!w.sessions.length && !w.running.length && !w.failed.length && !w.done.length) return [h("section", { class: "card" }, empty("bolt", "blue", t("empty_work"), t("empty_work_sub")))];
    const busy = (items) => h("section", { class: "card flush" }, items.map((item) => h("div", { class: "row" }, h("span", { class: "pulse" }), h("div", { class: "main" }, h("div", { class: "title" }, item.title || "…")))));
    const result = async (item) => {
      haptic();
      const body = await run("job.show", { id: item.id }, { quiet: true });
      if (body.ok) sheet(t("result"), h("div", { class: "code" }, body.result));
    };
    return [
      w.sessions.length ? [h("div", { class: "section" }, t("sessions")), busy(w.sessions),
        h("div", { style: "margin-bottom:12px" }, button(t("stop_all"), async () => { if (await confirmSheet(t("sure_stop"), t("stop_all"))) run("sessions.stop"); }, "danger wide"))] : null,
      w.running.length ? [h("div", { class: "section" }, t("running")), busy(w.running)] : null,
      w.failed.length ? [h("div", { class: "section" }, t("failed")), w.failed.map((job) => h("section", { class: "card" },
        h("div", { style: "display:flex;gap:12px;align-items:center" }, tile("alert", "red"), h("div", { style: "min-width:0;overflow-wrap:anywhere" }, job.title)),
        h("div", { class: "btns", style: "margin-top:12px" },
          button(t("dismiss"), async () => { if (await confirmSheet(t("sure_dismiss"), t("dismiss"), job.title)) run("job.drop", { id: job.id }); }, "small"),
          button(t("result"), () => result(job), "small"),
          button(t("retry"), () => run("job.retry", { id: job.id }), "small primary"))))] : null,
      w.done.length ? [h("div", { class: "section" }, t("finished")), h("section", { class: "card flush" }, w.done.map((job) =>
        h("button", { type: "button", class: "row", onclick: () => result(job) }, tile(job.ok ? "check" : "stop", job.ok ? "green" : "gray"),
          h("div", { class: "main" }, h("div", { class: "title" }, job.title)), h("span", { class: "chev" }, icon("chevron")))))] : null,
    ];
  },
};

RENDER.weather = (d) => {
  const w = d.weather;
  if (!w) {
    return [head(t("tab_weather"), d.city || null, refreshButton()), h("section", { class: "card" },
      empty("weather", "blue", d.city ? t("weather_off") : t("set_city"), d.city ? t("weather_off_sub") : "", d.available ? button(t("change_city"), () => addSheet("city"), "primary") : null))];
  }
  const low = Math.min(...w.days.map((x) => x.low)), high = Math.max(...w.days.map((x) => x.high)), span = Math.max(1, high - low);
  const dayName = (iso, i) => i === 0 ? t("today") : new Date(iso + "T12:00:00").toLocaleDateString(locale(), { weekday: "short", day: "numeric" });
  const stat = (label, value) => h("div", { class: "card" }, h("h2", null, label), h("div", { class: "stat" }, value));
  const stats = [
    w.wind === null ? null : stat(t("wind"), w.wind + " " + t("ms")),
    w.humidity === null ? null : stat(t("humidity"), w.humidity + "%"),
    w.sunrise ? stat(t("sunrise"), w.sunrise) : null,
    w.sunset ? stat(t("sunset"), w.sunset) : null,
  ];
  return [
    h("div", { class: "hero " + skyClass(w), style: "min-height:250px;padding:20px" },
      weatherArt(w.sky, w.night, true),
      h("button", { type: "button", class: "pill tap", style: "background:rgba(255,255,255,.2);color:#fff", onclick: () => { haptic(); addSheet("city"); } }, icon("pin"), w.city),
      h("div", { class: "big", style: "font-size:92px;margin-top:22px" }, w.temp + "°"),
      h("div", { class: "title" }, w.words),
      h("div", { class: "small", style: "margin-top:6px" }, "↑" + w.high + "°  ↓" + w.low + "°" + (w.feels === null ? "" : "  ·  " + t("feels", { t: w.feels + "°" }))),
      hoursStrip(w.hours)),
    h("section", { class: "card" }, h("h2", null, t("week")), w.days.map((x, i) => h("div", { class: "week" },
      h("span", null, dayName(x.date, i)), weatherArt(x.sky, false, false, true), h("span", { class: "muted", title: x.words }, x.low + "°"),
      h("div", { class: "range" }, h("i", { style: "left:" + ((x.low - low) / span) * 100 + "%;right:" + ((high - x.high) / span) * 100 + "%" })),
      h("b", null, x.high + "°")))),
    h("div", { class: "grid2" }, stats),
  ];
};

RENDER.speaker = (d) => {
  const state = h("span", { class: "pill", style: "background:rgba(255,255,255,.2);color:#fff" }, d.ready ? t("speaker_ready") : t("speaker_off"));
  const eq = h("div", { class: "eq" }, Array.from({ length: 22 }, (_, i) => h("i", { style: "--n:" + ((i * 7) % 11) })));
  const hero = h("div", { class: "hero sk-violet" }, state, h("div", { class: "title", style: "margin-top:12px" }, t("station")), eq);
  if (!d.ready) return [head(t("tab_speaker")), hero, h("section", { class: "card" }, empty("speaker", "gray", t("speaker_off"), t("speaker_off_sub")))];
  let quiet = 0;
  const pulse = (on) => { eq.classList.toggle("live", on); clearTimeout(quiet); if (on) quiet = setTimeout(() => eq.classList.remove("live"), 6000); };
  const press = (key) => async () => {
    haptic("medium");
    pulse(!["pause", "stop"].includes(key));
    const body = await call("speaker", "speaker.key", { key }).catch((e) => ({ ok: false, say: "err_" + e.message }));
    if (!body.ok) { pulse(false); haptic("bad"); toast(body.text || t(body.say)); }
  };
  const keyButton = (key, glyph, cls) => h("button", { type: "button", class: "key tap " + (cls || ""), "aria-label": key, onclick: press(key) }, icon(glyph));
  const controls = h("section", { class: "card" },
    h("div", { class: "transport" }, keyButton("prev", "prev"), keyButton("pause", "pause"), keyButton("resume", "play", "main"), keyButton("next", "next")),
    h("div", { class: "volume" }, [["down", "minus"], ["stop", "stop"], ["up", "plus"]].map(([key, glyph]) => h("button", { type: "button", class: "tap", "aria-label": key, onclick: press(key) }, icon(glyph)))));
  const moods = h("div", { class: "moods" }, [["wave", "wave", "violet"], ["calm", "moon", "blue"], ["upbeat", "bolt", "orange"]].map(([key, glyph, color]) =>
    h("button", { type: "button", class: "tap c-" + color, onclick: press(key) }, icon(glyph), t(key))));
  const saying = store.mode === "say";
  const input = h("textarea", { rows: 2, maxlength: saying ? 900 : 100, placeholder: t(saying ? "say_ph" : "cmd_ph"), oninput: (e) => { store.draft = e.target.value; } });
  input.value = store.draft;
  const send = async () => {
    const text = input.value.trim();
    if (!text) { input.focus(); return; }
    haptic("medium");
    const body = await call("speaker", "speaker." + store.mode, { text }).catch((e) => ({ ok: false, say: "err_" + e.message }));
    if (body.ok) { store.draft = ""; input.value = ""; haptic("ok"); pulse(true); toast(t("speaker_sent")); }
    else { haptic("bad"); toast(body.text || t(body.say)); }
  };
  const composer = h("section", { class: "card" },
    segmented([["command", t("cmd")], ["say", t("say")]], store.mode, (value) => { store.mode = value; draw(""); }),
    h("div", { class: "field" }, input, h("button", { type: "button", class: "send tap", "aria-label": t("send"), onclick: send }, icon("send"))),
    saying ? null : h("div", { class: "chips" }, t("cmd_chips").split("|").map((text) => h("button", { type: "button", class: "chip tap", onclick: () => { haptic("pick"); store.draft = text; input.value = text; send(); } }, text))));
  return [head(t("tab_speaker")), hero, controls, h("div", { class: "section" }, t("mood")), moods, composer,
    d.rejected ? h("div", { class: "alert" }, tile("alert", "orange"), h("span", { class: "main" }, t("attention_speaker"), h("small", null, t("attention_speaker_sub")))) : null];
};

const linkRow = (glyph, color, title, sub, onclick, right) => h("button", { type: "button", class: "row", onclick: () => { haptic(); onclick(); } },
  tile(glyph, color), h("div", { class: "main" }, h("div", { class: "title" }, title), sub ? h("div", { class: "sub" }, sub) : null), right || null, h("span", { class: "chev" }, icon("chevron")));

RENDER.more = (d) => [
  head(t("tab_more"), t("more_sub")),
  h("section", { class: "card flush" },
    linkRow("server", d.server.problems.length ? "red" : "green", t("server"), d.server.problems.length ? d.server.problems.map((p) => t("p_" + p)).join(", ") : d.server.known ? t("ok_title") : t("no_data"), () => show("server")),
    linkRow("memory", "violet", t("memory"), t("facts", { n: d.memory }), () => show("memory")),
    linkRow("settings", "gray", t("settings"), null, () => show("settings"))),
  h("section", { class: "card flush" }, linkRow("chat", "blue", t("chat"), null, () => tg && tg.close())),
];

RENDER.server = (d) => {
  const bad = d.problems.length > 0;
  const color = (value, limit) => (value >= limit ? "var(--danger)" : value >= limit - 15 ? "var(--orange)" : "var(--green)");
  const gauge = (label, value, limit) => value === null ? null : h("div", { class: "card" }, ring(value, value + "%", color(value, limit), 96), h("div", { class: "muted" }, label));
  const fact = (label, value) => value === null || value === undefined ? null : h("div", { class: "card" }, h("h2", null, label), h("div", { class: "stat" }, value));
  const w = d.watch;
  return [
    head(t("server"), null, refreshButton()),
    h("div", { class: "hero " + (bad ? "sk-bad" : d.known ? "sk-ok" : "sk-cloud") },
      h("div", { class: "title" }, !d.known ? t("no_data") : bad ? t("bad_title") : t("ok_title")),
      bad ? h("div", { class: "small", style: "margin-top:4px" }, d.problems.map((p) => t("p_" + p)).join(", ")) : null,
      d.uptime ? h("div", { class: "small", style: "margin-top:4px" }, t("up", { t: d.uptime })) : null),
    h("div", { class: "gauges" }, gauge(t("disk"), d.disk, 85), gauge(t("ram"), d.memory, 90)),
    h("div", { class: "grid2" },
      fact(t("load"), d.load === null || d.load === undefined ? null : Number(d.load).toFixed(2)),
      fact(t("units"), d.failed_units),
      fact(t("cert"), d.cert === null || d.cert === undefined ? null : d.cert + " " + t("days"))),
    h("section", { class: "card" },
      h("div", { class: "between" },
        h("div", null, h("b", null, t("watch")), h("div", { class: "muted" }, !w.available ? t("watch_off") : (w.paused ? t("watch_paused") : t("watch_on")) + (w.last ? " · " + t("watch_last", { t: w.last }) : ""))),
        w.available ? h("button", { type: "button", class: "switch" + (w.paused ? "" : " on"), role: "switch", "aria-checked": w.paused ? "false" : "true", "aria-label": t("watch"), onclick: (e) => { haptic("medium"); e.currentTarget.classList.toggle("on"); run(w.paused ? "watch.resume" : "watch.pause", {}, { quiet: true }); } }) : null),
      w.problems && w.problems.length ? w.problems.map((text) => h("div", { class: "pill red", style: "margin-top:8px;white-space:normal" }, text)) : null,
      w.available ? h("div", { style: "margin-top:12px" }, button(t("watch_now"), () => run("watch.now"), "wide")) : null),
  ];
};

RENDER.memory = (d) => {
  const list = h("div");
  const fill = () => {
    const needle = store.filter.trim().toLowerCase();
    const facts = d.facts.filter((f) => !needle || f.text.toLowerCase().includes(needle));
    list.replaceChildren(facts.length ? h("section", { class: "card flush" }, facts.map((fact) => {
      const forget = async () => { if (await confirmSheet(t("sure_forget"), t("forget"), fact.text)) run("memory.delete", { id: fact.id }, { quiet: true }); };
      return swipeRow(h("button", { type: "button", class: "row", onclick: () => {
        haptic();
        sheet(null, [h("p", { class: "pre" }, fact.text), h("div", { class: "btns" }, button(t("close"), () => closeSheet()), button(t("forget"), () => { closeSheet(true); forget(); }, "danger"))]);
      } }, tile("memory", "violet"), h("div", { class: "main" }, h("div", { class: "title" }, fact.text))), forget);
    })) : h("section", { class: "card" }, d.facts.length ? empty("memory", "gray", t("nothing_found"), "") : empty("memory", "violet", t("empty_memory"), t("empty_memory_sub"), d.available ? button(t("add_fact"), () => addSheet("fact"), "primary") : null)));
  };
  const search = h("input", { type: "search", placeholder: t("memory_search"), oninput: (e) => { store.filter = e.target.value; fill(); } });
  search.value = store.filter;
  fill();
  return [head(t("memory"), t("facts", { n: d.facts.length })), d.facts.length > 5 ? h("div", { class: "field", style: "margin-bottom:12px" }, search) : null, list];
};

RENDER.settings = (d) => {
  const choose = (title, verb, block, prefix) => h("section", { class: "card" }, h("h2", null, title),
    segmented(block.options.map((o) => [o, t(prefix + o)]), block.value, (value) => run(verb, { value }, { quiet: true })));
  return [
    head(t("settings")),
    d.voice ? choose(t("voice"), "settings.voice", d.voice, "voice_") : null,
    choose(t("style"), "settings.style", d.style, "style_"),
    d.weather ? h("section", { class: "card flush" }, linkRow("pin", "blue", t("city"), d.city || "?", () => addSheet("city"))) : null,
    h("section", { class: "card" }, h("h2", null, t("keyboard")), h("div", { class: "btns" },
      button(t("hide"), () => run("settings.keyboard", { value: "off" })),
      button(t("show"), () => run("settings.keyboard", { value: "on" })))),
    h("section", { class: "card" }, button(t("new_chat"), () => run("settings.new"), "wide primary")),
  ];
};

/* ---------- frame ---------- */
const SKELETON = { today: [290, 78, 150, 130], plan: [44, 220, 90], weather: [330, 260], speaker: [150, 170, 90], more: [180, 60], server: [110, 150, 90], memory: [60, 240], settings: [100, 100, 60] };

function problemCard(kind) {
  const close = kind !== "net" && kind !== "failed";
  return h("section", { class: "card", style: "margin-top:12vh" }, empty(kind === "net" ? "wind" : kind === "owner" ? "lock" : "alert", kind === "net" || kind === "failed" ? "orange" : "gray",
    t("err_" + kind), t("err_" + kind + "_sub"),
    close ? (tg && tg.initData ? button(t("close"), () => tg.close(), "primary") : null) : button(t("retry_load"), () => { store.problem = ""; draw(""); load(store.screen); }, "primary")));
}

function drawTabs() {
  const current = parents[store.screen] || store.screen;
  let thumb = tabsBar.querySelector(".thumb");
  if (!thumb || tabsBar.dataset.lang !== lang) {
    thumb = h("span", { class: "thumb" });
    tabsBar.dataset.lang = lang;
    tabsBar.replaceChildren(thumb, ...TABS.map((name) => h("button", { type: "button", "data-tab": name, onclick: () => {
      haptic("pick");
      if (store.screen === name) { window.scrollTo({ top: 0, behavior: "smooth" }); load(name); }
      else show(name);
    } }, icon(name), t("tab_" + name))));
  }
  thumb.style.transform = "translateX(" + TABS.indexOf(current) * 100 + "%)";
  tabsBar.querySelectorAll("button").forEach((b) => {
    const on = b.dataset.tab === current;
    b.classList.toggle("on", on);
    if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
}

function drawFab() {
  const cached = store.cache[store.screen];
  let kind = null;
  if (cached && !store.problem) {
    if (store.screen === "plan") kind = { tasks: "task", reminders: "reminder", goals: "goal" }[store.segment] || null;
    if (store.screen === "memory" && cached.data.available) kind = "fact";
  }
  fab.hidden = !kind;
  if (kind) {
    fab.replaceChildren(icon("plus"));
    fab.setAttribute("aria-label", t("add"));
    fab.onclick = () => { haptic("medium"); addSheet(kind); };
  }
}

/* "enter" replays the entrance; "" swaps the content in place. */
function draw(motion) {
  const cached = store.cache[store.screen];
  view.className = "";
  let nodes, kind;
  if (store.problem) { nodes = [problemCard(store.problem)]; kind = "problem"; }
  else if (!cached) { nodes = SKELETON[store.screen].map((height) => h("div", { class: "skel", style: "height:" + height + "px" })); kind = "skeleton"; }
  else { nodes = RENDER[store.screen](cached.data); kind = "page"; }
  const first = view.dataset.kind !== "page" && kind === "page";
  nodes = nodes.flat(4).filter(Boolean);
  nodes.forEach((node, i) => node.style.setProperty("--i", Math.min(i, 8)));
  const y = window.scrollY;
  view.replaceChildren(...nodes);
  view.dataset.kind = kind;
  if (motion || first) {
    view.offsetHeight;
    view.className = "enter " + (motion === "fwd" || motion === "back" ? motion : "");
  } else window.scrollTo(0, y);
  tabsBar.hidden = ["auth", "expired", "owner"].includes(store.problem);
  drawTabs();
  drawFab();
}

function backButton() {
  if (!since("6.1")) return;
  if (sheetOpen || parents[store.screen]) tg.BackButton.show();
  else tg.BackButton.hide();
}

function show(screen) {
  if (!PAGES.includes(screen)) screen = "today";
  const from = store.screen;
  let motion = "enter";
  if (parents[screen] && !parents[from]) motion = "fwd";
  else if (parents[from] && !parents[screen]) motion = "back";
  else if (TABS.indexOf(screen) !== TABS.indexOf(from)) motion = TABS.indexOf(screen) > TABS.indexOf(from) ? "fwd" : "back";
  closeSheet(true);
  store.screen = screen;
  store.problem = "";
  store.filter = "";
  draw(motion);
  window.scrollTo(0, 0);
  backButton();
  load(screen, true);
}

function theme() {
  const dark = tg && tg.colorScheme ? tg.colorScheme === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.scheme = dark ? "dark" : "light";
  if (since("6.1")) {
    tg.setHeaderColor("secondary_bg_color");
    tg.setBackgroundColor("secondary_bg_color");
  }
  if (since("7.10")) tg.setBottomBarColor("secondary_bg_color");
}

if (tg) {
  tg.ready();
  tg.expand();
  if (since("7.7")) tg.disableVerticalSwipes();
  if (tg.onEvent) tg.onEvent("themeChanged", theme);
  if (since("6.1")) tg.BackButton.onClick(() => { haptic(); if (sheetOpen) closeSheet(); else show(parents[store.screen] || "today"); });
}
theme();
document.addEventListener("visibilitychange", () => { if (!document.hidden && !sheetOpen && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) load(store.screen, true); });

const asked = new URLSearchParams(location.search).get("s");
store.screen = PAGES.includes(asked) ? asked : "today";
if (!tg || !tg.initData) { store.problem = "auth"; draw(""); }
else { draw(""); backButton(); load(store.screen); }
})();
