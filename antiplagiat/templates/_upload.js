const get = id => document.getElementById(id);
const form = get("upload-form");
const fields = form.elements;
const picker = fields.archive;
const drop = get("drop");
const statusLine = get("student-list");
const warnings = get("warnings");
const submitButton = get("submit");
const demo = get("demo");
const choices = get("choices");
const materials = get("materials");
const quickHint = get("mode-hint").textContent;
let course = Boolean(fields.plan_id.value);
const quick = get("quick-mode");
const graded = get("course-mode");
let pendingPreview;
let request;
let demoRequest;

function showSettings(show) {
  get("options").hidden = !show;
  get("options-button").setAttribute("aria-expanded", String(show));
}
get("options-button").addEventListener("click", () => showSettings(get("options").hidden));
form.addEventListener("invalid", event => {
  if (get("options").contains(event.target)) showSettings(true);
}, true);

function listItem(list, text) {
  const item = document.createElement("li");
  item.textContent = text;
  list.append(item);
}

function updatePlan() {
  const plan = fields.plan_id.selectedOptions[0];
  get("course-fields").hidden = !course;
  get("make-course").hidden = !course;
  fields.plan_id.required = course;
  fields.plan_id.options[0].text = "Выберите ведомость";
  quick.setAttribute("aria-pressed", String(!course));
  graded.setAttribute("aria-pressed", String(course));
  graded.disabled = fields.plan_id.disabled;
  fields.plan_version.value = plan.dataset.version || "";
  fields.plan_version.disabled = !plan.value;
  const previous = fields.lab.value;
  get("lab-field").hidden = fields.lab.disabled = !plan.value;
  fields.lab.replaceChildren(new Option("Выберите работу", ""));
  for (const lab of JSON.parse(plan.dataset.labs || "[]")) {
    fields.lab.add(new Option(lab.name + " · " + lab.maximum + " б.", lab.name));
  }
  if (fields.lab.dataset.plan === plan.value) fields.lab.value = previous;
  fields.lab.dataset.plan = plan.value;
  get("mode-hint").textContent = !course ? quickHint : plan.value ?
    "Результат сохранится в выбранной ведомости" : "Выберите группу и дисциплину или создайте план";
}
fields.lab.dataset.plan = fields.plan_id.value;
updatePlan();
function changeMode(value) {
  if (value === course) return;
  course = value;
  if (!course) fields.plan_id.value = "";
  updatePlan();
  reviewFiles(false);
  if (course) fields.plan_id.focus();
}
quick.addEventListener("click", () => changeMode(false));
graded.addEventListener("click", () => changeMode(true));
fields.plan_id.addEventListener("change", () => {
  course = true;
  updatePlan();
  reviewFiles(false);
});
fields.lab.addEventListener("change", () => reviewFiles(false, true));

function showMatches(data) {
  if (data.roster_version) {
    fields.roster_version.value = data.roster_version;
    fields.roster_version.disabled = false;
  }
  if (data.ambiguous || !data.roster_version) return;
  get("batch-hint").hidden = !data.items.some(work => work.batch_peer);
  const known = new Set(data.roster);
  const incoming = new Set(data.students);
  for (const work of data.items) {
    const exact = known.has(work.student);
    if (!work.batch_peer && (exact || !known.size)) continue;
    const label = document.createElement("label");
    label.className = "field";
    label.textContent = work.student;
    const select = document.createElement("select");
    select.name = "match";
    select.dataset.student = work.student;
    if (work.batch_peer || work.suggestions.length) {
      select.required = true;
      select.add(new Option("Уточните автора", ""));
    }
    select.add(new Option("Оставить отдельно", select.required ? JSON.stringify([work.student, null]) : ""));
    for (const name of exact ? [] : new Set([...work.suggestions, ...data.roster])) {
      const option = new Option(name, JSON.stringify([work.student, name]));
      if (incoming.has(name)) {
        option.disabled = true;
        option.textContent += " · уже в загрузке";
      }
      select.add(option);
    }
    const hint = document.createElement("small");
    if (work.batch_peer) hint.textContent = "Похожее имя в этой загрузке — " + work.batch_peer + ". ";
    if (work.suggestions.length) hint.textContent += "Похожие имена в группе — " + work.suggestions.join(", ");
    label.append(select, hint);
    choices.append(label);
  }
  get("matching").hidden = !choices.childElementCount;
}
choices.addEventListener("change", () => {
  const used = new Set();
  for (const select of choices.querySelectorAll("select")) {
    const target = select.value && JSON.parse(select.value)[1];
    select.setCustomValidity(target && used.has(target) ? "Этот студент уже выбран для другой работы." : "");
    if (target) used.add(target);
  }
});

function showMaterials(items) {
  for (const item of items) {
    const label = document.createElement("label");
    label.className = "mode";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.name = "confirmed_file";
    checkbox.value = item.token;
    checkbox.checked = item.confirmed;
    label.append(checkbox, "Включить файл " + item.path + " (" + item.student + "). " +
      item.reason + ". Фрагмент — " + item.excerpt);
    materials.append(label);
  }
  get("material-review").hidden = !items.length;
}
materials.addEventListener("change", async event => {
  // Предпросмотр создаёт флажки заново. Вернём фокус, если пользователь ещё не перешёл дальше.
  const token = event.target.value;
  reviewFiles(false, true, true);
  const current = pendingPreview;
  await current;
  if (current === pendingPreview && document.activeElement === document.body) {
    Array.from(materials.querySelectorAll("input")).find(input => input.value === token)?.focus();
  }
});

function showPreview(data, matches) {
  statusLine.textContent = "";
  warnings.replaceChildren();
  if (!data.students.length) {
    warnings.textContent = data.errors.join(" ") || "Работы не найдены. Проверьте имена и содержимое файлов.";
    return false;
  }
  fields.code_threshold.placeholder = String(+(100 * data.code_threshold).toPrecision(15));
  fields.text_threshold.placeholder = String(+(100 * data.text_threshold).toPrecision(15));
  const stats = ["Принято работ " + data.accepted + " из " + data.items.length];
  if (data.reports) stats.push("отчётов " + data.reports);
  if (data.sources) stats.push("файлов кода " + data.sources);
  statusLine.textContent = stats.join(" · ");
  if (data.accepted === 1) statusLine.textContent += ". Для сравнения нужны работы других студентов по этому заданию.";
  if (!data.accepted && fields.plan_id.value && !data.ambiguous) {
    statusLine.textContent += ". При запуске в истории появится ошибка загрузки. Принятые ранее работы сохранятся.";
  }
  const naming = !!data.suffixes && !data.ambiguous;
  get("naming").hidden = fields.name_mode.disabled = !naming;
  const undecided = naming && !fields.name_mode.value;
  if (naming) {
    get("naming-hint").textContent = "Найдены окончания " + data.suffixes.join(", ") + ". " +
      (undecided ? "Пока показаны имена без этих окончаний. Выберите правило и сверьте список ниже." :
        "Файлы с одинаковым именем студента попадут в одну работу. Сверьте список ниже.");
  }
  if (!undecided && !data.ambiguous) {
    // При подтверждении файла не переносим старый выбор на изменившийся список группы.
    if (matches.size && fields.roster_version.value !== data.roster_version) {
      warnings.textContent = "Список группы изменился. Проверьте авторов и подтвердите выбор заново.";
      matches.clear();
    }
    showMaterials(data.warnings);
    showMatches(data);
    for (const select of choices.querySelectorAll("select")) {
      const saved = matches.get(select.dataset.student);
      if (saved) select.value = saved;
    }
    choices.dispatchEvent(new Event("change"));
  }
  const list = get("students");
  list.replaceChildren();
  for (const work of data.items) {
    const names = [work.report, ...work.files].filter(Boolean).join(", ");
    const excerpt = work.excerpt ? ". Фрагмент — «" + work.excerpt + "»" : "";
    listItem(list, work.student + " — " + (names || "нет принятых файлов") + excerpt);
  }
  const details = get("preview-details");
  details.hidden = false;
  details.open = data.items.length <= 6 || data.ambiguous || naming;
  if (data.ambiguous) {
    warnings.textContent = "Проверьте имена студентов. Если всё верно, укажите уровень " + data.depth +
      " в настройках. Если видите общую папку, увеличьте уровень на один.";
    showSettings(true);
  }
  if (data.errors.length) {
    const problems = document.createElement("details");
    const title = document.createElement("summary");
    title.textContent = "Замечаний к файлам — " + data.errors.length;
    const messages = document.createElement("ul");
    for (const error of data.errors) listItem(messages, error);
    problems.append(title, messages);
    problems.open = true;
    warnings.append(problems);
  }
  return (data.accepted > 0 || !!fields.plan_id.value) && !data.ambiguous && !undecided;
}

async function preview(signal, confirmations, matches) {
  statusLine.textContent = "Проверяю файлы…";
  const data = new FormData();
  for (const file of picker.files) data.append("archive", file);
  for (const token of confirmations) data.append("confirmed_file", token);
  if (!fields.example.disabled) data.set("example", "true");
  else if (fields.plan_id.value) {
    data.set("plan_id", fields.plan_id.value);
    data.set("plan_version", fields.plan_version.value);
  }
  const depth = fields.student_depth.value;
  if (depth !== "") data.set("student_depth", depth);
  if (fields.name_mode.value) data.set("name_mode", fields.name_mode.value);
  try {
    const response = await fetch("/upload/preview", {method:"POST", body:data, signal});
    if (!response.ok) throw new Error();
    const result = await response.json();
    return !signal.aborted && showPreview(result, matches);
  } catch {
    if (!signal.aborted) {
      statusLine.textContent = "";
      warnings.textContent = "Не удалось проверить файлы. Убедитесь, что приложение запущено, и попробуйте ещё раз.";
    }
    return false;
  }
}

function reviewFiles(resetDepth, keepNameMode = false, confirming = false) {
  if (demoRequest) {
    demoRequest.abort();
    demoRequest = null;
    sending(false);
  }
  request?.abort();
  pendingPreview = null;
  if (resetDepth) fields.student_depth.value = "";
  if (!keepNameMode) {
    fields.name_mode.value = "";
    get("naming").hidden = fields.name_mode.disabled = true;
  }
  const files = Array.from(picker.files);
  const zipped = files.length === 1 && /\.zip$/i.test(files[0].name);
  get("depth-field").hidden = !zipped;
  get("depth-hint").hidden = !zipped;
  get("preview-details").hidden = true;
  get("matching").hidden = true;
  const confirmations = [];
  const matches = new Map();
  if (confirming) {
    for (const input of materials.querySelectorAll(":checked")) confirmations.push(input.value);
    for (const select of choices.querySelectorAll("select")) matches.set(select.dataset.student, select.value);
  }
  get("material-review").hidden = true;
  materials.replaceChildren();
  fields.roster_version.disabled = true;
  choices.replaceChildren();
  statusLine.textContent = "";
  warnings.replaceChildren();
  drop.classList.toggle("chosen", files.length > 0);
  get("choose").textContent = files.length ? "Заменить" : "Выбрать файлы";
  get("selection").textContent = files.length === 1 ? files[0].name :
    files.length ? "Выбрано файлов · " + files.length : "Перетащите работы сюда";
  if (!files.length || !fields.student_depth.validity.valid) return;
  if (files.reduce((sum, file) => sum + file.size, 0) > 48 * 1024 * 1024) {
    warnings.textContent = "Размер загрузки превышает 48 МиБ. Выберите меньше файлов.";
    return;
  }
  request = new AbortController();
  pendingPreview = preview(request.signal, confirmations, matches);
}
function setExample(active) {
  fields.example.disabled = !active;
  fields.plan_id.disabled = active;
  if (active) {
    fields.plan_id.value = "";
    course = false;
  }
  updatePlan();
  if (active) get("mode-hint").textContent =
    "Пример сохранится в истории без записи в ведомость. Чтобы выбрать план, замените файлы.";
}

function selectFiles() {
  setExample(false);
  reviewFiles(true);
}
picker.addEventListener("change", selectFiles);
fields.student_depth.addEventListener("input", () => reviewFiles(false));
fields.name_mode.addEventListener("change", () => reviewFiles(false, true));
drop.addEventListener("dragover", event => {
  event.preventDefault();
  drop.classList.add("drag");
});
drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
drop.addEventListener("drop", event => {
  event.preventDefault();
  drop.classList.remove("drag");
  if (event.dataTransfer.files.length) {
    picker.files = event.dataTransfer.files;
    selectFiles();
  }
});

function sending(active) {
  submitButton.disabled = active;
  submitButton.textContent = active ? "Идёт проверка…" : "Запустить проверку";
}
form.addEventListener("submit", async event => {
  event.preventDefault();
  if (submitButton.disabled) return;
  if (!pendingPreview) reviewFiles(false);
  const current = pendingPreview;
  const hadChoices = !get("matching").hidden;
  const hadMaterials = !get("material-review").hidden;
  sending(true);
  const valid = await current;
  if (!valid && current === pendingPreview) pendingPreview = null;
  // Если во время ожидания появились варианты, сначала показываем их преподавателю.
  if (valid && current === pendingPreview && !hadMaterials && !get("material-review").hidden) {
    materials.querySelector("input").focus();
    sending(false);
  } else if (valid && current === pendingPreview && !hadChoices && !get("matching").hidden) {
    choices.querySelector("select").focus();
    sending(false);
  } else if (valid && current === pendingPreview && form.reportValidity()) {
    HTMLFormElement.prototype.submit.call(form);
  } else {
    sending(false);
  }
});
window.addEventListener("pageshow", () => {
  sending(false);
  if (fields.plan_id.value) course = true;
  updatePlan();
  if (!fields.example.disabled) get("mode-hint").textContent = "Учебный пример сохранится в истории без записи в ведомость.";
  if (picker.files.length) reviewFiles(false);
});

get("demo-open").addEventListener("click", () => demo.showModal());
get("demo-close").addEventListener("click", () => demo.close());
for (const button of demo.querySelectorAll("[data-demo]")) {
  button.addEventListener("click", async () => {
    demo.close();
    picker.value = "";
    setExample(true);
    reviewFiles(true);
    demoRequest = new AbortController();
    submitButton.disabled = true;
    submitButton.textContent = "Загружаю пример…";
    const signal = demoRequest.signal;
    try {
      const response = await fetch(button.dataset.demo, {signal});
      if (!response.ok) throw new Error();
      const blob = await response.blob();
      if (signal.aborted) return;
      const selection = new DataTransfer();
      selection.items.add(new File([blob], button.dataset.name, {type:"application/zip"}));
      picker.files = selection.files;
      fields.code_threshold.value = fields.text_threshold.value = "";
      fields.static_only.checked = false;
      reviewFiles(true);
    } catch {
      if (!signal.aborted) {
        demoRequest = null;
        sending(false);
        setExample(false);
        warnings.textContent = "Не удалось открыть пример. Попробуйте ещё раз или скачайте ZIP для быстрой проверки.";
      }
    }
  });
}
const more = get("more-checks");
const historySearch = get("history-search");
function filterHistory() {
  const query = historySearch.value.normalize("NFC").trim().toLowerCase();
  const expanded = more?.getAttribute("aria-expanded") === "true";
  let count = 0;
  for (const row of document.querySelectorAll(".history-row")) {
    row.hidden = !row.textContent.normalize("NFC").toLowerCase().includes(query)
      || (!query && !expanded && count >= 4);
    if (!row.hidden) count++;
  }
  get("no-results").hidden = count > 0;
  if (more) more.hidden = Boolean(query);
}
historySearch?.addEventListener("input", filterHistory);
if (historySearch) filterHistory();
more?.addEventListener("click", () => {
  const open = more.getAttribute("aria-expanded") !== "true";
  more.setAttribute("aria-expanded", String(open));
  more.textContent = open ? "Свернуть" : "Показать все проверки · " + document.querySelectorAll(".history-row").length;
  filterHistory();
  if (!open) historySearch.scrollIntoView({block:"center"});
});
