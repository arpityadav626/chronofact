(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var msg = $("msg");

  function show(text, kind) {
    msg.hidden = false; msg.className = "notice " + (kind || "bad"); msg.textContent = text;
  }
  function done(token, user) {
    try {
      sessionStorage.setItem("chronofact_auth_token", token);
      sessionStorage.setItem("chronofact_auth_user", user || "");
      sessionStorage.removeItem("chronofact_demo_mode");
    } catch (e) { show("This browser blocks session storage, so sign-in cannot continue."); return; }
    location.replace("/workbench");
  }

  fetch("/api/auth/config").then(function (r) { return r.json(); }).then(function (cfg) {
    var anyMethod = false;
    if (cfg.password_login) {
      anyMethod = true; $("pw").hidden = false;
    }
    if (cfg.google_client_id) {
      anyMethod = true; $("g-wrap").hidden = false;
      if (cfg.password_login) $("or").hidden = false;
      var s = document.createElement("script");
      s.src = "https://accounts.google.com/gsi/client"; s.async = true;
      s.onload = function () {
        google.accounts.id.initialize({
          client_id: cfg.google_client_id,
          callback: function (resp) {
            fetch("/api/auth/google", { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ credential: resp.credential }) })
              .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
              .then(function (x) {
                if (!x.ok) return show(x.j.detail || "Google sign-in failed.");
                fetch("/api/auth/verify", { method: "POST", headers: { Authorization: "Bearer " + x.j.access_token } })
                  .then(function (r) { return r.json(); })
                  .then(function (v) { done(x.j.access_token, v.user && v.user.username); });
              }).catch(function () { show("Could not reach the server."); });
          }
        });
        google.accounts.id.renderButton($("g-btn"), { theme: "outline", size: "large", text: "signin_with", width: 340 });
      };
      s.onerror = function () { show("Google sign-in could not load. Check your connection."); };
      document.head.appendChild(s);
    }
    if (!anyMethod) show("No sign-in method is configured. Set GOOGLE_CLIENT_ID or enable password sign-in on the server.", "warn");
    if (cfg.demo_mode) $("fine").textContent = "Demo mode is on: this server uses public demo accounts and synthetic data only. Never expose it to a network.";
  }).catch(function () { show("Cannot reach the ChronoFact server."); });

  $("pw").addEventListener("submit", function (e) {
    e.preventDefault();
    var btn = $("go"); btn.disabled = true; msg.hidden = true;
    var fd = new FormData(e.target);
    fetch("/api/auth/login", { method: "POST", body: fd })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        if (!x.ok) { btn.disabled = false; return show(typeof x.j.detail === "string" ? x.j.detail : "Sign-in failed."); }
        done(x.j.access_token, fd.get("username"));
      }).catch(function () { btn.disabled = false; show("Could not reach the server."); });
  });

  try { if (sessionStorage.getItem("chronofact_auth_token")) {
    fetch("/api/auth/verify", { method: "POST", headers: { Authorization: "Bearer " + sessionStorage.getItem("chronofact_auth_token") } })
      .then(function (r) { return r.json(); }).then(function (v) { if (v.valid) location.replace("/workbench"); });
  } } catch (e) {}
})();
