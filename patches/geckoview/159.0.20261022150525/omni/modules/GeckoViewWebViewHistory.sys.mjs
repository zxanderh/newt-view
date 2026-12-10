/* Direct per-session history snapshots for the framework WebView adapter. */
import { GeckoViewModule } from "resource://gre/modules/GeckoViewModule.sys.mjs";

const STATE = "GeckoView:WebViewHistory:State";
const ICON = "GeckoView:WebViewHistory:Icon";
const MAX_ENCODED_ICON_LENGTH = 4 * Math.ceil((64 * 1024) / 3);
const ENABLE = "GeckoView:WebViewHistory:Enable";
const CLEAR = "GeckoView:WebViewHistory:Clear";

class HistoryListener {
  constructor(owner) {
    this.owner = owner;
    this.QueryInterface = ChromeUtils.generateQI([
      "nsISHistoryListener",
      "nsISupportsWeakReference",
    ]);
  }
  OnHistoryCommit() { this.owner.publish(); }
  // These notifications precede the mutation. A queued snapshot observes
  // the resulting state even when the operation does not commit a document.
  OnHistoryNewEntry() { this.owner.schedule(); }
  OnHistoryGotoIndex() { this.owner.schedule(); }
  OnHistoryPurge() { this.owner.schedule(); }
  OnHistoryTruncate() { this.owner.schedule(); }
  OnHistoryReplaceEntry() { this.owner.schedule(); }
  OnHistoryReload() { this.owner.schedule(); return true; }
  OnDocumentViewerEvicted() {}
  OnEntryUpdated() { this.owner.schedule(); }
}

export class GeckoViewWebViewHistory extends GeckoViewModule {
  onInit() {
    this.closed = false;
    this.historyEnabled = false;
    this.clearGeneration = 0;
    this.registerListener([ENABLE, CLEAR]);
  }

  onEvent(event, data, callback) {
    if (this.closed) return;
    if (event === CLEAR) {
      try {
        this.browser.purgeSessionHistory();
      } finally {
        // Any snapshots already queued before this purge retain the old generation.
        this.clearGeneration = data.clearGeneration;
        this.publish();
      }
      return;
    }
    if (event !== ENABLE) return;
    if (this.historyEnabled) { callback?.onSuccess(); return; }
    this.historyEnabled = true;
    this.listener = new HistoryListener(this);
    this.browserId = this.browser.browsingContext?.browserId;
    Services.obs.addObserver(this, "browsing-context-did-set-embedder");
    this.attach(this.browser.browsingContext);
    callback?.onSuccess();
  }

  observe(context, topic) {
    if (topic !== "browsing-context-did-set-embedder" || this.closed || !this.historyEnabled ||
        context !== context.top || context.embedderElement !== this.browser) return;
    this.browserId = context.browserId;
    this.attach(context);
  }

  attach(context) {
    const history = context?.sessionHistory;
    if (history !== this.history) {
      if (this.history) this.history.removeSHistoryListener(this.listener);
      this.history = history;
      if (history) history.addSHistoryListener(this.listener);
    }
    this.publish();
  }

  publish() {
    if (this.closed || !this.historyEnabled) return;
    const context = BrowsingContext.getCurrentTopByBrowserId(this.browserId);
    const history = context?.sessionHistory;
    if (!history) return;
    if (history !== this.history) {
      this.attach(context);
      return;
    }
    const entries = [];
    for (let i = 0; i < history.count; i++) {
      const entry = history.getEntryAtIndex(i);
      const url = entry.URI?.spec ?? null;
      const originalUrl = entry.originalURI?.spec ?? url;
      entries.push({
        entryId: String(entry.ID),
        url: entry.webViewHistoryUrl ? originalUrl : url,
        originalUrl,
        title: entry.title,
      });
    }
    this.eventDispatcher.sendRequest(STATE, {
      index: history.index,
      count: history.count,
      clearGeneration: this.clearGeneration,
      entries,
    });
  }

  iconEntry(actor) {
    const context = actor.browsingContext;
    if (this.closed || !this.historyEnabled || !this.settings.webViewInitialSettings ||
        context !== context?.top || context?.embedderElement !== this.browser ||
        actor.manager !== context.currentWindowGlobal) {
      return null;
    }
    const documentURI = actor.manager.documentURI;
    const history = context.sessionHistory;
    if (!history || history.index < 0 ||
        (!documentURI?.schemeIs("http") && !documentURI?.schemeIs("https"))) {
      return null;
    }
    const entry = history.getEntryAtIndex(history.index);
    return !entry.webViewHistoryUrl && entry.URI?.equals(documentURI) ? entry : null;
  }

  reportIcon(actor, data) {
    const entry = this.iconEntry(actor);
    if (!entry || typeof data?.png !== "string" || data.png.length > MAX_ENCODED_ICON_LENGTH) return;
    this.publish();
    this.eventDispatcher.sendRequest(ICON, {
      entryId: String(entry.ID),
      url: entry.URI.spec,
      png: data.png,
    });
  }

  schedule() {
    if (this.queued || this.closed) return;
    this.queued = true;
    Services.tm.dispatchToMainThread(() => {
      this.queued = false;
      this.publish();
    });
  }

  onDestroy() {
    this.closed = true;
    if (!this.historyEnabled) return;
    Services.obs.removeObserver(this, "browsing-context-did-set-embedder");
    if (this.history) this.history.removeSHistoryListener(this.listener);
    this.history = null;
    this.listener = null;
  }
}
