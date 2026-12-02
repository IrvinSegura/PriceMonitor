// Small touches on top of pages that already work without JavaScript.
document.documentElement.classList.add("js");

// Words the page shows from here, in its language (the server puts them on <body>).
const words = {
  copied: document.body.dataset.tCopied || "Copied",
  copiedLink: document.body.dataset.tCopiedLink || "Link copied: {name}",
  copyFailed: document.body.dataset.tCopyFailed || "Could not copy: the link is selected, press Ctrl+C.",
  dismiss: document.body.dataset.tDismiss || "Dismiss",
};

// Says something to screen readers through the page's live region.
const announce = (text) => {
  const live = document.getElementById("live");
  if (!live) return;
  live.textContent = "";
  // A fresh change after clearing, so the same words are announced again on a second copy.
  setTimeout(() => {
    live.textContent = text;
  }, 50);
};

// Actions that are hard to undo (rejecting, blocking, revoking) ask first. Without JavaScript
// the form is simply sent.
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});

// While someone waits for approval or connects Telegram, ask every few seconds whether the bot
// has moved them on, and reload the page when it has. Also right when they come back to the
// tab, usually from Telegram, since browsers slow down timers in tabs out of sight.
(() => {
  const stage = document.body.dataset.stage;
  const watchTelegram = document.querySelector("[data-watch-telegram]") !== null;
  if (stage !== "waiting" && !watchTelegram) return;
  let reloading = false;
  const check = async () => {
    if (reloading) return;
    try {
      const response = await fetch("/sign-in-status", { cache: "no-store", credentials: "same-origin" });
      if (!response.ok) return;
      const now = await response.json();
      if (now.stage !== stage || (watchTelegram && now.telegram)) {
        reloading = true;
        location.reload();
      }
    } catch {
      // Offline for a moment: try again on the next tick.
    }
  };
  setInterval(check, 3000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") check();
  });
  window.addEventListener("focus", check);
})();

// Toasts after an action: they can be closed, and close by themselves once read.
document.querySelectorAll("[data-toast]").forEach((toast, index) => {
  const leave = () => {
    if (toast.classList.contains("leaving")) return;
    toast.classList.add("leaving");
    const gone = () => {
      const stack = toast.parentElement;
      toast.remove();
      if (stack && !stack.children.length) stack.remove();
    };
    toast.addEventListener("animationend", gone, { once: true });
    setTimeout(gone, 400); // in case animations are off
  };
  const close = document.createElement("button");
  close.type = "button";
  close.className = "dismiss";
  close.setAttribute("aria-label", words.dismiss);
  close.innerHTML =
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';
  close.addEventListener("click", leave);
  toast.querySelector(".toast-body").after(close);

  // Longer messages and warnings get more time; the timer bar runs out, then it leaves.
  const count = toast.textContent.trim().split(/\s+/).length;
  const life = Math.min(14, (toast.classList.contains("warning") ? 7 : 4.5) + count * 0.12 + index);
  toast.style.setProperty("--life", `${life}s`);
  toast.classList.add("timed");
  toast.querySelector(".toast-timer").addEventListener("animationend", leave);
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  document.querySelectorAll("[data-toast] .dismiss").forEach((button) => button.click());
});

// Forms that take a while (reading a store's page) say so, and can't be sent twice.
document.querySelectorAll("form[data-busy]").forEach((form) => {
  form.addEventListener("submit", () => {
    const button = form.querySelector("button:not([type=button])");
    if (!button) return;
    // Disable after the submit has been dispatched, so the browser still sends the form.
    setTimeout(() => {
      button.disabled = true;
      button.innerHTML = `<span class="spinner" aria-hidden="true"></span><span>${form.dataset.busy}</span>`;
    });
  });
});

// Old links to the add form on the overview go to its own page now.
if (location.pathname === "/" && location.hash === "#add" && document.body.dataset.stage === "ready") {
  location.replace("/add");
}

// Switching product goes straight there.
document.querySelectorAll("form[data-autosubmit] select").forEach((select) => {
  select.addEventListener("change", () => select.form.submit());
});

// Copy buttons. The label is read once, so quick repeated clicks never leave "Copied" behind.
document.querySelectorAll("[data-copy]").forEach((button) => {
  const label = button.querySelector("span");
  const original = label?.textContent;
  let timer;
  button.addEventListener("click", async () => {
    const name = button.dataset.copiedName;
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      clearTimeout(timer);
      button.classList.add("copied");
      if (label) label.textContent = words.copied;
      announce(name ? words.copiedLink.replace("{name}", name) : words.copied);
      timer = setTimeout(() => {
        button.classList.remove("copied");
        if (label) label.textContent = original;
      }, 1600);
    } catch {
      // No clipboard access: select the link next to the button, ready for Ctrl+C.
      button.parentElement?.querySelector("[data-select-all]")?.select();
      announce(words.copyFailed);
    }
  });
});

// A link box selects all of itself on click, so copying by hand is one shortcut away.
document.querySelectorAll("[data-select-all]").forEach((input) => {
  input.addEventListener("focus", () => input.select());
  input.addEventListener("click", () => input.select());
});

// The link list on the add page: search by name or address.
document.querySelectorAll("[data-filter-list]").forEach((input) => {
  const list = document.getElementById(input.dataset.filterList);
  if (!list) return;
  const items = [...list.children];
  const empty = list.parentElement.querySelector(".empty-filter");
  input.addEventListener("input", () => {
    const query = input.value.trim().toLowerCase();
    let shown = 0;
    items.forEach((item) => {
      item.hidden = Boolean(query) && !item.dataset.name.includes(query);
      if (!item.hidden) shown += 1;
    });
    if (empty) empty.hidden = shown > 0;
  });
});

// The product list: search by name, quick filters and sortable columns.
document.querySelectorAll("[data-filter]").forEach((input) => {
  const table = document.getElementById(input.dataset.filter);
  if (!table) return;
  const body = table.tBodies[0];
  const rows = [...body.rows];
  const empty = table.parentElement.querySelector(".empty-filter");
  const count = document.querySelector(`[data-count-for="${table.id}"]`);
  const chips = [...document.querySelectorAll(`[data-chips="${table.id}"] [data-chip]`)];
  const fill = (template, values) =>
    template.replace(/\{(\w+)\}/g, (all, key) => (key in values ? values[key] : all));
  const noun = (n) =>
    fill((n === 1 ? count?.dataset.one : count?.dataset.many) || "{count} products", { count: n });
  let chip = "all";

  const apply = () => {
    const query = input.value.trim().toLowerCase();
    let shown = 0;
    rows.forEach((row) => {
      const match =
        (!query || row.dataset.name.includes(query)) &&
        (chip === "all" || row.dataset[chip] === "yes");
      row.hidden = !match;
      if (match) shown += 1;
    });
    if (empty) empty.hidden = shown > 0;
    if (count) {
      count.textContent =
        shown === rows.length
          ? noun(rows.length)
          : fill(count.dataset.of || "{shown} of {total}", { shown, total: noun(rows.length) });
    }
  };
  input.addEventListener("input", apply);
  const choose = (name) => {
    const button = chips.find((candidate) => candidate.dataset.chip === name);
    if (!button) return false;
    chip = name;
    chips.forEach((other) => other.setAttribute("aria-pressed", String(other === button)));
    apply();
    return true;
  };
  chips.forEach((button) => button.addEventListener("click", () => choose(button.dataset.chip)));

  // The summary cards above the list show its products: the same filter as their chip.
  const heading = document.getElementById(`${table.id}-title`);
  const show = (name) => {
    if (!choose(name)) return;
    input.value = "";
    apply();
    heading?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  document.querySelectorAll("[data-show]").forEach((card) => {
    card.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return; // a new tab: let it go
      event.preventDefault();
      show(card.dataset.show);
      history.replaceState(null, "", card.getAttribute("href"));
    });
  });
  const asked = new URLSearchParams(location.search).get("show");
  if (asked) show(asked);

  // Click a column heading to sort by it; click again to reverse. Empty values go last.
  table.querySelectorAll("th .sort").forEach((button) => {
    const th = button.closest("th");
    const column = [...th.parentElement.children].indexOf(th);
    const numeric = button.dataset.sort === "num";
    button.addEventListener("click", () => {
      const ascending = th.getAttribute("aria-sort") !== "ascending";
      table.querySelectorAll("th[aria-sort]").forEach((other) => other.setAttribute("aria-sort", "none"));
      th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
      const value = (row) => row.cells[column].dataset.value ?? "";
      const sorted = [...rows].sort((a, b) => {
        const left = value(a);
        const right = value(b);
        if (left === "" || right === "") return (left === "") - (right === "");
        const order = numeric ? Number(left) - Number(right) : left.localeCompare(right);
        return ascending ? order : -order;
      });
      body.append(...sorted);
    });
  });
});

// On small screens the sidebar is a drawer, opened from the top bar.
(() => {
  const toggle = document.querySelector("[data-nav-toggle]");
  const scrim = document.querySelector("[data-nav-close]");
  if (!toggle) return;
  const sidebar = document.getElementById("sidebar");
  const isOpen = () => document.body.classList.contains("nav-open");
  // While closed, the drawer is hidden in CSS (visibility), so Tab skips its links.
  const set = (open) => {
    document.body.classList.toggle("nav-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    if (scrim) scrim.hidden = !open;
    // Opening moves the focus into the drawer, for keyboards and screen readers.
    if (open) setTimeout(() => sidebar?.querySelector("a")?.focus(), 0);
  };
  toggle.addEventListener("click", () => set(!isOpen()));
  scrim?.addEventListener("click", () => set(false));
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !isOpen()) return;
    set(false);
    toggle.focus(); // back to the button that opened it
  });
  // Following a link inside the drawer (like "Add product") closes it.
  document.querySelectorAll(".sidebar a").forEach((link) => link.addEventListener("click", () => set(false)));
})();

// The price chart: a crosshair and a tooltip at the check nearest the pointer.
document.querySelectorAll("svg.chart").forEach((svg) => {
  const tip = svg.parentElement.querySelector(".chart-tip");
  const dots = [...svg.querySelectorAll(".dot")].map((dot) => ({
    x: Number(dot.getAttribute("cx")),
    y: Number(dot.getAttribute("cy")),
    when: dot.dataset.when,
    price: dot.dataset.price,
  }));
  const cursor = svg.querySelector(".cursor");
  if (!tip || !dots.length || !cursor) return;
  const line = cursor.querySelector(".crosshair");
  const focus = cursor.querySelector(".focus");
  const viewBox = svg.viewBox.baseVal;

  const show = (clientX) => {
    const box = svg.getBoundingClientRect();
    const scale = box.width / viewBox.width;
    const x = (clientX - box.left) / scale;
    let nearest = dots[0];
    for (const dot of dots) {
      if (Math.abs(dot.x - x) < Math.abs(nearest.x - x)) nearest = dot;
    }
    line.setAttribute("x1", nearest.x);
    line.setAttribute("x2", nearest.x);
    focus.setAttribute("cx", nearest.x);
    focus.setAttribute("cy", nearest.y);
    svg.classList.add("hovering");
    tip.innerHTML = "";
    const price = document.createElement("strong");
    price.textContent = nearest.price;
    const when = document.createElement("span");
    when.textContent = nearest.when;
    tip.append(price, when);
    tip.hidden = false;
    const half = tip.offsetWidth / 2;
    const left = Math.min(Math.max(nearest.x * scale, half), box.width - half);
    tip.style.left = `${left}px`;
    tip.style.top = `${nearest.y * scale}px`;
  };
  const hide = () => {
    svg.classList.remove("hovering");
    tip.hidden = true;
  };
  svg.addEventListener("pointermove", (event) => show(event.clientX));
  svg.addEventListener("pointerdown", (event) => show(event.clientX));
  svg.addEventListener("pointerleave", hide);
});

// The add page's store window. The store opens in a tab of its own; this page can't see
// where the visitor goes there (another site), so the "Add to Price Monitor" bookmark, clicked
// on the product, opens this dashboard's add page with the link, and that page hands it over
// on a channel only this site's pages share. The store tab then closes, and the link lands in
// the form. Pasting or dropping the link stays as a fallback.
const PICK_CHANNEL = "price-monitor-pick";
// The bookmark reads this name to tell the store tab opened here from any other page.
const STORE_TAB = "price-monitor-store";
// Told to the store tab once its link was taken, so the bookmark running there closes it.
const TAKEN = "price-monitor-taken";

(() => {
  const dialog = document.getElementById("store-window");
  const tools = document.querySelector("[data-store-tools]");
  const productUrl = document.getElementById("product-url");
  if (!dialog || !tools || !productUrl || typeof dialog.showModal !== "function") return;
  tools.hidden = false;

  const t = dialog.dataset;
  const address = dialog.querySelector("[data-store-address]");
  const addressInput = dialog.querySelector("[data-store-url]");
  const steps = dialog.querySelector("[data-store-steps]");
  const waiting = dialog.querySelector("[data-store-waiting]");
  const message = waiting.querySelector("[data-store-message]");
  const focusHint = waiting.querySelector("[data-store-focus-hint]");
  const pick = dialog.querySelector("[data-store-pick]");
  const pickInput = dialog.querySelector("[data-store-pick-url]");
  let storeTab = null; // the store's tab, to close it once the product comes back
  let watcher = 0;

  const hostOf = (url) => new URL(url).hostname.replace(/^www\./, "");
  // "store.example/x" becomes "https://store.example/x"; anything but a web address is null.
  const normalize = (text) => {
    let value = (text || "").trim();
    // Words, not an address: the browser would turn "not a link" into https://not%20a%20link/.
    if (!value || /\s/.test(value)) return null;
    if (!/^[a-z][a-z0-9+.-]*:/i.test(value)) value = `https://${value}`;
    try {
      const url = new URL(value);
      return (url.protocol === "http:" || url.protocol === "https:") && url.hostname ? url.href : null;
    } catch {
      return null;
    }
  };
  // "amazon" would become https://amazon/, which is no store: its full address is needed.
  const incomplete = (url) => {
    const host = new URL(url).hostname;
    return !host.includes(".") && !host.includes(":") && host !== "localhost";
  };
  const refuse = (input, text) => {
    input.setCustomValidity(text);
    input.reportValidity();
    input.focus();
  };
  [addressInput, pickInput].forEach((input) => input.addEventListener("input", () => input.setCustomValidity("")));

  const stopWatching = () => {
    clearInterval(watcher);
    watcher = 0;
  };
  const showSteps = (text) => {
    stopWatching();
    waiting.hidden = true;
    focusHint.hidden = true;
    steps.dataset.state = "";
    if (text) announce(text);
  };

  const openStore = (url) => {
    // A blank tab first: it is this site's for a moment, so it can be cut off from this page
    // (no window.opener for the store to redirect the dashboard with) before going to the store.
    const tab = storeTab && !storeTab.closed ? storeTab : window.open("about:blank", STORE_TAB);
    if (!tab) {
      showSteps();
      return refuse(addressInput, t.tPopupBlocked);
    }
    try {
      tab.opener = null;
    } catch {
      // Already showing a store: it was cut off when it first opened.
    }
    tab.location.href = url;
    storeTab = tab;
    addressInput.value = url;
    message.textContent = (t.tWaiting || "").replace("{host}", hostOf(url));
    focusHint.textContent = (t.tSwitchTabs || "").replace("{host}", hostOf(url));
    focusHint.hidden = true;
    steps.dataset.state = "waiting";
    waiting.hidden = false;
    stopWatching();
    // A closed store tab means nothing is coming back: say so instead of waiting forever.
    watcher = setInterval(() => {
      if (storeTab && storeTab.closed) showSteps(t.tClosed);
    }, 1000);
  };

  const usePicked = (url) => {
    productUrl.value = url;
    productUrl.setCustomValidity("");
    if (dialog.open) dialog.close();
    pickInput.value = "";
    productUrl.focus();
    productUrl.classList.add("flash");
    setTimeout(() => productUrl.classList.remove("flash"), 1200);
    announce(t.tPicked);
  };

  dialog.addEventListener("close", () => {
    stopWatching();
    waiting.hidden = true;
    steps.dataset.state = "";
  });

  // The button opens the window, suggesting the store of a link already in the form.
  tools.querySelector("[data-store-open]").addEventListener("click", () => {
    if (!addressInput.value) {
      const typed = normalize(productUrl.value);
      if (typed) addressInput.value = `${new URL(typed).origin}/`;
    }
    dialog.showModal();
    addressInput.focus();
  });
  dialog.querySelectorAll("[data-store-close]").forEach((button) => button.addEventListener("click", () => dialog.close()));
  // A click on the shaded area around the window closes it too.
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });

  address.addEventListener("submit", (event) => {
    event.preventDefault();
    const url = normalize(addressInput.value);
    if (!url) return refuse(addressInput, t.tInvalid);
    if (incomplete(url)) return refuse(addressInput, t.tIncomplete);
    openStore(url);
  });
  dialog.querySelectorAll("[data-store-shortcut]").forEach((button) => {
    button.addEventListener("click", () => openStore(button.dataset.storeShortcut));
  });
  // The store tab is cut off from this page (so the store can't redirect the dashboard), and most
  // browsers then refuse to switch to it from here. Try, and if this page is still the one in
  // front a moment later, say where the tab is instead of a button that seems to do nothing.
  dialog.querySelector("[data-store-focus]").addEventListener("click", () => {
    if (!storeTab || storeTab.closed) return showSteps(t.tClosed);
    let left = false;
    const away = () => {
      left = true;
    };
    window.addEventListener("blur", away, { once: true });
    storeTab.focus();
    setTimeout(() => {
      window.removeEventListener("blur", away);
      if (left || document.visibilityState === "hidden" || !document.hasFocus()) return;
      focusHint.hidden = false;
      announce(focusHint.textContent);
    }, 400);
  });

  // The bookmark's page, open in another tab, hands the product over while this window is open.
  if ("BroadcastChannel" in window) {
    const channel = new BroadcastChannel(PICK_CHANNEL);
    channel.addEventListener("message", (event) => {
      const data = event.data || {};
      if (data.type !== "pick" || !dialog.open) return;
      const url = normalize(data.url);
      if (!url || new URL(url).origin === location.origin) return;
      channel.postMessage({ type: "taken", id: data.id });
      if (storeTab && !storeTab.closed) storeTab.close();
      storeTab = null;
      usePicked(url);
      window.focus();
    });
  }

  // The fallback: the link pasted, typed or dropped on the bar.
  pick.addEventListener("submit", (event) => {
    event.preventDefault();
    const url = normalize(pickInput.value);
    if (!url) return refuse(pickInput, t.tInvalid);
    if (incomplete(url)) return refuse(pickInput, t.tIncomplete);
    usePicked(url);
  });
  const dropped = (data) => {
    const list = data.getData("text/uri-list");
    const first = list.split(/\r?\n/).find((line) => line && !line.startsWith("#"));
    return first || data.getData("text/plain");
  };
  pick.addEventListener("dragover", (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    pick.classList.add("drop-ready");
  });
  pick.addEventListener("dragleave", (event) => {
    if (!pick.contains(event.relatedTarget)) pick.classList.remove("drop-ready");
  });
  pick.addEventListener("drop", (event) => {
    event.preventDefault();
    pick.classList.remove("drop-ready");
    const url = normalize(dropped(event.dataTransfer));
    if (!url) return refuse(pickInput, t.tInvalid);
    pickInput.value = url;
    pickInput.setCustomValidity("");
    pickInput.focus();
  });
  dialog.querySelector("[data-store-paste]").addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      pickInput.value = text.trim();
      pickInput.setCustomValidity("");
      pickInput.focus();
    } catch {
      pickInput.focus();
      announce(t.tPasteFailed);
      pick.querySelector("[data-store-pick-hint]").textContent = t.tPasteFailed;
    }
  });
})();

// The add page the bookmark opened (?url=): when another tab of this dashboard is waiting in
// its store window, the link goes there and this tab closes (the store's closes too).
// Otherwise it is the add form, with the link filled in.
(() => {
  const handoff = document.querySelector("[data-handoff]");
  const link = new URLSearchParams(location.search).get("url");
  if (!handoff || !link || !("BroadcastChannel" in window)) return;
  const channel = new BroadcastChannel(PICK_CHANNEL);
  const id = `${Date.now()}-${Math.random()}`;
  const timer = setTimeout(() => channel.close(), 1500);
  channel.addEventListener("message", (event) => {
    if (event.data?.type !== "taken" || event.data.id !== id) return;
    clearTimeout(timer);
    channel.close();
    handoff.hidden = false;
    document.querySelector(".add-grid")?.setAttribute("hidden", "");
    // The store tab that opened this one; the dashboard may not be allowed to close it.
    try {
      window.opener?.postMessage(TAKEN, "*");
    } catch {
      // No store tab to tell.
    }
    // Only tabs a script opened can close themselves; the message stays for any other.
    window.close();
  });
  channel.postMessage({ type: "pick", url: link, id });
})();

// The "Add to Price Monitor" bookmark only works from a store's page: here it explains itself.
// A click shakes it, shows the steps for a moment and points at "drag it, don't click it".
document.querySelectorAll("[data-bookmarklet]").forEach((link) => {
  const box = link.closest("[data-bookmark-install]");
  link.addEventListener("click", (event) => {
    event.preventDefault();
    announce(link.dataset.tDrag);
    link.classList.add("nudge");
    setTimeout(() => link.classList.remove("nudge"), 600);
    if (!box) return;
    box.classList.add("explain");
    clearTimeout(box.explainTimer);
    box.explainTimer = setTimeout(() => box.classList.remove("explain"), 4000);
  });
});
// Macs show the bookmarks bar with ⌘ instead of Ctrl.
if (/Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)) {
  document.querySelectorAll("[data-mod-key]").forEach((key) => {
    key.textContent = "⌘";
  });
}

// The account menu closes on a click elsewhere or Escape, like any menu.
document.querySelectorAll("details[data-menu]").forEach((menu) => {
  document.addEventListener("click", (event) => {
    if (menu.open && !menu.contains(event.target)) menu.open = false;
  });
  menu.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && menu.open) {
      menu.open = false;
      menu.querySelector("summary")?.focus();
    }
  });
});

// Without a saved theme the page follows the device: the switch shows that and flips it.
document.querySelectorAll(".switch[data-theme-auto]").forEach((toggle) => {
  const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  toggle.setAttribute("aria-checked", String(dark));
  toggle.href = `/theme/${dark ? "light" : "dark"}?next=${toggle.dataset.next}`;
});

// Hiding the sidebar on large screens: in place, remembered in the cookie the links set.
document.querySelectorAll("[data-sidebar]").forEach((link) => {
  link.addEventListener("click", (event) => {
    event.preventDefault();
    const hide = link.dataset.sidebar === "hide";
    document.body.classList.toggle("side-hidden", hide);
    document.cookie = hide
      ? `pm_sidebar=hidden; path=/; max-age=${365 * 86400}; samesite=lax`
      : "pm_sidebar=; path=/; max-age=0; samesite=lax";
    document.querySelector(`[data-sidebar="${hide ? "show" : "hide"}"]`)?.focus();
  });
});
