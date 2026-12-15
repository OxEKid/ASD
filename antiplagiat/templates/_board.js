// Сводка и CSV относятся ко всему плану. Отбор затрагивает только строки таблицы.
(() => {
  const book = document.getElementById("gradebook");
  const picker = document.getElementById("plan-switch");
  picker.addEventListener("change", () => {
    location.assign("/plans/" + picker.value);
  });

  const menu = document.querySelector(".upload-menu");
  document.addEventListener("click", event => {
    if (!menu.contains(event.target)) menu.open = false;
  });
  menu.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });

  window.addEventListener("pageshow", event => {
    // Назад из кэша браузера может вернуть оценки до последнего решения.
    if (event.persisted) location.reload();
  });
  const nav = document.querySelector(".board-tabs");
  const tabs = [...nav.querySelectorAll("[data-tab]")];
  const panels = [...document.querySelectorAll("[data-panel]")];
  const params = new URLSearchParams(location.search);
  let current;
  function display(section, userAction = false) {
    current = tabs.some(a => a.dataset.tab === section) ? section : "gradebook";
    for (const a of tabs) {
      if (a.dataset.tab === current) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
    for (const panel of panels) panel.hidden = panel.dataset.panel !== current;
    if (!userAction) return;
    const url = new URL(location.href);
    for (const name of ["added", "removed", "saved", "back"]) url.searchParams.delete(name);
    if (current === "gradebook") url.searchParams.delete("tab");
    else url.searchParams.set("tab", current);
    url.hash = "";
    history.replaceState(null, "", url);
    if (nav.getBoundingClientRect().top < 0) nav.scrollIntoView({block:"start"});
    document.getElementById(current)?.focus({preventScroll:true});
  }
  const hash = location.hash.slice(1);
  display(tabs.some(a => a.dataset.tab === hash) ? hash : nav.dataset.initial);
  for (const link of document.querySelectorAll("[data-tab],[data-open]")) {
    link.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      display(link.dataset.tab || link.dataset.open, true);
    });
  }
  const defaults = document.querySelector("[data-defaults]");
  defaults?.addEventListener("click", () => {
    const values = defaults.dataset.defaults.split(",");
    document.querySelectorAll(".scale-fields input").forEach((el,i) => el.value = values[i]);
  });
  const search = document.getElementById("find-student");
  if (!search) {
    for (const link of document.querySelectorAll(".segment")) {
      link.addEventListener("click", event => {
        event.preventDefault();
        display("gradebook", true);
      });
    }
    return;
  }
  const rows = [...book.querySelectorAll("tbody > tr")];
  const table = book.querySelector(".scroll");
  const head = book.querySelector("thead");
  const nameColumn = head.querySelector("th");
  new ResizeObserver(() => {
    table.style.setProperty("--head-height", head.offsetHeight + 8 + "px");
    table.style.setProperty("--name-width", nameColumn.offsetWidth + 8 + "px");
  }).observe(head);
  const options = [...book.querySelectorAll("[data-filter]")];
  const scope = document.getElementById("scope");
  const totals = document.getElementById("found");
  const empty = document.getElementById("no-results");
  const expand = document.getElementById("details-toggle");
  function setExpanded(on) {
    book.classList.toggle("expanded", on);
    expand.setAttribute("aria-pressed", String(on));
    expand.textContent = on ? "Компактно" : "Подробнее";
  }
  setExpanded(params.get("expanded") === "1");
  expand.addEventListener("click", () => {
    setExpanded(!book.classList.contains("expanded"));
    update();
  });
  for (const row of rows) {
    const reveal = row.querySelector(".reveal-row");
    reveal.addEventListener("click", () => {
      const on = row.classList.toggle("opened");
      reveal.setAttribute("aria-expanded", String(on));
      reveal.textContent = on ? "Свернуть" : "Работы";
    });
  }
  const reason = document.getElementById("grade-reason");
  document.getElementById("reason-scale").addEventListener("click", () => {
    reason.close();
    display("scale", true);
  });
  book.addEventListener("click", event => {
    const grade = event.target.closest("button.grade");
    if (!grade) return;
    const row = grade.closest("tr");
    document.getElementById("reason-name").textContent =
      row.cells[0].querySelector("strong").textContent + " · " + grade.textContent;
    const text = grade.parentElement.querySelector("template").content.cloneNode(true);
    document.getElementById("reason-text").replaceChildren(text);
    const tasks = document.getElementById("reason-tasks");
    tasks.replaceChildren();
    const status = {review:"Проверить", fail:"Пересдать", error:"Ошибка загрузки", absent:"Не сдано"};
    const outstanding = [...row.querySelectorAll('td[data-lab]:not([data-status="passed"])')];
    outstanding.sort((a, b) => Number(b.dataset.status === "review") - Number(a.dataset.status === "review"));
    for (const cell of outstanding) {
      const link = cell.querySelector("div > a");
      const item = document.createElement(link ? "button" : "span");
      const label = cell.dataset.label.replace(/ · макс\. 0$/, " · без баллов");
      item.textContent = label + " · " + status[cell.dataset.status] + (link ? " →" : "");
      if (link) item.addEventListener("click", () => {
        reason.close();
        link.click();
      });
      tasks.append(item);
    }
    reason.showModal();
  });
  const selected = options.find(btn => btn.dataset.filter === params.get("view"));
  let view = selected ? selected.dataset.filter : "all";
  const segments = [...document.querySelectorAll(".segment")];
  let segment = segments.find(link => link.dataset.lab === params.get("lab")
    && link.dataset.status === params.get("state"));
  search.value = params.get("q") || "";

  const searchName = text => text.normalize("NFC").trim().toLowerCase().replace(/[\s_]+/g, " ");
  function update() {
    const term = searchName(search.value);
    let shown = 0;
    for (const row of rows) {
      const match = searchName(row.cells[0].querySelector("strong").textContent).includes(term);
      const target = segment && row.querySelector('[data-lab="' + segment.dataset.lab + '"]');
      const status = !segment || target.dataset.status === segment.dataset.status;
      const category = view === "all" || row.dataset.filters.split(" ").includes(view);
      row.hidden = !(match && status && category);
      if (!row.hidden) shown++;
      for (const cell of row.querySelectorAll("[data-lab]")) {
        cell.classList.toggle("selected-lab", cell === target);
      }
    }
    for (const btn of options) {
      btn.setAttribute("aria-pressed", String(btn.dataset.filter === view && !segment));
    }
    for (const item of segments) item.classList.toggle("selected", item === segment);
    scope.hidden = !segment;
    book.querySelector(".filter-options").hidden = view === "all" || Boolean(segment);
    if (segment) {
      scope.textContent = segment.closest(".progress-row").querySelector("strong").textContent
        + " · " + segment.querySelector("span").textContent + " ×";
      scope.title = "Снять отбор по лабораторной";
    }
    totals.textContent = "Показано " + shown + " из " + rows.length;
    book.querySelector(".search-tools [data-reset]").hidden = !(term || segment || view !== "all");
    for (const link of document.querySelectorAll(".total[data-filter]")) {
      link.classList.toggle("active", !segment && link.dataset.filter === view);
    }
    empty.hidden = shown > 0;
    table.hidden = shown === 0;
    const url = new URL(location.pathname, location.origin);
    if (current !== "gradebook") url.searchParams.set("tab", current);
    if (book.classList.contains("expanded")) url.searchParams.set("expanded","1");
    if (view !== "all") url.searchParams.set("view", view);
    if (search.value) url.searchParams.set("q", search.value);
    if (segment) {
      url.searchParams.set("lab", segment.dataset.lab);
      url.searchParams.set("state", segment.dataset.status);
    }
    if (params.has("back")) {
      url.searchParams.set("back", params.get("back"));
      params.delete("back");
    }
    if (!tabs.some(a => a.hash === location.hash)) url.hash = location.hash;
    history.replaceState(history.state, "", url);
  }

  function showBook() {
    display("gradebook", true);
    book.focus({preventScroll: true});
    if (book.getBoundingClientRect().top > innerHeight * .6) book.scrollIntoView({block: "start"});
    table.scrollTop = 0;
    const target = book.querySelector("tr:not([hidden]) > .selected-lab");
    if (target && table.scrollWidth > table.clientWidth && table.clientWidth > 420) {
      const left = target.getBoundingClientRect().left - table.getBoundingClientRect().left;
      const frozen = target.parentElement.cells[0].offsetWidth;
      if (left < frozen || left + target.offsetWidth > table.clientWidth) {
        table.scrollLeft += left - frozen - 8;
      }
    } else {
      table.scrollLeft = 0;
    }
  }

  for (const control of document.querySelectorAll("[data-filter], .segment, [data-reset], #scope")) {
    control.addEventListener("click", event => {
      event.preventDefault();
      view = control.dataset.filter || "all";
      segment = control.matches(".segment") ? control : null;
      if (!book.contains(control) || control.hasAttribute("data-reset")) search.value = "";
      update();
      if (!book.contains(control)) showBook();
      else if (control === scope || empty.contains(control)) search.focus();
      if (control.hasAttribute("data-reset")) {
        table.scrollTop = 0;
        table.scrollLeft = 0;
      }
    });
  }
  search.addEventListener("input", update);
  for (const link of document.querySelectorAll("[data-person]")) {
    link.addEventListener("click", event => {
      event.preventDefault();
      view = "all";
      segment = null;
      search.value = link.dataset.person;
      update();
      showBook();
    });
  }
  update();
})();
