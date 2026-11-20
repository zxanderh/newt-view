/* Opt-in experiment only: neither weak observation is assumed authoritative. */
export class GeckoViewBridgeGcChild extends JSWindowActorChild {
  handleEvent(event) {
    if (!Services.prefs.getBoolPref("geckoview.bridge_gc_probe.enabled", false) ||
        event.type !== "DOMWindowCreated" || !this.contentWindow) return;
    const win = this.contentWindow;
    if (!win.location.href.startsWith("data:text/html")) return;
    let weakJs, weakCu, released = false;
    const actor = this;
    const api = Cu.createObjectIn(win);
    Cu.exportFunction(() => {
      const object = Cu.createObjectIn(win);
      Cu.exportFunction(() => 73, object, {defineAs: "ping"});
      const pageObject = Cu.waiveXrays(object);
      weakJs = new WeakRef(pageObject);
      weakCu = Cu.getWeakReference(pageObject);
      return object;
    }, api, {defineAs: "make"});
    Cu.exportFunction(() => {
      Cu.forceGC(); Cu.forceCC(); Cu.forceGC();
      const jsAlive = !!weakJs?.deref();
      const cuAlive = !!weakCu?.get();
      if (!jsAlive && !cuAlive && !released) {
        released = true;
        actor.sendAsyncMessage("WeakRefsCleared", {});
      }
      return JSON.stringify({jsAlive, cuAlive, releaseSent: released});
    }, api, {defineAs: "collect"});
    Cu.waiveXrays(win).bridgeGc = api;
  }
}
