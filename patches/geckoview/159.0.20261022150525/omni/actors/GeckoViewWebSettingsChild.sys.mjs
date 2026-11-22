/** Applies image policy to the actual docshell in each content process. */
export class GeckoViewWebSettingsChild extends JSWindowActorChild {
  actorCreated() { this.applyPublished("actor-created"); }
  handleEvent(event) {
    if (event.type !== "DOMWindowCreated") return;
    this.applyPublished("document-created");
  }
  applyPublished(stage) {
    const key = `GeckoViewWebSettings/browser/${this.browsingContext.browserId}`;
    const settings = Services.cpmm.sharedData.get(key);
    if (settings) this.applySettings(settings, stage);
    else dump(`WebSettingsImages: ${stage} no-snapshot top=${this.browsingContext.top.id}\n`);
  }
  receiveMessage({name, data}) {
    if (name === "Update") this.applySettings(data, "update");
    if (name === "ThirdPartyCookiePolicy") {
      return this.browsingContext.top.webViewThirdPartyCookiePolicy;
    }
    if (name === "Inspect") {
      const key = `GeckoViewWebSettings/browser/${this.browsingContext.browserId}`;
      const published = Services.cpmm.sharedData.get(key) ?? null;
      const shell = this.docShell;
      const top = this.browsingContext.top;
      return {key, browserId: String(this.browsingContext.browserId), published, hasDocShell: !!shell, allowImages: shell?.allowImages ?? null,
        nativeImagePolicy: "webViewLoadsImages" in top ? top.webViewLoadsImages : null,
        nativeDomStorage: "webViewLocalStorageEnabled" in top ? top.webViewLocalStorageEnabled : null,
        currentGlobal: this.manager.isCurrentGlobal};
    }
  }
  applySettings(settings, stage) {
    const shell = this.docShell;
    if (shell) {
      shell.allowImages = settings.nativeImagePolicy === true || settings.loadsImages === true;
      dump(`WebSettingsImages: ${stage} top=${this.browsingContext.top.id} frame=${this.browsingContext.id} allow=${shell.allowImages}\n`);
    } else {
      dump(`WebSettingsImages: ${stage} missing-docshell\n`);
    }
  }
}
