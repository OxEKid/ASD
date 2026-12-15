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
  const search = document.getElementById("find-student");
  if (!search) return;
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
  const params = new URLSearchParams(location.search);
  const selected = options.find(btn => btn.dataset.filter === params.get("view"));
  let view = selected ? selected.dataset.filter : "all";
  const segments = [...document.querySelectorAll(".segment")];
  let segment = segments.find(link => link.dataset.lab === params.get("lab")
    && link.dataset.status === params.get("state"));
  search.value = params.get("q") || "";

  const searchName = text => text.trim().toLowerCase().replace(/[\s_]+/g, " ");
  function update() {
    const term = searchName(search.value);
    let shown = 0;
    for (const row of rows) {
      const match = searchName(row.cells[0].textContent).includes(term);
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
    if (segment) {
      scope.textContent = segment.closest(".progress-row").querySelector("strong").textContent
        + " · " + segment.querySelector("span").textContent + " ×";
      scope.title = "Снять отбор по лабораторной";
    }
    totals.textContent = "Показано " + shown + " из " + rows.length;
    empty.hidden = shown > 0;
    table.hidden = shown === 0;
    const url = new URL(location.pathname, location.origin);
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
    url.hash = location.hash;
    history.replaceState(history.state, "", url);
  }

  function showBook() {
    book.focus({preventScroll: true});
    book.scrollIntoView({block: "start"});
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
  update();
})();
