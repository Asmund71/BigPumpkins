const $ = (id) => document.getElementById(id);
const LB_PER_KG = 2.2046226218;
const number = (value, digits = 1) => new Intl.NumberFormat("ru-RU", { maximumFractionDigits: digits }).format(value);
const pct = (value) => {
  if (value == null) return "—";
  if (value > 0 && value < 0.0001) return "< 0,01 %";
  return `${number(value * 100, 2)} %`;
};
const weight = (kg, lb = Number(kg) * LB_PER_KG) => kg == null ? "—" : `${number(kg)} кг / ${number(lb)} фунт.`;
const fields = {
  intercept: "Базовый вес", year_decades: "Сезон", mother_weight_delta: "Вес материнского плода",
  mother_known: "Известен вес материнского плода", father_weight_delta: "Вес плода-опылителя",
  father_known: "Известен вес плода-опылителя", grower_skill: "История выращивателя",
};
const login = $("login");
let auth = "";

function node(tag, value = null, className = "") {
  const el = document.createElement(tag);
  if (value !== null) el.textContent = value;
  if (className) el.className = className;
  return el;
}

function issue(message) {
  if (typeof message === "string") return message;
  return "Проверьте выбранные тыквы и числовые поля.";
}

async function api(path, options = {}) {
  if (!auth && !login.open) login.showModal();
  const { body, signal, file } = options;
  const response = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { Authorization: auth, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal,
    cache: "no-store",
  });
  if (response.status === 401) {
    auth = "";
    if (!login.open) login.showModal();
    throw new Error("Проверьте имя пользователя и пароль.");
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.detail ? issue(data.detail) : "Сервис недоступен. Попробуйте ещё раз.");
  }
  return file ? response.blob() : response.json();
}

function handle(form, action) {
  const button = form.querySelector('button[type="submit"]');
  const feedback = form.querySelector(".feedback");
  return async (event) => {
    event?.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    const original = button.textContent;
    button.textContent = "Загрузка…";
    feedback.textContent = "";
    try {
      await action();
    } catch (error) {
      feedback.textContent = error instanceof TypeError ? "Сервис недоступен. Проверьте подключение." : error.message;
    } finally {
      button.textContent = original;
      button.disabled = false;
    }
  };
}

function picker(id, labelText, forGrower = false) {
  const container = $(id);
  const input = node("input");
  input.id = `${id}-input`;
  input.placeholder = forGrower ? "Введите имя или фамилию" : "Название или вес, например 1000 кг";
  input.autocomplete = "off";
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  const label = node("label", labelText);
  label.htmlFor = input.id;
  const list = node("ul", null, "suggestions");
  list.id = `${id}-list`;
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", labelText);
  input.setAttribute("aria-controls", list.id);
  const note = node("p", null, "picker-note");
  note.setAttribute("aria-live", "polite");
  container.append(label, input, list, note);
  let selected = null, candidates = [], active = -1, timer, request;
  function close() {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  function cancel() {
    clearTimeout(timer);
    request?.abort();
    close();
  }
  function select(item) {
    cancel();
    selected = item;
    input.value = item.name;
    note.textContent = forGrower ? item.country || "" : weight(item.weight_kg, item.weight_lbs);
  }
  function highlight(index) {
    active = (index + candidates.length) % candidates.length;
    [...list.children].forEach((option, i) => option.setAttribute("aria-selected", String(active === i)));
    const option = list.children[active];
    input.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({ block: "nearest" });
  }
  async function populate(q) {
    request = new AbortController();
    const signal = request.signal;
    try {
      const path = forGrower ? "/growers" : "/search";
      const results = await api(`${path}?q=${encodeURIComponent(q)}`, { signal });
      if (signal.aborted || document.activeElement !== input) return;
      candidates = results;
      list.replaceChildren();
      active = -1;
      candidates.forEach((item, index) => {
        const option = node("li", item.name);
        option.id = `${id}-option-${index}`;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", "false");
        if (forGrower ? item.country : item.weight_kg != null) {
          option.append(node("small", forGrower ? item.country : weight(item.weight_kg, item.weight_lbs)));
        }
        option.addEventListener("mousedown", (event) => event.preventDefault());
        option.addEventListener("click", () => select(item));
        list.append(option);
      });
      list.hidden = !candidates.length;
      input.setAttribute("aria-expanded", String(!list.hidden));
      note.textContent = candidates.length ? "" : "Совпадений нет.";
    } catch (error) {
      if (!signal.aborted) note.textContent = error.message;
    }
  }
  input.addEventListener("input", () => {
    cancel();
    selected = null;
    note.textContent = "";
    const term = input.value.trim();
    if (term.length >= (forGrower ? 2 : 1)) timer = setTimeout(() => populate(term), 180);
  });
  input.addEventListener("focus", () => {
    if (!selected && input.value.trim().length >= (forGrower ? 2 : 1)) populate(input.value.trim());
  });
  input.addEventListener("blur", cancel);
  input.addEventListener("keydown", (event) => {
    if (list.hidden) return;
    if (event.key === "Escape") cancel();
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      highlight(active < 0 ? (event.key === "ArrowDown" ? 0 : candidates.length - 1) :
        active + (event.key === "ArrowDown" ? 1 : -1));
    }
    if (event.key === "Enter") {
      event.preventDefault();
      select(candidates[Math.max(active, 0)]);
    }
  });
  close();
  return { select, value: () => selected, typed: () => input.value.trim() };
}

function required(input, message) {
  const selected = input.value();
  if (!selected) throw new Error(message);
  return selected.id;
}

function params(object) {
  return String(new URLSearchParams(object));
}

function show(element, ...children) {
  element.replaceChildren(...children);
  element.hidden = false;
}

function figures(entries) {
  const group = node("dl", null, "figures");
  for (const [label, value] of entries) {
    const item = node("div");
    item.append(node("dt", label), node("dd", value));
    group.append(item);
  }
  return group;
}

function exportsBar(path, filename, body) {
  const bar = node("div", null, "exports");
  const status = node("p", null, "feedback");
  status.setAttribute("aria-live", "polite");
  bar.append(node("span", "Выгрузить отчёт"));
  for (const format of ["pdf", "csv"]) {
    const button = node("button", format.toUpperCase(), "secondary");
    button.type = "button";
    button.addEventListener("click", async () => {
      button.disabled = true;
      status.textContent = "";
      try {
        const blob = await api(path(format), { body, file: true });
        const link = node("a");
        link.href = URL.createObjectURL(blob);
        link.download = `${filename}.${format}`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      } catch (error) {
        status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    bar.append(button);
  }
  bar.append(status);
  return bar;
}

function table(headers, items, renderRow, sortBy) {
  const wrapper = node("div", null, "table-wrap");
  const table = node("table");
  const head = node("thead");
  const titleRow = node("tr");
  let direction = -1;
  let sortHeader;
  for (const header of headers) {
    const th = node("th");
    th.scope = "col";
    if (sortBy?.label === header) {
      const button = node("button", header, "text-button table-sort");
      th.setAttribute("aria-sort", "descending");
      button.addEventListener("click", () => {
        direction *= -1;
        th.setAttribute("aria-sort", direction === 1 ? "ascending" : "descending");
        draw();
      });
      th.append(button);
      sortHeader = th;
    } else th.textContent = header;
    titleRow.append(th);
  }
  const body = node("tbody");
  function draw() {
    const sorted = sortHeader ? [...items].sort((a, b) => direction * (a[sortBy.key] - b[sortBy.key])) : items;
    body.replaceChildren(...sorted.map((item, index) => {
      const row = node("tr");
      for (const value of renderRow(item, index)) {
        const cell = node("td");
        if (value instanceof Node) cell.append(value);
        else cell.textContent = value;
        row.append(cell);
      }
      return row;
    }));
  }
  draw();
  head.append(titleRow);
  table.append(head, body);
  wrapper.append(table);
  return wrapper;
}

function parentProfile(item, label) {
  const box = node("div");
  box.append(node("h3", label), node("p", item.name),
    node("p", weight(item.weight_kg, item.weight_lbs)),
    node("small", `OTT: ${item.ott > 0 ? `${number(item.ott)} дюйм.` : "нет данных"} · Отклонение от таблицы: ${item.pct_chart == null ? "нет данных" : `${number(item.pct_chart)} %`}`));
  const sourceNames = { bigpumpkins_gpc: "GPC", pumpkinfanatic: "PumpkinFanatic" };
  const ul = node("ul");
  item.sources.forEach((source) => {
    try {
      const url = new URL(source.url);
      if (url.protocol !== "https:" && url.protocol !== "http:") return;
      const li = node("li");
      const link = node("a", sourceNames[source.name] || source.name);
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      li.append(link);
      ul.append(li);
    } catch { /* A source may have no public URL. */ }
  });
  if (ul.children.length) box.append(ul);
  return box;
}

function renderForecast(data, payload) {
  const probability = data.probability_above_threshold;
  const progress = node("progress", null, "probability-bar");
  progress.value = probability;
  progress.max = 1;
  progress.setAttribute("aria-label", "Вероятность по модели");
  const [low, high] = data.prediction_interval_90_kg;
  const [lowLbs, highLbs] = data.prediction_interval_90_lbs;
  const stats = figures([
    ["Ожидаемый вес", weight(data.predicted_weight_kg, data.predicted_weight_lbs)],
    ["90% прогнозный интервал веса", `${number(low)}–${number(high)} кг / ${number(lowLbs)}–${number(highLbs)} фунт.`],
  ]);
  const history = data.pair_history;
  const pair = node("div", null, "history");
  pair.append(node("h3", "История этой пары"));
  if (history.n) {
    pair.append(node("p", `${history.above} из ${history.n} потомков превысили порог (${pct(history.observed_probability)}).`),
      node("small", `95% доверительный интервал наблюдаемой доли: ${history.observed_interval_95.map(pct).join(" – ")}`));
  } else pair.append(node("p", "В выгрузке нет потомков этой пары. Исторический интервал недоступен.", "muted"));
  show($("forecast-result"), node("h2", "Результат прогноза"),
    node("div", pct(probability), "probability"),
    node("p", `Шанс превысить ${weight(data.threshold_kg, data.threshold_lbs)} в ${data.year} году по модели`, "probability-label"),
    progress, stats, pair, exportsBar((f) => `/export/predict/${f}`, "pumpkin-forecast", payload));
  const profiles = node("div", null, "parents");
  profiles.append(parentProfile(data.mother, "Материнский плод"), parentProfile(data.father, "Плод-опылитель"));
  const details = node("details");
  details.append(node("summary", "Вклад признаков в ожидаемый вес"),
    table(["Признак", "Вклад в оценку"], Object.entries(data.contributions_lbs),
      ([key, value]) => [fields[key] || key, weight(value / LB_PER_KG, value)]));
  const grower = data.grower_history;
  const notes = node("p", `Модель обучена на ${number(data.training_n, 0)} записях за ${data.model_train_years} годы. ${data.calibration_applied
    ? `Оценка для этого порога откалибрована на сезонах ${data.calibration_years}.`
    : "Для этого порога отдельной калибровки нет."}`, "muted");
  const growerNote = node("p", grower
    ? `История выращивателя: ${grower.name}, ${grower.n} замеров. Средний вес ${weight(grower.mean_lbs == null ? null : grower.mean_lbs / LB_PER_KG, grower.mean_lbs)}.`
    : "Без выбранного выращивателя модель применяет нулевую поправку на его историю.", "muted");
  show($("explanation"), node("h2", "На чём основан прогноз"), notes, profiles, growerNote,
    node("p", "OTT и отклонение от таблицы веса показаны по замерам родителей для справки. Текущая модель использует вес родителей, сезон и историю выращивателя.", "muted"), details);
  if (history.examples.length) {
    const examples = node("details");
    examples.append(node("summary", `Примеры потомков (${history.examples.length} из ${history.n})`),
      table(["Название", "Вес"], history.examples, (item) => [item.name, weight(item.weight_kg, item.weight_lbs)]));
    $("explanation").append(examples);
  }
}

function treeView(data) {
  const all = new Map(data.nodes.map((item) => [item.id, item]));
  const roles = [["mother", "Мать"], ["father", "Отец"]];
  function branch(item, generation, label) {
    const li = node("li");
    const details = node("details", null, "tree-node");
    details.open = generation < 2;
    details.append(node("summary", `${label} · ${item.name} · ${weight(item.weight_kg, item.weight_lbs)}`));
    details.append(node("small", [item.grower, item.country, item.ott > 0 ? `OTT ${number(item.ott)} дюйм.` : null].filter(Boolean).join(" · ")));
    if (generation < data.depth) {
      const children = node("ul", null, "tree-list");
      for (const [role, description] of roles) {
        const parent = all.get(item[`${role}_id`]);
        const raw = item[`${role}_label`];
        children.append(parent ? branch(parent, generation + 1, description) :
          node("li", raw ? `${description} · ${raw} · связь не установлена` : `${description} · нет данных`, "unresolved"));
      }
      details.append(children);
    }
    li.append(details);
    return li;
  }
  const root = node("ul", null, "tree-list");
  root.append(branch(all.get(data.root_id), 0, "Выбранная тыква"));
  return root;
}

const mother = picker("mother-picker", "Материнский плод");
const father = picker("father-picker", "Плод-опылитель");
const grower = picker("grower-picker", "Выращиватель", true);
const partner = picker("partners-picker", "Тыква");
const tree = picker("tree-picker", "Тыква");

function route() {
  const section = location.hash.slice(1);
  const valid = ["forecast", "partners", "pedigree", "rankings"].includes(section) ? section : "forecast";
  document.querySelectorAll("main > section").forEach((area) => { area.hidden = area.id !== valid; });
  document.querySelectorAll("nav a").forEach((link) => {
    if (link.hash === `#${valid}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}
window.addEventListener("hashchange", route);
route();
login.addEventListener("cancel", (event) => event.preventDefault());
login.showModal();

const loginForm = $("login-form");
loginForm.addEventListener("submit", handle(loginForm, async () => {
  const username = $("login-name").value;
  const password = $("login-password").value;
  if (!/^[\x20-\x7e]+$/.test(username) || !/^[\x20-\x7e]+$/.test(password) || username.includes(":")) {
    throw new Error("Используйте латиницу, цифры и обычные символы. Имя пользователя вводится без двоеточия.");
  }
  auth = `Basic ${btoa(`${username}:${password}`)}`;
  const stats = await api("/stats");
  $("login-password").value = "";
  login.close();
  $("dataset-count").textContent = `${number(stats.pumpkins, 0)} записей`;
  $("dataset-years").textContent = `${stats.first_year}–${stats.last_year} · GPC и PumpkinFanatic`;
}));

$("forecast-threshold").addEventListener("input", (event) => {
  const amount = event.target.valueAsNumber;
  $("forecast-lbs").textContent = amount > 0 ? `≈ ${number(amount * LB_PER_KG)} фунт.` : "";
});

const forecastForm = $("forecast-form");
$("sample").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const feedback = forecastForm.querySelector(".feedback");
  button.disabled = true;
  feedback.textContent = "";
  try {
    const names = ["2641.1 Paton 2024", "2144 Barron 2022"];
    const results = await Promise.all(names.map((name) => api(`/search?q=${encodeURIComponent(name)}`)));
    if (!results[0].length || !results[1].length) throw new Error("В этом наборе данных нет примерной пары.");
    mother.select(results[0][0]);
    father.select(results[1][0]);
    partner.select(results[0][0]);
    tree.select(results[0][0]);
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

forecastForm.addEventListener("submit", handle(forecastForm, async () => {
  if (grower.typed() && !grower.value()) throw new Error("Выберите выращивателя из подсказок или очистите поле.");
  const payload = {
    mother_id: required(mother, "Выберите материнский плод из подсказок."),
    father_id: required(father, "Выберите плод-опылитель из подсказок."),
    threshold_kg: $("forecast-threshold").valueAsNumber,
    grower_id: grower.value()?.id ?? null,
  };
  renderForecast(await api("/predict", { body: payload }), payload);
}));

const partnersForm = $("partners-form");
partnersForm.addEventListener("submit", handle(partnersForm, async () => {
  const id = required(partner, "Выберите тыкву из подсказок.");
  const data = await api(`/recommend/${id}?${params({
    threshold_kg: $("partners-threshold").value, role: $("partner-role").value, limit: $("partner-limit").value,
  })}`);
  const title = node("h2", data.selected.name);
  const threshold = node("p", `Шанс превысить ${weight(data.threshold_kg)} в ${data.year} году по модели без поправки на выращивателя.`, "muted");
  const rows = table(["Кандидат", "Вес", "Вероятность", "Потомков пары", "Средний вес", "Максимальный вес"],
    data.candidates, (item) => [item.name, weight(item.weight_kg, item.weight_lbs),
      pct(item.probability_above_threshold), number(item.n, 0), weight(item.mean_kg), weight(item.max_kg)],
    { key: "probability_above_threshold", label: "Вероятность" });
  show($("partners-result"), title, threshold, data.candidates.length ? rows : node("p", "Кандидатов нет."));
}));

const treeForm = $("tree-form");
treeForm.addEventListener("submit", handle(treeForm, async () => {
  const id = required(tree, "Выберите тыкву из подсказок.");
  const query = params({ depth: $("tree-depth").value });
  const data = await api(`/tree/${id}?${query}`);
  show($("tree-result"), node("h2", `Предки до ${data.depth}-го поколения`), treeView(data),
    exportsBar((format) => `/export/tree/${id}/${format}?${query}`, "pumpkin-pedigree"));
}));

const rankingsForm = $("rankings-form");
rankingsForm.addEventListener("submit", handle(rankingsForm, async () => {
  const kind = $("ranking-kind").value;
  const data = await api(`/rankings?${params({ kind, minimum: $("ranking-minimum").value })}`);
  const rows = table(["Место", kind === "seeds" ? "Семя" : "Мать × отец", "Потомков", "Средний вес", "Максимальный вес"],
    data, (item, i) => [i + 1, item.name || `${item.mother} × ${item.father}`, number(item.n, 0),
      weight(item.mean_kg), weight(item.max_kg)]);
  show($("rankings-result"), node("h2", kind === "seeds" ? "Семена" : "Линии скрещивания"),
    data.length ? rows : node("p", "Под выбранный минимум никто не попал."));
}));
