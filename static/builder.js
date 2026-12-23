function setupLibrary(root) {
  const list = root.querySelector("[data-list]");
  const items = Array.from(list.querySelectorAll("[data-title]"));
  const search = root.querySelector("[data-search]");
  const scope = root.querySelector("[data-scope]");
  const sort = root.querySelector("[data-sort]");
  const count = root.querySelector("[data-count]");
  const jump = root.querySelector("[data-jump]");

  function filter() {
    const query = search.value.trim().toLocaleLowerCase("ru");
    let matches = 0;
    for (const item of items) {
      const allowed = !scope?.value || item.dataset.scopeValue.split(" ").includes(scope.value);
      item.hidden = !allowed || !item.dataset.title.toLocaleLowerCase("ru").includes(query);
      if (!item.hidden) matches++;
    }
    root.querySelector("[data-nothing]").hidden = !items.length || matches > 0;
  }

  function sortItems() {
    const sorted = items.slice();
    if (sort.value === "oldest") sorted.reverse();
    if (sort.value === "title") {
      sorted.sort((a, b) => a.dataset.title.localeCompare(b.dataset.title, "ru", {numeric: true}));
    }
    list.append(...sorted);
  }

  function showCount() {
    const total = root.querySelectorAll('input[name="questions"]:is(:checked, [type=hidden])').length;
    count.textContent = total;
    jump.querySelector("span").textContent = total;
    jump.hidden = !total || root.querySelector("#selection").getBoundingClientRect().bottom > 0;
  }

  if (search) {
    search.addEventListener("input", filter);
    scope?.addEventListener("change", filter);
    filter();
  }
  if (sort) {
    sort.addEventListener("change", sortItems);
    sortItems();
  }
  if (count) {
    list.addEventListener("change", showCount);
    const observer = new IntersectionObserver(showCount);
    observer.observe(root.querySelector("#selection"));
    showCount();
  }
}

function setupOrder(form) {
  const list = form.querySelector("ol");
  const rows = Array.from(list.children);
  if (rows.length < 2) return;
  const save = form.querySelector("button.primary");
  let dragged = null;

  function refresh() {
    for (const row of rows) {
      row.querySelector(".move").hidden = false;
      row.querySelector("[data-move=up]").disabled = !row.previousElementSibling;
      row.querySelector("[data-move=down]").disabled = !row.nextElementSibling;
    }
    save.hidden = rows.every((row, index) => row === list.children[index]);
  }

  for (const row of rows) {
    row.querySelector("[data-move=up]").onclick = () => {
      row.previousElementSibling.before(row);
      refresh();
    };
    row.querySelector("[data-move=down]").onclick = () => {
      row.nextElementSibling.after(row);
      refresh();
    };
    row.querySelector("[draggable]").ondragstart = event => {
      dragged = row;
      event.dataTransfer.setData("text/plain", row.querySelector("input").value);
      event.dataTransfer.effectAllowed = "move";
      row.classList.add("dragging");
    };
    row.ondragover = event => {
      if (dragged) event.preventDefault();
    };
    row.ondrop = event => {
      if (!dragged || row === dragged) return;
      event.preventDefault();
      if (dragged.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING) {
        row.after(dragged);
      } else {
        row.before(dragged);
      }
      refresh();
    };
    row.ondragend = () => {
      row.classList.remove("dragging");
      dragged = null;
    };
  }
  refresh();
}

function setupPreview(root) {
  const steps = root.querySelectorAll("[data-step]");
  if (!steps.length) return;
  const prev = root.querySelector("[data-prev]");
  const next = root.querySelector("[data-next]");
  const close = root.querySelector("[data-close]");
  let index = 0;
  function show(step) {
    index = step;
    steps.forEach((item, i) => item.hidden = i !== index);
    prev.hidden = index === 0;
    next.hidden = index === steps.length - 1;
    close.hidden = !next.hidden;
  }
  prev.onclick = () => show(index - 1);
  next.onclick = () => show(index + 1);
  show(0);
}

document.querySelectorAll("[data-library]").forEach(setupLibrary);
document.querySelectorAll("[data-order]").forEach(setupOrder);
document.querySelectorAll("[data-preview]").forEach(setupPreview);
