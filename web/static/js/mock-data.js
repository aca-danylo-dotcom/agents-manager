/* ============================================================
   Agent Stats — тестовые данные (этап 2)
   Генерируются детерминированно: один и тот же результат при
   каждом открытии страницы. Заменятся на данные из БД на этапе 6.
   ============================================================ */

(function (global) {
  'use strict';

  var DAYS = 90;                 // глубина истории
  var TODAY = new Date(2026, 6, 26);   // 26 июля 2026

  /* --- детерминированный генератор (mulberry32) --- */
  function rng(seed) {
    return function () {
      seed |= 0; seed = (seed + 0x6D2B79F5) | 0;
      var t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function dayOffset(i) {           // i = 0 → самый старый день
    var d = new Date(TODAY);
    d.setDate(d.getDate() - (DAYS - 1 - i));
    return d;
  }

  /* --- профили агентов --- */
  var PROFILES = {
    consultant: {
      client: 'vympel',
      name: 'Консультант по абонементам',
      platform: 'Telegram',
      seed: 1071,
      baseOps: 46,          // операций в будний день
      growth: 0.35,         // рост нагрузки за 90 дней
      autoRate: 0.93,
      replyMs: 1450,
      waitMs: 2100,
      tokensPerOp: [820, 260],
      pricePer1k: 0.55,     // ₴ за 1000 токенов
      errorRate: 0.006,
      lastSeenMin: 4,
      errorKinds: [
        'timeout при обращении к модели',
        'пустой ответ модели, отправлен фолбэк',
        'Telegram API: 429 Too Many Requests'
      ]
    },
    intake: {
      client: 'vympel',
      name: 'Запись на тренировки',
      platform: 'Telegram',
      seed: 2244,
      baseOps: 27,
      growth: 0.18,
      autoRate: 0.88,
      replyMs: 980,
      waitMs: 1400,
      tokensPerOp: [540, 180],
      pricePer1k: 0.55,
      errorRate: 0.011,
      lastSeenMin: 12,
      errorKinds: [
        'конфликт слотов в расписании',
        'timeout при обращении к модели',
        'не распознана дата тренировки'
      ]
    },
    support: {
      client: 'prodazhi',
      name: 'Поддержка клиентов',
      platform: 'Telegram',
      seed: 3319,
      baseOps: 38,
      growth: 0.05,
      autoRate: 0.81,
      replyMs: 1900,
      waitMs: 3200,
      tokensPerOp: [1120, 380],
      pricePer1k: 0.55,
      errorRate: 0.028,
      lastSeenMin: 160,          // молчит почти 3 часа → статус «нет связи»
      errorKinds: [
        'ошибка авторизации в CRM',
        'timeout при обращении к модели',
        'превышен лимит контекста'
      ]
    },
    leads: {
      client: 'prodazhi',
      name: 'Квалификация лидов',
      platform: 'Telegram',
      seed: 4483,
      baseOps: 21,
      growth: 0.62,
      autoRate: 0.9,
      replyMs: 1250,
      waitMs: 1800,
      tokensPerOp: [700, 300],
      pricePer1k: 0.55,
      errorRate: 0.009,
      lastSeenMin: 27,
      errorKinds: [
        'не удалось записать лид в таблицу',
        'timeout при обращении к модели',
        'дубль контакта, пропущен'
      ]
    }
  };

  var CLIENTS = {
    vympel: {
      id: 'vympel',
      name: 'Зал бокса «Вымпел»',
      contact: 'Игорь Луценко · @vympel_box',
      since: '12 марта 2026',
      hourlyRate: 180,       // ₴ за час работы оператора
      manualMin: 6,          // минут на одну операцию вручную
      fee: 9000              // абонплата агентству, ₴ в месяц
    },
    prodazhi: {
      id: 'prodazhi',
      name: 'ООО «Продажи+»',
      contact: 'Марина Дяченко · sales@prodazhi.ua',
      since: '2 мая 2026',
      hourlyRate: 240,
      manualMin: 9,
      fee: 14000
    }
  };

  var KEYS = {
    consultant: 'ags_live_7f3c91a4e2b8d60c5417',
    intake:     'ags_live_2b81de40c73f9a15e6d2',
    support:    'ags_live_9c04ab7e13f5d820b6a3',
    leads:      'ags_live_5e72fc918a3b0d46c1f7'
  };

  /* --- построение дневного ряда по профилю --- */
  function buildSeries(p) {
    var r = rng(p.seed);
    var days = [];
    for (var i = 0; i < DAYS; i++) {
      var date = dayOffset(i);
      var wd = date.getDay();                          // 0 = вс
      var weekend = (wd === 0 || wd === 6) ? 0.45 : 1;
      var trend = 1 + p.growth * (i / (DAYS - 1));
      var noise = 0.78 + 0.44 * r();

      var ops = Math.max(0, Math.round(p.baseOps * weekend * trend * noise));
      var automated = Math.round(ops * p.autoRate * (0.96 + 0.06 * r()));
      if (automated > ops) automated = ops;

      var users = Math.max(1, Math.round(ops * (0.52 + 0.12 * r())));
      var repeat = Math.max(0, Math.round(users * (0.28 + 0.16 * r())));

      var tokIn = Math.round(ops * p.tokensPerOp[0] * (0.9 + 0.2 * r()));
      var tokOut = Math.round(ops * p.tokensPerOp[1] * (0.9 + 0.2 * r()));

      var errBase = ops * p.errorRate * (0.4 + 1.6 * r());
      var errors = Math.floor(errBase) + (r() < (errBase % 1) ? 1 : 0);

      days.push({
        date: date,
        ops: ops,
        automated: automated,
        users: users,
        repeatUsers: repeat,
        replySum: ops * p.replyMs * (0.85 + 0.3 * r()),
        waitSum: ops * p.waitMs * (0.85 + 0.3 * r()),
        tokensIn: tokIn,
        tokensOut: tokOut,
        cost: (tokIn + tokOut) / 1000 * p.pricePer1k,
        errors: errors
      });
    }
    return days;
  }

  /* --- распределение нагрузки по часам --- */
  function buildHours(p) {
    var r = rng(p.seed + 7);
    var shape = [1,1,1,1,1,2,4,8,14,20,24,26,23,21,24,27,29,26,22,17,12,8,5,2];
    var out = [];
    for (var h = 0; h < 24; h++) out.push(Math.round(shape[h] * (0.75 + 0.5 * r())));
    return out;
  }

  /* --- лог ошибок --- */
  function buildErrorLog(key, p, days) {
    var r = rng(p.seed + 13);
    var log = [];
    for (var i = days.length - 1; i >= 0 && log.length < 40; i--) {
      for (var k = 0; k < days[i].errors && log.length < 40; k++) {
        var d = new Date(days[i].date);
        d.setHours(8 + Math.floor(r() * 13), Math.floor(r() * 60), 0, 0);
        log.push({
          at: d,
          msg: p.errorKinds[Math.floor(r() * p.errorKinds.length)]
        });
      }
    }
    log.sort(function (a, b) { return b.at - a.at; });
    return log;
  }

  /* --- сборка --- */
  var AGENTS = {};
  Object.keys(PROFILES).forEach(function (key) {
    var p = PROFILES[key];
    var days = buildSeries(p);
    AGENTS[key] = {
      id: key,
      name: p.name,
      platform: p.platform,
      clientId: p.client,
      apiKey: KEYS[key],
      lastSeenMin: p.lastSeenMin,
      pricePer1k: p.pricePer1k,
      days: days,
      hours: buildHours(p),
      errorLog: buildErrorLog(key, p, days)
    };
  });

  Object.keys(CLIENTS).forEach(function (cid) {
    CLIENTS[cid].agentIds = Object.keys(AGENTS).filter(function (k) {
      return AGENTS[k].clientId === cid;
    });
  });

  global.MOCK = {
    today: TODAY,
    days: DAYS,
    clients: CLIENTS,
    agents: AGENTS,
    /* кто «залогинен» в демо-режиме на клиентском дашборде */
    currentClientId: 'vympel',
    /* порог, после которого агент считается потерявшим связь (минуты) */
    offlineAfterMin: 120
  };
})(window);
