import { GeckoViewModule } from "resource://gre/modules/GeckoViewModule.sys.mjs";
import { setTimeout, clearTimeout } from "resource://gre/modules/Timer.sys.mjs";

/** Per-session WebView settings; requires GeckoViewWebSettings actor registration. */
export class GeckoViewWebSettings extends GeckoViewModule {
  onInit() {
    this.key = `GeckoViewWebSettings/browser/${this.browser.browsingContext.browserId}`;
    this.registerListener(["GeckoView:WebSettings:Update", "GeckoView:WebSettings:Inspect",
      "GeckoView:WebSettings:ThirdPartyCookies", "GeckoView:WebSettings:AwaitThirdPartyCookies"]);
    const initial = this.settings.webViewInitialSettings;
    if (initial) {
      this.applySettings(initial);
      if (typeof initial.acceptThirdPartyCookies === "boolean") {
        const ready = this.applyThirdPartyCookiePolicy(initial.acceptThirdPartyCookies);
        this.moduleManager.webViewCookiePolicyReady = ready;
        // The app can query readiness after startup. Retain the rejection for that query.
        ready.catch(() => {});
      }
    }
  }
  async onEvent(event, data, callback) {
    try {
      if (event === "GeckoView:WebSettings:AwaitThirdPartyCookies") {
        const ready = this.moduleManager.webViewCookiePolicyReady;
        if (!ready) throw new Error("Per-view cookie policy is uninitialized");
        await ready;
        callback?.onSuccess();
        return;
      }
      if (event === "GeckoView:WebSettings:ThirdPartyCookies") {
        const update = this.applyThirdPartyCookiePolicy(data.accept);
        this.moduleManager.webViewCookiePolicyReady = update;
        await update;
        callback?.onSuccess();
        return;
      }
      if (event === "GeckoView:WebSettings:Inspect") {
        const top = this.browser.browsingContext.top;
        const frames = [];
        const requests = [];
        const visit = context => {
          const frame = {id: String(context.id), top: context === top};
          frames.push(frame);
          try {
            const actor = context.currentWindowGlobal?.getActor("GeckoViewWebSettings");
            if (!actor) frame.error = "no actor";
            else requests.push(actor.sendQuery("Inspect", {}).then(value => { frame.child = value; }, error => { frame.error = String(error); }));
          } catch (error) { frame.error = String(error); }
          for (const child of context.children) visit(child);
        };
        visit(top);
        let timer;
        const timedOut = await Promise.race([
          Promise.all(requests).then(() => false),
          new Promise(resolve => { timer = setTimeout(() => resolve(true), 2500); }),
        ]);
        clearTimeout(timer);
        callback?.onSuccess(JSON.stringify({topId: String(top.id), browserId: String(top.browserId), key: this.key, textZoom: top.textZoom,
          nativeImagePolicy: "webViewLoadsImages" in top ? top.webViewLoadsImages : null,
          nativeDomStorage: "webViewLocalStorageEnabled" in top ? top.webViewLocalStorageEnabled : null,
          published: Services.ppmm.sharedData.get(this.key) ?? null, timedOut, frames}));
        return;
      }
      if (event !== "GeckoView:WebSettings:Update") throw new Error("Unknown setting event");
      this.applySettings(data);
      callback?.onSuccess();
    } catch (error) { callback?.onError(String(error)); }
  }

  applySettings(data) {
    const top = this.browser.browsingContext.top;
    const nativeImagePolicy = data.nativeImagePolicy === true;
    if (nativeImagePolicy && !("webViewLoadsImages" in top)) {
      throw new Error("Native image deferral capability is missing");
    }
    if (typeof data.domStorageEnabled === "boolean" && !("webViewLocalStorageEnabled" in top)) {
      throw new Error("Native DOM storage capability is missing");
    }
    if (typeof data.allowFileAccess === "boolean" && !("webViewFileAccessPolicy" in top)) {
      throw new Error("Native file access capability is missing");
    }
    if (typeof data.reuseTopLevelWindow === "boolean") {
      if (!("webViewReuseTopLevelWindow" in top)) {
        throw new Error("Native single-window capability is missing");
      }
      top.webViewReuseTopLevelWindow = data.reuseTopLevelWindow;
    }
    if (typeof data.allowContentAccess === "boolean") {
      this.browser.setAttribute("geckoview-android-webview-content", String(data.allowContentAccess));
    }
    if (typeof data.allowFileAccess === "boolean") {
      top.webViewFileAccessPolicy = data.allowFileAccess ? 2 : 1;
    }
    top.textZoom = data.textZoom / 100;
    if (nativeImagePolicy) top.webViewLoadsImages = data.loadsImages === true;
    if (typeof data.domStorageEnabled === "boolean") top.webViewLocalStorageEnabled = data.domStorageEnabled;
    const settings = {loadsImages: data.loadsImages === true, nativeImagePolicy};
    dump(`WebSettingsImages: parent-update top=${top.id} browser=${top.browserId} allow=${settings.loadsImages}\n`);
    Services.ppmm.sharedData.set(this.key, settings);
    Services.ppmm.sharedData.flush();
    function update(context) {
      try { context.currentWindowGlobal?.getActor("GeckoViewWebSettings")?.sendAsyncMessage("Update", settings); }
      catch (error) { console.error("WebSettings actor update", error); }
      for (const child of context.children) update(child);
    }
    update(top);
  }

  async applyThirdPartyCookiePolicy(accept) {
    const top = this.browser.browsingContext.top;
    if (typeof accept !== "boolean" || !("webViewThirdPartyCookiePolicy" in top)) {
      throw new Error("Native per-view cookie policy is unavailable");
    }
    const policy = accept ? 2 : 1;
    top.webViewThirdPartyCookiePolicy = policy;

    // Wait for existing documents before app-dispatched script or navigation.
    // New documents inherit the synced policy as their contexts are attached.
    const confirmations = [];
    function visit(context) {
      const global = context.currentWindowGlobal;
      if (global && !global.isClosed && !global.isInProcess) {
        const actor = global.getActor("GeckoViewWebSettings");
        confirmations.push(actor.sendQuery("ThirdPartyCookiePolicy").catch(error => {
          if (!global.isClosed && context.currentWindowGlobal === global) throw error;
        }));
      }
      for (const child of context.children) visit(child);
    }
    visit(top);
    const observed = await Promise.all(confirmations);
    if (top.webViewThirdPartyCookiePolicy === policy &&
        observed.some(value => value !== undefined && value !== policy)) {
      throw new Error("Renderer did not receive per-view cookie policy");
    }
  }

  onDestroy() {
    Services.ppmm.sharedData.delete(this.key);
    Services.ppmm.sharedData.flush();
  }
}
