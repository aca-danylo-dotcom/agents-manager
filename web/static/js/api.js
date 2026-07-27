/* ============================================================
   Agent Stats — разговор с сервером (этап 6)

   Страница просит снимок данных у /api/v1/stats/snapshot и рисует по нему.
   Если сервера нет — файл открыт двойным кликом или лежит на GitHub Pages —
   запрос не проходит, и та же страница показывает тестовые данные из
   mock-data.js. Так одна вёрстка работает и как демо, и как рабочий кабинет;
   про режим говорит флаг snapshot.live.
   ============================================================ */

(function (global) {
  'use strict';

  var ROOT = '/api/v1';
  var TIMEOUT_MS = 6000;      // сервера нет — не держать страницу пустой
  var cached = null;

  /* ---------- разбор дат ---------- */

  /* 'YYYY-MM-DD' → полночь по местному времени.
     new Date('2026-07-27') понял бы строку как UTC и на нашем поясе сдвинул
     бы день назад, поэтому собираем дату по частям. */
  function parseDay(text) {
    var p = String(text || '').split('-');
    return new Date(+p[0], +p[1] - 1, +p[2]);
  }

  /* 'YYYY-MM-DDTHH:MM:SS' → то же самое, но с временем. Сервер уже перевёл
     момент в местное время, зоны в строке нет. */
  function parseMoment(text) {
    var parts = String(text || '').split('T');
    var d = parseDay(parts[0]);
    var t = (parts[1] || '').split(':');
    d.setHours(+t[0] || 0, +t[1] || 0, Math.floor(+t[2]) || 0, 0);
    return d;
  }

  /* ---------- запросы ---------- */

  function request(method, path, body) {
    var options = { method: method, headers: { 'Accept': 'application/json' } };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    /* AbortController есть везде, где есть fetch, но в старом окружении
       (или при открытии файла с диска) лучше молча обойтись без таймаута */
    var timer;
    if (global.AbortController) {
      var ctrl = new global.AbortController();
      options.signal = ctrl.signal;
      timer = setTimeout(function () { ctrl.abort(); }, TIMEOUT_MS);
    }

    return fetch(ROOT + path, options).then(function (res) {
      clearTimeout(timer);
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!res.ok) throw new Error(errorText(data, res.status));
        if (data === null) throw new Error('сервер вернул не JSON');
        return data;
      });
    }, function (err) {
      clearTimeout(timer);
      throw err;
    });
  }

  /** Человеческий текст ошибки: FastAPI кладёт причину в detail. */
  function errorText(data, status) {
    var detail = data && data.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail) && detail.length) {
      return detail.map(function (d) {
        var field = (d.loc || []).slice(1).join('.');
        return (field ? field + ': ' : '') + (d.msg || 'некорректное значение');
      }).join('; ');
    }
    return 'сервер ответил ' + status;
  }

  /* ---------- снимок ---------- */

  /** Привести снимок к тому виду, в котором его ждёт app.js: даты — объектами Date. */
  function normalize(raw) {
    raw.today = parseDay(raw.today);
    Object.keys(raw.agents).forEach(function (id) {
      var agent = raw.agents[id];
      agent.days.forEach(function (day) { day.date = parseDay(day.date); });
      agent.hours = agent.hours || [];
      agent.errorLog = (agent.errorLog || []).map(function (e) {
        return { at: parseMoment(e.at), msg: e.msg };
      });
    });
    raw.live = true;
    return raw;
  }

  /** Тестовые данные как запасной вариант: сервера нет, но страница должна жить. */
  function demo() {
    var mock = global.MOCK;
    if (!mock) return null;
    mock.live = false;
    mock.scope = 'demo';
    return mock;
  }

  /**
   * Данные для страницы. Промис никогда не отклоняется: не достучались до
   * сервера — вернутся демо-данные, а страница сама поймёт это по snapshot.live.
   *
   * @param {{clientId?: string, days?: number, force?: boolean}} [opts]
   */
  function loadSnapshot(opts) {
    opts = opts || {};
    if (cached && !opts.force) return Promise.resolve(cached);

    var query = '?days=' + (opts.days || 90);
    if (opts.clientId) query += '&client_id=' + encodeURIComponent(opts.clientId);

    return request('GET', '/stats/snapshot' + query)
      .then(function (data) {
        cached = normalize(data);
        return cached;
      })
      .catch(function () {
        cached = demo();
        return cached;
      });
  }

  /* ---------- управление (этап 5) ---------- */

  function createClient(data) { return request('POST', '/admin/clients', data); }

  function updateClient(clientId, data) {
    return request('PATCH', '/admin/clients/' + encodeURIComponent(clientId), data);
  }

  function createAgent(clientId, data) {
    return request('POST', '/admin/clients/' + encodeURIComponent(clientId) + '/agents', data);
  }

  global.AgentStatsApi = {
    loadSnapshot: loadSnapshot,
    createClient: createClient,
    updateClient: updateClient,
    createAgent: createAgent,
    parseDay: parseDay,
    parseMoment: parseMoment
  };
})(window);
