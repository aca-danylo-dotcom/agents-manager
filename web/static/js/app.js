/* ============================================================
   Agent Stats — логика дашбордов
   Точка входа: <body data-page="...">, см. запуск внизу файла.

   Данные приходят одним объектом от api.js: с сервера — из базы, без
   сервера — тестовые из mock-data.js. Формат одинаковый, поэтому весь
   счёт ниже не знает, откуда цифры; про режим говорит M.live.
   ============================================================ */

(function () {
  'use strict';

  var M = null;                   // снимок данных, заполняется перед отрисовкой
  var API = window.AgentStatsApi; // запросы к серверу, см. api.js
  var state = { period: 30 };
  var redraws = [];               // перерисовка графиков при ресайзе

  /* ---------- форматирование ---------- */

  var NBSP = ' ';

  function fmtInt(n) {
    return Math.round(n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
  }
  function fmtMoney(n) { return fmtInt(n) + NBSP + '₴'; }
  function fmtPct(x, digits) {
    return (x * 100).toFixed(digits === undefined ? 1 : digits).replace('.', ',') + '%';
  }
  function fmtSec(ms) { return (ms / 1000).toFixed(1).replace('.', ',') + NBSP + 'с'; }
  function fmtTokens(n) {
    if (n >= 1e6) return (n / 1e6).toFixed(1).replace('.', ',') + NBSP + 'млн';
    if (n >= 1e3) return Math.round(n / 1e3) + NBSP + 'тыс';
    return fmtInt(n);
  }
  function fmtDate(d) {
    return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
  }
  function fmtDateTime(d) {
    return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }) + ', ' +
      d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
  }
  function fmtAgo(min) {
    if (min === null || min === undefined) return 'событий ещё не было';
    if (min < 60) return min + NBSP + 'мин назад';
    var h = Math.floor(min / 60), m = min % 60;
    return h + NBSP + 'ч' + (m ? ' ' + m + NBSP + 'мин' : '') + ' назад';
  }
  function plural(n, one, few, many) {
    var a = Math.abs(n) % 100, b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b > 1 && b < 5) return few;
    if (b === 1) return one;
    return many;
  }

  /* ---------- расчёт метрик за период ---------- */

  // Оценка «сколько раз в среднем один и тот же человек обращается за период».
  // Нужна только демо-данным: сервер присылает agent.periods, где уникальные
  // клиенты посчитаны честным distinct, и тогда оценка не используется.
  var VISITS_PER_USER = { 1: 1.04, 7: 1.15, 30: 1.9, 90: 2.6 };

  // норма времени ответа, с которой сравниваем агента в блоке «Как работает агент»
  var REPLY_NORM_MS = 5000;

  function slice(agent, period, shift) {
    var end = agent.days.length - (shift || 0) * period;
    return agent.days.slice(Math.max(0, end - period), Math.max(0, end));
  }

  function sumDays(days) {
    var t = {
      ops: 0, messages: 0, automated: 0, users: 0, repeatUsers: 0, replySum: 0, waitSum: 0,
      tokensIn: 0, tokensOut: 0, cost: 0, errors: 0
    };
    var goals = {};
    days.forEach(function (d) {
      // токенов и себестоимости в клиентском слое нет вовсе — считаем их нулём,
      // иначе одно отсутствующее поле превратило бы всю сумму в NaN
      for (var k in t) t[k] += d[k] || 0;
      // цели — словарь на день, у каждого бота свой набор имён
      for (var g in (d.goals || {})) goals[g] = (goals[g] || 0) + d.goals[g];
    });
    t.goals = goals;
    return t;
  }

  /** Сколько раз бот довёл дело до результата — по всем целям сразу. */
  function goalTotal(goals) {
    var sum = 0;
    for (var g in (goals || {})) sum += goals[g];
    return sum;
  }

  function zeros(n) {
    var out = [];
    for (var i = 0; i < n; i++) out.push(0);
    return out;
  }

  /** Пустая история: только что созданный агент ещё не прислал ни одного события. */
  function blankDays(count) {
    var out = [];
    for (var i = count - 1; i >= 0; i--) {
      var d = new Date(M.today.getFullYear(), M.today.getMonth(), M.today.getDate() - i);
      out.push({
        date: d, ops: 0, messages: 0, automated: 0, users: 0, repeatUsers: 0, replySum: 0,
        waitSum: 0, tokensIn: 0, tokensOut: 0, cost: 0, errors: 0, goals: {}
      });
    }
    return out;
  }

  /**
   * Уникальные и повторные клиенты за период.
   * Сервер считает их честно (один человек за неделю — один), тестовые данные
   * знают только дневные суммы, поэтому для них остаётся прежняя оценка.
   */
  function usersOverPeriod(agent, period, dayTotals) {
    var known = agent.periods && agent.periods[period];
    if (known) {
      return {
        unique: known.users,
        repeatShare: known.users ? known.repeat / known.users : 0
      };
    }
    return {
      unique: Math.round(dayTotals.users / (VISITS_PER_USER[period] || 2)),
      repeatShare: dayTotals.users ? dayTotals.repeatUsers / dayTotals.users : 0
    };
  }

  /**
   * Все метрики одного агента за период. Клиентские и внутренние вместе —
   * страница показывает только то, что положено её роли.
   */
  function agentStats(agent, period) {
    var client = M.clients[agent.clientId];
    var cur = sumDays(slice(agent, period, 0));
    var prev = sumDays(slice(agent, period, 1));

    var people = usersOverPeriod(agent, period, cur);
    var savedHours = cur.ops * client.manualMin / 60;
    // абонплата может быть не задана — тогда ни стоимости агента, ни ROI нет
    var clientCost = client.fee ? client.fee * period / 30 : 0;

    return {
      period: period,
      agent: agent,
      client: client,
      days: slice(agent, period, 0),

      // обращение — это разговор целиком, а не каждая реплика бота: серия
      // сообщений одного клиента склеена сервером (см. SESSION_GAP_MIN)
      ops: cur.ops,
      opsPrev: prev.ops,
      opsDelta: prev.ops ? (cur.ops - prev.ops) / prev.ops : 0,
      messages: cur.messages,

      uniqueUsers: people.unique,
      repeatShare: people.repeatShare,
      autoPct: cur.ops ? cur.automated / cur.ops : 0,
      escalated: cur.ops - cur.automated,

      // а вот скорость — свойство реплики, а не разговора: делим на сообщения
      avgReply: cur.messages ? cur.replySum / cur.messages : 0,
      avgWait: cur.messages ? cur.waitSum / cur.messages : 0,

      goals: cur.goals,
      goalsTotal: goalTotal(cur.goals),
      goalsPrev: goalTotal(prev.goals),

      tokensIn: cur.tokensIn,
      tokensOut: cur.tokensOut,
      apiCost: cur.cost,
      costPerOp: cur.ops ? cur.cost / cur.ops : 0,
      apiCostPrev: prev.cost,

      errors: cur.errors,
      // ошибка случается на сообщении, а не на разговоре — знаменатель тот же
      errorRate: (cur.messages + cur.errors) ? cur.errors / (cur.messages + cur.errors) : 0,
      successRate: (cur.messages + cur.errors) ? cur.messages / (cur.messages + cur.errors) : 1,

      savedHours: savedHours,
      savedDays: savedHours / 8,
      savedMoney: savedHours * client.hourlyRate,
      clientCost: clientCost,
      roi: clientCost ? (savedHours * client.hourlyRate - clientCost) / clientCost : 0,
      margin: clientCost - cur.cost,

      // событий не было вовсе — это не «активен», это «связи ещё не было»
      online: agent.lastSeenMin !== null && agent.lastSeenMin !== undefined &&
        agent.lastSeenMin < M.offlineAfterMin
    };
  }

  /** Сумма по нескольким агентам (клиент целиком или всё агентство). */
  function groupStats(agentIds, period) {
    var parts = agentIds.map(function (id) { return agentStats(M.agents[id], period); });
    var g = {
      period: period, parts: parts, agentIds: agentIds,
      ops: 0, opsPrev: 0, messages: 0, uniqueUsers: 0, escalated: 0, automated: 0,
      goals: {}, goalsTotal: 0, goalsPrev: 0,
      tokensIn: 0, tokensOut: 0, apiCost: 0, apiCostPrev: 0, errors: 0,
      savedHours: 0, savedMoney: 0, clientCost: 0, replyW: 0, offline: 0
    };
    parts.forEach(function (s) {
      g.ops += s.ops; g.opsPrev += s.opsPrev; g.messages += s.messages;
      g.uniqueUsers += s.uniqueUsers; g.escalated += s.escalated;
      g.automated += s.ops - s.escalated;
      g.goalsTotal += s.goalsTotal; g.goalsPrev += s.goalsPrev;
      for (var name in s.goals) g.goals[name] = (g.goals[name] || 0) + s.goals[name];
      g.tokensIn += s.tokensIn; g.tokensOut += s.tokensOut;
      g.apiCost += s.apiCost; g.apiCostPrev += s.apiCostPrev;
      g.errors += s.errors;
      g.savedHours += s.savedHours; g.savedMoney += s.savedMoney;
      // среднее по группе взвешено сообщениями: агент с тремя репликами не должен
      // весить столько же, сколько агент с тремя сотнями
      g.replyW += s.avgReply * s.messages;
      if (!s.online) g.offline++;
    });
    // абонплату клиента считаем один раз, а не по числу его агентов
    var seen = {};
    parts.forEach(function (s) {
      if (seen[s.client.id]) return;
      seen[s.client.id] = 1;
      g.clientCost += s.clientCost;
    });

    g.opsDelta = g.opsPrev ? (g.ops - g.opsPrev) / g.opsPrev : 0;
    g.goalsDelta = g.goalsPrev ? (g.goalsTotal - g.goalsPrev) / g.goalsPrev : 0;
    g.autoPct = g.ops ? g.automated / g.ops : 0;
    g.avgReply = g.messages ? g.replyW / g.messages : 0;
    g.costPerOp = g.ops ? g.apiCost / g.ops : 0;
    g.errorRate = (g.messages + g.errors) ? g.errors / (g.messages + g.errors) : 0;
    g.successRate = 1 - g.errorRate;
    g.savedDays = g.savedHours / 8;
    g.margin = g.clientCost - g.apiCost;
    g.roi = g.clientCost ? (g.savedMoney - g.clientCost) / g.clientCost : 0;
    return g;
  }

  /** Дневной ряд по группе агентов — для общих графиков. */
  function groupSeries(agentIds, period, field) {
    var out = [];
    agentIds.forEach(function (id) {
      slice(M.agents[id], period, 0).forEach(function (d, i) {
        out[i] = (out[i] || 0) + d[field];
      });
    });
    return out;
  }

  /** Прогноз расхода до конца месяца по темпу последних 14 дней. */
  function monthForecast(agentIds) {
    var perDay = 0;
    agentIds.forEach(function (id) {
      var s = sumDays(slice(M.agents[id], 14, 0));
      perDay += s.cost / 14;
    });
    var d = M.today;
    var inMonth = new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
    var spent = 0;
    agentIds.forEach(function (id) {
      M.agents[id].days.forEach(function (day) {
        if (day.date.getMonth() === d.getMonth() && day.date.getFullYear() === d.getFullYear()) spent += day.cost;
      });
    });
    return { spent: spent, forecast: spent + perDay * (inMonth - d.getDate()) };
  }

  /* ---------- вспомогательный DOM ---------- */

  function el(id) { return document.getElementById(id); }
  function css(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }
  function deltaHtml(x, invert) {
    if (!isFinite(x) || x === 0) return '<span class="delta">без изменений</span>';
    var up = x > 0;
    var good = invert ? !up : up;
    return '<span class="delta ' + (good ? 'up' : 'down') + '">' +
      (up ? '+' : '−') + Math.abs(x * 100).toFixed(0) + '% к прошлому периоду</span>';
  }
  /* Иконки — инлайном, чтобы страница оставалась одним файлом без внешних запросов. */
  function svg(paths) {
    return '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + paths + '</svg>';
  }
  var ICON = {
    chat: svg('<path d="M21 12a8 8 0 0 1-8 8H5l-2 2v-9a8 8 0 0 1 8-8h2a8 8 0 0 1 8 7z"/>'),
    users: svg('<circle cx="9" cy="8" r="3.2"/><path d="M3 20a6 6 0 0 1 12 0"/><path d="M16 5.5a3.2 3.2 0 0 1 0 6"/><path d="M18 14.6a6 6 0 0 1 3 5.4"/>'),
    bolt: svg('<path d="M13 3L5 14h6l-1 7 8-11h-6l1-7z"/>'),
    clock: svg('<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>'),
    refresh: svg('<path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4v4h-4"/>'),
    sliders: svg('<path d="M4 8h10M18 8h2M4 16h4M12 16h8"/><circle cx="16" cy="8" r="2"/><circle cx="10" cy="16" r="2"/>'),
    download: svg('<path d="M12 4v10"/><path d="M8 11l4 4 4-4"/><path d="M5 19h14"/>'),
    // цель достигнута: календарь с галочкой — записи, отмены, переносы
    check: svg('<rect x="3.5" y="5" width="17" height="15" rx="2.5"/><path d="M8 3v4M16 3v4M3.5 10h17"/><path d="M9 15l2 2 4-4"/>')
  };

  // человеческие названия целей: бот шлёт код, дашборд знает те, что встречал.
  // Незнакомая цель не теряется — попадает в общий счётчик и в подпись как есть.
  var GOAL_NAMES = {
    booking: 'записей',
    cancel: 'отмен',
    reschedule: 'переносов'
  };

  /** «12 записей · 2 отмены» — расшифровка целей под плиткой. */
  function goalsCaption(goals, skip) {
    var parts = [];
    for (var name in (goals || {})) {
      if (!goals[name] || name === skip) continue;
      parts.push(fmtInt(goals[name]) + NBSP + (GOAL_NAMES[name] || name));
    }
    return parts.join(' · ');
  }

  /**
   * Плитка «до чего бот довёл дело». Записи — главная цифра, отмены и переносы
   * идут отдельной строкой: складывать их с записями нельзя, это разные события.
   * Бот без записей (другая ниша) показывает общий счёт своих целей.
   */
  function goalsKpi(s, withIcon) {
    var booking = s.goals.booking || 0;
    var hasBooking = 'booking' in s.goals || s.goalsTotal === 0;
    var caption = goalsCaption(s.goals, hasBooking ? 'booking' : null);
    return kpi(hasBooking ? 'Записей создано' : 'Целей достигнуто',
      fmtInt(hasBooking ? booking : s.goalsTotal),
      '<span class="delta">' + (caption || 'клиентов довёл до результата') + '</span>', 'good',
      // иконка — только там, где иконки есть у соседних плиток
      withIcon ? { tone: 'i5', svg: ICON.check } : null);
  }

  /**
   * Отдельное окно «сколько людей агент записал»: крупная цифра, разбивка
   * отмен/переносов и записи по дням. Есть только у агентов с целью booking —
   * остальным (поддержка, лиды) карточка просто не показывается.
   * Возвращает функцию перерисовки графика или null, если карточки нет.
   */
  function goalsPanel(prefix, s) {
    var card = el(prefix + 'Card');
    if (!card) return null;
    if (!('booking' in s.goals)) { card.hidden = true; return null; }
    card.hidden = false;

    var booking = s.goals.booking || 0;
    var share = s.ops ? Math.min(1, booking / s.ops) : 0;

    el(prefix + 'Box').innerHTML =
      '<span class="label">Записей ' + periodWord(state.period) + '</span>' +
      '<span class="value">' + fmtInt(booking) + '</span>' +
      '<span class="note">это <b>' + fmtInt(booking) + NBSP +
      plural(booking, 'человек', 'человека', 'человек') + '</b>, которых агент записал сам — ' +
      'из <b>' + fmtInt(s.ops) + '</b> ' +
      plural(s.ops, 'обращения', 'обращений', 'обращений') + '</span>';

    var rows = meterRow('Обращений закончились записью', fmtPct(share, 0), share,
      'остальные — вопросы, на которые агент просто ответил', 'good');
    ['cancel', 'reschedule'].forEach(function (name) {
      if (!(name in s.goals)) return;
      var n = s.goals[name] || 0;
      rows += meterRow(name === 'cancel' ? 'Отмен через бота' : 'Переносов через бота',
        fmtInt(n), booking ? Math.min(1, n / booking) : 0,
        'тренеру не пришлось разбираться вручную');
    });
    el(prefix + 'Meters').innerHTML = rows;

    var days = s.days;
    return function () {
      drawBars(prefix + 'Chart', days.map(function (d) { return (d.goals || {}).booking || 0; }), {
        height: 220,
        labels: days.map(function (d, i) {
          var step = Math.ceil(days.length / 5);
          return i % step === 0 ? fmtDate(d.date) : '';
        })
      });
    };
  }

  function kpi(label, value, extra, cls, icon) {
    var body = '<span class="label">' + label + '</span>' +
      '<span class="value' + (cls ? ' ' + cls : '') + '">' + value + '</span>' +
      (extra ? extra : '');
    if (!icon) return '<div class="kpi">' + body + '</div>';
    return '<div class="kpi with-ico"><span class="ico ' + icon.tone + '">' + icon.svg + '</span>' +
      '<span class="body">' + body + '</span></div>';
  }

  /** Строка «показатель + полоска» для блока «Как работает агент». */
  function meterRow(name, valueText, fill, note, tone) {
    return '<div class="meter-row">' +
      '<span class="top"><span class="m-name">' + name + '</span>' +
      '<span class="m-val">' + valueText + '</span></span>' +
      '<span class="meter-track"><span class="meter-fill' + (tone ? ' ' + tone : '') +
      '" style="width:' + Math.round(Math.max(0, Math.min(1, fill)) * 100) + '%"></span></span>' +
      (note ? '<span class="m-note">' + note + '</span>' : '') +
      '</div>';
  }

  function noteCard(tone, icon, title, text) {
    return '<div class="note-card"><span class="ico ' + tone + '">' + icon + '</span>' +
      '<span><span class="t">' + title + '</span><br><span class="d">' + text + '</span></span></div>';
  }
  function statusPill(online, min) {
    return '<span class="status-pill"><span class="dot ' + (online ? 'ok' : 'down') + '"></span>' +
      (online ? 'активен' : 'нет связи') + (min !== undefined ? ' · ' + fmtAgo(min) : '') + '</span>';
  }

  var toastTimer;
  function toast(text) {
    var t = el('toast');
    if (!t) return;
    t.textContent = text;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove('show'); }, 2600);
  }

  /* ---------- графики на canvas ---------- */

  function prep(c, height) {
    if (!c || !c.clientWidth) return null;          // скрытый канвас — рисовать нечего
    var dpr = window.devicePixelRatio || 1;
    var w = c.clientWidth, h = height || 170;
    c.style.height = h + 'px';
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
    var ctx = c.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx: ctx, w: w, h: h };
  }

  function niceMax(v) {
    if (v <= 0) return 1;
    var mag = Math.pow(10, Math.floor(Math.log10(v)));
    var n = v / mag;
    var step = n <= 1.2 ? 1.2 : n <= 2 ? 2 : n <= 3 ? 3 : n <= 5 ? 5 : n <= 8 ? 8 : 10;
    return step * mag;
  }

  /** Линия с заливкой: динамика по дням. */
  function drawLine(canvasId, values, opts) {
    opts = opts || {};
    var c = el(canvasId);
    var p = prep(c, opts.height || 180);
    if (!p) return;
    var ctx = p.ctx, w = p.w, h = p.h;
    var padL = 44, padR = 8, padT = 12, padB = 22;
    var plotW = w - padL - padR, plotH = h - padT - padB;
    var max = niceMax(Math.max.apply(null, values.concat([1])));

    var grid = css('--border'), muted = css('--text-muted');
    ctx.font = '11px -apple-system, Segoe UI, sans-serif';
    ctx.textBaseline = 'middle';

    for (var g = 0; g <= 3; g++) {
      var y = padT + plotH * (g / 3);
      ctx.strokeStyle = grid; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(padL, y + 0.5); ctx.lineTo(w - padR, y + 0.5); ctx.stroke();
      ctx.fillStyle = muted; ctx.textAlign = 'right';
      ctx.fillText(fmtInt(max * (1 - g / 3)), padL - 8, y);
    }

    var xAt = function (i) {
      return padL + (values.length > 1 ? plotW * i / (values.length - 1) : plotW / 2);
    };
    var yAt = function (v) { return padT + plotH - plotH * (v / max); };

    var a1 = css('--accent-1'), a2 = css('--accent-2');
    var fill = ctx.createLinearGradient(0, padT, 0, padT + plotH);
    fill.addColorStop(0, hexA(a2, 0.28));
    fill.addColorStop(1, hexA(a2, 0));

    ctx.beginPath();
    ctx.moveTo(xAt(0), yAt(values[0]));
    values.forEach(function (v, i) { ctx.lineTo(xAt(i), yAt(v)); });
    ctx.lineTo(xAt(values.length - 1), padT + plotH);
    ctx.lineTo(xAt(0), padT + plotH);
    ctx.closePath();
    ctx.fillStyle = fill; ctx.fill();

    ctx.beginPath();
    values.forEach(function (v, i) { i ? ctx.lineTo(xAt(i), yAt(v)) : ctx.moveTo(xAt(i), yAt(v)); });
    var stroke = ctx.createLinearGradient(padL, 0, w - padR, 0);
    stroke.addColorStop(0, a1); stroke.addColorStop(1, a2);
    ctx.strokeStyle = stroke; ctx.lineWidth = 2; ctx.lineJoin = 'round';
    ctx.stroke();

    var lx = xAt(values.length - 1), ly = yAt(values[values.length - 1]);
    ctx.beginPath(); ctx.arc(lx, ly, 3.5, 0, Math.PI * 2);
    ctx.fillStyle = a2; ctx.fill();
    ctx.beginPath(); ctx.arc(lx, ly, 6.5, 0, Math.PI * 2);
    ctx.strokeStyle = hexA(a2, 0.35); ctx.lineWidth = 2; ctx.stroke();

    if (opts.labels && opts.labels.length) {
      ctx.fillStyle = muted; ctx.textAlign = 'center';
      var picks = [0, Math.floor((values.length - 1) / 2), values.length - 1];
      picks.forEach(function (i, n) {
        ctx.textAlign = n === 0 ? 'left' : n === 2 ? 'right' : 'center';
        ctx.fillText(opts.labels[i], xAt(i), h - padB / 2 + 2);
      });
    }
  }

  /** Столбики: нагрузка по часам, расходы по дням. */
  function drawBars(canvasId, values, opts) {
    opts = opts || {};
    var c = el(canvasId);
    var p = prep(c, opts.height || 160);
    if (!p) return;
    var ctx = p.ctx, w = p.w, h = p.h;
    var padL = 40, padR = 6, padT = 10, padB = 20;
    var plotW = w - padL - padR, plotH = h - padT - padB;
    var max = niceMax(Math.max.apply(null, values.concat([1])));
    var grid = css('--border'), muted = css('--text-muted');

    ctx.font = '11px -apple-system, Segoe UI, sans-serif';
    ctx.textBaseline = 'middle';
    for (var g = 0; g <= 2; g++) {
      var y = padT + plotH * (g / 2);
      ctx.strokeStyle = grid; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(padL, y + 0.5); ctx.lineTo(w - padR, y + 0.5); ctx.stroke();
      ctx.fillStyle = muted; ctx.textAlign = 'right';
      ctx.fillText(opts.fmt ? opts.fmt(max * (1 - g / 2)) : fmtInt(max * (1 - g / 2)), padL - 8, y);
    }

    var slot = plotW / values.length;
    var bw = Math.max(2, Math.min(18, slot - 3));
    var a1 = css('--accent-1'), a2 = css('--accent-2');
    values.forEach(function (v, i) {
      var bh = Math.max(1, plotH * (v / max));
      var x = padL + slot * i + (slot - bw) / 2;
      var y = padT + plotH - bh;
      var grad = ctx.createLinearGradient(0, y, 0, y + bh);
      grad.addColorStop(0, a2); grad.addColorStop(1, hexA(a1, 0.65));
      ctx.fillStyle = grad;
      roundRect(ctx, x, y, bw, bh, Math.min(4, bw / 2));
      ctx.fill();
    });

    if (opts.labels) {
      ctx.fillStyle = muted;
      opts.labels.forEach(function (lb, i) {
        if (!lb) return;
        ctx.textAlign = 'center';
        ctx.fillText(lb, padL + slot * i + slot / 2, h - padB / 2 + 2);
      });
    }
  }

  function roundRect(ctx, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h); ctx.lineTo(x, y + h);
    ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }

  function hexA(hex, a) {
    hex = (hex || '#8b5cf6').trim();
    if (hex[0] !== '#') return hex;
    if (hex.length === 4) hex = '#' + hex[1] + hex[1] + hex[2] + hex[2] + hex[3] + hex[3];
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + ((n >> 16) & 255) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + a + ')';
  }

  /** Сравнение «руками vs агент» — обычные div-столбики фиксированной высоты. */
  function compareBars(containerId, items) {
    var box = el(containerId);
    if (!box) return;
    var max = Math.max.apply(null, items.map(function (i) { return i.amount; })) * 1.12 || 1;
    box.innerHTML = items.map(function (it) {
      var h = Math.min(104, Math.max(10, Math.round(it.amount / max * 104)));
      return '<div class="bar-col">' +
        '<span class="amt">' + fmtMoney(it.amount) + '</span>' +
        '<span class="bar-track"><span class="bar ' + it.kind + '" style="height:' + h + 'px"></span></span>' +
        '<span class="cap">' + it.caption + '</span>' +
        '</div>';
    }).join('');
  }

  /** Заглушка вместо содержимого страницы, если запрошенной карточки нет. */
  function notFound(text) {
    var box = document.querySelector('.content');
    if (box) box.innerHTML = '<p>' + text + '</p>';
  }

  /* ---------- формы поверх страницы ---------- */

  function esc(text) {
    return String(text == null ? '' : text)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function fieldHtml(f) {
    return '<div class="field"><label for="mf-' + f.name + '">' + esc(f.label) + '</label>' +
      '<input id="mf-' + f.name + '" type="' + (f.type || 'text') + '"' +
      (f.min != null ? ' min="' + f.min + '"' : '') +
      (f.step != null ? ' step="' + f.step + '"' : '') +
      ' value="' + esc(f.value) + '" placeholder="' + esc(f.placeholder || '') + '">' +
      (f.hint ? '<span class="hint">' + esc(f.hint) + '</span>' : '') +
      '</div>';
  }

  /**
   * Небольшая форма поверх страницы: создать клиента, создать агента.
   * Поля — [{name, label, type, value, placeholder, hint, min, step}].
   * onSubmit(values, ui) получает введённое и помощников: ui.error(текст) объясняет
   * отказ и возвращает кнопку в рабочее состояние, ui.close() закрывает окно,
   * ui.done(html) показывает результат вместо формы — так выдаётся ключ агента,
   * который надо успеть скопировать.
   */
  function openForm(opts) {
    var submitText = opts.submit || 'Сохранить';
    var back = document.createElement('div');
    back.className = 'modal-back';
    back.innerHTML =
      '<div class="modal-card" role="dialog" aria-modal="true" aria-label="' + esc(opts.title) + '">' +
      '<h3>' + esc(opts.title) + '</h3>' +
      '<div class="modal-body">' + opts.fields.map(fieldHtml).join('') + '</div>' +
      '<p class="modal-error" hidden></p>' +
      '<div class="modal-actions">' +
      '<button type="button" class="ghost-btn" data-close>Отмена</button>' +
      '<button type="button" class="cta-btn" data-submit>' + esc(submitText) + '</button>' +
      '</div></div>';
    document.body.appendChild(back);

    var card = back.querySelector('.modal-card');
    var errBox = back.querySelector('.modal-error');

    var ui = {
      close: function () {
        document.removeEventListener('keydown', onKey);
        if (back.parentNode) back.parentNode.removeChild(back);
      },
      error: function (text) {
        errBox.textContent = text;
        errBox.hidden = false;
        var b = card.querySelector('[data-submit]');
        if (b) { b.disabled = false; b.textContent = submitText; }
      },
      done: function (html) {
        card.innerHTML = html +
          '<div class="modal-actions"><button type="button" class="cta-btn" data-close>Готово</button></div>';
      }
    };

    function submitNow() {
      var b = card.querySelector('[data-submit]');
      if (!b || b.disabled) return;
      var values = {};
      opts.fields.forEach(function (f) {
        var input = card.querySelector('#mf-' + f.name);
        values[f.name] = input ? input.value.trim() : '';
      });
      errBox.hidden = true;
      b.disabled = true;
      b.textContent = 'Сохраняем…';
      opts.onSubmit(values, ui);
    }

    function onKey(e) {
      if (e.key === 'Escape') ui.close();
      if (e.key === 'Enter' && e.target.tagName === 'INPUT') submitNow();
    }
    document.addEventListener('keydown', onKey);

    back.addEventListener('click', function (e) {
      if (e.target === back || e.target.closest('[data-close]')) { ui.close(); return; }
      if (e.target.closest('[data-submit]')) submitNow();
    });

    var first = card.querySelector('input');
    if (first) first.focus();
    return ui;
  }

  /** Кнопки, меняющие данные, работают только с сервером; в демо честно об этом говорим. */
  function needServer() {
    if (M.live) return false;
    toast('Демо-режим: изменения сохраняются, только когда страница открыта с сервера');
    return true;
  }

  /* ---------- переключатель периода ---------- */

  function initPeriod(onChange) {
    setRange();
    var box = document.querySelector('.period-pills');
    if (!box) return;
    box.addEventListener('click', function (e) {
      var b = e.target.closest('.pill');
      if (!b) return;
      state.period = +b.dataset.period;
      box.querySelectorAll('.pill').forEach(function (p) {
        p.classList.toggle('active', p === b);
      });
      setRange();
      onChange(state.period);
    });
    box.querySelectorAll('.pill').forEach(function (p) {
      p.classList.toggle('active', +p.dataset.period === state.period);
    });
  }

  function periodWord(p) {
    return p === 1 ? 'сегодня' : p === 7 ? 'за неделю' : p === 30 ? 'за месяц' : 'за 3 месяца';
  }

  /** Подпись выбранного диапазона дат: считается от периода, вручную не выбирается. */
  function rangeLabel(period) {
    var end = M.today;
    var start = new Date(end.getFullYear(), end.getMonth(), end.getDate() - (period - 1));
    var year = NBSP + end.getFullYear();
    return period === 1 ? fmtDate(end) + year : fmtDate(start) + ' — ' + fmtDate(end) + year;
  }
  function setRange() {
    var r = el('dateRange');
    if (r) r.textContent = rangeLabel(state.period);
  }

  /* ---------- выгрузка отчёта ---------- */

  function downloadCsv(filename, rows) {
    var csv = rows.map(function (r) {
      return r.map(function (v) {
        v = String(v).replace(/"/g, '""');
        return /[;"\n]/.test(v) ? '"' + v + '"' : v;
      }).join(';');
    }).join('\r\n');
    var blob = new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8;' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
    toast('Отчёт «' + filename + '» скачан');
  }

  /* Дата для отчёта — местная. toISOString() перевёл бы её в UTC и на нашем
     поясе поставил бы в CSV предыдущий день. */
  function isoDay(d) {
    var m = d.getMonth() + 1, day = d.getDate();
    return d.getFullYear() + '-' + (m < 10 ? '0' : '') + m + '-' + (day < 10 ? '0' : '') + day;
  }

  function clientReport(agentIds, period) {
    var rows = [['Дата', 'Агент', 'Обращений', 'Сообщений', 'Записей',
      'Автоматически', 'Передано человеку', 'Ср. ответ, с']];
    agentIds.forEach(function (id) {
      var a = M.agents[id];
      slice(a, period, 0).forEach(function (d) {
        rows.push([isoDay(d.date), a.name, d.ops, d.messages || 0, goalTotal(d.goals),
          d.automated, d.ops - d.automated,
          (d.messages ? d.replySum / d.messages / 1000 : 0).toFixed(2).replace('.', ',')]);
      });
    });
    return rows;
  }

  function adminReport(agentIds, period) {
    var rows = [['Дата', 'Клиент', 'Агент', 'Обращений', 'Сообщений', 'Ошибок',
      'Токенов вход', 'Токенов выход', 'Расход, ₴']];
    agentIds.forEach(function (id) {
      var a = M.agents[id];
      slice(a, period, 0).forEach(function (d) {
        var client = M.clients[a.clientId];
        rows.push([isoDay(d.date), client ? client.name : '—', a.name, d.ops, d.messages || 0, d.errors,
          d.tokensIn || 0, d.tokensOut || 0, (d.cost || 0).toFixed(2).replace('.', ',')]);
      });
    });
    return rows;
  }

  /* ---------- страница: кабинет клиента ---------- */

  function initDashboard() {
    var client = M.clients[M.currentClientId];
    // база пустая или клиент ещё не заведён — страница должна объяснить это, а не сломаться
    if (!client) return notFound('Кабинет пока пуст: клиент не найден.');
    if (!client.agentIds.length) {
      return notFound('У клиента «' + client.name + '» ещё нет агентов — ' +
        'как только агент подключится и пришлёт первое событие, здесь появятся цифры.');
    }

    var selected = client.agentIds[0];

    el('clientName').textContent = client.name;
    el('agentCount').textContent = client.agentIds.length;

    function renderList() {
      el('agentList').innerHTML = client.agentIds.map(function (id) {
        var s = agentStats(M.agents[id], state.period);
        return '<button class="agent-item' + (id === selected ? ' active' : '') +
          '" data-id="' + id + '" type="button">' +
          '<span class="row-top"><span class="dot ' + (s.online ? 'ok' : 'down') + '"></span>' +
          '<span class="name">' + M.agents[id].name + '</span></span>' +
          '<span class="meta">' + fmtInt(s.ops) + ' ' +
          plural(s.ops, 'обращение', 'обращения', 'обращений') + ' ' + periodWord(state.period) + '</span>' +
          '</button>';
      }).join('');
    }

    function renderDetail() {
      var a = M.agents[selected];
      var s = agentStats(a, state.period);

      el('adMeta').innerHTML = 'Ключевые показатели агента «' + a.name + '» · ' +
        a.platform + ' · ' + statusPill(s.online, a.lastSeenMin);

      el('adKpi').innerHTML =
        kpi('Обращений', fmtInt(s.ops), deltaHtml(s.opsDelta),
          '', { tone: 'i1', svg: ICON.chat }) +
        goalsKpi(s, true) +
        kpi('Клиентов обслужено', fmtInt(s.uniqueUsers),
          '<span class="delta">разных людей ' + periodWord(state.period) + '</span>', '',
          { tone: 'i2', svg: ICON.users }) +
        kpi('Автоматизировано', fmtPct(s.autoPct, 0),
          '<span class="delta">без участия человека</span>', 'good',
          { tone: 'i3', svg: ICON.bolt }) +
        kpi('Среднее время ответа', fmtSec(s.avgReply),
          '<span class="delta">ожидание клиента ' + fmtSec(s.avgWait) + '</span>', '',
          { tone: 'i4', svg: ICON.clock });

      el('adSaved').innerHTML =
        '<span class="label">Сэкономлено ' + periodWord(state.period) + '</span>' +
        '<span class="value">' + fmtMoney(s.savedMoney) + '</span>' +
        '<span class="note">это <b>' + Math.round(s.savedHours) + NBSP +
        plural(Math.round(s.savedHours), 'час', 'часа', 'часов') + '</b> работы оператора — ' +
        '≈ <b>' + s.savedDays.toFixed(1).replace('.', ',') + '</b> ' +
        plural(Math.round(s.savedDays), 'рабочий день', 'рабочих дня', 'рабочих дней') + '</span>';

      el('adRoi').innerHTML =
        kpi('Возврат вложений', (s.roi > 0 ? '+' : '') + Math.round(s.roi * 100) + '%',
          '<span class="delta">экономия против стоимости агента</span>', s.roi > 0 ? 'good' : 'bad');

      compareBars('adCompare', [
        { amount: Math.round(s.savedMoney), kind: 'cost', caption: 'Если бы<br>вручную' },
        { amount: Math.round(s.clientCost), kind: 'agent', caption: 'Агент' }
      ]);

      var inNorm = s.avgReply ? Math.min(1, REPLY_NORM_MS / s.avgReply) : 1;
      el('adQuality').innerHTML =
        meterRow('Успешных ответов', fmtPct(s.successRate, 1), s.successRate,
          'сообщения, на которые агент ответил без сбоя', s.successRate >= 0.98 ? 'good' : 'warn') +
        meterRow('Передано человеку', fmtInt(s.escalated), s.ops ? s.escalated / s.ops : 0,
          'из ' + fmtInt(s.ops) + ' ' + plural(s.ops, 'обращения', 'обращений', 'обращений') +
          ' — остальное агент закрыл сам', 'warn') +
        meterRow('Возвращаются снова', fmtPct(s.repeatShare, 0), s.repeatShare,
          'доля тех, кто обратился к агенту не первый раз') +
        meterRow('Ответ в пределах нормы', fmtSec(s.avgReply), inNorm,
          'норма — ' + fmtSec(REPLY_NORM_MS) + ' на ответ',
          inNorm >= 1 ? 'good' : 'warn');

      el('adNotes').innerHTML =
        noteCard('n1', ICON.refresh, 'Данные обновляются сами',
          'последнее событие от агента — ' + fmtAgo(a.lastSeenMin)) +
        noteCard('n2', ICON.sliders, 'Расчёт по вашим настройкам',
          fmtMoney(s.client.hourlyRate) + '/час оператора, ' + s.client.manualMin +
          NBSP + 'мин на обращение вручную') +
        noteCard('n3', ICON.download, 'Отчёт можно забрать',
          'кнопка «Скачать отчёт» — CSV за выбранный период');

      var days = s.days;
      redraws = [
        function () {
          drawLine('adChart', days.map(function (d) { return d.ops; }),
            { labels: days.map(function (d) { return fmtDate(d.date); }), height: 240 });
        },
        function () {
          drawBars('adHours', a.hours, {
            height: 200,
            labels: a.hours.map(function (_, i) { return i % 6 === 0 ? i + ':00' : ''; })
          });
        }
      ];
      var drawGoals = goalsPanel('adGoals', s);
      if (drawGoals) redraws.push(drawGoals);
      redraws.forEach(function (f) { f(); });
    }

    function renderAll() { renderList(); renderDetail(); }

    el('agentList').addEventListener('click', function (e) {
      var b = e.target.closest('.agent-item');
      if (!b) return;
      selected = b.dataset.id;
      renderList();
      renderDetail();
    });

    el('btnReport').addEventListener('click', function () {
      downloadCsv('otchet-' + state.period + 'd.csv', clientReport(client.agentIds, state.period));
    });

    initPeriod(renderAll);
    renderAll();
  }

  /* ---------- страница: обзор агентства ---------- */

  function initAdminOverview() {
    var all = Object.keys(M.agents);
    // ни одного агента — считать нечего, и графики рисовать не по чему
    if (!all.length) {
      return notFound('Пока нет ни одного агента. Заведите клиента и агента в разделе «Клиенты» — ' +
        'цифры появятся после первого события.');
    }

    function render() {
      var g = groupStats(all, state.period);
      var f = monthForecast(all);

      el('ovKpi').innerHTML =
        kpi('Обращений ' + periodWord(state.period), fmtInt(g.ops), deltaHtml(g.opsDelta)) +
        kpi('Расход на API', fmtMoney(g.apiCost),
          '<span class="delta">' + fmtMoney(g.costPerOp * 1000) + ' за 1000 обращений</span>') +
        kpi('Маржа', fmtMoney(g.margin),
          '<span class="delta">абонплаты ' + fmtMoney(g.clientCost) + '</span>',
          g.margin > 0 ? 'good' : 'bad') +
        kpi('Успешных ответов', fmtPct(g.successRate, 1),
          '<span class="delta">' + fmtInt(g.errors) + ' ' +
          plural(g.errors, 'ошибка', 'ошибки', 'ошибок') + ' за период</span>',
          g.errorRate > 0.02 ? 'bad' : 'good');

      el('ovForecast').innerHTML =
        '<span class="label">Потрачено в этом месяце</span>' +
        '<span class="value">' + fmtMoney(f.spent) + '</span>' +
        '<span class="note">прогноз до конца месяца — <b>' + fmtMoney(f.forecast) + '</b> ' +
        'по темпу последних 14 дней</span>';

      el('ovHealth').innerHTML =
        '<div class="kpi"><span class="label">Агентов на связи</span>' +
        '<span class="value">' + (all.length - g.offline) + ' / ' + all.length + '</span>' +
        '<span class="delta' + (g.offline ? ' down' : ' up') + '">' +
        (g.offline ? fmtInt(g.offline) + ' ' + plural(g.offline, 'молчит', 'молчат', 'молчат') +
          ' дольше ' + (M.offlineAfterMin / 60) + ' ч' : 'все отвечают') + '</span></div>' +
        '<div class="kpi"><span class="label">Средний ответ</span>' +
        '<span class="value">' + fmtSec(g.avgReply) + '</span>' +
        '<span class="delta">по всем агентам</span></div>' +
        '<div class="kpi"><span class="label">Токенов израсходовано</span>' +
        '<span class="value">' + fmtTokens(g.tokensIn + g.tokensOut) + '</span>' +
        '<span class="delta">вход ' + fmtTokens(g.tokensIn) + ' · выход ' + fmtTokens(g.tokensOut) + '</span></div>';

      var rows = all.map(function (id) { return agentStats(M.agents[id], state.period); })
        .sort(function (a, b) { return b.ops - a.ops; });

      el('ovTable').innerHTML = rows.map(function (s) {
        return '<tr class="row-click" data-id="' + s.agent.id + '">' +
          '<td><b>' + s.agent.name + '</b><br><span style="color:var(--text-muted)">' +
          s.client.name + '</span></td>' +
          '<td>' + statusPill(s.online, s.agent.lastSeenMin) + '</td>' +
          '<td class="num">' + fmtInt(s.ops) + '</td>' +
          '<td class="num">' + fmtPct(s.errorRate, 1) + '</td>' +
          '<td class="num">' + fmtMoney(s.apiCost) + '</td>' +
          '<td class="num">' + s.costPerOp.toFixed(2).replace('.', ',') + NBSP + '₴</td>' +
          '</tr>';
      }).join('');

      var days = slice(M.agents[all[0]], state.period, 0);
      redraws = [
        function () {
          drawBars('ovChartCost', groupSeries(all, state.period, 'cost'), {
            height: 240,
            fmt: function (v) { return Math.round(v) + NBSP + '₴'; },
            labels: days.map(function (d, i) {
              var step = Math.ceil(days.length / 5);
              return i % step === 0 ? fmtDate(d.date) : '';
            })
          });
        },
        function () {
          drawLine('ovChartOps', groupSeries(all, state.period, 'ops'), {
            height: 240,
            labels: days.map(function (d) { return fmtDate(d.date); })
          });
        }
      ];
      redraws.forEach(function (f) { f(); });
    }

    el('ovTable').addEventListener('click', function (e) {
      var tr = e.target.closest('tr[data-id]');
      if (!tr) return;
      location.href = 'admin_agent.html?a=' + tr.dataset.id + '&from=overview';
    });

    el('btnReport').addEventListener('click', function () {
      downloadCsv('agentstvo-' + state.period + 'd.csv', adminReport(all, state.period));
    });

    initPeriod(render);
    render();
  }

  /* ---------- страница: список клиентов ---------- */

  function initAdminClients() {
    function render() {
      var ids = Object.keys(M.clients);
      if (!ids.length) {
        el('clientCards').innerHTML =
          '<p class="sub">Клиентов пока нет — начните с кнопки «Новый клиент».</p>';
        return;
      }
      el('clientCards').innerHTML = ids.map(function (cid) {
        var c = M.clients[cid];
        var g = groupStats(c.agentIds, state.period);
        var chip = g.offline
          ? '<span class="chip warn">' + g.offline + ' ' +
            plural(g.offline, 'агент молчит', 'агента молчат', 'агентов молчат') + '</span>'
          : '<span class="chip auto">всё работает</span>';
        return '<a class="client-card" href="admin_client.html?c=' + cid + '">' +
          '<span class="head"><span>' +
          '<span class="cname">' + c.name + '</span>' +
          '<span class="contact">' + (c.contact || 'контакт не указан') + '</span>' +
          '</span>' + chip + '</span>' +
          '<span class="facts">' +
          fact('Агентов', c.agentIds.length) +
          fact('Обращений ' + periodWord(state.period), fmtInt(g.ops)) +
          fact('Маржа', fmtMoney(g.margin)) +
          '</span>' +
          '<span class="since">подключён ' + (c.since || '—') + ' · ' +
          (c.fee ? 'абонплата ' + fmtMoney(c.fee) + '/мес' : 'абонплата не задана') + '</span>' +
          '</a>';
      }).join('');
    }
    function fact(k, v) {
      return '<span class="fact"><span class="k">' + k + '</span><span class="v">' + v + '</span></span>';
    }

    el('btnNewClient').addEventListener('click', function () {
      if (needServer()) return;
      openForm({
        title: 'Новый клиент',
        submit: 'Создать',
        fields: [
          { name: 'name', label: 'Название', placeholder: 'Например: Вымпел' },
          { name: 'contact', label: 'Контакт', placeholder: 'почта или телефон' },
          { name: 'hourly_rate', label: 'Ставка оператора, ₴/час', type: 'number', min: 0, step: 10, value: 250 },
          { name: 'manual_min', label: 'Время на обращение вручную, мин', type: 'number', min: 1, step: 1, value: 6 },
          {
            name: 'fee', label: 'Абонплата, ₴/мес', type: 'number', min: 0, step: 500,
            placeholder: 'необязательно', hint: 'Нужна для расчёта маржи, клиенту не видна'
          }
        ],
        onSubmit: function (v, ui) {
          if (!v.name) { ui.error('Укажите название клиента'); return; }
          var body = {
            name: v.name,
            hourly_rate: +v.hourly_rate || 0,
            manual_min: +v.manual_min || 1
          };
          if (v.contact) body.contact = v.contact;
          if (v.fee) body.fee = +v.fee;
          API.createClient(body).then(function (created) {
            ui.close();
            // сразу в карточку: следующий шаг — завести агента и забрать ключ
            location.href = 'admin_client.html?c=' + created.id;
          }, function (err) {
            ui.error(err.message || 'Не получилось создать клиента');
          });
        }
      });
    });

    initPeriod(render);
    render();
  }

  /* ---------- страница: карточка клиента ---------- */

  function initAdminClient() {
    var cid = new URLSearchParams(location.search).get('c') || Object.keys(M.clients)[0];
    var c = M.clients[cid];
    if (!c) { notFound('Клиент не найден.'); return; }

    el('ccName').textContent = c.name;
    el('ccMeta').textContent = (c.contact || 'контакт не указан') +
      (c.since ? ' · подключён ' + c.since : '');
    el('ccRate').value = c.hourlyRate;
    el('ccTime').value = c.manualMin;
    // абонплата необязательна: пустое поле — значит не задана, а не «ноль»
    el('ccFee').value = c.fee != null ? c.fee : '';

    function render() {
      var g = groupStats(c.agentIds, state.period);
      el('ccKpi').innerHTML =
        kpi('Обращений ' + periodWord(state.period), fmtInt(g.ops), deltaHtml(g.opsDelta)) +
        kpi('Расход на API', fmtMoney(g.apiCost),
          '<span class="delta">' + fmtTokens(g.tokensIn + g.tokensOut) + ' токенов</span>') +
        kpi('Маржа', fmtMoney(g.margin),
          '<span class="delta">абонплата ' + fmtMoney(g.clientCost) + ' за период</span>',
          g.margin > 0 ? 'good' : 'bad') +
        kpi('Экономия клиента', fmtMoney(g.savedMoney),
          '<span class="delta">это он видит у себя в кабинете</span>', 'grad');

      if (!c.agentIds.length) {
        el('ccAgents').innerHTML =
          '<p class="sub" style="margin:0">Агентов пока нет — добавьте первого кнопкой ниже.</p>';
        return;
      }

      el('ccAgents').innerHTML = c.agentIds.map(function (id) {
        var s = agentStats(M.agents[id], state.period);
        return '<div class="agent-row">' +
          '<span class="r-main"><span class="r-name">' + s.agent.name + '</span>' +
          '<span class="r-meta">' + s.agent.platform + ' · ' + fmtInt(s.ops) + ' ' +
          plural(s.ops, 'обращение', 'обращения', 'обращений') + ' ' + periodWord(state.period) +
          ' · ' + statusPill(s.online, s.agent.lastSeenMin) + '</span></span>' +
          '<span class="key-box"><span data-key="' + id + '">ags_live_••••••••••••</span>' +
          '<button type="button" data-toggle="' + id + '">показать</button></span>' +
          '<a class="ghost-btn" href="admin_agent.html?a=' + id + '&from=client&c=' + cid + '">Статистика</a>' +
          '</div>';
      }).join('');
    }

    el('ccAgents').addEventListener('click', function (e) {
      var b = e.target.closest('button[data-toggle]');
      if (!b) return;
      var id = b.dataset.toggle;
      var span = el('ccAgents').querySelector('[data-key="' + id + '"]');
      var hidden = b.textContent === 'показать';
      span.textContent = hidden
        ? (M.agents[id].apiKey || 'ключ виден только агентству')
        : 'ags_live_••••••••••••';
      b.textContent = hidden ? 'скрыть' : 'показать';
    });

    el('ccSave').addEventListener('click', function () {
      var rate = +el('ccRate').value;
      var manual = +el('ccTime').value;
      var feeRaw = el('ccFee').value.trim();
      var fee = feeRaw === '' ? null : +feeRaw;   // пустое поле — абонплаты нет

      if (!(rate >= 0)) { toast('Ставка оператора должна быть числом'); el('ccRate').focus(); return; }
      if (!(manual >= 1)) { toast('Время на обращение — не меньше минуты'); el('ccTime').focus(); return; }

      function applyLocally() {
        c.hourlyRate = rate;
        c.manualMin = manual;
        c.fee = fee;
        el('ccSaved').hidden = false;
        setTimeout(function () { el('ccSaved').hidden = true; }, 2200);
        render();
      }

      if (!M.live) {   // демо без сервера: пересчитываем на месте, чтобы кнопка не молчала
        applyLocally();
        toast('Демо-режим: параметры пересчитаны только на этой странице');
        return;
      }

      var btn = el('ccSave');
      btn.disabled = true;
      API.updateClient(cid, { hourly_rate: rate, manual_min: manual, fee: fee })
        .then(function () {
          btn.disabled = false;
          applyLocally();
          toast('Параметры сохранены — цифры пересчитаны');
        }, function (err) {
          btn.disabled = false;
          toast(err.message || 'Не получилось сохранить параметры');
        });
    });

    el('ccAddAgent').addEventListener('click', function () {
      var f = el('newAgentForm');
      f.hidden = !f.hidden;
      el('ccAddAgent').textContent = f.hidden ? '+ Добавить агента' : 'Отмена';
    });

    el('ccCreateAgent').addEventListener('click', function () {
      var name = el('naName').value.trim();
      if (!name) { toast('Укажите название агента'); el('naName').focus(); return; }
      if (needServer()) return;

      var body = { name: name, platform: el('naPlatform').value.trim() || 'Telegram' };
      var note = el('naNote').value.trim();
      if (note) body.note = note;

      var btn = el('ccCreateAgent');
      btn.disabled = true;
      API.createAgent(cid, body).then(function (created) {
        btn.disabled = false;
        var id = String(created.id);
        // событий у нового агента ещё нет: пустые дни, чтобы страница считала по нему нули
        M.agents[id] = {
          id: id, name: created.name, platform: created.platform, clientId: cid,
          lastSeenMin: null, days: blankDays(M.days || 90), hours: zeros(24), periods: {},
          apiKey: created.api_key, errorLog: []
        };
        c.agentIds.push(id);

        el('naName').value = '';
        el('naNote').value = '';
        el('newAgentForm').hidden = true;
        el('ccAddAgent').textContent = '+ Добавить агента';
        render();

        showKey(created);
      }, function (err) {
        btn.disabled = false;
        toast(err.message || 'Не получилось создать агента');
      });
    });

    /** Ключ показываем один раз крупно: его нужно вписать в `.env` бота. */
    function showKey(agent) {
      openForm({
        title: 'Агент «' + agent.name + '» создан',
        fields: [],
        onSubmit: function (_v, ui) { ui.close(); }
      }).done(
        '<h3>Агент «' + esc(agent.name) + '» создан</h3>' +
        '<p class="sub">Впишите ключ в <code>.env</code> бота — переменная ' +
        '<code>AGENT_STATS_KEY</code>. Ключ всегда можно посмотреть в списке агентов.</p>' +
        '<p class="modal-key">' + esc(agent.api_key) + '</p>'
      );
    }

    initPeriod(render);
    render();
  }

  /* ---------- страница: агент глазами админа ---------- */

  function initAdminAgent() {
    var q = new URLSearchParams(location.search);
    var id = q.get('a') || Object.keys(M.agents)[0];
    var a = M.agents[id];
    if (!a) { notFound('Агент не найден.'); return; }

    var back = el('backLink');
    if (q.get('from') === 'client') {
      back.textContent = '← Карточка клиента';
      back.href = 'admin_client.html?c=' + a.clientId;
    } else {
      back.textContent = '← Обзор агентства';
      back.href = 'admin_overview.html';
    }

    el('aaName').textContent = a.name;

    function render() {
      var s = agentStats(a, state.period);
      el('aaMeta').innerHTML = M.clients[a.clientId].name + ' · ' + a.platform + ' · ' +
        statusPill(s.online, a.lastSeenMin);

      el('aaClientKpi').innerHTML =
        kpi('Обращений', fmtInt(s.ops),
          '<span class="delta">' + fmtInt(s.messages) + ' ' +
          plural(s.messages, 'сообщение', 'сообщения', 'сообщений') + ' в них</span>') +
        goalsKpi(s) +
        kpi('Уникальных клиентов', fmtInt(s.uniqueUsers),
          '<span class="delta">повторных ' + fmtPct(s.repeatShare, 0) + '</span>') +
        kpi('Автоматизировано', fmtPct(s.autoPct, 0),
          '<span class="delta">' + fmtInt(s.escalated) + ' на человека</span>', 'good') +
        kpi('Среднее время ответа', fmtSec(s.avgReply),
          '<span class="delta">ожидание ' + fmtSec(s.avgWait) + '</span>');

      el('aaAdminKpi').innerHTML =
        kpi('Токенов', fmtTokens(s.tokensIn + s.tokensOut),
          '<span class="delta">вход ' + fmtTokens(s.tokensIn) + ' · выход ' + fmtTokens(s.tokensOut) + '</span>') +
        kpi('Расход на API', fmtMoney(s.apiCost),
          deltaHtml(s.apiCostPrev ? (s.apiCost - s.apiCostPrev) / s.apiCostPrev : 0, true)) +
        kpi('Себестоимость обращения', s.costPerOp.toFixed(2).replace('.', ',') + NBSP + '₴',
          '<span class="delta">' + fmtMoney(s.costPerOp * 1000) + ' за 1000</span>') +
        kpi('Доля ошибок', fmtPct(s.errorRate, 1),
          '<span class="delta">' + fmtInt(s.errors) + ' ' +
          plural(s.errors, 'ошибка', 'ошибки', 'ошибок') + ' за период</span>',
          s.errorRate > 0.02 ? 'bad' : 'good');

      var since = new Date(M.today);
      since.setDate(since.getDate() - state.period);
      var log = (a.errorLog || []).filter(function (e) { return e.at >= since; }).slice(0, 12);
      el('aaErrors').innerHTML = log.length
        ? log.map(function (e) {
            return '<div class="error-row"><span class="msg">' + e.msg + '</span>' +
              '<span class="when">' + fmtDateTime(e.at) + '</span></div>';
          }).join('')
        : '<p class="sub" style="margin:0">За период ошибок не было.</p>';
      el('aaErrCount').textContent = log.length
        ? 'последние ' + log.length + ' из ' + fmtInt(s.errors)
        : 'чисто';

      var days = s.days;
      redraws = [
        function () {
          drawLine('aaChartOps', days.map(function (d) { return d.ops; }),
            { labels: days.map(function (d) { return fmtDate(d.date); }), height: 240 });
        },
        function () {
          drawBars('aaChartCost', days.map(function (d) { return d.cost; }), {
            height: 240,
            fmt: function (v) { return Math.round(v) + NBSP + '₴'; },
            labels: days.map(function (d, i) {
              var step = Math.ceil(days.length / 5);
              return i % step === 0 ? fmtDate(d.date) : '';
            })
          });
        },
        function () {
          drawBars('aaHours', a.hours, {
            height: 200,
            labels: a.hours.map(function (_, i) { return i % 6 === 0 ? i + ':00' : ''; })
          });
        }
      ];
      redraws.forEach(function (f) { f(); });
    }

    el('btnReport').addEventListener('click', function () {
      downloadCsv(id + '-' + state.period + 'd.csv', adminReport([id], state.period));
    });

    initPeriod(render);
    render();
  }

  /* ---------- запуск ---------- */

  var resizeTimer;
  window.addEventListener('resize', function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      redraws.forEach(function (f) { f(); });
    }, 120);
  });

  var PAGES = {
    dashboard: initDashboard,
    'admin-overview': initAdminOverview,
    'admin-clients': initAdminClients,
    'admin-client': initAdminClient,
    'admin-agent': initAdminAgent
  };

  /** Подпись у переключателя внизу: демо это или живые данные из базы. */
  function markMode() {
    var label = document.querySelector('.demo-switch span');
    if (label) label.textContent = M.live ? 'Данные с сервера:' : 'Демо-режим:';
  }

  document.addEventListener('DOMContentLoaded', function () {
    var page = document.body.dataset.page;
    if (!PAGES[page]) return;

    var opts = {};
    // кабинет можно открыть за конкретного клиента: ?c=<id> — тогда сервер отдаст
    // клиентский слой, без токенов, себестоимости и ключей
    if (page === 'dashboard') {
      var cid = new URLSearchParams(location.search).get('c');
      if (cid) opts.clientId = cid;
    }

    var ready = API
      ? API.loadSnapshot(opts)
      : Promise.resolve(window.MOCK || null);   // api.js не подключён — остаются демо-данные

    ready.then(function (data) {
      if (!data) { notFound('Данные недоступны: сервер не ответил.'); return; }
      M = data;
      markMode();
      PAGES[page]();
    });
  });
})();
