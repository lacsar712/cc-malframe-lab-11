/* 畸形字节流台 · 样本入库（入库工作台 · 跨步锁同锁页） */
(function () {
  const api = "/api/samples";
  const title = "样本入库";

  async function refresh() {
    const [rows, guard] = await Promise.all([MF.get(api), MF.loadGuard(true)]);
    const items = rows.items || [];
    const tableEl = document.getElementById("data-table");
    if (!items.length) {
      tableEl.innerHTML = '<p class="muted">暂无数据</p>';
    } else {
      const head = ["id", "status", "sample_tag", "blob_kind", "跨步锁"];
      const body = items.map((r) => "<tr>" +
        "<td>" + (r.id ?? "") + "</td>" +
        "<td>" + MF.chipForStatus(r.status) + "</td>" +
        "<td>" + MF.esc(r.sample_tag) + "</td>" +
        "<td>" + MF.esc(r.blob_kind) + "</td>" +
        // 坏头徽与可核徽互斥：服务端给单一结论
        "<td>" + MF.guardBadgeHtml("samples", r.sample_tag) + "</td>" +
        "</tr>").join("");
      tableEl.innerHTML = "<table><thead><tr>" + head.map((k) => "<th>" + k + "</th>").join("") +
        "</tr></thead><tbody>" + body + "</tbody></table>";
    }
    const sum = await MF.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await MF.renderGuardPanel(document.getElementById("guard-panel"), "samples", "入库工作台");
    const el = document.getElementById("guard-banner");
    const info = guard.reconcile.pages.samples || { red: false, items: [] };
    el.className = "guard-banner " + (info.red ? "locked" : "open");
    el.innerHTML = info.red
      ? '<span class="chip guard-bad">跨步锁 · 坏头样本禁翻绿</span><span class="muted">' +
        info.items.length + ' 个坏头键未走完中游（帧/解压/归档），现行灯锁闭合</span>'
      : '<span class="chip guard-ok">跨步锁 · 账实一致</span><span class="muted">无坏头影子键</span>';
  }

  function bind() {
    MF.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => MF.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await MF.post(api, body);
        MF.flash(title + "已写入", false);
        e.target.reset();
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
