(function () {
  "use strict";
  /* ChronoFact workbench. All server/evidence text is inserted with textContent - never innerHTML. */
  var TOKEN = null;
  try { TOKEN = sessionStorage.getItem("chronofact_auth_token"); } catch (e) {}
  if (!TOKEN) { location.replace("/login"); return; }

  var state = { me: null, evidence: [], issues: [], counts: {}, caseInfo: {} };
  var main = document.getElementById("main");

  // ---------------------------------------------------------------- helpers
  function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v == null || v === false) return;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    });
    (function add(list) {
      list.forEach(function (c) {
        if (c == null || c === false) return;
        if (Array.isArray(c)) return add(c);
        el.appendChild(typeof c === "string" || typeof c === "number" ? document.createTextNode(String(c)) : c);
      });
    })(Array.prototype.slice.call(arguments, 2));
    return el;
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
  function toast(text, bad) {
    var t = document.getElementById("toast"); t.textContent = text; t.className = "toast" + (bad ? " bad" : ""); t.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.hidden = true; }, 5000);
  }
  function api(path, opts) {
    opts = opts || {}; opts.headers = Object.assign({ Authorization: "Bearer " + TOKEN }, opts.headers || {});
    return fetch(path, opts).then(function (r) {
      if (r.status === 401) { signOut(); throw new Error("Session expired"); }
      return r.text().then(function (t) {
        var j = null; try { j = t ? JSON.parse(t) : null; } catch (e) {}
        if (!r.ok) {
          var d = j && (j.detail || (j.error && (j.error.message || j.error.error_code)) || j.status);
          throw new Error(typeof d === "string" ? d : "Request failed (" + r.status + ")");
        }
        return j;
      });
    });
  }
  function post(path, body) {
    return api(path, { method: "POST", headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
  }
  function signOut() { try { sessionStorage.clear(); } catch (e) {} location.replace("/login"); }
  function fmtBytes(n) { return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB"; }
  function shortHash(s) { return s ? s.slice(0, 12) + "..." + s.slice(-6) : "-"; }
  function busy(btn, on, label) { btn.disabled = on; btn.textContent = ""; if (on) btn.appendChild(h("span", { class: "spinner", "aria-hidden": "true" })); btn.appendChild(document.createTextNode((on ? " " : "") + label)); }
  function page(title, lead) { clear(main); main.appendChild(h("header", null, h("h1", { text: title }), lead ? h("p", { text: lead }) : null)); main.focus({ preventScroll: true }); }
  function sheet(title) { var s = h("section", { class: "sheet" }); if (title) s.appendChild(h("h3", { text: title })); main.appendChild(s); return s; }

  function download(path, filename) {
    return fetch(path, { headers: { Authorization: "Bearer " + TOKEN } }).then(function (r) {
      if (!r.ok) throw new Error("Download failed (" + r.status + ")");
      return r.blob();
    }).then(function (b) { var a = document.createElement("a"); a.href = URL.createObjectURL(b); a.download = filename; a.click(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000); });
  }
  function copyBtn(text) {
    return h("button", { class: "btn quiet tiny", type: "button", onclick: function (e) {
      var b = e.currentTarget;
      (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(function () { b.textContent = "Copied"; }, function () { b.textContent = "Press Ctrl+C"; });
      setTimeout(function () { b.textContent = "Copy"; }, 1500);
    } }, "Copy");
  }
  function store(k, v) { try { if (v === undefined) return JSON.parse(localStorage.getItem("cf_" + k) || "null"); localStorage.setItem("cf_" + k, JSON.stringify(v)); } catch (e) { return null; } }
  function applySize() { var n = store("size") || 100; document.documentElement.style.fontSize = n + "%"; }
  applySize();

  // ---------------------------------------------------------------- navigation
  var VIEWS = [
    ["overview", "Overview"], ["evidence", "Evidence"], ["search", "Search"], ["analyst", "AI analyst"], ["timeline", "Timeline"], ["geo", "Locations"],
    ["conflicts", "Conflicts"], ["people", "Entities"], ["graph", "Connections"], ["anomalies", "Log anomalies"], ["integrity", "Audit log"], ["export", "Export"], ["settings", "AI settings"]
  ];
  var ICONS = { overview: "dashboard", evidence: "folder_open", search: "search", analyst: "psychology", timeline: "timeline", geo: "map", conflicts: "warning",
    people: "group", graph: "hub", anomalies: "monitoring", integrity: "receipt_long", export: "archive", settings: "settings" };
  function ms(name) { return h("span", { class: "ms", "aria-hidden": "true", text: name }); }
  function renderNav(active) {
    var nav = clear(document.getElementById("nav"));
    VIEWS.forEach(function (v) {
      if (v[0] === "settings") return;
      var count = v[0] === "evidence" ? state.counts.evidence : v[0] === "conflicts" ? state.counts.issues : null;
      nav.appendChild(h("a", { href: "#" + v[0], "aria-current": v[0] === active ? "page" : null },
        h("span", { class: "l" }, ms(ICONS[v[0]]), v[1]),
        count ? h("span", { class: "badge" + (v[0] === "conflicts" ? " warn" : ""), text: count }) : null));
    });
    var crumb = document.getElementById("crumbpage");
    if (crumb) crumb.textContent = (VIEWS.filter(function (v) { return v[0] === active; })[0] || [0, "Overview"])[1];
  }
  function route() {
    var name = (location.hash || "#overview").slice(1);
    if (!VIEWS.some(function (v) { return v[0] === name; })) name = "overview";
    renderNav(name);
    (views[name] || views.overview)();
  }

  // ---------------------------------------------------------------- data
  function loadBasics() {
    return Promise.all([api("/api/evidence"), api("/api/inconsistencies").catch(function () { return { inconsistencies: [] }; })]).then(function (r) {
      state.evidence = r[0].evidence_items || []; state.issues = r[1].inconsistencies || [];
      state.counts = { evidence: state.evidence.length, issues: state.issues.length };
      return api("/api/case").catch(function () { return {}; });
    }).then(function (ci) {
      state.caseInfo = ci || {};
      var cn = document.getElementById("casename"); if (cn) cn.textContent = state.caseInfo.case_number || state.caseInfo.case_title || "Current case";
    });
  }

  // ---------------------------------------------------------------- views
  var views = {};

  views.overview = function () {
    page("Case overview", state.evidence.length ? "Here is where the case stands. Run the AI brief for a first read, then check each claim against its exhibit." :
      "This case is empty. Upload the exhibits you have (chats, e-mails, logs, call records, documents) to begin.");
    main.appendChild(h("div", { class: "facts" },
      h("div", null, h("b", { text: state.evidence.length }), h("span", { text: "exhibits in the vault" })),
      h("div", null, h("b", { text: state.issues.length }), h("span", { text: "conflicts flagged by rules" })),
      h("div", { id: "f-ai" }, h("b", { text: "..." }), h("span", { text: "AI analyst" }))));
    api("/api/ai/status").then(function (s) {
      var box = document.getElementById("f-ai"); if (!box) return; clear(box);
      box.appendChild(h("b", { text: s.ready ? (s.is_local ? "Local" : "Cloud") : "Off" }));
      box.appendChild(h("span", { text: s.ready ? s.provider + " / " + s.model : "Not configured" }));
    }).catch(function () {});

    var has = state.evidence.length > 0;
    var steps = [["Add evidence", "Chats, e-mails, logs, documents.", "#overview", has], ["Review conflicts", "Where exhibits disagree.", "#conflicts", false],
      ["Ask the AI analyst", "Every answer is quote-checked.", "#analyst", false], ["Export the dossier", "Hashes, timeline, certificate draft.", "#integrity", false]];
    var nextIdx = has ? 1 : 0;
    main.appendChild(h("ol", { class: "flow" }, steps.map(function (st, i) {
      return h("li", { class: (i === 0 && has ? "done" : "") + (i === nextIdx ? " next" : "") }, h("a", { href: st[2] }, h("span", { class: "no", text: i === 0 && has ? "\u2713" : i + 1 }), h("strong", { text: st[0] }), h("span", { class: "d", text: st[1] })));
    })));
    var add = sheet(state.evidence.length ? "Add more evidence" : "Add evidence");
    uploadPanel(add);
    if (state.evidence.length)
      add.appendChild(h("div", { class: "actions" }, h("button", { class: "btn quiet", type: "button", onclick: newCaseDialog }, "Start a new case")));

    if (state.evidence.length) {
      var next = sheet("Next step");
      next.appendChild(h("p", { text: "Ask the AI analyst for a case brief. You will only see statements it can prove by quoting your exhibits." }));
      next.appendChild(h("a", { class: "btn primary", href: "#analyst" }, "Open the AI analyst"));
    }
  };

  var TYPES_HINT = "Chats (WhatsApp/Telegram export, .txt or .json), e-mails (.eml), logs and call records (.csv), documents (.pdf, .docx, .html, .md), and scans or photos (.png, .jpg, .tif) when OCR is installed, up to 50 MB each.";
  function uploadPanel(host) {
    var staged = [];
    var input = h("input", { type: "file", multiple: true, class: "sr", id: "file", "aria-label": "Choose exhibit files" });
    var names = h("ul", { class: "small staged" });
    var drop = h("div", { class: "drop" }, h("p", { text: TYPES_HINT }), h("label", { class: "btn", for: "file" }, "Choose files"), input);
    var meta = h("div"); meta.hidden = true;
    var fields = {};
    [["source_description", "Where did it come from?", "For example: phone seized at the suspect's home"], ["device_type", "Device or source", "Android phone, laptop, mail server"],
     ["owner", "Owner or suspect", "Name or alias"], ["acquisition_tool", "How it was copied", "Cellebrite, FTK Imager, manual export"], ["notes", "Notes for the record", "Anything a court should know"]].forEach(function (f) {
      fields[f[0]] = h("input", { maxlength: f[0] === "source_description" ? 100 : 120, placeholder: f[2] });
      meta.appendChild(h("label", { class: "field" }, h("span", { text: f[1] }), fields[f[0]]));
    });
    var go = h("button", { class: "btn primary", type: "button" }, "Add to vault");
    meta.appendChild(h("div", { class: "actions" }, go));
    var results = h("ul", { class: "results" });
    function show(files) {
      staged = Array.prototype.slice.call(files); clear(names);
      staged.forEach(function (f) { names.appendChild(h("li", { text: f.name + " (" + fmtBytes(f.size) + ")" })); });
      meta.hidden = !staged.length; clear(results);
    }
    ["dragover", "dragenter"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { show(e.dataTransfer.files); });
    input.addEventListener("change", function () { show(input.files); });
    go.addEventListener("click", function () {
      busy(go, true, "Adding"); clear(results);
      var ok = 0, dup = 0;
      staged.reduce(function (p, f) {
        return p.then(function () {
          var fd = new FormData(); fd.append("file", f);
          Object.keys(fields).forEach(function (k) { if (fields[k].value.trim()) fd.append(k, fields[k].value.trim()); });
          return api("/api/upload", { method: "POST", body: fd }).then(function (r) {
            var isDup = r && r.status === "ALREADY_INGESTED"; if (isDup) dup++; else ok++;
            results.appendChild(h("li", null, h("span", { class: "tag " + (isDup ? "MEDIUM" : "LOW"), text: isDup ? "already in vault" : "added" }), " ", f.name,
              r && r.facts_extracted != null ? h("span", { class: "muted small", text: "  " + r.facts_extracted + " facts read" }) : null,
              r && r.warning ? h("div", { class: "notice warn small", text: r.warning }) : null));
          }).catch(function (e) { results.appendChild(h("li", null, h("span", { class: "tag HIGH", text: "failed" }), " " + f.name + ": " + e.message)); });
        });
      }, Promise.resolve()).then(loadBasics).then(function () {
        busy(go, false, "Add to vault"); renderNav("overview"); toast(ok + " added" + (dup ? ", " + dup + " already there" : "") + ".");
        staged = []; clear(names); meta.hidden = true;
        results.appendChild(h("li", null, h("a", { class: "btn primary", href: "#analyst" }, "Analyse with AI"), " ", h("a", { class: "btn", href: "#evidence" }, "See exhibits")));
      });
    });
    host.appendChild(drop); host.appendChild(names); host.appendChild(meta); host.appendChild(results);
  }

  views.evidence = function () {
    page("Evidence", "Each exhibit is hashed with SHA-256 and SHA-3-256 when it arrives, then locked in the vault.");
    var s = sheet();
    if (!state.evidence.length) { s.appendChild(h("p", { text: "No exhibits yet. Add some from the overview." })); s.appendChild(h("a", { class: "btn", href: "#overview" }, "Go to overview")); return; }
    var rows = state.evidence.map(function (e, n) {
      return h("tr", null, h("td", { class: "exno" }, h("span", { class: "tent", text: n + 1 })), h("td", null, h("strong", { text: e.filename }), h("div", { class: "muted small raw", text: e.id })),
        h("td", { text: (e.file_type || "").replace("_", " ").toLowerCase() }), h("td", { text: fmtBytes(e.size_bytes || 0) }),
        h("td", { class: "raw", title: e.sha256, text: shortHash(e.sha256) }),
        h("td", null, h("button", { class: "btn quiet", type: "button", onclick: function () { inspect(e); } }, "Details")));
    });
    s.appendChild(h("div", { class: "tbl-wrap" }, h("table", null,
      h("thead", null, h("tr", null, ["", "Exhibit", "Type", "Size", "SHA-256", ""].map(function (t) { return h("th", { text: t }); }))), h("tbody", null, rows))));
    s.appendChild(h("div", { id: "inspect" }));
  };
  function inspect(e) {
    var box = clear(document.getElementById("inspect")); box.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Re-reading the exhibit..."));
    api("/api/evidence/" + encodeURIComponent(e.id) + "/inspect").then(function (r) {
      clear(box);
      box.appendChild(h("h3", { text: e.filename }));
      box.appendChild(h("div", { class: "notice " + (r.hash_matches_ledger && !r.total_anomalies ? "ok" : "warn") },
        h("strong", { text: r.hash_matches_ledger ? "Matches the hash recorded on arrival. " : "Does NOT match the recorded hash. " }),
        r.total_anomalies ? r.total_anomalies + " structural anomalies found." : "No structural anomalies found.",
        h("div", { class: "small muted", text: "Integrity score " + r.integrity_score + "/100. " + (r.magic_description || "") })));
      [["SHA-256", e.sha256], ["SHA-3-256", e.sha3_256]].forEach(function (x) {
        if (x[1]) box.appendChild(h("p", { class: "hashrow" }, h("b", { text: x[0] }), h("code", { class: "raw", text: x[1] }), copyBtn(x[1])));
      });
      if (e.source_description) box.appendChild(h("p", { class: "small" }, h("b", { text: "Source: " }), e.source_description));
      box.appendChild(h("p", { class: "small muted", text: "Added by " + e.uploaded_by + " on " + e.uploaded_at }));
      (r.anomalies || []).slice(0, 8).forEach(function (a) {
        box.appendChild(h("p", { class: "small" }, h("span", { class: "tag " + a.severity, text: a.severity }), " ", h("strong", { text: a.title }), " - ", a.explanation));
      });
      var hexHost = h("div"); var more = h("button", { class: "btn quiet", type: "button" }, "Show raw bytes");
      var ask = h("button", { class: "btn", type: "button" }, "Ask the AI about this exhibit only");
      ask.addEventListener("click", function () { state.focus = [e.id]; location.hash = "#analyst"; });
      var off = 0;
      more.addEventListener("click", function () {
        api("/api/evidence/" + encodeURIComponent(e.id) + "/hex?offset=" + off + "&length=512").then(function (x) {
          if (!hexHost.firstChild) hexHost.appendChild(h("pre", { class: "hexv", tabindex: "0", "aria-label": "Raw bytes of the exhibit" }));
          hexHost.firstChild.appendChild(document.createTextNode(x.rows.map(function (r) { return ("00000000" + r.offset.toString(16)).slice(-8) + "  " + (r.hex + "                                                ").slice(0, 47) + "  " + r.ascii; }).join("\n") + "\n"));
          off += 512; if (off >= x.total_bytes) more.hidden = true; else more.textContent = "Show next 512 bytes";
        }).catch(function (er) { toast(er.message, true); });
      });
      box.appendChild(h("div", { class: "actions" }, more, ask)); box.appendChild(hexHost);
      box.scrollIntoView({ block: "nearest" });
    }).catch(function (err) { clear(box); box.appendChild(h("div", { class: "notice bad", text: err.message })); });
  }

  views.timeline = function () {
    page("Timeline", "Every dated fact from every exhibit, in order. Filter by exhibit or person, and switch the clock between IST and UTC.");
    var s = sheet(); s.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Building timeline..."));
    api("/api/timeline").then(function (r) {
      clear(s);
      var ev = (r.timeline_events || []).slice().sort(function (a, b) { return String(a.t_min).localeCompare(String(b.t_min)); });
      if (!ev.length) { s.appendChild(h("p", { text: "No dated facts yet. Add exhibits to build a timeline." })); return; }
      var names = {}; state.evidence.forEach(function (e) { names[e.id] = e.filename; });
      var actors = Array.from(new Set(ev.map(function (e) { return e.actor; }).filter(function (a) { return a && a !== "Unknown"; }))).sort();
      var exSel = h("select", null, h("option", { value: "", text: "All exhibits" }), state.evidence.map(function (e) { return h("option", { value: e.id, text: e.filename }); }));
      var acSel = h("select", null, h("option", { value: "", text: "Everyone" }), actors.map(function (a) { return h("option", { value: a, text: a }); }));
      var tz = store("tz") || "IST";
      var tzBtn = h("button", { class: "btn quiet", type: "button" }, "Clock: " + tz);
      s.appendChild(h("div", { class: "filters" }, h("label", { class: "field" }, h("span", { text: "Exhibit" }), exSel), h("label", { class: "field" }, h("span", { text: "Person" }), acSel), tzBtn));
      var count = h("p", { class: "small muted" }); var host = h("div"); s.appendChild(count); s.appendChild(host);
      function when(e) {
        if (tz === "IST") return e.t_min_display_ist || e.t_min;
        var d = new Date(e.t_min); return isNaN(d) ? (e.t_min || "") : d.toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
      }
      function draw() {
        var list = ev.filter(function (e) { return (!exSel.value || e.evidence_id === exSel.value) && (!acSel.value || e.actor === acSel.value); });
        count.textContent = list.length + " of " + ev.length + " events";
        clear(host); var ol = h("ol", { class: "timeline" }); host.appendChild(ol);
        list.forEach(function (e) {
          ol.appendChild(h("li", null, h("time", { text: when(e) }),
            h("span", { class: "meta", text: [e.actor && e.actor !== "Unknown" ? e.actor : null, (e.fact_type || "").replace(/_/g, " ").toLowerCase(), names[e.evidence_id], e.uncertainty_label].filter(Boolean).join(", ") }),
            (e.content || e.raw_text) ? h("blockquote", { text: e.content || e.raw_text }) : null));
        });
        if (!list.length) host.appendChild(h("p", { text: "Nothing matches these filters." }));
      }
      exSel.addEventListener("change", draw); acSel.addEventListener("change", draw);
      tzBtn.addEventListener("click", function () { tz = tz === "IST" ? "UTC" : "IST"; store("tz", tz); tzBtn.textContent = "Clock: " + tz; draw(); });
      draw();
    }).catch(function (e) { clear(s); s.appendChild(h("div", { class: "notice bad", text: e.message })); });
  };

  views.conflicts = function () {
    page("Conflicts", "Places where one exhibit contradicts another. These are leads for you to examine, not findings of guilt.");
    if (!state.issues.length) { var s = sheet(); s.appendChild(h("p", { text: state.evidence.length ? "No conflicts were flagged by the rules." : "Add exhibits to look for conflicts." })); return; }
    state.issues.forEach(function (i) {
      var s = sheet();
      s.appendChild(h("p", null, i.severity ? h("span", { class: "tag " + i.severity, text: i.severity }) : h("span", { class: "tag", text: i.category || "Conflict" }), " ", h("strong", { text: i.title || String(i.rule_id || "").replace(/_/g, " ").toLowerCase() })));
      s.appendChild(h("p", { text: i.description }));
      if ((i.benign_explanations || []).length) {
        s.appendChild(h("p", { class: "small muted", text: "Innocent explanations to rule out:" }));
        s.appendChild(h("ul", { class: "small" }, i.benign_explanations.map(function (b) { return h("li", { text: b }); })));
      }
      s.appendChild(reviewBlock(i));
    });
  };

  var REVIEW_LABEL = { confirmed: "Confirmed as a real discrepancy", dismissed: "Dismissed, explained innocently", follow_up: "Needs follow-up" };
  function reviewBlock(i) {
    var box = h("div", { class: "review" });
    function show(rv) {
      clear(box);
      if (rv) box.appendChild(h("p", { class: "small" }, h("span", { class: "tag " + (rv.status === "confirmed" ? "HIGH" : ""), text: REVIEW_LABEL[rv.status] }), " by " + rv.reviewer + ". ", h("span", { class: "muted", text: rv.note })));
      var note = h("input", { placeholder: "Reason (needed to confirm or dismiss)", maxlength: 500, "aria-label": "Review note" });
      var row = h("div", { class: "actions" }, note);
      [["confirmed", "Confirm"], ["dismissed", "Dismiss"], ["follow_up", "Follow up"]].forEach(function (b) {
        var btn = h("button", { class: "btn quiet", type: "button" }, b[1]);
        btn.addEventListener("click", function () {
          busy(btn, true, b[1]);
          post("/api/conflicts/review", { sig: i.sig, status: b[0], note: note.value }).then(function (r) { i.review = r; toast("Review saved and logged."); show(r); })
            .catch(function (e) { toast(e.message, true); busy(btn, false, b[1]); });
        });
        row.appendChild(btn);
      });
      box.appendChild(row);
    }
    show(i.review);
    return box;
  }

  views.search = function () {
    page("Search", "Find any word, name, number or IP across every exhibit. Each hit shows the exact line it came from.");
    var s = sheet();
    var q = h("input", { type: "search", placeholder: "For example: server, 192.168, Vikram", "aria-label": "Search the case", maxlength: 200 });
    var go = h("button", { class: "btn primary", type: "submit" }, ms("search"), "Search");
    var form = h("form", { class: "searchbox" }, q, go);
    var out = h("div"); s.appendChild(form); s.appendChild(out);
    function mark(text, words) {
      var frag = []; var low = text.toLowerCase(); var i = 0;
      while (i < text.length) {
        var best = -1, bl = 0;
        words.forEach(function (w) { var p = low.indexOf(w, i); if (p >= 0 && (best < 0 || p < best)) { best = p; bl = w.length; } });
        if (best < 0) { frag.push(text.slice(i)); break; }
        if (best > i) frag.push(text.slice(i, best));
        frag.push(h("mark", { class: "span", text: text.slice(best, best + bl) })); i = best + bl;
      }
      return frag;
    }
    form.addEventListener("submit", function (ev) {
      ev.preventDefault(); var term = q.value.trim(); if (term.length < 2) { toast("Type at least 2 characters.", true); return; }
      clear(out); out.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Searching..."));
      api("/api/search?q=" + encodeURIComponent(term)).then(function (r) {
        clear(out); var words = term.toLowerCase().split(/\s+/).filter(function (w) { return w.length > 1; });
        if (!r.hits.length) { out.appendChild(h("p", { text: "Nothing found for \"" + term + "\". Try fewer or different words." })); return; }
        out.appendChild(h("p", { class: "small muted", text: r.hits.length + " matching line" + (r.hits.length === 1 ? "" : "s") }));
        r.hits.forEach(function (x) {
          out.appendChild(h("article", { class: "hit" },
            h("p", { class: "meta small" }, h("strong", { text: x.filename || "Exhibit" }), " \u00b7 " + (x.locator || "") + (x.actor && x.actor !== "Unknown" ? " \u00b7 " + x.actor : "")),
            h("blockquote", null, mark(x.raw_text || "", words))));
        });
      }).catch(function (e) { clear(out); out.appendChild(h("div", { class: "notice bad", text: e.message })); });
    });
    q.focus();
  };

  function caseDetails() {
    var ci = state.caseInfo || {}, admin = state.me && state.me.role === "examiner";
    var s = sheet("Case details");
    s.appendChild(h("p", { class: "small muted", text: admin ? "Filled once, used on the certificate draft, the printable report and the evidence bundle. Saved changes are written to the audit log." : "Only the lead examiner can edit these." }));
    var F = [["case_number", "Case or FIR number"], ["case_title", "Case title"], ["investigator", "Examiner name"], ["designation", "Designation"], ["agency", "Agency or laboratory"], ["place_of_examination", "Place of examination"]];
    var inputs = {}, grid = h("div", { class: "grid2" });
    F.forEach(function (f) { var i = h("input", { value: ci[f[0]] || "", maxlength: 200, disabled: !admin, "aria-label": f[1] }); inputs[f[0]] = i; grid.appendChild(h("label", { class: "field" }, h("span", { text: f[1] }), i)); });
    s.appendChild(grid);
    if (admin) {
      var save = h("button", { class: "btn primary", type: "button" }, "Save case details");
      save.addEventListener("click", function () {
        var body = {}; F.forEach(function (f) { body[f[0]] = inputs[f[0]].value; });
        busy(save, true, "Saving");
        api("/api/case", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(function (r) {
          state.caseInfo = r; var cn = document.getElementById("casename"); if (cn) cn.textContent = r.case_number || r.case_title || "Current case"; toast("Case details saved.");
        }).catch(function (e) { toast(e.message, true); }).then(function () { busy(save, false, "Save case details"); });
      });
      s.appendChild(h("div", { class: "actions" }, save));
    }
  }
  var _overview = views.overview;
  views.overview = function () { _overview(); caseDetails(); };

  function svgEl(tag, attrs, text) {
    var el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (k) { el.setAttribute(k, attrs[k]); });
    if (text != null) el.textContent = text;
    return el;
  }
  views.geo = function () {
    page("Locations", "The cell towers that handled a phone's signal, in time order. A tower shows where the signal was handled, not exactly where the person stood.");
    var s = sheet(); s.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Reading tower records..."));
    api("/api/geo").then(function (g) {
      clear(s); var pts = g.points || [];
      if (!pts.length) {
        s.appendChild(h("p", { text: "No tower coordinates found. Upload a call-record CSV with columns timestamp, msisdn, cell_tower_id, azimuth, latitude, longitude." }));
        if (g.skipped_rows_without_coordinates) s.appendChild(h("p", { class: "small muted", text: g.skipped_rows_without_coordinates + " call records had no readable coordinates." }));
        return;
      }
      var W = 760, H = 420, pad = 70;
      var lats = pts.map(function (p) { return p.lat; }), lons = pts.map(function (p) { return p.lon; });
      var minLat = Math.min.apply(null, lats), maxLat = Math.max.apply(null, lats), minLon = Math.min.apply(null, lons), maxLon = Math.max.apply(null, lons);
      var k = Math.cos(((minLat + maxLat) / 2) * Math.PI / 180);
      var spanX = Math.max((maxLon - minLon) * k, 0.01), spanY = Math.max(maxLat - minLat, 0.01);
      var sc = Math.min((W - 2 * pad) / spanX, (H - 2 * pad) / spanY);
      var offX = (W - spanX * sc) / 2, offY = (H - spanY * sc) / 2;
      function X(lon) { return offX + (lon - minLon) * k * sc; }
      function Y(lat) { return H - offY - (lat - minLat) * sc; }
      var svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Plot of cell towers in time order", style: "width:100%;height:auto;background:var(--low);border:1px solid var(--outline);border-radius:12px" });
      for (var gx = 1; gx < 8; gx++) svg.appendChild(svgEl("line", { x1: gx * W / 8, y1: 0, x2: gx * W / 8, y2: H, stroke: "#DCE0E5", "stroke-width": 1 }));
      for (var gy = 1; gy < 5; gy++) svg.appendChild(svgEl("line", { x1: 0, y1: gy * H / 5, x2: W, y2: gy * H / 5, stroke: "#DCE0E5", "stroke-width": 1 }));
      var legByKey = {}; (g.legs || []).forEach(function (l) { legByKey[l.msisdn + "|" + l.from_time_ist + "|" + l.to_time_ist] = l; });
      for (var i = 1; i < pts.length; i++) {
        var a = pts[i - 1], b = pts[i]; if (a.msisdn !== b.msisdn) continue;
        var bad = (legByKey[a.msisdn + "|" + a.time_ist + "|" + b.time_ist] || {}).implausible;
        if (a.lat === b.lat && a.lon === b.lon) continue;
        svg.appendChild(svgEl("line", { x1: X(a.lon), y1: Y(a.lat), x2: X(b.lon), y2: Y(b.lat), stroke: bad ? "#991B1B" : "#1D3557", "stroke-width": 2, "stroke-dasharray": bad ? "6 5" : "none", opacity: .8 }));
      }
      var towers = {}, order = [];
      pts.forEach(function (p, idx) { var key = p.tower + "|" + p.lat + "|" + p.lon; if (!towers[key]) { towers[key] = { p: p, n: order.length + 1, visits: 0 }; order.push(key); } towers[key].visits++; p.n = towers[key].n; });
      order.forEach(function (key) {
        var t = towers[key], cx = X(t.p.lon), cy = Y(t.p.lat);
        svg.appendChild(svgEl("circle", { cx: cx, cy: cy, r: 15, fill: "#1D3557" }));
        svg.appendChild(svgEl("text", { x: cx, y: cy + 5, "text-anchor": "middle", fill: "#fff", "font-size": 14, "font-weight": 700 }, t.n));
        svg.appendChild(svgEl("text", { x: cx, y: cy - 22, "text-anchor": "middle", fill: "#111827", "font-size": 12, "font-weight": 600 }, t.p.tower + (t.visits > 1 ? " (x" + t.visits + ")" : "")));
      });
      s.appendChild(svg);
      s.appendChild(h("p", { class: "small muted", style: "margin-top:.6rem", text: g.note }));
      var bad = (g.legs || []).filter(function (l) { return l.implausible; });
      s.appendChild(h("div", { class: "notice " + (bad.length ? "warn" : "ok"), style: "margin-top:.8rem" },
        bad.length ? bad.length + " movement" + (bad.length === 1 ? "" : "s") + " between towers would need an impossible speed. Check the clocks and the carrier records before relying on this." : "No movement between towers needed an impossible speed."));

      var t1 = sheet("Tower records in time order");
      t1.appendChild(h("div", { class: "tbl-wrap" }, h("table", null, h("thead", null, h("tr", null, ["#", "Time (IST)", "Phone", "Tower", "Position", "Seconds", ""].map(function (x) { return h("th", { text: x }); }))),
        h("tbody", null, pts.map(function (p) {
          return h("tr", null, h("td", { class: "exno" }, h("span", { class: "tent", text: p.n })), h("td", { text: p.time_ist }), h("td", { class: "raw", text: p.msisdn }), h("td", { text: p.tower }),
            h("td", { class: "raw", text: p.lat.toFixed(4) + ", " + p.lon.toFixed(4) }), h("td", { text: p.duration_sec || "" }),
            h("td", null, h("a", { href: "https://www.openstreetmap.org/?mlat=" + p.lat + "&mlon=" + p.lon + "#map=14/" + p.lat + "/" + p.lon, target: "_blank", rel: "noopener noreferrer", text: "Open in OpenStreetMap" })));
        })))));
      if ((g.legs || []).length) {
        var t2 = sheet("Movement between towers");
        t2.appendChild(h("div", { class: "tbl-wrap" }, h("table", null, h("thead", null, h("tr", null, ["From", "To", "Distance", "Time", "Speed", ""].map(function (x) { return h("th", { text: x }); }))),
          h("tbody", null, g.legs.map(function (l) {
            return h("tr", null, h("td", { text: l.from_tower + " at " + l.from_time_ist }), h("td", { text: l.to_tower + " at " + l.to_time_ist }), h("td", { text: l.distance_km + " km" }),
              h("td", { text: l.minutes + " min" }), h("td", { text: l.speed_kmh == null ? "-" : l.speed_kmh + " km/h" }), h("td", null, l.implausible ? h("span", { class: "pill bad", text: "Impossible speed" }) : h("span", { class: "pill ok", text: "Possible" })));
          })))));
      }
    }).catch(function (e) { clear(s); s.appendChild(h("div", { class: "notice bad", text: e.message })); });
  };

  views.people = function () {
    page("Entities", "E-mail addresses, phone numbers, IP addresses and usernames found in the exhibits, with how often each appears.");
    var s = sheet(); s.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Loading..."));
    api("/api/entities").then(function (r) {
      clear(s); var list = r.entities || [];
      if (!list.length) { s.appendChild(h("p", { text: "No entities yet. Add exhibits that contain addresses, numbers or IPs." })); return; }
      s.appendChild(h("div", { class: "tbl-wrap" }, h("table", null, h("thead", null, h("tr", null, ["Type", "Value", "Appears"].map(function (t) { return h("th", { text: t }); }))),
        h("tbody", null, list.map(function (x) { return h("tr", null, h("td", { text: String(x.entity_type).toLowerCase() }), h("td", { class: "raw", text: x.raw_value }), h("td", { text: x.mentions })); })))));
    }).catch(function (e) { clear(s); s.appendChild(h("div", { class: "notice bad", text: e.message })); });
  };

  views.graph = function () {
    page("Connections", "Which addresses, numbers and names appear in which exhibits. A value that shows up in more than one exhibit is a link between them.");
    var s = sheet(); s.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Mapping connections..."));
    api("/api/graph").then(function (g) {
      clear(s);
      var ents = g.entities || [], exs = g.exhibits || [];
      if (!ents.length) { s.appendChild(h("p", { text: "Nothing to connect yet. Add exhibits that contain names, e-mail addresses, phone numbers or IPs." })); return; }
      var shared = ents.filter(function (e) { return e.exhibit_count > 1; });
      s.appendChild(h("p", { class: "small", text: shared.length ? shared.length + " value" + (shared.length === 1 ? "" : "s") + " appear in more than one exhibit (drawn in colour)." : "No value appears in more than one exhibit yet, so no exhibit is linked to another by name, address, number or IP." }));
      var show = ents.slice(0, 24), used = {}; show.forEach(function (e) { Object.keys(e.exhibits).forEach(function (x) { used[x] = 1; }); });
      var exShow = exs.filter(function (x) { return used[x.id]; });
      var rowH = 34, H = Math.max(exShow.length, show.length) * rowH + 30, W = 900, lx = 190, rx = 560;
      var svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Exhibits on the left, entities on the right, lines where an entity appears in an exhibit", style: "width:100%;height:auto;max-width:" + W + "px" });
      var pos = {}; exShow.forEach(function (x, i) { pos[x.id] = 20 + i * rowH * (show.length / Math.max(exShow.length, 1)) + rowH / 2; });
      var epos = {}; show.forEach(function (e, i) { epos[e.id] = 20 + i * rowH + rowH / 2; });
      show.forEach(function (e) {
        Object.keys(e.exhibits).forEach(function (x) {
          if (pos[x] == null) return;
          svg.appendChild(svgEl("line", { x1: lx, y1: pos[x], x2: rx - 8, y2: epos[e.id], stroke: e.exhibit_count > 1 ? "#1E4E79" : "#C5CBD3", "stroke-width": e.exhibit_count > 1 ? 2 : 1 }));
        });
      });
      exShow.forEach(function (x) {
        var y = pos[x.id];
        svg.appendChild(svgEl("rect", { x: 4, y: y - 12, width: lx - 4, height: 24, rx: 3, fill: "#EEF0F3", stroke: "#DCE0E5" }));
        svg.appendChild(svgEl("text", { x: 12, y: y + 4, "font-size": 12, fill: "#111827" }, x.filename.length > 24 ? x.filename.slice(0, 23) + "\u2026" : x.filename));
      });
      show.forEach(function (e) {
        var hot = e.exhibit_count > 1;
        svg.appendChild(svgEl("circle", { cx: rx - 4, cy: epos[e.id], r: hot ? 5 : 3.5, fill: hot ? "#1E4E79" : "#8E95A2" }));
        svg.appendChild(svgEl("text", { x: rx + 8, y: epos[e.id] + 4, "font-size": 12, fill: "#111827", "font-weight": hot ? 600 : 400 }, e.kind.toLowerCase() + "  " + (e.label.length > 40 ? e.label.slice(0, 39) + "\u2026" : e.label)));
      });
      s.appendChild(h("div", { class: "tbl-wrap" }, svg));
      if ((g.links || []).length) {
        var t = sheet("Appear together in the same line");
        t.appendChild(h("div", { class: "tbl-wrap" }, h("table", null, h("thead", null, h("tr", null, ["Value", "Value", "Times together"].map(function (x) { return h("th", { text: x }); }))),
          h("tbody", null, g.links.slice(0, 30).map(function (l) { return h("tr", null, h("td", { class: "raw", text: l.a_label }), h("td", { class: "raw", text: l.b_label }), h("td", { text: l.weight })); })))));
      }
      main.appendChild(h("p", { class: "small muted", text: g.note }));
    }).catch(function (e) { clear(s); s.appendChild(h("div", { class: "notice bad", text: e.message })); });
  };

  views.anomalies = function () {
    page("Log anomalies", "A statistical model ranks the log lines that look unusual. These are leads to review, not findings.");
    var s = sheet(); var out = h("div");
    var sel = h("select", null, [["0.1", "Strict (about 10%)"], ["0.2", "Balanced (about 20%)"], ["0.3", "Wide (about 30%)"]].map(function (o) { return h("option", { value: o[0], text: o[1], selected: o[0] === "0.2" }); }));
    var go = h("button", { class: "btn primary", type: "button" }, "Scan the logs");
    s.appendChild(h("div", { class: "filters" }, h("label", { class: "field" }, h("span", { text: "How many to flag" }), sel), go)); s.appendChild(out);
    go.addEventListener("click", function () {
      busy(go, true, "Scanning"); clear(out);
      api("/api/ml/anomalies?contamination=" + sel.value).then(function (r) {
        out.appendChild(h("p", { class: "small muted", text: r.total_analyzed + " log lines analysed, " + r.anomalies_detected + " flagged. " + (r.note || "") }));
        var flagged = (r.anomalies || []).filter(function (a) { return a.is_anomaly; });
        if (!flagged.length) { out.appendChild(h("p", { text: "Nothing stood out." })); return; }
        out.appendChild(h("div", { class: "tbl-wrap" }, h("table", null, h("thead", null, h("tr", null, ["Time", "Line", "Why it stood out"].map(function (t) { return h("th", { text: t }); }))),
          h("tbody", null, flagged.slice(0, 50).map(function (a) { return h("tr", null, h("td", { class: "raw", text: a.timestamp || "" }), h("td", { text: a.raw_text || a.content || a.description || "" }), h("td", { class: "small", text: (a.reasons || a.reason || a.explanation || "").toString() })); })))));
      }).catch(function (e) { out.appendChild(h("div", { class: "notice bad", text: e.message })); }).then(function () { busy(go, false, "Scan the logs"); });
    });
  };

  // ---------------------------------------------------------------- AI analyst (the memorable screen)
  views.analyst = function () {
    page("AI analyst", "Ask in plain language. Each answer is split into claims, and each claim must quote your exhibits exactly.");
    var s = sheet();
    var q = h("input", { id: "q", maxlength: 1000, placeholder: "For example: Was the suspect really offline at 15:28?" });
    var askBtn = h("button", { class: "btn primary", type: "submit" }, "Ask");
    var form = h("form", { class: "ask" }, h("label", { class: "field" }, h("span", { text: "Your question" }), q), askBtn);
    var brief = h("button", { class: "btn", type: "button" }, "Write a case brief");
    var chosen = state.focus && state.focus.length ? state.focus.slice() : state.evidence.map(function (e) { return e.id; });
    state.focus = null;
    var chips = h("fieldset", { class: "chips" }, h("legend", { text: "Exhibits the AI may read" }));
    state.evidence.forEach(function (e) {
      var cb = h("input", { type: "checkbox", checked: chosen.indexOf(e.id) >= 0 });
      cb.addEventListener("change", function () { chosen = state.evidence.map(function (x) { return x.id; }).filter(function (id) { return id === e.id ? cb.checked : chosen.indexOf(id) >= 0; }); });
      chips.appendChild(h("label", { class: "chip" }, cb, " " + e.filename));
    });
    function ids() { return chosen.length === state.evidence.length ? null : chosen; }
    if (state.evidence.length > 1) s.appendChild(chips);
    s.appendChild(form); s.appendChild(h("div", { class: "actions" }, brief));
    var ideas = ["Who sent what to whom, and when?", "Are there statements that contradict the logs?", "What happened in the hour before the first alert?", "Which phone numbers, e-mail addresses or IPs appear in more than one exhibit?"];
    s.appendChild(h("div", { class: "ideas" }, h("span", { class: "muted small", text: "Try: " }), ideas.map(function (t) { return h("button", { class: "btn quiet tiny", type: "button", onclick: function () { q.value = t; q.focus(); } }, t); })));
    var out = h("div", { id: "ai-out" }); main.appendChild(out);

    function run(path, body, btn, label) {
      busy(btn, true, "Analysing"); clear(out);
      out.appendChild(h("div", { class: "notice" }, h("span", { class: "spinner" }), " Reading the exhibits and checking every quote. Local models can take a minute."));
      post(path, body).then(function (r) { renderAI(out, r); }).catch(function (e) { clear(out); out.appendChild(h("div", { class: "notice bad", text: e.message })); })
        .then(function () { busy(btn, false, label); });
    }
    form.addEventListener("submit", function (e) { e.preventDefault(); if (q.value.trim().length >= 3) run("/api/ai/ask", { question: q.value.trim(), evidence_ids: ids() }, askBtn, "Ask"); });
    brief.addEventListener("click", function () { run("/api/ai/solve", ids() ? { evidence_ids: ids() } : null, brief, "Write a case brief"); });
  };

  function renderAI(out, r) {
    clear(out);
    if (r.status === "LLM_UNAVAILABLE") {
      out.appendChild(h("div", { class: "notice warn" }, h("strong", { text: "The AI model is not available. " }), r.error + " ",
        h("a", { href: "#settings", text: "Open AI settings" })));
      var fb = r.fallback;
      if (fb && (fb.finding || fb.answer || fb.summary)) { out.appendChild(h("section", { class: "sheet" }, h("h3", { text: fb.title || "Rule-based answer instead" }), h("p", { text: String(fb.finding || fb.answer || fb.summary) }), fb.grounding_score != null ? h("p", { class: "small muted", text: "Grounding score: " + fb.grounding_score + ". This answer comes from the built-in rules, not an AI model." }) : null)); }
      return;
    }
    if (r.status === "NO_EVIDENCE") { out.appendChild(h("div", { class: "notice warn", text: r.answer })); return; }
    if (r.status === "MODEL_OUTPUT_INVALID") { out.appendChild(h("div", { class: "notice bad", text: r.error })); return; }

    var kind = r.overall_status === "FULLY_VERIFIED" ? "ok" : r.overall_status === "PARTIALLY_VERIFIED" ? "warn" : "bad";
    var head = h("section", { class: "sheet" }, h("div", { class: "verdict" },
      h("div", null, h("b", { text: r.verified_count + " of " + r.total_claims }), h("div", { class: "muted small", text: "claims proven by an exact quote" })),
      h("div", { class: "notice " + kind, style: "margin:0;flex:1 1 280px" }, r.overall_status === "FULLY_VERIFIED" ? "Every claim below is backed by a quote that exists in your exhibits." :
        r.verified_count ? "Only some claims could be proven. Treat rejected ones as unsupported." : "Nothing the model said could be proven from your exhibits.")));
    out.appendChild(head);

    var cols = h("div", { class: "cols" }); out.appendChild(cols);
    var left = h("section", { class: "sheet" }, h("h3", { text: "Claims" })); var right = h("section", { class: "sheet", "aria-live": "polite" }, h("h3", { text: "Where it appears" }));
    cols.appendChild(left); cols.appendChild(right);
    if (r.answer) left.appendChild(h("p", { class: "small" }, h("strong", { text: "AI summary (not proof): " }), r.answer));

    var excerpt = h("div", { class: "muted", text: "Select a proven claim to see the exact words highlighted inside the exhibit." }); right.appendChild(excerpt);
    var names = {}; state.evidence.forEach(function (e) { names[e.id] = e.filename; });
    var buttons = [];
    r.verified_claims.forEach(function (c, idx) {
      var b = h("button", { class: "claim", type: "button", "aria-pressed": "false" }, h("span", { class: "tent", text: idx + 1 }),
        h("span", null, h("span", { class: "ct", text: c.claim_text }), h("span", { class: "q", text: "“" + c.matched_quote + "”" })));
      b.addEventListener("click", function () {
        buttons.forEach(function (x) { x.setAttribute("aria-pressed", "false"); }); b.setAttribute("aria-pressed", "true");
        showExcerpt(excerpt, c, names[c.evidence_id], idx + 1);
      });
      buttons.push(b); left.appendChild(b);
    });
    r.rejected_claims.forEach(function (c) {
      left.appendChild(h("div", { class: "claim rejected", style: "cursor:default" }, h("span", { class: "cross", "aria-label": "rejected", text: "x" }),
        h("span", null, h("span", { text: c.claim_text }), h("span", { class: "q", text: "“" + (c.attempted_quote || "") + "”" }), h("span", { class: "why", text: c.reason || c.badge }))));
    });
    if (!r.total_claims) left.appendChild(h("p", { class: "muted", text: "The model made no claims. The exhibits may not answer this question." }));
    if (buttons[0]) buttons[0].click();

    if ((r.unresolved_contradictions || []).length || (r.limitations || []).length) {
      var more = h("section", { class: "sheet" }); out.appendChild(more);
      if (r.unresolved_contradictions.length) { more.appendChild(h("h3", { text: "Open contradictions" })); more.appendChild(h("ul", null, r.unresolved_contradictions.map(function (t) { return h("li", { text: t }); }))); }
      if (r.limitations.length) { more.appendChild(h("h3", { text: "Limits of this analysis" })); more.appendChild(h("ul", null, r.limitations.map(function (t) { return h("li", { text: t }); }))); }
    }
    var p = r.provider || {};
    out.appendChild(h("p", { class: "small muted", text: "Model: " + (p.model || "?") + " via " + (p.provider || "?") + (p.is_local ? " (ran on this server; evidence did not leave it)." : " (cloud API: excerpts were sent to a third party).") +
      ((r.context && r.context.exhibits_truncated && r.context.exhibits_truncated.length) ? " Some long exhibits were shortened to fit the model, so claims may be missing." : "") }));
  }

  function showExcerpt(host, c, filename, n) {
    clear(host); host.className = "";
    var span = c.byte_span || {}, ctx = span.surrounding_context || c.matched_quote, q = c.matched_quote;
    host.appendChild(h("p", null, h("span", { class: "tent", text: n }), " ", h("strong", { text: filename || c.evidence_id }), h("span", { class: "muted small", text: "  line " + (span.line_number || "?") + ", bytes " + (span.start_offset != null ? span.start_offset + "-" + span.end_offset : "?") })));
    var pre = h("div", { class: "excerpt" }); var i = ctx.indexOf(q);
    if (i < 0) pre.appendChild(document.createTextNode(ctx)); else { pre.appendChild(document.createTextNode(ctx.slice(0, i))); pre.appendChild(h("mark", { class: "span", text: q })); pre.appendChild(document.createTextNode(ctx.slice(i + q.length))); }
    host.appendChild(pre);
    host.appendChild(h("p", { class: "small muted", style: "margin-top:.6rem", text: "Found by a plain text match against the stored file. The AI did not decide this." }));
  }

  // ---------------------------------------------------------------- integrity
  views.integrity = function () {
    page("Audit log and integrity", "Prove the exhibits and the log have not changed since they arrived.");
    var s = sheet("Check the vault"); var out = h("div"); s.appendChild(out);
    var b1 = h("button", { class: "btn primary", type: "button" }, "Re-verify every exhibit");
    var b2 = h("button", { class: "btn", type: "button" }, "Check the audit log chain");
    s.appendChild(h("div", { class: "actions" }, b1, b2));
    b1.addEventListener("click", function () {
      busy(b1, true, "Verifying"); clear(out);
      api("/api/integrity/verify").then(function (r) {
        out.appendChild(h("div", { class: "notice " + (r.zero_bytes_altered ? "ok" : "bad") }, h("strong", { text: r.zero_bytes_altered ? "No exhibit has changed. " : "An exhibit has changed. " }),
          r.total_exhibits_audited + " exhibits re-hashed with SHA-256 and SHA-3-256.", h("div", { class: "raw small", style: "margin-top:.4rem", text: "Case Merkle root " + r.case_merkle_root })));
      }).catch(function (e) { out.appendChild(h("div", { class: "notice bad", text: e.message })); }).then(function () { busy(b1, false, "Re-verify every exhibit"); });
    });
    b2.addEventListener("click", function () {
      busy(b2, true, "Checking"); clear(out);
      api("/api/audit/verify").then(function (r) {
        out.appendChild(h("div", { class: "notice " + (r.status === "CHAIN_INTACT" ? "ok" : "bad") }, h("strong", { text: r.status === "CHAIN_INTACT" ? "Audit log is intact. " : "Audit log was altered. " }),
          r.entries_checked + " entries checked.", (r.problems || []).length ? h("div", { class: "small", text: JSON.stringify(r.problems.slice(0, 5)) }) : null));
      }).catch(function (e) { out.appendChild(h("div", { class: "notice bad", text: e.message })); }).then(function () { busy(b2, false, "Check the audit log chain"); });
    });

    var mk = sheet("Merkle tree"); var mkOut = h("div"); mk.appendChild(h("p", { class: "small muted", text: "One root hash that commits to every exhibit. If any exhibit changes, the root changes." }));
    var mb = h("button", { class: "btn", type: "button" }, "Show the Merkle root"); mk.appendChild(h("div", { class: "actions" }, mb)); mk.appendChild(mkOut);
    mb.addEventListener("click", function () {
      busy(mb, true, "Building"); clear(mkOut);
      api("/api/merkle").then(function (m) {
        mkOut.appendChild(h("p", { class: "hashrow" }, h("b", { text: "Root" }), h("code", { class: "raw", text: m.case_merkle_root || "" }), copyBtn(m.case_merkle_root || "")));
        mkOut.appendChild(h("p", { class: "small muted", text: (m.leaf_count != null ? m.leaf_count : "") + " exhibits, " + ((m.levels || []).length) + " levels." }));
        (m.levels || []).slice().reverse().forEach(function (lv, i) {
          mkOut.appendChild(h("div", { class: "mlevel" }, h("span", { class: "small muted", text: i === 0 ? "top" : "level " + (m.levels.length - 1 - i) }),
            (Array.isArray(lv) ? lv : []).map(function (x) { return h("code", { class: "raw", title: String(x), text: String(x).slice(0, 10) + "..." }); })));
        });
      }).catch(function (e) { mkOut.appendChild(h("div", { class: "notice bad", text: e.message })); }).then(function () { busy(mb, false, "Show the Merkle root"); });
    });

    var dz = sheet("Court dossier");
    dz.appendChild(h("p", { class: "small muted", text: "One ZIP with the exhibit manifest and hashes, the timeline, the conflicts briefing, the audit log, the Merkle root and an unsigned BSA 63(4) draft." }));
    var db = h("button", { class: "btn primary", type: "button" }, "Download dossier (ZIP)"); dz.appendChild(h("div", { class: "actions" }, db));
    db.addEventListener("click", function () {
      busy(db, true, "Packing"); download("/api/dossier", "chronofact-dossier.zip").then(function () { toast("Dossier downloaded."); }).catch(function (e) { toast(e.message, true); }).then(function () { busy(db, false, "Download dossier (ZIP)"); });
    });

    var c = sheet("Draft BSA Section 63(4) certificate");
    c.appendChild(h("p", { class: "small muted", text: "This is an unsigned draft. The certifying officer and the expert must review and sign it before it can be used." }));
    var f = h("form"); var fields = [["case_no", "Case number"], ["investigator", "Certifying officer"], ["designation", "Designation"], ["agency", "Agency or laboratory"]];
    var prof = store("profile") || {};
    fields.forEach(function (x) { f.appendChild(h("label", { class: "field" }, h("span", { text: x[1] }), h("input", { name: x[0], maxlength: 120, value: prof[x[0]] || "" }))); });
    var gb = h("button", { class: "btn", type: "submit" }, "Download draft"); f.appendChild(gb); c.appendChild(f);
    f.addEventListener("submit", function (e) {
      e.preventDefault(); var qs = new URLSearchParams();
      var save = {}; fields.forEach(function (x) { var v = f.elements[x[0]].value.trim(); if (v) { qs.set(x[0], v); save[x[0]] = v; } }); store("profile", save);
      busy(gb, true, "Preparing");
      api("/api/certificate/bsa63?" + qs.toString()).then(function (j) {
        var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(j, null, 2)], { type: "application/json" }));
        a.download = "BSA63_certificate_DRAFT.json"; a.click(); URL.revokeObjectURL(a.href);
      }).catch(function (er) { toast(er.message, true); }).then(function () { busy(gb, false, "Download draft"); });
    });
    dangerZone();
  };

  views.export = function () {
    clear(main); main.focus({ preventScroll: true });
    var go = h("button", { class: "btn primary", type: "button" }, ms("archive"), "Prepare evidence bundle");
    go.addEventListener("click", function () {
      go.disabled = true; download("/api/dossier", "chronofact-dossier.zip").then(function () { toast("Evidence bundle downloaded."); })
        .catch(function (e) { toast(e.message, true); }).then(function () { go.disabled = false; });
    });
    var rep = h("button", { class: "btn", type: "button" }, ms("print"), "Printable report");
    rep.addEventListener("click", function () {
      var w = window.open("", "_blank");
      fetch("/api/report", { headers: { Authorization: "Bearer " + TOKEN } }).then(function (r) { if (!r.ok) throw new Error("Report failed (" + r.status + ")"); return r.blob(); })
        .then(function (b) { var u = URL.createObjectURL(b); if (w) w.location = u; else toast("Allow pop-ups to see the report.", true); })
        .catch(function (e) { if (w) w.close(); toast(e.message, true); });
    });
    main.appendChild(h("section", { class: "card head" },
      h("div", null, h("div", { class: "row" }, h("h1", { text: "Evidence bundle review" }), h("span", { class: "pill warn", text: "Unsigned draft" })),
        h("p", { class: "small muted", style: "margin:0", text: "Review the draft and supporting records before use. Exporting records does not certify legal admissibility or replace human sign-off." })), h("div", { class: "actions", style: "margin:0" }, rep, go)));
    if (!state.evidence.length) { var e0 = sheet("Nothing to export yet"); e0.appendChild(h("p", { text: "Add exhibits first, then come back to review the bundle." })); e0.appendChild(h("a", { class: "btn", href: "#overview" }, "Go to overview")); return; }
    var split = h("section", { class: "split" }), left = h("div"), right = h("div", { class: "card" });
    split.appendChild(left); split.appendChild(right); main.appendChild(split);
    left.appendChild(h("article", { class: "card" }, h("p", { class: "muted small", html: null }, h("span", { class: "spinner" }), " Preparing the review...")));
    right.appendChild(h("p", { class: "muted small" }, h("span", { class: "spinner" }), " Loading the certificate draft..."));
    Promise.all([api("/api/timeline"), api("/api/audit/verify"), api("/api/certificate/bsa63")]).then(function (r) {
      var tl = (r[0].timeline_events || []).length, au = r[1], cert = r[2], n = state.evidence.length, k = state.issues.length;
      var items = [
        ["ok", "check_circle", "Exhibit fingerprints", "SHA-256 and SHA-3 manifest for " + n + " exhibit" + (n === 1 ? "" : "s"), "manifest.csv"],
        ["ok", "check_circle", "Chronological timeline", tl + " dated event" + (tl === 1 ? "" : "s"), "timeline.csv"],
        [k ? "warn" : "ok", k ? "warning" : "check_circle", "Conflict report", k ? k + " open discrepanc" + (k === 1 ? "y" : "ies") + " to review" : "No conflicts flagged by the rules", "conflicts_briefing.txt"],
        [au.status === "CHAIN_INTACT" ? "ok" : "warn", au.status === "CHAIN_INTACT" ? "check_circle" : "warning", "Tamper-evident audit log", au.entries_checked + " chained actions" + (au.status === "CHAIN_INTACT" ? ", chain intact" : ", CHAIN BROKEN"), "audit_log.csv"],
        ["ok", "check_circle", "Case Merkle root", "One hash that binds every exhibit", "merkle.json"],
        ["na", "description", "BSA Section 63(4) certificate draft", "Unsigned template requiring human completion", "bsa63_certificate_DRAFT.json"]];
      clear(left);
      var list = h("ul", { class: "bundle" }, items.map(function (it) {
        return h("li", null, h("div", { class: "it" }, h("span", { class: "ms " + it[0], "aria-hidden": "true", text: it[1] }), h("div", null, h("b", { text: it[2] }), h("span", { class: "s", text: it[3] }))), h("span", { class: "f", text: it[4] }));
      }));
      left.appendChild(h("article", { class: "card" }, h("div", { class: "head", style: "border-bottom:1px solid var(--outline);padding-bottom:.6rem;margin-bottom:.4rem" }, h("h3", { text: "Bundle contents", style: "border:0;margin:0;padding:0" }), h("span", { class: "pill ok", text: items.length + " files ready" })), list));
      left.appendChild(h("div", { class: "signoff" }, ms("gpp_maybe"), h("div", null, h("b", { text: "Human sign-off required" }),
        h("p", { text: "The certificate is an unsigned draft. A qualified person in lawful control of the device must check every statement and sign before any formal use. Fill in officer details under " }, h("a", { href: "#integrity", text: "Audit log" }), "."))));
      clear(right);
      var pa = cert.part_a || {}, pb = cert.part_b || {};
      right.appendChild(h("div", { class: "head", style: "border-bottom:1px solid var(--outline);padding-bottom:.8rem;margin-bottom:1rem" },
        h("div", null, h("span", { class: "pill warn", text: "Unsigned draft" }), h("h2", { text: "Certificate under Section 63(4), Bharatiya Sakshya Adhiniyam, 2023", style: "margin-top:.4rem" })),
        h("span", { class: "chip", text: "Draft" })));
      var box = h("div", { class: "cert" });
      box.appendChild(h("p", { text: "CASE REFERENCE: " + (cert.case_number || "") }));
      box.appendChild(h("p", { text: pa.statutory_declaration || "" }));
      box.appendChild(h("p", { text: "SHA-256 fingerprints recorded at intake:\n" + (pb.schedule || []).map(function (x) { return "- " + x.filename + " : " + (x.sha256 || "").slice(0, 16) + "..." + (x.sha256 || "").slice(-8); }).join("\n") }));
      box.appendChild(h("p", { text: "Case Merkle root: " + (cert.case_master_merkle_root || "") }));
      box.appendChild(h("div", { class: "sig" }, h("span", { text: "Signature: [UNSIGNED DRAFT]" }), h("span", { text: "Date: [PENDING REVIEW]" })));
      right.appendChild(box);
    }).catch(function (e) { clear(left); clear(right); right.appendChild(h("div", { class: "notice bad", text: e.message })); });
  };

  function newCaseDialog() {
    var old = document.getElementById("newcase-dlg"); if (old) old.remove();
    var t = h("input", { placeholder: "Type RESET", maxlength: 5, "aria-label": "Type RESET to confirm" });
    var go = h("button", { class: "btn danger", type: "button", disabled: true }, "Clear all data");
    var no = h("button", { class: "btn", type: "button" }, "Cancel");
    var box = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": "nc-t" },
      h("h3", { id: "nc-t", text: "Start a new case" }),
      h("p", { text: "This removes every uploaded exhibit, extracted fact, person and conflict from this vault, so you can begin with fresh evidence." }),
      h("p", { class: "small muted", text: "The audit log is not deleted. It keeps one line saying the case was cleared, so the chain of custody stays intact. This cannot be undone. Download your export first if you need it." }),
      h("label", { class: "field" }, h("span", { text: "Type RESET to confirm" }), t),
      h("div", { class: "actions" }, go, no));
    var wrap = h("div", { class: "scrim", id: "newcase-dlg" }, box);
    function close() { wrap.remove(); }
    no.addEventListener("click", close);
    wrap.addEventListener("click", function (e) { if (e.target === wrap) close(); });
    document.addEventListener("keydown", function esc(e) { if (e.key === "Escape") { close(); document.removeEventListener("keydown", esc); } });
    t.addEventListener("input", function () { go.disabled = t.value !== "RESET"; });
    go.addEventListener("click", function () {
      busy(go, true, "Clearing");
      post("/api/reset?confirm=RESET").then(function (r) { close(); toast("Cleared " + r.exhibits_removed + " exhibits. Ready for a new case."); return loadBasics(); })
        .then(function () { location.hash = "#overview"; route(); })
        .catch(function (e) { toast(e.message, true); busy(go, false, "Clear all data"); });
    });
    document.body.appendChild(wrap); t.focus();
  }

  function dangerZone() {
    var d = sheet("Start a new case");
    d.appendChild(h("p", { class: "small", text: "Clears every exhibit, fact and conflict so you can upload a new case. The audit log is kept and records the clearing." }));
    d.appendChild(h("div", { class: "actions" }, h("button", { class: "btn danger", type: "button", onclick: newCaseDialog }, "Clear all data")));
  }

  // ---------------------------------------------------------------- settings (provider & keys)
  views.settings = function () {
    page("AI settings", "Choose which model reads your exhibits. Local models keep evidence on this machine.");
    var s = sheet(); var admin = state.me && state.me.role === "examiner";
    var status = h("div"); s.appendChild(status);
    function showStatus(p) {
      clear(status);
      status.appendChild(h("div", { class: "notice " + (p.ready ? "ok" : "warn") }, h("strong", { text: p.ready ? "Ready: " : "Not ready: " }),
        p.ready ? p.provider + " / " + p.model + (p.is_local ? " (local, evidence stays here)" : " (cloud, evidence is sent to the provider)") : p.not_ready_reason));
    }
    api("/api/ai/status").then(showStatus).catch(function (e) { status.appendChild(h("div", { class: "notice bad", text: e.message })); });
    if (!admin) { s.appendChild(h("p", { class: "muted", text: "Only a lead examiner can change the AI provider." })); return; }

    var sel = h("select", { name: "provider" }, [["ollama", "Ollama (local, private)"], ["anthropic", "Claude API"], ["openai", "OpenAI or compatible"], ["gemini", "Google Gemini API"], ["none", "Off"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var model = h("input", { name: "model", placeholder: "Leave blank for the default model", maxlength: 100 });
    var key = h("input", { name: "api_key", type: "password", autocomplete: "off", placeholder: "Only needed for cloud providers", maxlength: 300 });
    var form = h("form", null, h("label", { class: "field" }, h("span", { text: "Provider" }), sel), h("label", { class: "field" }, h("span", { text: "Model" }), model),
      h("label", { class: "field" }, h("span", { text: "API key" }), key, h("small", { text: "Kept in server memory only. It is never shown again and is lost on restart; set it in the server environment to keep it." })));
    var save = h("button", { class: "btn primary", type: "submit" }, "Save"); var test = h("button", { class: "btn", type: "button" }, "Test connection");
    form.appendChild(h("div", { class: "actions" }, save, test)); s.appendChild(form);
    s.appendChild(h("div", { class: "notice warn", style: "margin-top:1rem", text: "Cloud providers receive excerpts of your exhibits. The server refuses them unless the operator set LLM_ALLOW_CLOUD=true." }));
    form.addEventListener("submit", function (e) {
      e.preventDefault(); busy(save, true, "Saving");
      post("/api/ai/config", { provider: sel.value, model: model.value.trim() || null, api_key: key.value || null })
        .then(function (p) { key.value = ""; showStatus(p); toast("AI provider saved."); }).catch(function (er) { toast(er.message, true); }).then(function () { busy(save, false, "Save"); });
    });
    test.addEventListener("click", function () {
      busy(test, true, "Testing");
      post("/api/ai/ping").then(function (p) { toast(p.reachable ? "The model responded." : p.detail, !p.reachable); }).catch(function (er) { toast(er.message, true); }).then(function () { busy(test, false, "Test connection"); });
    });
  };

  // ---------------------------------------------------------------- boot
  document.getElementById("out").addEventListener("click", signOut);
  [["sz-", -10], ["sz+", 10]].forEach(function (x) {
    var b = document.getElementById(x[0]); if (b) b.addEventListener("click", function () { store("size", Math.max(80, Math.min(150, (store("size") || 100) + x[1]))); applySize(); });
  });
  window.addEventListener("hashchange", route);
  post("/api/auth/verify").then(function (v) {
    if (!v.valid) return signOut();
    state.me = v.user;
    document.getElementById("who").textContent = v.user.name || v.user.username;
    document.getElementById("avatar").textContent = String(v.user.name || v.user.username || "?").trim().slice(0, 2).toUpperCase();
    fetch("/api/auth/config").then(function (r) { return r.json(); }).then(function (c) {
      if (c && c.demo_mode) document.getElementById("vaultnote").textContent = "Encrypted vault, local";
    }).catch(function () {});
    var nb = document.getElementById("newcase"); if (nb) { nb.hidden = false; nb.addEventListener("click", newCaseDialog); }
    document.getElementById("role").textContent = v.user.role === "examiner" ? "Lead examiner" : "Analyst";
    return loadBasics().then(route);
  }).catch(function (e) { main.appendChild(h("div", { class: "notice bad", text: "Could not load the workbench: " + e.message })); });
})();
