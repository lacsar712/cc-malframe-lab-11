/* 畸形字节流台 · 校验和核验（跨步锁同锁页） */
(function () {
  const api = "/api/checksums";
  const title = "校验和核验";

  async function refresh() {
    const [rows, guard] = await Promise.all([MF.get(api), MF.loadGuard(true)]);
    const items = rows.items || [];
    const tableEl = document.getElementById("data-table");
    if (!items.length) {
      tableEl.innerHTML = '<p class="muted">暂无数据</p>';
    } else {
      const head = ["id", "status", "chk_no", "arc_no", "跨步锁"];
      const body = items.map((r) => "<tr>" +
        "<td>" + (r.id ?? "") + "</td>" +
        "<td>" + MF.chipForStatus(r.status) + "</td>" +
        "<td>" + MF.esc(r.chk_no) + "</td>" +
        "<td>" + MF.esc(r.arc_no) + "</td>" +
        // 坏头徽与可核徽互斥：只渲染服务端单一结论
        "<td>" + MF.guardBadgeHtml("checksums", r.chk_no) + "</td>" +
        "</tr>").join("");
      tableEl.innerHTML = "<table><thead><tr>" + head.map((k) => "<th>" + k + "</th>").join("") +
        "</tr></thead><tbody>" + body + "</tbody></table>";
    }
    const sum = await MF.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await MF.renderGuardPanel(document.getElementById("guard-panel"), "checksums", "校验附页");
    renderBanner(guard);
  }

  function renderBanner(guard) {
    const el = document.getElementById("guard-banner");
    const info = guard.reconcile.pages.checksums || { red: false };
    el.className = "guard-banner " + (info.red ? "locked" : "open");
    el.innerHTML = info.red
      ? '<span class="chip guard-bad">跨步锁 · 坏头影子摘要拦截中</span><span class="muted">坏头徽与可核徽禁并写；本页 ' +
        info.items.length + ' 键被锁</span>'
      : '<span class="chip guard-ok">跨步锁 · 无坏头影子键</span><span class="muted">走完中游的现行键可推进</span>';
  }

  function bindFormLock() {
    const arcInput = document.getElementById("arc-input");
    const form = document.getElementById("action-form");
    const sync = async () => {
      const arc = arcInput.value.trim();
      if (!arc) {
        form.classList.remove("locked-form");
        form.dataset.guardCode = "";
        return;
      }
      try {
        const v = await MF.get("/api/gate/verdict?kind=arc&key=" + encodeURIComponent(arc));
        if (v.verdict === "blocked") {
          form.classList.add("locked-form");
          form.dataset.guardCode = v.code || "MAG_GUARD_BAD_HEAD";
          MF.flash({ message: "核验拒因：" + (v.code || "MAG_GUARD_BAD_HEAD") + " · " + (v.reason || "") }, true);
        } else {
          form.classList.remove("locked-form");
          form.dataset.guardCode = "";
        }
      } catch (_) { /* 写口后端仍硬拦，界面预判失败不放开锁语义 */ }
    };
    arcInput.addEventListener("change", sync);
    arcInput.addEventListener("blur", sync);
  }

  function bind() {
    MF.wireChrome();
    bindFormLock();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => MF.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      const form = e.target;
      if (form.dataset.guardCode) {
        MF.flash({ message: "跨步锁拦截：" + form.dataset.guardCode + "，坏头未走完中游禁止开校验" }, true);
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

    const bp = document.getElementById("btn-probe");
    if (bp) bp.onclick = async () => {
      try {
        const hex = document.getElementById("probe-hex").value.trim();
        const out = await MF.post("/api/codec/checksum", { hex });
        document.getElementById("probe-out").textContent = JSON.stringify(out, null, 2);
        const ind = document.getElementById("replay-indicator");
        if (out.code === "MAG_GUARD_BAD_HEAD") {
          ind.className = "replay-indicator";
          ind.dataset.stable = "1";
          ind.innerHTML = '<span class="chip guard-bad">坏头闸拦截</span> <code class="reason-code">' + out.code + "</code>";
        }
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
