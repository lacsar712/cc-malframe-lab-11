/* 畸形字节流台 · 对抗报告（报告策略队列 · 跨步锁同锁页） */
(function () {
  const api = "/api/reports";
  const title = "对抗报告";

  async function refresh() {
    const [rows, guard] = await Promise.all([MF.get(api), MF.loadGuard(true)]);
    const items = rows.items || [];
    const tableEl = document.getElementById("data-table");
    if (!items.length) {
      tableEl.innerHTML = '<p class="muted">暂无数据</p>';
    } else {
      const head = ["id", "status", "rpt_no", "chk_no", "跨步锁"];
      const body = items.map((r) => "<tr>" +
        "<td>" + (r.id ?? "") + "</td>" +
        "<td>" + MF.chipForStatus(r.status) + "</td>" +
        "<td>" + MF.esc(r.rpt_no) + "</td>" +
        "<td>" + MF.esc(r.chk_no) + "</td>" +
        // 坏头徽与可核徽互斥
        "<td>" + MF.guardBadgeHtml("reports", r.rpt_no) + "</td>" +
        "</tr>").join("");
      tableEl.innerHTML = "<table><thead><tr>" + head.map((k) => "<th>" + k + "</th>").join("") +
        "</tr></thead><tbody>" + body + "</tbody></table>";
    }
    const sum = await MF.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await MF.renderGuardPanel(document.getElementById("guard-panel"), "reports", "报告策略队列");
    const el = document.getElementById("guard-banner");
    const info = guard.reconcile.pages.reports || { red: false, items: [] };
    el.className = "guard-banner " + (info.red ? "locked" : "open");
    el.innerHTML = info.red
      ? '<span class="chip guard-bad">跨步锁 · 假绿拦截中</span><span class="muted">' +
        info.items.length + ' 条报告引用坏头/断链核验，禁止对账成可出报</span>'
      : '<span class="chip guard-ok">跨步锁 · 队列可推进</span><span class="muted">在报键均有干净中游依据</span>';
  }

  function bindFormLock() {
    const chkInput = document.getElementById("chk-input");
    const form = document.getElementById("action-form");
    const sync = async () => {
      const chk = chkInput.value.trim();
      if (!chk) {
        form.classList.remove("locked-form");
        form.dataset.guardCode = "";
        return;
      }
      try {
        const v = await MF.get("/api/gate/verdict?kind=chk&key=" + encodeURIComponent(chk));
        if (v.verdict === "blocked") {
          form.classList.add("locked-form");
          form.dataset.guardCode = v.code || "MAG_GUARD_BAD_HEAD";
          MF.flash({ message: "核验拒因：" + (v.code || "MAG_GUARD_BAD_HEAD") + " · " + (v.reason || "") }, true);
        } else {
          form.classList.remove("locked-form");
          form.dataset.guardCode = "";
        }
      } catch (_) { /* 后端写口硬拦兜底 */ }
    };
    chkInput.addEventListener("change", sync);
    chkInput.addEventListener("blur", sync);
    form.addEventListener("submit", (e) => {
      if (form.dataset.guardCode) {
        e.preventDefault();
        MF.flash({ message: "跨步锁拦截：" + form.dataset.guardCode + "，不得出报" }, true);
      }
    });
  }

  function bind() {
    MF.wireChrome();
    bindFormLock();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => MF.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      const form = e.target;
      if (form.dataset.guardCode) {
        MF.flash({ message: "跨步锁拦截：" + form.dataset.guardCode }, true);
        return;
      }
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await MF.post(api, body);
        MF.flash(title + "已写入（跨步闸通过）", false);
        e.target.reset();
        form.classList.remove("locked-form");
        await refresh();
      } catch (ex) { MF.flash(ex, true); await refresh(); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await MF.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        MF.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { MF.flash(ex, true); }
    };
    const br = document.getElementById("btn-replay");
    if (br) br.onclick = async () => {
      try {
        const hex = document.getElementById("probe-hex").value.trim();
        const rep = await MF.renderReplay(
          document.getElementById("probe-out"),
          document.getElementById("replay-indicator"),
          { hex }
        );
        if (rep.stable !== true) MF.flash({ message: "流式复现失败：拒因码不稳定" }, true);
      } catch (ex) { MF.flash(ex, true); }
    };
  }

  function start() {
    bind();
    setTimeout(async () => {
      try { await MF.boot(title); await refresh(); }
      catch (e) { MF.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
