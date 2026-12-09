(function () {
  "use strict";
  /* ChronoFact workbench. All server/evidence text is inserted with textContent - never innerHTML. */
  var TOKEN = null;
  try { TOKEN = sessionStorage.getItem("chronofact_auth_token"); } catch (e) {}
  if (!TOKEN) { location.replace("/login"); return; }

  var state = { me: null, evidence: [], issues: [], counts: {} };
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

  // ---------------------------------------------------------------- navigation
  var VIEWS = [
    ["overview", "Overview"], ["evidence", "Evidence"], ["timeline", "Timeline"],
    ["conflicts", "Conflicts"], ["analyst", "AI analyst"], ["integrity", "Integrity"], ["settings", "AI settings"]
  ];
  function renderNav(active) {
    var nav = clear(document.getElementById("nav"));
    VIEWS.forEach(function (v) {
      var count = v[0] === "evidence" ? state.counts.evidence : v[0] === "conflicts" ? state.counts.issues : null;
      nav.appendChild(h("a", { href: "#" + v[0], "aria-current": v[0] === active ? "page" : null }, v[1],
        count != null ? h("span", { class: "count", text: count }) : null));
    });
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
    });
  }

  // ---------------------------------------------------------------- views
  var views = {};

  views.overview = function () {
    page("Case overview", state.evidence.length ? "Here is where the case stands. Run the AI brief for a first read, then check each claim against its exhibit." :
      "This case is empty. Add the exhibits you seized, or load the synthetic sample case to see how ChronoFact works.");
    main.appendChild(h("div", { class: "facts" },
      h("div", null, h("b", { text: state.evidence.length }), h("span", { text: "exhibits in the vault" })),
      h("div", null, h("b", { text: state.issues.length }), h("span", { text: "conflicts flagged by rules" })),
      h("div", { id: "f-ai" }, h("b", { text: "..." }), h("span", { text: "AI analyst" }))));
    api("/api/ai/status").then(function (s) {
      var box = document.getElementById("f-ai"); if (!box) return; clear(box);
      box.appendChild(h("b", { text: s.ready ? (s.is_local ? "Local" : "Cloud") : "Off" }));
      box.appendChild(h("span", { text: s.ready ? s.provider + " / " + s.model : "Not configured" }));
    }).catch(function () {});

    var add = sheet(state.evidence.length ? "Add more evidence" : "Add evidence");
    var input = h("input", { type: "file", multiple: true, class: "sr", id: "file", "aria-label": "Choose exhibit files" });
    var drop = h("div", { class: "drop" }, h("p", { text: "Drop exhibits here (chat exports, e-mails, CSV or log files, up to 50 MB each)." }),
      h("label", { class: "btn", for: "file" }, "Choose files"), input);
    ["dragover", "dragenter"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { upload(e.dataTransfer.files); });
    input.addEventListener("change", function () { upload(input.files); });
    add.appendChild(drop);
    var sample = h("button", { class: "btn quiet", type: "button" }, "Load synthetic sample case");
    sample.addEventListener("click", function () {
      busy(sample, true, "Loading");
      post("/api/load-sample").then(function () { toast("Sample case loaded."); return loadBasics(); }).then(route)
        .catch(function (e) { toast(e.message, true); busy(sample, false, "Load synthetic sample case"); });
    });
    add.appendChild(h("div", { class: "actions" }, sample));

    if (state.evidence.length) {
      var next = sheet("Next step");
      next.appendChild(h("p", { text: "Ask the AI analyst for a case brief. You will only see statements it can prove by quoting your exhibits." }));
      next.appendChild(h("a", { class: "btn primary", href: "#analyst" }, "Open the AI analyst"));
    }
  };

  function upload(files) {
    if (!files || !files.length) return;
    var list = Array.prototype.slice.call(files), ok = 0, dup = 0;
    list.reduce(function (p, f) {
      return p.then(function () {
        var fd = new FormData(); fd.append("file", f);
        return api("/api/upload", { method: "POST", body: fd }).then(function (r) {
          if (r && r.status === "ALREADY_INGESTED") dup++; else ok++;
        }).catch(function (e) { toast(f.name + ": " + e.message, true); });
      });
    }, Promise.resolve()).then(loadBasics).then(function () {
      toast(ok + " added" + (dup ? ", " + dup + " already in the vault" : "") + "."); route();
    });
  }

  views.evidence = function () {
    page("Evidence", "Each exhibit is hashed with SHA-256 and SHA-3-256 when it arrives, then locked in the vault.");
    var s = sheet();
    if (!state.evidence.length) { s.appendChild(h("p", { text: "No exhibits yet. Add some from the overview." })); s.appendChild(h("a", { class: "btn", href: "#overview" }, "Go to overview")); return; }
    var rows = state.evidence.map(function (e) {
      return h("tr", null, h("td", null, h("strong", { text: e.filename }), h("div", { class: "muted small raw", text: e.id })),
        h("td", { text: (e.file_type || "").replace("_", " ").toLowerCase() }), h("td", { text: fmtBytes(e.size_bytes || 0) }),
        h("td", { class: "raw", title: e.sha256, text: shortHash(e.sha256) }),
        h("td", null, h("button", { class: "btn quiet", type: "button", onclick: function () { inspect(e, s); } }, "Inspect")));
    });
    s.appendChild(h("div", { class: "tbl-wrap" }, h("table", null,
      h("thead", null, h("tr", null, ["Exhibit", "Type", "Size", "SHA-256", ""].map(function (t) { return h("th", { text: t }); }))), h("tbody", null, rows))));
    s.appendChild(h("div", { id: "inspect" }));
  };
  function inspect(e, host) {
    var box = clear(document.getElementById("inspect")); box.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Re-reading the exhibit..."));
    api("/api/evidence/" + encodeURIComponent(e.id) + "/inspect").then(function (r) {
      clear(box);
      box.appendChild(h("div", { class: "notice " + (r.hash_matches_ledger && !r.total_anomalies ? "ok" : "warn") },
        h("strong", { text: r.hash_matches_ledger ? "Matches the hash recorded on arrival. " : "Does NOT match the recorded hash. " }),
        r.total_anomalies ? r.total_anomalies + " structural anomalies found." : "No structural anomalies found.",
        h("div", { class: "small muted", text: "Integrity score " + r.integrity_score + "/100. First bytes: " + r.magic_bytes_hex + ". " + r.magic_description })));
      (r.anomalies || []).slice(0, 8).forEach(function (a) {
        box.appendChild(h("p", { class: "small" }, h("span", { class: "tag " + a.severity, text: a.severity }), " ", h("strong", { text: a.title }), " - ", a.explanation));
      });
    }).catch(function (err) { clear(box); box.appendChild(h("div", { class: "notice bad", text: err.message })); });
  }

  views.timeline = function () {
    page("Timeline", "Every dated fact from every exhibit, in order. Times are shown in IST.");
    var s = sheet(); s.appendChild(h("p", { class: "muted" }, h("span", { class: "spinner" }), " Building timeline..."));
    api("/api/timeline").then(function (r) {
      clear(s);
      var ev = (r.timeline_events || []).slice().sort(function (a, b) { return String(a.t_min).localeCompare(String(b.t_min)); });
      if (!ev.length) { s.appendChild(h("p", { text: "No dated facts yet. Add exhibits to build a timeline." })); return; }
      var names = {}; state.evidence.forEach(function (e) { names[e.id] = e.filename; });
      var ol = h("ol", { class: "timeline" });
      ev.forEach(function (e) {
        ol.appendChild(h("li", null, h("time", { text: e.t_min_display_ist || e.t_min }),
          h("span", { class: "meta", text: [e.actor && e.actor !== "Unknown" ? e.actor : null, (e.fact_type || "").replace(/_/g, " ").toLowerCase(), names[e.evidence_id], e.uncertainty_label].filter(Boolean).join(", ") }),
          (e.content || e.raw_text) ? h("blockquote", { text: e.content || e.raw_text }) : null));
      });
      s.appendChild(ol);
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
    s.appendChild(form); s.appendChild(h("div", { class: "actions" }, brief));
    var out = h("div", { id: "ai-out" }); main.appendChild(out);

    function run(path, body, btn, label) {
      busy(btn, true, "Analysing"); clear(out);
      out.appendChild(h("div", { class: "notice" }, h("span", { class: "spinner" }), " Reading the exhibits and checking every quote. Local models can take a minute."));
      post(path, body).then(function (r) { renderAI(out, r); }).catch(function (e) { clear(out); out.appendChild(h("div", { class: "notice bad", text: e.message })); })
        .then(function () { busy(btn, false, label); });
    }
    form.addEventListener("submit", function (e) { e.preventDefault(); if (q.value.trim().length >= 3) run("/api/ai/ask", { question: q.value.trim() }, askBtn, "Ask"); });
    brief.addEventListener("click", function () { run("/api/ai/solve", null, brief, "Write a case brief"); });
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
    page("Integrity", "Prove the exhibits and the log have not changed since they arrived.");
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

    var c = sheet("Draft BSA Section 63(4) certificate");
    c.appendChild(h("p", { class: "small muted", text: "This is an unsigned draft. The certifying officer and the expert must review and sign it before it can be used." }));
    var f = h("form"); var fields = [["case_no", "Case number"], ["investigator", "Certifying officer"], ["designation", "Designation"], ["agency", "Agency or laboratory"]];
    fields.forEach(function (x) { f.appendChild(h("label", { class: "field" }, h("span", { text: x[1] }), h("input", { name: x[0], maxlength: 120 }))); });
    var gb = h("button", { class: "btn", type: "submit" }, "Download draft"); f.appendChild(gb); c.appendChild(f);
    f.addEventListener("submit", function (e) {
      e.preventDefault(); var qs = new URLSearchParams();
      fields.forEach(function (x) { var v = f.elements[x[0]].value.trim(); if (v) qs.set(x[0], v); });
      busy(gb, true, "Preparing");
      api("/api/certificate/bsa63?" + qs.toString()).then(function (j) {
        var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(j, null, 2)], { type: "application/json" }));
        a.download = "BSA63_certificate_DRAFT.json"; a.click(); URL.revokeObjectURL(a.href);
      }).catch(function (er) { toast(er.message, true); }).then(function () { busy(gb, false, "Download draft"); });
    });
  };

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
  window.addEventListener("hashchange", route);
  post("/api/auth/verify").then(function (v) {
    if (!v.valid) return signOut();
    state.me = v.user;
    document.getElementById("who").textContent = v.user.name || v.user.username;
    document.getElementById("role").textContent = v.user.role === "examiner" ? "Lead examiner" : "Analyst";
    return loadBasics().then(route);
  }).catch(function (e) { main.appendChild(h("div", { class: "notice bad", text: "Could not load the workbench: " + e.message })); });
})();
