import { GeckoViewActorParent } from "resource://gre/modules/GeckoViewActorParent.sys.mjs";

export class GeckoViewWebViewIconParent extends GeckoViewActorParent {
  receiveMessage({ name, data }) {
    const history = this.window?.moduleManager.getModule("GeckoViewWebViewHistory");
    if (name === "WebViewIcon:Authorize") return !!history?.iconEntry(this);
    if (name === "WebViewIcon:Available") history?.reportIcon(this, data);
    return null;
  }
}
