window.MF = {
  tokenKey: "malframe_token",
  getToken() { try { return sessionStorage.getItem(this.tokenKey) || ""; } catch (_) { return ""; } },
  setToken(token) {
    try {
      if (token) sessionStorage.setItem(this.tokenKey, token);
      else sessionStorage.removeItem(this.tokenKey);
    } catch (_) {}
  },
  headers(extra) {
    const h = Object.assign({}, extra || {});
    const token = this.getToken();
    if (token) h["X-Malframe-Token"] = token;
    return h;
  },
  wireChrome() {
    const btn = document.getElementById("btn-logout");
    if (btn && !btn.dataset.bound) {
      btn.dataset.bound = "1";
      btn.onclick = async () => {
        try { await this.post("/api/logout", {}); } catch (_) {}
        this.setToken("");
        location.href = "/login";
      };
    }
    document.querySelectorAll("nav.mf-bottom a").forEach((a) => {
      if (location.pathname.endsWith(a.getAttribute("href"))) a.classList.add("active");
    });
  },
  chipForStatus(st) {
    const s = String(st || "");
    if (["失败", "截断", "坏魔数", "越界"].some((x) => s.includes(x))) return '<span class="chip warn">' + s + "</span>";
    if (["正式", "已签发", "已完成"].some((x) => s.includes(x))) return '<span class="chip ok">' + s + "</span>";
    return '<span class="chip">' + s + "</span>";
  },
  // ---- 跨步锁：坏头徽与可核徽互斥，同一键只渲染服务端给出的单一结论 ----
  guardCache: null,
  guardPromise: null,
  async loadGuard(force) {
    if (this.guardCache && !force) return this.guardCache;
    if (this.guardPromise && !force) return this.guardPromise;
    this.guardPromise = this.get("/api/gate/guard").then((d) => { this.guardCache = d; return d; });
    return this.guardPromise;
  },
  guardBadgeHtml(page, key) {
    const g = this.guardCache && this.guardCache.guard;
    const v = g && g[page] ? g[page][key] : null;
    if (!v) return '<span class="chip muted-chip">未核</span>';
    if (v.verdict === "blocked") {
      return '<span class="chip guard-bad" title="' + this.esc(v.reason) + '">坏头 · ' + this.esc(v.code) + "</span>";
    }
    return '<span class="chip guard-ok" title="' + this.esc(v.reason) + '">可核</span>';
  },
  guardVerdict(page, key) {
    const g = this.guardCache && this.guardCache.guard;
    return g && g[page] ? g[page][key] || null : null;
  },
  esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  },
  async renderGuardPanel(el, page, pageTitle) {
    if (!el) return;
    const data = await this.loadGuard(true);
    const rec = data.reconcile;
    const info = rec.pages[page] || { red: false, items: [] };
    const led = rec.consistent && !info.red;
    const rows = (info.items || []).map((it) =>
      '<li><span class="chip guard-bad">坏头</span> <b>' + this.esc(it.key) + "</b> " +
      '<code class="reason-code">' + this.esc(it.code) + "</code><br/><span class=\"muted\">" + this.esc(it.reason) + "</span></li>"
    ).join("");
    el.innerHTML =
      '<div class="guard-head ' + (led ? "is-ok" : "is-bad") + '">' +
      '<span class="chip ' + (led ? "guard-ok" : "guard-bad") + '">跨步锁 · ' + (led ? "账实一致" : "红灯") + "</span>" +
      "<span>" + this.esc(pageTitle) + " · " + this.esc(rec.rule) + "</span></div>" +
      '<div class="ledger-row">' + Object.entries(rec.ledgers).map(([k, v]) =>
        "<span class=\"ledger-pill\">" + k + ": " + JSON.stringify(v) + "</span>").join("") + "</div>" +
      (info.red ? '<ul class="guard-list">' + rows + "</ul>" : '<p class="muted">本页无坏头影子键，可推进现行灯。</p>');
  },
  renderReplay(outEl, indicatorEl, payload) {
    return this.post("/api/gate/replay", payload).then((rep) => {
      const stable = rep.stable === true;
      if (indicatorEl) {
        indicatorEl.innerHTML = stable
          ? '<span class="chip guard-ok">流式复现 · 拒因稳定</span> <code class="reason-code">' + this.esc(rep.code || "") + "</code>"
          : '<span class="chip guard-bad">流式复现失败 · 拒因不稳定</span>';
        indicatorEl.dataset.stable = stable ? "1" : "0";
      }
      if (outEl) {
        const runs = (rep.runs || []).map((r) => ({
          mode: r.mode, seen_bytes: r.seen_bytes,
          status: r.result.status, code: r.result.code || "", reason: r.result.reason || "",
        }));
        outEl.textContent = JSON.stringify({
          overall: rep.status, stable: rep.stable, reason_codes: rep.reason_codes || [rep.code],
          runs, full_check: rep.full_check || null,
        }, null, 2);
      }
      return rep;
    });
  },
  async boot(title) {
    this.wireChrome();
    let me = null;
    try { me = await this.get("/api/me"); } catch (_) { me = null; }
    if (!me || !me.user) { location.href = "/login"; return; }
    const banner = document.getElementById("session-banner");
    if (banner) banner.textContent = me.user.username + " · " + me.user.role + (title ? " · " + title : "");
    if (me.user.role !== "dispatcher") {
      document.querySelectorAll("[data-write-only]").forEach((el) => {
        el.style.opacity = .5;
        el.querySelectorAll("input,button,select,textarea").forEach(i => i.disabled = true);
      });
    }
    this.renderChainHint();
  },
  renderChainHint() {
    const box = document.getElementById("triage-hint");
    if (!box) return;
    this.get("/api/gate/triage").then((data) => {
      if (!data.items || !data.items.length) {
        box.innerHTML = '<span class="chip ok">当前无阻断提示</span>';
        return;
      }
      box.innerHTML = "<p class=\"muted\">共 " + data.count + " 条</p><ul>" +
        data.items.slice(0, 12).map(i => "<li>" + this.chipForStatus(i.kind) + " " + i.ref + " · " + i.text + "</li>").join("") +
        "</ul>";
    }).catch((e) => { box.textContent = e.message || String(e); });
  },
  renderReadiness(el, readiness) {
    if (!el || !readiness) return;
    el.innerHTML = "<p>" + (readiness.summary_zh || "") + "</p>" + (readiness.checks || []).map(c =>
      '<div class="chip ' + (c.ok ? "ok" : "warn") + '">' + c.title + ": " + (c.ok ? "可继续" : "阻断") + '</div> <span class="muted">' + c.detail + "</span><br/>"
    ).join("");
  },
  async get(url) {
    const r = await fetch(url, { credentials: "same-origin", headers: this.headers() });
    if (r.status === 401) { this.setToken(""); location.href = "/login"; throw new Error("未登录"); }
    return r.json();
  },
  async post(url, body) {
    const r = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(body || {})
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || data.reason || ("HTTP " + r.status));
    return data;
  },
  async api(method, url, body) {
    if (method === "GET") return this.get(url);
    const data = await this.post(url, body);
    if (data.token) this.setToken(data.token);
    return data;
  },
  renderTable(el, rows, prefer) {
    if (!el) return;
    if (!rows || !rows.length) { el.innerHTML = "<p class=\"muted\">暂无数据</p>"; return; }
    const keys = prefer && prefer.length ? [...new Set([...prefer, ...Object.keys(rows[0])])] : Object.keys(rows[0]);
    el.innerHTML = "<table><thead><tr>" + keys.map(k => "<th>" + k + "</th>").join("") + "</tr></thead><tbody>" +
      rows.map(r => "<tr>" + keys.map(k => {
        if (k === "status") return "<td>" + MF.chipForStatus(r[k]) + "</td>";
        return "<td>" + (r[k] ?? "") + "</td>";
      }).join("") + "</tr>").join("") + "</tbody></table>";
  },
  flash(msg, err) {
    const bar = document.getElementById("flash-bar");
    if (!bar) { alert(msg); return; }
    bar.classList.remove("hidden");
    bar.classList.toggle("err", !!err);
    bar.textContent = String(msg && msg.message ? msg.message : msg);
  }
};
MF.wireChrome();
