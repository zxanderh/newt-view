import { GeckoViewActorParent } from "resource://gre/modules/GeckoViewActorParent.sys.mjs";
/* Opt-in experiment only; actor registration must be limited to the probe. */
export class GeckoViewBridgeGcParent extends GeckoViewActorParent {
  receiveMessage({name}) {
    if (!Services.prefs.getBoolPref("geckoview.bridge_gc_probe.enabled", false) ||
        name !== "WeakRefsCleared" || !this.manager.isCurrentGlobal ||
        !this.manager.documentURI?.schemeIs("data") ||
        this.browsingContext.top !== this.window?.moduleManager?.browser?.browsingContext ||
        !this.eventDispatcher) return;
    this.eventDispatcher.sendRequest("GeckoView:BridgeGcProbe:Release", {
      browsingContextId: String(this.browsingContext.id), innerWindowId: String(this.manager.innerWindowId),
    });
  }
}
