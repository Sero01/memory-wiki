// Minimal progressive-enhancement JS: mobile nav + expand/collapse all tool blocks.

(function () {
  "use strict";

  // Mobile sidebar toggle.
  var toggle = document.getElementById("navToggle");
  var sidebar = document.getElementById("sidebar");
  if (toggle && sidebar) {
    toggle.addEventListener("click", function () {
      sidebar.classList.toggle("is-open");
    });
    // Close the drawer when a link is tapped (mobile).
    sidebar.addEventListener("click", function (e) {
      if (e.target.closest("a") && window.innerWidth <= 860) {
        sidebar.classList.remove("is-open");
      }
    });
  }

  // Expand / collapse every tool block on a session page.
  var btn = document.getElementById("toggleTools");
  if (btn) {
    btn.addEventListener("click", function () {
      var blocks = document.querySelectorAll(".chat details.tool-block");
      var anyClosed = Array.prototype.some.call(blocks, function (d) {
        return !d.open;
      });
      blocks.forEach(function (d) {
        d.open = anyClosed;
      });
      btn.textContent = anyClosed ? "Collapse all tool calls" : "Expand all tool calls";
    });
  }
})();
