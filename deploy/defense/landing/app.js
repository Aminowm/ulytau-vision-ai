"use strict";
(function () {
  var T = {
    ru: {
      lead: "Интеллектуальный видеоконтроль: компьютерное зрение для города",
      choose: "Выберите кейс",
      caseN1: "Кейс 1", caseN2: "Кейс 2",
      y: "Контроль стоянки на жёлтой линии: обнаружение, фиксация нарушения, кадры-доказательства.",
      y1: "ИИ распознаёт транспорт и номер",
      y2: "Таймер: 120 с — обнаружено, ещё 60 с — зафиксировано",
      y3: "Журнал, аналитика, отчёт XLSX",
      p: "Въезд и выезд, расчёт оплаты по тарифу, журнал парковочных сессий и аналитика.",
      p1: "ИИ фиксирует въезд и выезд",
      p2: "15 минут бесплатно, затем 100 ₸ за каждый начатый час",
      p3: "Заполненность, журнал, выгрузка",
      open: "Открыть →",
      note: "Вход по учётной записи команды. Демонстрационные записи явно помечены в интерфейсе.",
      wait: "Проверяем связь…", ok: "Сервер доступен",
      bad: "Нет связи из этой сети — подключитесь к мобильному интернету"
    },
    kk: {
      lead: "Зияткерлік бейнебақылау: қалаға арналған компьютерлік көру",
      choose: "Кейсті таңдаңыз",
      caseN1: "1-кейс", caseN2: "2-кейс",
      y: "Сары сызықта тұруды бақылау: анықтау, бұзушылықты тіркеу, дәлел кадрлары.",
      y1: "ЖИ көлік пен нөмірді таниды",
      y2: "Таймер: 120 с — анықталды, тағы 60 с — тіркелді",
      y3: "Журнал, талдау, XLSX есебі",
      p: "Кіру мен шығу, тариф бойынша төлемді есептеу, тұрақ сессияларының журналы және талдау.",
      p1: "ЖИ кіру мен шығуды тіркейді",
      p2: "15 минут тегін, одан кейін басталған әр сағат үшін 100 ₸",
      p3: "Толымдылық, журнал, жүктеп алу",
      open: "Ашу →",
      note: "Кіру — команданың есептік жазбасы арқылы. Демонстрациялық жазбалар интерфейсте анық белгіленген.",
      wait: "Байланыс тексерілуде…", ok: "Сервер қолжетімді",
      bad: "Бұл желіден байланыс жоқ — мобильді интернетке қосылыңыз"
    }
  };

  // Адреса кейсов: тот же узел, порты Funnel 8443 (Y) и 10000 (P); локально — 8141 / 8142
  var host = location.hostname;
  var local = host === "127.0.0.1" || host === "localhost";
  var url = {
    y: local ? "http://127.0.0.1:8141/" : "https://" + host + ":8443/",
    p: local ? "http://127.0.0.1:8142/" : "https://" + host + ":10000/"
  };
  document.getElementById("case-y").href = url.y;
  document.getElementById("case-p").href = url.p;

  var lang;
  try { lang = localStorage.getItem("uv_landing_lang"); } catch (e) { lang = null; }
  if (lang !== "kk" && lang !== "ru") lang = /^kk/i.test(navigator.language || "") ? "kk" : "ru";

  function apply() {
    var t = T[lang];
    document.documentElement.lang = lang;
    var els = document.querySelectorAll("[data-i18n]");
    for (var i = 0; i < els.length; i++) els[i].textContent = t[els[i].getAttribute("data-i18n")];
    var st = document.querySelectorAll(".status");
    for (var j = 0; j < st.length; j++) st[j].textContent = t[st[j].getAttribute("data-state")];
    var bs = document.querySelectorAll(".lang button");
    for (var k = 0; k < bs.length; k++) bs[k].setAttribute("aria-pressed", String(bs[k].getAttribute("data-lang") === lang));
  }
  var bs = document.querySelectorAll(".lang button");
  for (var k = 0; k < bs.length; k++) bs[k].addEventListener("click", function (ev) {
    lang = ev.currentTarget.getAttribute("data-lang");
    try { localStorage.setItem("uv_landing_lang", lang); } catch (e) { /* приватный режим */ }
    apply();
  });

  function setState(c, s) {
    var el = document.querySelector('.status[data-case="' + c + '"]');
    el.setAttribute("data-state", s);
    el.textContent = T[lang][s];
  }

  // Доступность кейса из сети зрителя (порт мог быть закрыт сетью площадки). no-cors: нужен только факт ответа.
  function check(c) {
    var ctl = "AbortController" in window ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctl) ctl.abort(); }, 8000);
    fetch(url[c] + "healthz", { mode: "no-cors", cache: "no-store", signal: ctl ? ctl.signal : undefined })
      .then(function () { setState(c, "ok"); })
      .catch(function () { setState(c, "bad"); })
      .then(function () { clearTimeout(timer); });
  }
  apply();
  check("y"); check("p");
  setInterval(function () { check("y"); check("p"); }, 30000);
})();
