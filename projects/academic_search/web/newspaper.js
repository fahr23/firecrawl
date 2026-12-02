"use strict";

(() => {
  const panel = document.querySelector("#newspaper-view");
  const tab = document.querySelector("#newspaper-tab");
  const editionChoice = document.querySelector("#newspaper-edition");
  const editionDate = document.querySelector("#newspaper-date");
  const refresh = document.querySelector("#newspaper-refresh");
  const status = document.querySelector("#newspaper-status");
  const stories = document.querySelector("#newspaper-stories");
  const contents = document.querySelector("#newspaper-contents");
  const form = document.querySelector("#newspaper-interest-form");
  const interestStatus = document.querySelector("#newspaper-interest-status");
  const interests = document.querySelector("#newspaper-interests");
  const archive = document.querySelector("#newspaper-archive");
  const archiveForm = document.querySelector("#newspaper-archive-form");
  const archiveStatus = document.querySelector("#newspaper-archive-status");
  const archiveResults = document.querySelector("#newspaper-archive-results");
  const archivePages = document.querySelector("#newspaper-archive-pages");
  const archivePrevious = document.querySelector("#newspaper-archive-prev");
  const archiveNext = document.querySelector("#newspaper-archive-next");
  const briefDialog = document.querySelector("#newspaper-brief-dialog");
  const briefForm = document.querySelector("#newspaper-brief-form");
  const briefStory = document.querySelector("#newspaper-brief-story");
  const briefStatus = document.querySelector("#newspaper-brief-status");
  const briefOpen = document.querySelector("#newspaper-brief-open");
  const briefNewTopic = document.querySelector("#newspaper-brief-new-topic");
  const briefClose = document.querySelector("#newspaper-brief-close");
  const api = "/api/v1/newspaper";
  const editionFormat = new Intl.DateTimeFormat("en-GB", { dateStyle: "full", timeZone: "UTC" });
  const publicationDate = {
    day: new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeZone: "UTC" }),
    month: new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" }),
    year: new Intl.DateTimeFormat("en-GB", { year: "numeric", timeZone: "UTC" }),
  };
  let working = false;
  let polling = false;
  let loadVersion = 0;
  let shownEdition = "";
  let lastDatesKey;
  let lastStoryKey;
  let lastInterestKey;
  let briefSource;
  let savedBrief;
  let briefLookup;
  let savingBrief = false;
  let archiveRequest;
  let archiveNeedsLoad = false;
  let archivePage = 1;
  let archiveFilters = { q: "", section_id: "" };

  function notice(node, message, error = false) {
    node.textContent = message;
    node.hidden = !message;
    node.classList.toggle("newspaper-error", error);
  }

  function article(story, featured, source, sectionName) {
    const item = element("article", featured ? "newspaper-story newspaper-lead" : "newspaper-story");
    const precision = ["month", "year"].includes(story.date_precision) ? story.date_precision : "day";
    const format = publicationDate[precision];
    const time = element("time", "", format.format(new Date(story.published_at)));
    time.dateTime = story.published_at;
    const meta = element("div", "newspaper-byline");
    meta.append(element("span", "", story.publisher), time);
    if (story.work_type) meta.append(element("span", "newspaper-work-type", story.work_type === "review" ? "Review" : "Article"));
    const heading = element("h3");
    const link = element("a", "", story.title);
    link.href = story.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    heading.append(link);
    const text = element("div", "newspaper-story-text");
    text.append(meta, heading);
    if (story.authors) text.append(element("p", "newspaper-authors", story.authors));
    if (story.summary) {
      const abstract = element("p", "newspaper-abstract");
      abstract.append(element("strong", "", "Abstract excerpt"), document.createTextNode(` ${story.summary}`));
      text.append(abstract);
    }
    if (story.doi) text.append(element("p", "newspaper-doi", `DOI ${story.doi}`));
    if (sectionName) {
      text.append(element("p", "newspaper-archive-source",
        `${sectionName} · Edition ${publicationDate.day.format(new Date(source.day))}`));
    }
    const save = element("button", "newspaper-save", "Save to brief");
    save.type = "button";
    save.setAttribute("aria-label", `Save to brief · ${story.title}`);
    window.flowTip?.(save, "publication-brief");
    save.addEventListener("click", () => openBriefDialog(story, source));
    text.append(save);
    item.append(text);
    return item;
  }

  async function searchArchive(filters, page = 1, focusResults = false) {
    archiveNeedsLoad = false;
    archiveRequest?.abort();
    const { signal } = archiveRequest = new AbortController();
    const params = new URLSearchParams({ ...filters, page });
    notice(archiveStatus, "Searching saved editions…");
    archiveResults.setAttribute("aria-busy", "true");
    try {
      const data = await requestJson(`${api}/publications?${params}`, { cache: "no-store", signal },
        "Could not search the publication archive.");
      if (signal.aborted) return;
      archiveFilters = filters;
      archivePage = data.page;
      const sectionControl = archiveForm.elements.section_id;
      sectionControl.replaceChildren(new Option("All sections", ""),
        ...data.sections.map(({ id, name }) => new Option(name, id)));
      sectionControl.value = filters.section_id;
      archiveResults.replaceChildren(...data.items.map((publication) => article(publication, false, {
        day: publication.day, section_id: publication.section_id,
        project: state.projects.has(publication.section_id) ? publication.section_id : null,
      }, publication.section)));
      const start = (data.page - 1) * data.page_size;
      let resultMessage = "No publications matched in the saved editions.";
      if (data.items.length) {
        resultMessage = data.total === 1 ? "1 publication found."
          : `Showing ${start + 1}–${start + data.items.length} of ${data.total} publications`;
      }
      notice(archiveStatus, resultMessage);
      archivePrevious.hidden = data.page === 1;
      archiveNext.hidden = start + data.page_size >= data.total;
      archivePages.hidden = archivePrevious.hidden && archiveNext.hidden;
      if (focusResults) archiveStatus.focus();
    } catch (error) {
      if (!signal.aborted) notice(archiveStatus, error.message, true);
    } finally {
      if (!signal.aborted) archiveResults.removeAttribute("aria-busy");
    }
  }

  function newsSection(section, day, windowDays, current) {
    const front = section.kind === "publications";
    const node = element("section", "newspaper-section");
    node.id = `newspaper-section-${section.id}`;
    const heading = element("h2", "", section.name);
    heading.id = `${node.id}-label`;
    node.setAttribute("aria-labelledby", heading.id);
    const kind = { publications: "Across disciplines", study: "Study topic", interest: "Followed interest" }[section.kind];
    const header = element("header", "newspaper-section-heading");
    header.append(heading, element("span", "", kind));
    node.append(header);
    const messages = {
      pending: "Checking for recent publications…",
      empty: front ? "No recent publications found." : `No matching publications found in the past ${windowDays} days.`,
      unavailable: current
        ? (section.stories.length ? "OpenAlex is unavailable. Showing publications from today’s last successful check."
          : "OpenAlex is temporarily unavailable. Try Refresh publications.")
        : "OpenAlex was unavailable for this section when the edition was prepared.",
    };
    if (messages[section.status]) node.append(element("p", "newspaper-section-note", messages[section.status]));
    if (section.coverage_query) {
      node.append(element("p", "newspaper-section-note", `Related coverage for “${section.coverage_query}”.`));
    }
    const items = [...section.stories];
    const source = { day, section_id: section.id, project: section.kind === "study" ? section.id : null };
    if (front && items.length) node.append(article(items.shift(), true, source));
    if (items.length) {
      const list = element("div", "newspaper-story-grid");
      list.append(...items.map((item) => article(item, false, source)));
      node.append(list);
    }
    return node;
  }

  function updateControls() {
    editionChoice.disabled = working;
    refresh.disabled = working;
    refresh.hidden = Boolean(editionChoice.value);
    form.querySelector("button").disabled = working;
    for (const button of interests.querySelectorAll("button")) button.disabled = working;
  }

  function render(data) {
    editionDate.dateTime = data.day;
    editionDate.textContent = editionFormat.format(new Date(data.day));
    const selected = data.day === data.today ? "" : data.day;
    const dates = [...new Set([...data.history, ...(selected ? [selected] : [])])].filter((day) => day !== data.today);
    const datesKey = JSON.stringify(dates);
    if (datesKey !== lastDatesKey) {
      lastDatesKey = datesKey;
      editionChoice.replaceChildren(new Option("Today", ""), ...dates.map((day) =>
        new Option(publicationDate.day.format(new Date(day)), day)));
    }
    editionChoice.value = selected;
    shownEdition = selected;
    const storyKey = JSON.stringify([data.day, data.edition]);
    if (storyKey !== lastStoryKey) {
      lastStoryKey = storyKey;
      const sections = data.edition?.sections || [];
      const links = sections.map((section) => {
        const item = element("li");
        const link = element("a", "", section.name);
        link.href = `#newspaper-section-${section.id}`;
        item.append(link);
        return item;
      });
      contents.querySelector("ul").replaceChildren(...links);
      contents.hidden = !links.length;
      if (sections.length) {
        stories.replaceChildren(...sections.map((section) =>
          newsSection(section, data.day, data.publication_window_days, !selected)));
      } else {
        stories.replaceChildren(element("p", "newspaper-empty",
          selected ? "There is no publication edition for this date." : "Today’s edition is waiting for its first publication check."));
      }
    }
    const interestKey = JSON.stringify(data.interests);
    if (interestKey !== lastInterestKey) {
      lastInterestKey = interestKey;
      interests.replaceChildren(...data.interests.map((interest) => {
        const item = element("li");
        const remove = element("button", "newspaper-remove", "Remove");
        remove.type = "button";
        remove.setAttribute("aria-label", `Remove interest ${interest.name}`);
        remove.addEventListener("click", () => editInterest(interest));
        item.append(element("span", "", interest.name), remove);
        return item;
      }));
    }
    updateControls();
  }

  function canPoll() {
    return !working && !panel.hidden && !document.hidden && !editionChoice.value &&
      !briefDialog.open && !panel.contains(document.activeElement);
  }

  async function load({ build = false, reload = false, quiet = false } = {}) {
    const version = ++loadVersion;
    const stillCurrent = () => version === loadVersion && (!quiet || canPoll());
    if (!quiet) notice(status, reload ? "Checking for publications…" : "Loading the edition…");
    const day = editionChoice.value;
    try {
      let data;
      if (reload) {
        data = await requestJson(`${api}/check?refresh=true`, { method: "POST" }, "Could not refresh publications.");
      } else {
        const url = day ? `${api}?day=${encodeURIComponent(day)}` : api;
        data = await requestJson(url, { cache: "no-store" }, "Could not load the newspaper.");
        if (!stillCurrent()) return false;
        if (!day && data.pending && build) {
          render(data);
          notice(status, "Checking for publications…");
          data = await requestJson(`${api}/check`, { method: "POST" }, "Could not build today’s edition.");
        }
      }
      if (!stillCurrent()) return false;
      render(data);
      if (!quiet) {
        const sections = data.edition?.sections || [];
        const unavailable = sections.filter((section) => section.status === "unavailable").length;
        const partial = unavailable > 0 && unavailable < sections.length;
        const message = partial ? "OpenAlex coverage is incomplete for this edition."
          : unavailable ? "OpenAlex coverage is unavailable for this edition."
          : reload ? "Publication check complete." : "";
        notice(status, message, unavailable > 0);
      }
      if (reload && archive.open) archiveNeedsLoad = true;
      return true;
    } catch (error) {
      if (stillCurrent() && !quiet) {
        editionChoice.value = shownEdition;
        notice(status, error.message, true);
      }
      return false;
    }
  }

  async function run(action) {
    if (working) return;
    const previousFocus = panel.contains(document.activeElement) ? document.activeElement : null;
    working = true;
    panel.setAttribute("aria-busy", "true");
    updateControls();
    try {
      await action();
    } finally {
      working = false;
      panel.removeAttribute("aria-busy");
      updateControls();
      if (!panel.hidden && previousFocus?.isConnected && document.activeElement === document.body) {
        previousFocus.focus({ preventScroll: true });
      }
      if (archiveNeedsLoad && archive.open && !panel.hidden) {
        void searchArchive(archiveFilters);
      }
    }
  }

  function editInterest(interest) {
    return run(async () => {
      notice(interestStatus, "");
      try {
        if (interest) {
          const response = await fetch(`${api}/interests/${encodeURIComponent(interest.id)}`, { method: "DELETE" });
          if (!response.ok) throw new Error("Could not remove this interest. Try again.");
        } else {
          await requestJson(`${api}/interests`, jsonOptions({ name: form.elements.interest.value }, "POST"),
            "Could not add this interest.");
          form.reset();
        }
        editionChoice.value = "";
        const refreshed = await load({ build: true });
        if (refreshed && archive.open) archiveNeedsLoad = true;
        const saved = interest ? "Interest removed." : "Interest added.";
        notice(interestStatus, refreshed ? saved : `${saved} Refresh publications to update the edition.`);
        if (!panel.hidden) form.elements.interest.focus({ preventScroll: true });
      } catch (error) {
        notice(interestStatus, error.message, true);
      }
    });
  }

  const briefSubmit = briefForm.querySelector("button[type=submit]");
  const { project: briefProject, brief: briefDestination, question: briefQuestion, note: briefNote } = briefForm.elements;

  function showNewQuestion() {
    const creating = !briefDestination.value;
    document.querySelector("#newspaper-brief-question-field").hidden = !creating;
    briefQuestion.required = creating;
    briefQuestion.disabled = !creating;
  }

  async function loadBriefDestinations(signal) {
    briefDestination.replaceChildren(new Option("Start a new brief", ""));
    showNewQuestion();
    briefDestination.disabled = true;
    briefSubmit.disabled = true;
    try {
      const data = await requestJson(`/api/v1/research-briefs?project_id=${encodeURIComponent(briefProject.value)}`,
        { signal, cache: "no-store" }, "Could not load saved briefs for this topic.");
      if (signal.aborted) return;
      briefDestination.append(...data.items.map((item) => new Option(item.data.question, item.id)));
      notice(briefStatus, "");
    } catch (error) {
      if (!signal.aborted) notice(briefStatus, `${error.message} You can still start a new brief.`, true);
    } finally {
      if (!signal.aborted) {
        briefDestination.disabled = false;
        briefSubmit.disabled = false;
      }
    }
  }

  async function openBriefDialog(story, source) {
    briefSource = { day: source.day, section_id: source.section_id, url: story.url };
    savedBrief = null;
    briefForm.reset();
    briefForm.hidden = false;
    briefOpen.hidden = true;
    briefNewTopic.hidden = true;
    briefSubmit.disabled = true;
    briefProject.disabled = true;
    briefProject.replaceChildren();
    briefDestination.replaceChildren(new Option("Start a new brief", ""));
    briefDestination.disabled = true;
    showNewQuestion();
    briefClose.textContent = "Cancel";
    briefStory.textContent = `${story.title} · ${story.publisher}`;
    notice(briefStatus, "Loading research topics…");
    const { signal } = briefLookup = new AbortController();
    briefDialog.showModal();
    try {
      const { projects } = await requestJson("/api/v1/projects", { signal }, "Could not load research topics.");
      if (signal.aborted) return;
      if (!projects.length) {
        briefForm.hidden = true;
        briefNewTopic.hidden = false;
        notice(briefStatus, "Create a research topic to save a publication to a brief.");
        return;
      }
      briefProject.append(...projects.map((item) => new Option(item.name, item.id)));
      const preferred = source.project || selectedProjectId();
      if (projects.some((item) => item.id === preferred)) briefProject.value = preferred;
      briefProject.disabled = false;
      await loadBriefDestinations(signal);
      if (!signal.aborted && document.activeElement === briefClose) briefProject.focus();
    } catch (error) {
      if (!signal.aborted) notice(briefStatus, error.message, true);
    }
  }

  briefProject.addEventListener("change", () => {
    briefLookup.abort();
    briefLookup = new AbortController();
    notice(briefStatus, "Loading briefs…");
    void loadBriefDestinations(briefLookup.signal);
  });
  briefDestination.addEventListener("change", showNewQuestion);
  briefClose.addEventListener("click", () => briefDialog.close());
  briefDialog.addEventListener("close", () => briefLookup?.abort());
  briefDialog.addEventListener("cancel", (event) => { if (savingBrief) event.preventDefault(); });
  briefNewTopic.addEventListener("click", () => {
    briefDialog.close();
    document.querySelector("#new-project").click();
  });
  briefOpen.addEventListener("click", () => {
    briefDialog.close();
    window.openWorkspaceBrief(savedBrief.project_id, savedBrief.id);
  });
  briefForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (savingBrief || briefSubmit.disabled) return;
    const destination = briefDestination.value ? { brief_id: briefDestination.value } : { question: briefQuestion.value.trim() };
    const url = `/api/v1/projects/${encodeURIComponent(briefProject.value)}/workspace/ideas/from-news`;
    savingBrief = true;
    briefSubmit.disabled = true;
    briefProject.disabled = true;
    briefDestination.disabled = true;
    briefClose.disabled = true;
    notice(briefStatus, "Saving publication…");
    try {
      savedBrief = await requestJson(url, jsonOptions({ ...briefSource, ...destination, note: briefNote.value }),
        "Could not save this publication.");
      briefForm.hidden = true;
      briefOpen.hidden = false;
      briefClose.textContent = "Done";
      notice(briefStatus, `Saved to “${savedBrief.data.question}”.`);
      briefOpen.focus();
    } catch (error) {
      notice(briefStatus, error.message, true);
    } finally {
      savingBrief = false;
      briefSubmit.disabled = false;
      briefProject.disabled = false;
      briefDestination.disabled = false;
      briefClose.disabled = false;
    }
  });

  refresh.addEventListener("click", () => run(() => load({ reload: true })));
  editionChoice.addEventListener("change", () => run(() => load({ build: true })));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void editInterest();
  });
  archive.addEventListener("toggle", () => {
    if (!archive.open) {
      archiveNeedsLoad = false;
      archiveRequest?.abort();
      archiveResults.removeAttribute("aria-busy");
    } else if (working) {
      archiveNeedsLoad = true;
    } else {
      void searchArchive(archiveFilters);
    }
  });
  archiveForm.addEventListener("submit", (event) => {
    event.preventDefault();
    void searchArchive({ q: archiveForm.elements.q.value.trim(), section_id: archiveForm.elements.section_id.value });
  });
  archivePrevious.addEventListener("click", () => searchArchive(archiveFilters, archivePage - 1, true));
  archiveNext.addEventListener("click", () => searchArchive(archiveFilters, archivePage + 1, true));
  document.addEventListener("academic-workspace-change", () => {
    if (!panel.hidden) void run(() => load({ build: true }));
    else if (archive.open) {
      archiveNeedsLoad = true;
      archiveRequest?.abort();
      archiveResults.removeAttribute("aria-busy");
    }
  });
  window.setInterval(async () => {
    if (polling || !canPoll()) return;
    polling = true;
    try {
      await load({ quiet: true });
    } finally {
      polling = false;
    }
  }, 60_000);
  const views = new URLSearchParams(window.location.search);
  if (views.get("view") === "newspaper") {
    selectView(tab);
    if (views.get("archive") === "1") archive.open = true;
  }
})();
