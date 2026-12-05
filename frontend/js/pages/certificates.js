/* 罐头杀菌釜台 · 出库合格单
 * cr_f15 切口：F0累计 / 商检抽样 / 保温试验 三项未齐禁签发。
 * 列表读拒因、联读逐项打勾、已签发册与缺项关闸册分屏只读。 */
(function () {
  const api = "/api/certificates";
  const title = "出库合格单";
  const STORY_BATCH = "CAN-班章06";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function canWrite() {
    return !CR.user || CR.user.role === "dispatcher";
  }

  async function runCross(pile) {
    const out = await CR.get("/api/gate/snapshot?batch_no=" + encodeURIComponent(pile));
    const pre = document.getElementById("cross-out");
    if (pre) pre.textContent = JSON.stringify(out, null, 2);
    const readyBox = document.getElementById("readiness-box");
    if (readyBox) CR.renderReadiness(readyBox, out.readiness);
    const triadBox = document.getElementById("triad-box");
    if (triadBox) CR.renderTriad(triadBox, out.triad);
    return out;
  }

  function renderCertTable(rows) {
    const el = document.getElementById("data-table");
    if (!el) return;
    if (!rows || !rows.length) {
      el.innerHTML = '<p class="muted">暂无数据</p>';
      return;
    }
    const writable = canWrite();
    const head = ["id", "合格单号", "批号", "F0引用", "状态/角标", "拒因（三项门）", "操作"];
    el.innerHTML =
      "<table><thead><tr>" + head.map(function (h) { return "<th>" + h + "</th>"; }).join("") +
      "</tr></thead><tbody>" +
      rows.map(function (r) {
        const issued = r.status === "已签发";
        const badge = r.reject_reason
          ? CR.cornerBadge("缺项拒签")
          : issued
            ? CR.cornerBadge("已签发", true)
            : CR.cornerBadge("草稿", true);
        const reason = r.reject_reason
          ? '<div class="reject-reason-cell">' + esc(r.reject_reason) + "</div>"
          : '<span class="muted">—</span>';
        const btn = issued
          ? '<button type="button" class="btn-seal" disabled>已盖签章</button>'
          : '<button type="button" class="btn-seal" data-sign-id="' + r.id + '"' + (writable ? "" : " disabled") + ">点签发</button>";
        return "<tr>" +
          "<td>" + (r.id ?? "") + "</td>" +
          "<td>" + esc(r.cert_no ?? "") + "</td>" +
          "<td>" + esc(r.batch_no ?? "") + "</td>" +
          "<td>" + esc(r.f0_ref ?? "") + "</td>" +
          '<td><span class="chip ' + (issued ? "ok" : "warn") + '">' + esc(r.status ?? "") + "</span> " + badge + "</td>" +
          "<td>" + reason + "</td>" +
          "<td>" + btn + "</td>" +
          "</tr>";
      }).join("") + "</tbody></table>";

    el.querySelectorAll("button[data-sign-id]").forEach(function (btn) {
      btn.onclick = function () { signCert(Number(btn.dataset.signId), btn); };
    });
  }

  async function signCert(id, btn) {
    const row = (window.__certRows || []).find(function (r) { return Number(r.id) === id; });
    const batch = row ? row.batch_no : "";
    if (btn) { btn.disabled = true; btn.textContent = "盖签中…"; }
    try {
      const out = await CR.post(api + "/" + id + "/sign", {});
      CR.flash("合格单 " + out.item.cert_no + " 已盖签章（F0商检保温三项齐套）", false);
    } catch (ex) {
      // 后端已把拒因写在合格单条；刷新列表即可读到拒因与缺项角标。
      CR.flash(ex, true);
    }
    await refresh();
    if (batch) {
      const input = document.getElementById("cross-batch");
      if (input && input.value.trim() === batch) {
        runCross(batch).catch(function (e) { CR.flash(e, true); });
      }
    }
  }

  async function refreshBook() {
    const issuedBox = document.getElementById("issued-book-box");
    const blockedBox = document.getElementById("blocked-book-box");
    try {
      const book = await CR.get("/api/gate/issue-book");
      const ic = document.getElementById("issued-count");
      const bc = document.getElementById("blocked-count");
      if (ic) ic.textContent = String(book.counts.issued || 0);
      if (bc) bc.textContent = String(book.counts.blocked || 0);

      if (issuedBox) {
        issuedBox.innerHTML = (book.issued || []).length
          ? book.issued.map(function (r) {
              return '<div class="book-row"><span><b>' + esc(r.cert_no) + "</b> · " + esc(r.batch_no) +
                '<br><span class="book-missing">' + esc(r.actor || "") + " · " + esc(r.updated_at || "") + "</span></span>" +
                '<span class="chip ok">已签发</span></div>';
            }).join("")
          : '<p class="muted">暂无已签发册</p>';
      }

      if (blockedBox) {
        blockedBox.innerHTML = (book.blocked || []).length
          ? book.blocked.map(function (t) {
              return '<div class="book-row"><span><b>' + esc(t.batch_no) + "</b>" +
                '<br><span class="book-missing">缺：' + esc((t.missing_titles || []).join("、") || "三项形态") + "</span></span>" +
                '<span>' + CR.cornerBadge("缺项") +
                ' <button type="button" class="btn-mini" data-cross-batch="' + esc(t.batch_no) + '">联查</button></span></div>';
            }).join("")
          : '<p class="muted">无缺项批</p>';
        blockedBox.querySelectorAll("button[data-cross-batch]").forEach(function (b) {
          b.onclick = function () {
            const v = b.dataset.crossBatch;
            const input = document.getElementById("cross-batch");
            if (input) input.value = v;
            runCross(v).catch(function (e) { CR.flash(e, true); });
            const triadBox = document.getElementById("triad-box");
            if (triadBox && triadBox.scrollIntoView) triadBox.scrollIntoView({ behavior: "smooth", block: "center" });
          };
        });
      }
    } catch (e) {
      if (issuedBox) issuedBox.textContent = "签发簿读取失败：" + (e.message || e);
      if (blockedBox) blockedBox.textContent = "缺项关闸册读取失败：" + (e.message || e);
    }
  }

  async function refresh() {
    const data = await CR.get(api);
    window.__certRows = data.items || [];
    renderCertTable(window.__certRows);
    const sum = await CR.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await refreshBook();
  }

  function bind() {
    CR.wireChrome();
    document.getElementById("btn-refresh").onclick = function () {
      refresh().catch(function (e) { CR.flash(e, true); });
    };
    document.getElementById("action-form").onsubmit = async function (e) {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach(function (v, k) { body[k] = v; });
        await CR.post(api, body);
        CR.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) {
        CR.flash(ex, true);
        await refresh().catch(function () {});
      }
    };
    document.getElementById("btn-cross").onclick = async function () {
      try {
        const pile = document.getElementById("cross-batch").value.trim();
        if (!pile) { CR.flash("请填写装罐批号", true); return; }
        await runCross(pile);
      } catch (ex) {
        CR.flash(ex, true);
      }
    };
  }

  function start() {
    bind();
    setTimeout(async function () {
      try {
        await CR.boot(title);
        await refresh();
        const input = document.getElementById("cross-batch");
        if (input && !input.value.trim()) {
          input.value = STORY_BATCH;
          await runCross(STORY_BATCH);
        }
      } catch (e) {
        CR.flash(e, true);
      }
    }, 50);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
