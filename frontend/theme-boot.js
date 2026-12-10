/* Runs synchronously in <head> before first paint, so theme, auth state and sidebar
   state are applied with zero flash and zero layout shift. */
(function () {
  var root = document.documentElement;
  var pref = "system";
  var token = null;
  var collapsed = false;
  try {
    pref = localStorage.getItem("dociqen-theme") || "system";
    token = localStorage.getItem("dociqen-token");
    collapsed = localStorage.getItem("dociqen-sidebar") === "collapsed";
  } catch (e) {}
  if (pref !== "light" && pref !== "dark" && pref !== "system") pref = "system";
  var prefersDark = !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  var dark = pref === "dark" || (pref === "system" && prefersDark);
  root.setAttribute("data-theme", dark ? "dark" : "light");
  root.setAttribute("data-theme-pref", pref);
  var returning = token || location.hash.indexOf("token=") !== -1;
  root.setAttribute("data-state", returning ? "loading" : "auth");
  if (collapsed) root.setAttribute("data-sidebar", "collapsed");
  var meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", dark ? "#0b110d" : "#f3f6f4");
})();
