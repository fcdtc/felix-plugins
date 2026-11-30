"use strict";
(() => {
  const theme = document.getElementById("theme-choice");
  if (theme) theme.addEventListener("change", () => {
    if (theme.value === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", theme.value);
  });

  function bindMetric(button, row, label) {
    if (!button || !row || !label) return;
    button.addEventListener("click", () => {
      const expanded = button.getAttribute("aria-expanded") !== "true";
      button.setAttribute("aria-expanded", String(expanded));
      row.hidden = !expanded;
      label.textContent = expanded ? "收起 ▴" : "展开 ▾";
    });
  }
  bindMetric(document.getElementById("tool-drilldown-toggle"),
             document.getElementById("tool-drilldown-row"),
             document.getElementById("tool-drilldown-label"));
  if (!document.querySelectorAll) return;
  document.querySelectorAll("[data-metric-target]").forEach(button => {
    bindMetric(button, document.getElementById(button.dataset.metricTarget),
               button.querySelector(".metric-toggle-label"));
  });

  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  if (!tabs.length) return;
  const names = tabs.map(tab => tab.getAttribute("aria-controls"));
  function selectTab(name, updateHash = false) {
    const selected = names.includes(name) ? name : names[0];
    tabs.forEach(tab => {
      const active = tab.getAttribute("aria-controls") === selected;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      document.getElementById(tab.getAttribute("aria-controls")).hidden = !active;
    });
    if (updateHash) window.history.replaceState(null, "", "#" + selected);
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => selectTab(names[index], true));
    tab.addEventListener("keydown", event => {
      let next = index;
      if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      else return;
      event.preventDefault();
      selectTab(names[next], true);
      tabs[next].focus();
    });
  });
  document.querySelectorAll("[data-open-case]").forEach(link => {
    link.addEventListener("click", event => {
      if (event.button > 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      const detail = document.getElementById(link.dataset.openCase);
      if (!detail) return;
      event.preventDefault();
      selectTab("cases", true);
      detail.open = true;
      detail.scrollIntoView({block: "start"});
      const heading = detail.querySelector("summary");
      if (heading) heading.focus();
    });
  });
  window.addEventListener("hashchange", () => selectTab(window.location.hash.slice(1)));
  selectTab(window.location.hash.slice(1));
})();
