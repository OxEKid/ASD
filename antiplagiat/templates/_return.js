// Сохраняем положение внутри вкладки. Адрес возврата строится из номера
// плана открытой проверки, без переданного извне URL.
(() => {
  const pid = document.body.dataset.plan;
  if (!pid) return;
  const book = document.getElementById("gradebook");
  const url = new URL(location.href);
  const key = url.searchParams.get("back");
  const prefix = "brs:" + pid + ":";
  const detailPath = /^\/(check\/[0-9]+(\/(work|pair|reports))?|groups\/pair)$/;
  const planPath = "/plans/" + pid;
  const valid = value => /^[a-f0-9]{32}$/.test(value || "");
  function read(token) {
    if (!valid(token)) return null;
    try {
      return JSON.parse(sessionStorage.getItem(prefix + token));
    } catch {
      return null;
    }
  }

  if (book) {
    const table = book.querySelector(".scroll");
    const list = document.querySelector(".match-list");
    const progress = document.querySelector(".progress-list");
    const links = [...document.querySelectorAll("main a[href]")].filter(
      link => detailPath.test(new URL(link.href).pathname));
    const details = [...book.querySelectorAll("details[data-kind]")];
    const detailKey = item => [
      item.closest("tr").id, item.closest("td").dataset.lab, item.dataset.kind
    ].join(":");
    const state = read(key || history.state?.back);
    if (state) {
      for (const id of state.expandedRows || []) {
        const row = document.getElementById(id);
        if (row && !row.classList.contains("opened")) row.querySelector(".reveal-row")?.click();
      }
      const link = links.find(a => a.getAttribute("href") === state.href
        && a.closest("tr")?.id === state.row && a.closest("details")?.dataset.kind === state.kind);
      const opened = new Set(state.opened);
      for (const item of details) {
        item.open = opened.has(detailKey(item)) || item.contains(link || null);
      }
      requestAnimationFrame(() => {
        if (table) {
          table.scrollTop = state.top;
          table.scrollLeft = state.left;
        }
        if (list) list.scrollTop = state.pairs;
        if (progress) progress.scrollTop = state.labs;
        window.scrollTo(0, state.y);
        if (link && link.getClientRects().length) link.focus({preventScroll:true});
        else book.focus({preventScroll:true});
      });
      url.searchParams.delete("back");
      history.replaceState(null, "", url);
    }

    function remember(event) {
      const link = event.target.closest("a");
      if (!links.includes(link)) return;
      const to = new URL(link.href);
      const token = [...crypto.getRandomValues(new Uint8Array(16))]
        .map(n => n.toString(16).padStart(2, "0")).join("");
      const state = {
        href: link.getAttribute("href"), row: link.closest("tr")?.id,
        kind: link.closest("details")?.dataset.kind,
        expandedRows: [...book.querySelectorAll("tr.opened")].map(row => row.id),
        opened: details.filter(item => item.open).map(detailKey),
        query: location.search, y: window.scrollY, left: table?.scrollLeft || 0,
        top: table?.scrollTop || 0, pairs: list?.scrollTop || 0, labs: progress?.scrollTop || 0
      };
      try {
        sessionStorage.setItem(prefix + token, JSON.stringify(state));
      } catch {
        return;
      }
      history.replaceState({back:token}, "", location.href);
      to.searchParams.set("back", token);
      link.href = to;
      setTimeout(() => { link.setAttribute("href", state.href); }, 0);
    }
    document.addEventListener("click", remember);
    document.addEventListener("auxclick", remember);
    return;
  }

  const state = read(key);
  if (!state) return;
  const back = new URL(planPath, location.origin);
  back.search = state.query;
  back.searchParams.set("back", key);
  for (const link of document.querySelectorAll("main a[href]")) {
    const to = new URL(link.href);
    if (to.origin !== location.origin) continue;
    if (to.pathname === planPath) {
      link.href = back;
      if (link.closest(".crumb")) link.textContent = state.query ? "К ведомости с отбором" : "К ведомости";
    } else if (detailPath.test(to.pathname) && !link.getAttribute("href").startsWith("#")) {
      to.searchParams.set("back", key);
      link.href = to;
    }
  }
  for (const form of document.querySelectorAll('form[action$="/decision"]')) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = "back";
    input.value = key;
    form.append(input);
  }
})();
