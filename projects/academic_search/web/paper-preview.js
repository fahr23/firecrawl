// Quick preview: read a paper's key points and abstract in a side panel, step through
// the list with the arrow keys, and open, mark read, or shortlist without leaving it.
(() => {
  const dialog = document.querySelector("#paper-preview");
  const body = document.querySelector("#preview-body");
  const actions = document.querySelector("#preview-actions");
  const position = document.querySelector("#preview-position");
  const prevButton = document.querySelector("#preview-prev");
  const nextButton = document.querySelector("#preview-next");
  const closeButton = document.querySelector("#preview-close");

  const cache = new Map();
  let items = [];
  let index = 0;
  let current = null;
  let returnFocus = null;
  let controller = null;

  function previewQuery(item) {
    const view = item.closest("[role='tabpanel']")?.id;
    if (view === "papers-view") return state.paperSearch?.params.get("q") || queryInput.value;
    if (view === "journals-view") return journalTopicsInput.value;
    if (view === "discover-view") return document.querySelector("#discover-view input[name='query']")?.value || "";
    return state.projects.get(selectedProjectId())?.name || "";
  }

  function cacheKey(paper, query) {
    return `${paperKey(paper)}\n${query.trim().toLowerCase()}`;
  }

  function loadPreview(paper, query) {
    const key = cacheKey(paper, query);
    if (!cache.has(key)) {
      const request = requestJson("/api/v1/papers/preview", jsonOptions({
        title: paper.title || "", abstract: paper.abstract || null, doi: paper.doi || null, query,
      }), "The preview could not be prepared.").catch((error) => {
        cache.delete(key);
        throw error;
      });
      cache.set(key, request);
    }
    return cache.get(key);
  }

  function pill(text, className = "") {
    return element("span", `preview-pill ${className}`.trim(), text);
  }

  function section(title, ...children) {
    const wrapper = element("section", "preview-section");
    wrapper.append(element("h3", "", title), ...children);
    return wrapper;
  }

  // Highlight query words in text without using HTML strings.
  function marked(text, terms) {
    const fragment = document.createDocumentFragment();
    const stems = terms.map((term) => (term.length > 5 && term.endsWith("s") ? term.slice(0, -1) : term))
      .map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    if (!stems.length) {
      fragment.append(text);
      return fragment;
    }
    const pattern = new RegExp(`\\b(?:${stems.join("|")})[\\w-]*`, "gi");
    let last = 0;
    for (const match of text.matchAll(pattern)) {
      fragment.append(text.slice(last, match.index), element("mark", "", match[0]));
      last = match.index + match[0].length;
    }
    fragment.append(text.slice(last));
    return fragment;
  }

  function activityControl(item) {
    return item.querySelector(".paper-activity");
  }

  function renderHeader(paper) {
    const badges = element("div", "preview-pills");
    if (paper.is_retracted) badges.append(pill("Retracted", "danger"));
    if (paper.is_open_access) badges.append(pill("Open access", "positive"));
    const date = paper.publication_date || paper.year;
    if (date) badges.append(pill(String(date)));
    if (Number(paper.citation_count) > 0) badges.append(pill(`Cited by ${Number(paper.citation_count).toLocaleString()}`));
    const designs = element("span", "preview-designs");
    badges.append(designs);

    const title = element("h2", "", paper.title || "Untitled paper");
    title.id = "preview-title";
    const meta = element("p", "preview-meta");
    const authors = authorList(paper.authors);
    if (authors) meta.append(authors);
    const venue = [paper.journal, paper.doi ? `DOI ${paper.doi}` : null].filter(Boolean).join(" · ");
    if (venue) meta.append(`${authors ? " · " : ""}${venue}`);
    const sources = paper.found_in?.length ? paper.found_in : [paper.source].filter(Boolean);
    const origin = element("p", "preview-meta", sources.length ? `Found in ${sources.join(" + ")}` : "");
    const ubyt = ubytBadge(paper.ubyt);
    if (ubyt) origin.append(" ", ubyt);
    return { nodes: [badges, title, meta, origin], designs };
  }

  function renderKeyPoints(preview) {
    if (!preview.points.length) {
      return section("Key points", element("p", "preview-note", preview.abstract
        ? "No sentences in this abstract matched the reading sections. Read the full abstract below."
        : "Key points need an abstract."));
    }
    const list = element("dl", "preview-points");
    for (const point of preview.points) {
      const value = element("dd");
      for (const sentence of point.sentences) value.append(element("q", "", sentence), " ");
      list.append(element("dt", "", point.label), value);
    }
    const note = element("p", "preview-note", preview.structured
      ? "Grouped by the abstract’s own section headings. Sentences are quoted unchanged."
      : "Sentences quoted unchanged from the abstract and grouped by keyword rules. Check the full abstract before relying on them.");
    note.title = `Method: ${preview.method}`;
    return section("Key points", list, note);
  }

  function renderRelevance(preview) {
    if (!preview.query_terms.length) return null;
    const matched = new Set(preview.matched_terms);
    const chips = element("div", "preview-pills");
    for (const term of preview.query_terms) {
      const chip = pill(matched.has(term) ? `✓ ${term}` : `✗ ${term}`, matched.has(term) ? "positive" : "muted");
      chip.title = matched.has(term) ? "Appears in the title or abstract" : "Not mentioned in the title or abstract";
      chips.append(chip);
    }
    const summary = `${matched.size} of ${preview.query_terms.length} search words appear in the title or abstract.`;
    return section("Match with your search", element("p", "preview-note", summary), chips);
  }

  function renderAbstract(paper, preview) {
    if (!preview.abstract) {
      const lookup = preview.abstract_lookup;
      const tried = lookup.attempted ? ` Checked ${lookup.attempts.map((item) => `${item.source} (${item.status.replace("_", " ")})`).join(", ")} by DOI.` : "";
      const reason = paper.doi ? `No abstract was found.${tried}` : "No abstract was supplied, and papers without a DOI are not looked up elsewhere.";
      return section("Abstract", element("p", "preview-note", `${reason} Open the paper to read it.`));
    }
    const text = element("p", "preview-abstract");
    text.append(marked(preview.abstract, preview.matched_terms));
    const source = preview.abstract_source === "search result"
      ? `From ${paper.source || "the search result"}.`
      : `Looked up from ${preview.abstract_source} by DOI because the search result had no abstract.`;
    const parts = [text, element("p", "preview-note", source)];
    if (paper.keywords?.length) {
      const keywords = element("div", "preview-pills");
      for (const keyword of paper.keywords.slice(0, 12)) keywords.append(pill(keyword));
      parts.push(keywords);
    }
    return section("Abstract", ...parts);
  }

  // Show a looked-up abstract on the card too, so the list stays informative.
  function updateCardAbstract(item, preview) {
    if (!preview.abstract || preview.abstract_source === "search result") return;
    const article = item.querySelector("article");
    if (!article || article.querySelector(".abstract")) return;
    const text = preview.abstract.length > 360 ? `${preview.abstract.slice(0, 357)}…` : preview.abstract;
    const abstract = element("p", "abstract", text);
    abstract.title = `Abstract looked up from ${preview.abstract_source} by DOI`;
    article.querySelector(".paper-activity")?.before(abstract);
  }

  function renderActions(item, paper) {
    actions.replaceChildren();
    const open = element("a", "button-link", /^https?:\/\/(?:dx\.)?doi\.org\//i.test(paper.url) ? "Open DOI ↗" : "Open paper ↗");
    open.href = paper.url;
    open.target = "_blank";
    open.rel = "noopener noreferrer";
    open.dataset.shortcut = "open";
    trackPaperLink(open, paper, activityControl(item));
    actions.append(open);

    const read = element("button", "secondary", activityControl(item)?.read ? "Mark unread" : "Mark read");
    read.type = "button";
    read.dataset.shortcut = "read";
    read.addEventListener("click", async () => {
      read.disabled = true;
      try {
        const status = await requestJson("/api/v1/library/activity/read",
          jsonOptions({ ...paperRef(paper), read: !activityControl(item)?.read }), "Reading status could not be saved.");
        handlePaperActivity(paper, status);
        read.textContent = status.read_at ? "Mark unread" : "Mark read";
      } catch (error) {
        read.textContent = "Retry";
        read.title = error.message;
      } finally {
        read.disabled = false;
      }
    });
    actions.append(read);

    if (item.paperOrigin && selectedProjectId() && typeof window.shortlistWorkspacePaper === "function") {
      const save = element("button", "secondary", "Save to shortlist");
      save.type = "button";
      save.addEventListener("click", () => window.shortlistWorkspacePaper(item.paperOrigin, paper, save));
      actions.append(save);
    }
  }

  async function show(newIndex) {
    controller?.abort();
    controller = new AbortController();
    const { signal } = controller;
    index = newIndex;
    current = items[index];
    const paper = current.paperData;
    const query = previewQuery(current);
    position.textContent = items.length > 1 ? `Paper ${index + 1} of ${items.length}` : "Quick preview";
    prevButton.disabled = index === 0;
    nextButton.disabled = index === items.length - 1;

    const header = renderHeader(paper);
    const loading = element("p", "preview-note preview-loading",
      paper.abstract ? "Finding the key points…" : "Looking up the abstract by DOI…");
    body.replaceChildren(...header.nodes, loading);
    body.scrollTop = 0;
    renderActions(current, paper);

    try {
      const preview = await loadPreview(paper, query);
      if (signal.aborted) return;
      for (const design of preview.study_designs) header.designs.append(pill(design, "design"));
      if (preview.study_designs.length) header.designs.title = "Study design detected from the wording of the title and abstract";
      const scale = preview.scale.length
        ? element("p", "preview-scale", `Scale mentioned: ${preview.scale.join(" · ")}`) : null;
      loading.replaceWith(...[renderRelevance(preview), renderKeyPoints(preview), scale, renderAbstract(paper, preview)].filter(Boolean));
      updateCardAbstract(current, preview);
      prefetch(index + 1);
      prefetch(index + 2);
    } catch (error) {
      if (!signal.aborted) loading.textContent = error.message;
    }
  }

  // Prepare the next paper while this one is read, so stepping through the list stays instant.
  function prefetch(nextIndex) {
    const next = items[nextIndex];
    if (next) loadPreview(next.paperData, previewQuery(next)).catch(() => {});
  }

  function move(step) {
    const target = index + step;
    if (target >= 0 && target < items.length) void show(target);
  }

  window.openPaperPreview = (item, trigger) => {
    const list = item.parentElement;
    items = [...(list?.children || [item])].filter((candidate) => candidate.paperData);
    if (!items.includes(item)) items = [item];
    returnFocus = trigger;
    if (!dialog.open) dialog.showModal();
    void show(items.indexOf(item));
    closeButton.focus();
  };

  prevButton.addEventListener("click", () => move(-1));
  nextButton.addEventListener("click", () => move(1));
  closeButton.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.target.matches("input, textarea, select")) return;
    const key = event.key.toLowerCase();
    if (key === "arrowright" || key === "j") move(1);
    else if (key === "arrowleft" || key === "k") move(-1);
    else if (key === "o") actions.querySelector("[data-shortcut='open']")?.click();
    else if (key === "r") actions.querySelector("[data-shortcut='read']")?.click();
    else return;
    event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    controller?.abort();
    // Return to the paper that was previewed last, which may be further down the list.
    const target = current?.isConnected ? current.querySelector(".title-button") : returnFocus;
    if (current?.hidden) current.hidden = false;
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "nearest" });
    current = null;
  });
})();
