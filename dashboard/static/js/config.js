/* Where the Eagle Eye API lives.
 *
 * Served by the backend itself (python app.py) → leave API_URL empty.
 * Deployed separately (e.g. Firebase Hosting)   → set API_URL to the backend's public URL.
 *
 * Testing a hosted dashboard against a local backend: open ?api=http://localhost:5010 once.
 * Only localhost is accepted, so a link can never point the reviewer login elsewhere.
 */
(function () {
  var API_URL = "https://helpful-deviation-nottingham-options.trycloudflare.com";                 // e.g. "https://eagle-eye-api.example.com"
  var WHATSAPP_NUMBER = "";         // e.g. "2348000000000" (overrides the server's PUBLIC_WHATSAPP_NUMBER)

  var KEY = "eagle-eye-api-override";
  var LOCAL = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/;
  var override = null;
  try {
    var asked = new URLSearchParams(location.search).get("api");
    if (asked === "default") localStorage.removeItem(KEY);
    else if (asked && LOCAL.test(asked.replace(/\/+$/, ""))) localStorage.setItem(KEY, asked.replace(/\/+$/, ""));
    override = localStorage.getItem(KEY);
  } catch (e) { /* storage blocked */ }

  // Served by the backend itself (localhost, or opened through the tunnel): same origin, no API_URL.
  var api = API_URL.replace(/\/+$/, "");
  var sameHost = /^(localhost|127\.0\.0\.1)$/.test(location.hostname) || (api && api.indexOf("//" + location.host) > 0);
  window.EE_API = override || (sameHost ? "" : api);
  window.EE_WHATSAPP = WHATSAPP_NUMBER;
})();
