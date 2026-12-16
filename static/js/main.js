/* 交互增强：移动端导航、论文筛选/搜索、年份分组显示 */
(function () {
  "use strict";

  var isEn = (document.documentElement.lang || "zh").toLowerCase().indexOf("en") === 0;

  var toggle = document.querySelector(".nav-toggle");
  var nav = document.getElementById("nav-list");
  if (toggle && nav) {
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    nav.addEventListener("click", function (e) {
      if (e.target.tagName === "A") {
        nav.classList.remove("open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }

  // 导航滚动阴影 + 回到顶部按钮（所有页面生效，置于论文筛选的提前 return 之前）
  var header = document.querySelector(".site-header");
  var toTop = document.createElement("button");
  toTop.className = "to-top";
  toTop.type = "button";
  toTop.setAttribute("aria-label", isEn ? "Back to top" : "回到顶部");
  toTop.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5M5 12l7-7 7 7"/></svg>';
  document.body.appendChild(toTop);
  function onScroll() {
    var y = window.scrollY || window.pageYOffset || 0;
    if (header) header.classList.toggle("is-scrolled", y > 8);
    toTop.classList.toggle("show", y > 480);
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll);
  onScroll();
  toTop.addEventListener("click", function () {
    var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: reduce ? "auto" : "smooth" });
  });

  // 首页「代表作 / 最新发表」切换：两组列表均由 Hugo 预渲染，无 JS 时代表作仍可见
  (function () {
    var tabs = Array.prototype.slice.call(document.querySelectorAll("[data-pub-tab]"));
    if (!tabs.length) return;
    var panes = {
      selected: document.getElementById("pane-selected"),
      recent: document.getElementById("pane-recent")
    };
    function activate(name) {
      if (!panes[name]) return;
      tabs.forEach(function (t) {
        var on = t.getAttribute("data-pub-tab") === name;
        t.classList.toggle("is-active", on);
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.tabIndex = on ? 0 : -1;
      });
      Object.keys(panes).forEach(function (k) {
        if (panes[k]) panes[k].hidden = k !== name;
      });
    }
    tabs.forEach(function (t, i) {
      t.addEventListener("click", function () {
        var name = t.getAttribute("data-pub-tab");
        activate(name);
        try {
          history.replaceState(null, "", name === "recent" ? "#recent" : location.pathname + location.search);
        } catch (e) { /* 某些嵌入环境禁用 history，忽略即可 */ }
      });
      t.addEventListener("keydown", function (e) {
        if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
        e.preventDefault();
        var next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
        next.focus();
        activate(next.getAttribute("data-pub-tab"));
      });
    });
    if (location.hash === "#recent") activate("recent");
  })();

  // 首页「展开全部代表作」：原生 details 折叠，无 JS 也可展开；#all-selected 可直达
  (function () {
    var d = document.getElementById("pub-expand-selected");
    if (!d) return;
    if (location.hash === "#all-selected") d.open = true;
  })();

  // 配图灯箱：点击 .pub-thumb 缩略图在页内放大预览（不再跳转出版商）。
  // 对话框结构由 Hugo 预渲染（layouts/partials/lightbox.html），文案走 i18n；无 JS 时缩略图链接直接打开原图。
  (function () {
    var dlg = document.getElementById("pub-lightbox");
    if (!dlg || typeof dlg.showModal !== "function") return;
    var frame = dlg.querySelector(".lb-figure");
    var stage = dlg.querySelector(".lb-stage");
    var img = dlg.querySelector(".lb-img");
    var titleEl = dlg.querySelector(".lb-title");
    var titleZhEl = dlg.querySelector(".lb-title-zh");
    var metaEl = dlg.querySelector(".lb-meta");
    var countEl = dlg.querySelector(".lb-count");
    var statusEl = dlg.querySelector(".lb-status");
    var paperEl = dlg.querySelector(".lb-paper");
    var origEl = dlg.querySelector(".lb-orig");
    var prevBtn = dlg.querySelector(".lb-prev");
    var nextBtn = dlg.querySelector(".lb-next");
    var closeBtn = dlg.querySelector(".lb-close");
    var gallery = [];
    var index = 0;
    var lastFocus = null;
    var touchStart = null;
    var lastSwipe = 0;

    function isVisible(el) {
      // checkVisibility 会排除 display:none 的祖先（隐藏标签页、未展开的 details 内容、被筛选隐藏的条目）
      if (typeof el.checkVisibility === "function") return el.checkVisibility();
      return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
    }

    function loadImage(src, alt) {
      img.alt = alt;
      if (img.getAttribute("data-src") === src && img.complete && img.naturalWidth > 0) {
        stage.classList.remove("is-loading");
        statusEl.hidden = true;
        return;
      }
      img.setAttribute("data-src", src);
      statusEl.hidden = true;
      stage.classList.add("is-loading");
      img.src = src;
    }

    function preload(i) {
      if (gallery.length < 2) return;
      var s = gallery[(i + gallery.length) % gallery.length].getAttribute("data-lb-src");
      if (!s) return;
      var im = new Image();
      im.src = s;
    }

    function show(i) {
      if (!gallery.length) return;
      index = (i + gallery.length) % gallery.length;
      var a = gallery[index];
      var src = a.getAttribute("data-lb-src") || a.getAttribute("href") || "";
      var title = a.getAttribute("data-lb-title") || "";
      var titleZh = a.getAttribute("data-lb-title-zh") || "";
      var meta = a.getAttribute("data-lb-meta") || "";
      var paper = a.getAttribute("data-lb-paper") || "";

      loadImage(src, title);

      titleEl.textContent = title;
      titleEl.hidden = !title;
      titleZhEl.textContent = titleZh;
      titleZhEl.hidden = !titleZh;
      metaEl.textContent = meta;
      metaEl.hidden = !meta;

      origEl.href = src;
      if (paper) {
        paperEl.href = paper;
        paperEl.hidden = false;
      } else {
        paperEl.hidden = true;
      }

      var multi = gallery.length > 1;
      countEl.hidden = !multi;
      countEl.textContent = multi ? (index + 1) + " / " + gallery.length : "";
      prevBtn.hidden = !multi;
      nextBtn.hidden = !multi;

      preload(index + 1);
      preload(index - 1);
    }

    function step(delta) {
      if (gallery.length > 1) show(index + delta);
    }

    function open(a) {
      if (dlg.open) return;
      // 灯箱内只在本页当前可见的配图之间切换：标签页隐藏、折叠未展开或被筛选隐藏的条目不参与
      gallery = Array.prototype.slice.call(document.querySelectorAll("a.pub-thumb[data-lightbox]")).filter(isVisible);
      var i = gallery.indexOf(a);
      if (i === -1) { gallery = [a]; i = 0; }
      lastFocus = a;
      show(i);
      document.documentElement.classList.add("lb-open");
      dlg.showModal();
      // 焦点先落在对话框容器（不显示按钮焦点环），Tab 再进入关闭/翻页/链接按钮
      dlg.focus({ preventScroll: true });
    }

    function close() {
      if (dlg.open) dlg.close();
    }

    img.addEventListener("load", function () {
      stage.classList.remove("is-loading");
    });
    img.addEventListener("error", function () {
      if (!img.getAttribute("src")) return;
      stage.classList.remove("is-loading");
      statusEl.hidden = false;
    });

    closeBtn.addEventListener("click", close);
    prevBtn.addEventListener("click", function () { step(-1); });
    nextBtn.addEventListener("click", function () { step(1); });

    // 点击图片/说明以外的空白区域关闭
    dlg.addEventListener("click", function (e) {
      if (Date.now() - lastSwipe < 400) return;
      if (e.target === dlg || e.target === frame || e.target === stage) close();
    });

    dlg.addEventListener("keydown", function (e) {
      if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
      else if (e.key === "ArrowRight") { e.preventDefault(); step(1); }
    });

    dlg.addEventListener("touchstart", function (e) {
      if (e.touches.length !== 1) { touchStart = null; return; }
      touchStart = { x: e.touches[0].clientX, y: e.touches[0].clientY };
    }, { passive: true });
    dlg.addEventListener("touchend", function (e) {
      if (!touchStart) return;
      var t = e.changedTouches[0];
      var dx = t.clientX - touchStart.x;
      var dy = t.clientY - touchStart.y;
      touchStart = null;
      if (Math.abs(dx) > 45 && Math.abs(dx) > Math.abs(dy) * 1.4) {
        lastSwipe = Date.now();
        step(dx < 0 ? 1 : -1);
      }
    }, { passive: true });

    dlg.addEventListener("close", function () {
      document.documentElement.classList.remove("lb-open");
      if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus({ preventScroll: true });
      lastFocus = null;
    });

    // 事件委托：拦截普通左键点击；Ctrl/Cmd/Shift/中键仍保留浏览器默认的新标签打开原图行为
    document.addEventListener("click", function (e) {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      var t = e.target;
      var a = t && t.closest ? t.closest("a.pub-thumb[data-lightbox]") : null;
      if (!a) return;
      e.preventDefault();
      open(a);
    });
  })();

  var input = document.getElementById("pub-search");
  var yearSel = document.getElementById("pub-year");
  var typeSel = document.getElementById("pub-type");
  var list = document.getElementById("pub-list");
  var counter = document.getElementById("pub-count");
  if (!list) return;

  var items = Array.prototype.slice.call(list.querySelectorAll(".pub-item"));
  var headings = Array.prototype.slice.call(list.querySelectorAll(".year-heading"));
  var empty = document.getElementById("pub-empty");

  function apply() {
    var q = (input && input.value || "").trim().toLowerCase();
    var y = yearSel && yearSel.value || "all";
    var t = typeSel && typeSel.value || "all";
    var shown = 0;

    items.forEach(function (it) {
      var ok = true;
      if (q && (it.dataset.search || "").indexOf(q) === -1) ok = false;
      if (ok && y !== "all" && it.dataset.year !== y) ok = false;
      if (ok && t !== "all" && it.dataset.type !== t) ok = false;
      it.style.display = ok ? "" : "none";
      if (ok) shown++;
    });

    headings.forEach(function (h) {
      var yv = h.dataset.year;
      var anyVisible = items.some(function (it) {
        return it.dataset.year === yv && it.style.display !== "none";
      });
      h.style.display = anyVisible ? "" : "none";
    });

    if (counter) counter.textContent = isEn ? (shown + " / " + items.length) : (shown + " / " + items.length + " 条");
    if (empty) empty.style.display = shown === 0 ? "block" : "none";
  }

  [input, yearSel, typeSel].forEach(function (el) {
    if (!el) return;
    el.addEventListener(el === input ? "input" : "change", apply);
  });

  var clear = document.getElementById("pub-clear");
  if (clear) {
    clear.addEventListener("click", function () {
      if (input) input.value = "";
      if (yearSel) yearSel.value = "all";
      if (typeSel) typeSel.value = "all";
      apply();
    });
  }
  apply();
})();
