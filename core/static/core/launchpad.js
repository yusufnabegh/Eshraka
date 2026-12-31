/* The bar at the top: find a screen by name, and close open menus. */
(function () {
  "use strict";
  // Arabic letters people type in more than one way count as the same letter.
  function simple(text) {
    return text.toLowerCase().replace(/[\u064B-\u0652]/g, "").replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي").trim();
  }

  var input = document.getElementById("find-screen"), list = document.getElementById("find-list");
  if (input && list) {
    var links = Array.from(list.querySelectorAll("a")), nothing = list.querySelector("p");
    var names = links.map(function (a) { return simple(a.textContent); });
    var show = function () {
      var words = simple(input.value).split(/\s+/).filter(Boolean), found = 0;
      links.forEach(function (a, i) {
        a.hidden = !words.length || !words.every(function (w) { return names[i].includes(w); });
        if (!a.hidden) { found += 1; }
      });
      nothing.hidden = found > 0;
      list.hidden = !words.length;
    };
    input.addEventListener("input", show);
    input.addEventListener("focus", show);
    document.querySelector(".find").addEventListener("keydown", function (e) {
      var open = links.filter(function (a) { return !a.hidden; }), at = open.indexOf(document.activeElement);
      if (e.key === "Escape") { list.hidden = true; input.focus(); list.hidden = true; }
      else if (e.key === "Enter" && document.activeElement === input && open.length && !list.hidden) { e.preventDefault(); open[0].click(); }
      else if (e.key === "ArrowDown" && open.length) { e.preventDefault(); open[Math.min(at + 1, open.length - 1)].focus(); }
      else if (e.key === "ArrowUp" && open.length) { e.preventDefault(); (at > 0 ? open[at - 1] : input).focus(); }
    });
  }

  document.addEventListener("click", function (e) {
    if (list && !e.target.closest(".find")) { list.hidden = true; }
    document.querySelectorAll("details.menu[open]").forEach(function (d) { if (!d.contains(e.target)) { d.open = false; } });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { document.querySelectorAll("details.menu[open]").forEach(function (d) { d.open = false; d.querySelector("summary").focus(); }); }
  });

  // On a phone the areas scroll sideways; keep the open one in sight.
  var here = document.querySelector(".spaces .is-open");
  if (here) { here.scrollIntoView({ block: "nearest", inline: "center" }); }
})();
