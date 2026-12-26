/* EventBus с поддержкой scope для чистого unmount при переключении оболочек */
(function () {
  "use strict";
  const listeners = new Map();

  function on(event, handler, scope) {
    if (!listeners.has(event)) listeners.set(event, []);
    listeners.get(event).push({ handler, scope: scope || "global" });
  }

  function off(event, handler) {
    const arr = listeners.get(event);
    if (!arr) return;
    listeners.set(event, arr.filter((item) => item.handler !== handler));
  }

  function emit(event, payload) {
    const arr = listeners.get(event);
    if (!arr) return;
    arr.slice().forEach((item) => {
      try {
        item.handler(payload);
      } catch (err) {
        console.error("[AGBus]", event, err);
      }
    });
  }

  function clearScope(scope) {
    for (const [event, arr] of listeners.entries()) {
      listeners.set(event, arr.filter((item) => item.scope !== scope));
    }
  }

  window.AGBus = { on, off, emit, clearScope };
})();
