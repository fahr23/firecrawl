"use strict";

(() => {
  const guides = {
    "papers-tab": {
      tip: "Find papers, preview abstracts, and build a shortlist for a research topic.",
      steps: [
        "Select or create a topic to keep its saved searches and shortlist together.",
        "Enter a query. Use Live + saved to query the selected databases, or Saved only to search your local library.",
        "Preview a result, then add it to your shortlist or start a research brief from it.",
      ],
      next: ["discover-tab", "Open Discover to compare papers"],
    },
    "today-tab": {
      tip: "See reading progress, manuscript next actions, and deadlines across your topics.",
      steps: [
        "Open your daily publication digest or the reading list for a topic.",
        "Pick a manuscript action to resume its draft.",
        "Check submission deadlines and publisher updates for work that needs attention.",
      ],
      next: ["newspaper-tab", "Open Daily Newspaper"],
    },
    "daily-tab": {
      tip: "Get a small, scheduled list of papers to read for a topic.",
      steps: [
        "Select a research topic and set the keywords, sources, time zone, and daily paper count.",
        "Use Get today’s papers or let the schedule run while the local workspace is on.",
        "Mark papers as read. Use Edition to reopen a previous day’s list.",
      ],
      next: ["discover-tab", "Open Discover to develop a research question"],
    },
    "newspaper-tab": {
      tip: "Browse recent journal articles and reviews across academia, your topics, and your interests.",
      steps: [
        "Open a publication from the digest, or add a subject under Your interests to follow its research.",
        "Use Find publications in saved editions to browse newest first or search across issues. Use Edition to open a full past issue.",
        "Choose Save to brief to attach a publication to a research question and record why it matters.",
      ],
      next: ["discover-tab", "Open Discover to find your briefs"],
    },
    "discover-tab": {
      tip: "Explore publication trends, compare studies, and develop searchable research briefs.",
      steps: [
        "Run discovery with keywords to explore publication trends and recent papers.",
        "Use the Reading shortlist and Compare evidence to record methods, findings, and limitations.",
        "Create a brief with your question and supporting sources. Use Search research briefs and Group by to find it later.",
      ],
      next: ["manuscript-tab", "Open Manuscript"],
    },
    "inbox-tab": {
      tip: "Review matches for watched searches and see papers you’ve opened or marked read.",
      steps: [
        "In Papers, run a live search for a saved topic and choose Watch this search.",
        "In Inbox, set how often to check the watch or use Check for new papers.",
        "Open a result to review it, or use Reading activity to return to a paper.",
      ],
      next: ["papers-tab", "Open Papers to make a watched search"],
    },
    "journals-tab": {
      tip: "Find and follow journals, search their publications, and compare a sample with your manuscript.",
      steps: [
        "Choose a saved research topic and find a journal by name or ISSN.",
        "Search within the journal by subject and year to save a dated publication sample.",
        "Use Check alignment to compare your abstract with the sample, or follow the journal to see new issues and calls.",
      ],
      next: ["submissions-tab", "Open Submissions to check calls for papers"],
    },
    "submissions-tab": {
      tip: "Find calls for papers and track submissions, revisions, and deadlines.",
      steps: [
        "Find a special issue or save a submission route with its official publisher link.",
        "Check the scope, article types, fees, and deadline before choosing a target.",
        "Track the submitted draft and any revisions. Export reminders from the submission calendar.",
      ],
      next: ["manuscript-tab", "Open Manuscript to work on your draft"],
    },
    "manuscript-tab": {
      tip: "Draft from a research brief, link claims to evidence, and export your manuscript.",
      steps: [
        "Start an outline, or open a saved brief in Discover and choose Start manuscript from this brief.",
        "Write each section and link your claims to sources from the topic’s shortlist.",
        "Use Save version and review to keep a revision, or Download Word to export your latest edits.",
      ],
      next: ["submissions-tab", "Open Submissions to track your draft"],
    },
    "dossier-tab": {
      tip: "Collect academic evidence and link it to criteria for an application.",
      steps: [
        "Choose your application target and record the criteria from the official source.",
        "Add publications, projects, teaching, and other relevant activity to Shared evidence.",
        "Link evidence to each criterion, record your review, and export the dossier checklist.",
      ],
    },
  };

  const actionTips = {
    "new-topic": "Create a research topic to keep its papers, briefs, and manuscripts together.",
    "export-project": "Download the topic’s dated search and journal evidence.",
    "paper-query": "Try a research question, keywords, a quoted phrase, or a DOI.",
    "live-search": "Query selected databases and use saved copies when a source is unavailable.",
    "saved-search": "Search papers already in your local library without querying external databases.",
    "watch-search": "Track this query for the current topic. New matches appear in Inbox.",
    "paper-preview": "Read the abstract and source details in the workspace before opening the paper.",
    "shortlist-paper": "Keep this paper in the current topic’s shortlist. Add study notes in Discover.",
    "start-brief": "Start a research question in Discover with this paper linked as evidence.",
    "reading-check": "Ask for papers for this topic’s current edition. Daily Reading avoids repeating its earlier recommendations.",
    "paper-edition": "Choose a previous date to reread its publication digest.",
    "publication-archive": "Browse the latest papers captured in saved issues, or search by title, author, journal, DOI, or keyword.",
    "publication-refresh": "Recheck OpenAlex for this edition’s publications and show any source failures.",
    "publication-interest": "Add a keyword or subject to give it its own section in the newspaper.",
    "publication-brief": "Save the publication’s link, DOI, and your note to a new or existing research brief.",
    "brief-search": "Search brief questions, methods, custom groups, publication titles, or your notes.",
    "brief-grouping": "Group the matches by topic, review status, or the custom group set on each brief.",
    "journal-search": "Save a date-stamped sample of papers matching your subjects in this journal.",
    "journal-fit": "Compare your manuscript with this journal sample to see related papers and topic overlap.",
    "find-calls": "Search supported publisher listings for special issues and full-manuscript deadlines.",
    "save-version": "Save a revision you can reopen from Version history, then run the draft checks.",
    "download-word": "Export the latest edits and numbered references as a Word document.",
  };

  const guide = document.querySelector("#workflow-guide-content");
  const disclosure = document.querySelector("#workflow-guide");
  const tipRoot = document.querySelector("#workflow-tooltips");
  const tabs = [...document.querySelectorAll(".workspace-tabs [role=tab]")];
  const tips = new Map();
  let hovered = null;
  let focused = null;
  let active = null;
  let overTip = false;
  let dismissed = null;
  let timer;

  function tipText(key) {
    return guides[key]?.tip || actionTips[key];
  }

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  window.flowTip = (control, key) => {
    if (!tipText(key)) return control;
    if (!tips.has(key)) {
      const tip = node("div", tipText(key), "workflow-tooltip");
      tip.id = `workflow-tip-${key}`;
      tip.setAttribute("role", "tooltip");
      tip.hidden = true;
      tip.addEventListener("pointerenter", () => { overTip = true; queue(0); });
      tip.addEventListener("pointerleave", () => { overTip = false; queue(180); });
      tips.set(key, tip);
      tipRoot.append(tip);
    }
    control.dataset.flowTip = key;
    const described = control instanceof HTMLLabelElement && control.control ? control.control : control;
    const references = (described.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
    described.setAttribute("aria-describedby", [...new Set([...references, tips.get(key).id])].join(" "));
    return control;
  };

  for (const tab of tabs) window.flowTip(tab, tab.id);
  for (const control of document.querySelectorAll("[data-flow-tip]")) window.flowTip(control, control.dataset.flowTip);

  function renderGuide() {
    const tab = tabs.find((item) => item.getAttribute("aria-selected") === "true");
    const content = guides[tab?.id];
    if (!content || guide.dataset.view === tab.id) return false;
    guide.dataset.view = tab.id;
    const title = node("h2", `How to use ${tab.firstChild.textContent.trim()}`);
    const list = node("ol");
    list.append(...content.steps.map((step) => node("li", step)));
    guide.replaceChildren(title, list);
    if (content.next) {
      const [destination, label] = content.next;
      const next = node("button", label, "secondary");
      next.type = "button";
      next.addEventListener("click", () => selectView(document.getElementById(destination), true));
      guide.append(next);
    }
    return true;
  }

  function hideTip() {
    if (active) tips.get(active.dataset.flowTip).hidden = true;
    active = null;
    overTip = false;
  }

  function positionTip() {
    if (!active) return;
    const rect = active.getBoundingClientRect();
    if (!active.isConnected || !rect.width || rect.bottom < 0 || rect.top > window.innerHeight ||
        rect.right < 0 || rect.left > window.innerWidth) {
      hideTip();
      return;
    }
    const tip = tips.get(active.dataset.flowTip);
    const margin = 8;
    const left = rect.left + (rect.width - tip.offsetWidth) / 2;
    const top = rect.bottom + tip.offsetHeight + margin <= window.innerHeight
      ? rect.bottom + 5 : rect.top - tip.offsetHeight - 5;
    tip.style.left = `${Math.max(margin, Math.min(left, window.innerWidth - tip.offsetWidth - margin))}px`;
    tip.style.top = `${Math.max(margin, top)}px`;
  }

  function queue(delay) {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      const target = hovered || (overTip && active) || focused;
      if (target === active) return;
      hideTip();
      if (!target || target === dismissed || !target.isConnected) return;
      active = target;
      tips.get(target.dataset.flowTip).hidden = false;
      positionTip();
    }, delay);
  }

  function trigger(target) {
    return target instanceof Element ? target.closest("[data-flow-tip]") : null;
  }

  function clearDismissal() {
    if (dismissed !== hovered && dismissed !== focused) dismissed = null;
  }

  document.addEventListener("pointerover", (event) => {
    const control = trigger(event.target);
    if (event.pointerType === "touch" || !control || control.contains(event.relatedTarget)) return;
    hovered = control;
    clearDismissal();
    queue(300);
  });
  document.addEventListener("pointerout", (event) => {
    if (!hovered || hovered !== trigger(event.target) || hovered.contains(event.relatedTarget)) return;
    hovered = null;
    clearDismissal();
    queue(180);
  });
  document.addEventListener("focusin", (event) => {
    const control = trigger(event.target);
    focused = control && event.target.matches(":focus-visible") ? control : null;
    if (focused) {
      hovered = null;
      overTip = false;
    }
    clearDismissal();
    queue(0);
  });
  document.addEventListener("focusout", (event) => {
    if (focused !== trigger(event.target)) return;
    focused = null;
    clearDismissal();
    queue(0);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !active) return;
    dismissed = active;
    window.clearTimeout(timer);
    hideTip();
    event.preventDefault();
    event.stopPropagation();
  }, true);
  document.addEventListener("pointerdown", () => {
    dismissed = active || hovered;
    window.clearTimeout(timer);
    hideTip();
  });
  document.addEventListener("scroll", positionTip, { capture: true, passive: true });
  window.addEventListener("resize", positionTip);
  document.addEventListener("academic-workspace-change", () => {
    if (renderGuide()) {
      window.clearTimeout(timer);
      hideTip();
    } else {
      positionTip();
    }
  });
  renderGuide();
  disclosure.hidden = false;
})();
