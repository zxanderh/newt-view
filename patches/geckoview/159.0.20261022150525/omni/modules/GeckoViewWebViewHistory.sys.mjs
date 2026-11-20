/* Direct per-session history snapshots for the framework WebView adapter. */
import { GeckoViewModule } from "resource://gre/modules/GeckoViewModule.sys.mjs";

const STATE = "GeckoView:WebViewHistory:State";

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
    this.registerListener(["GeckoView:WebViewHistory:Enable"]);
  }

  onEvent(event, data, callback) {
    if (event !== "GeckoView:WebViewHistory:Enable" || this.closed) return;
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
    this.eventDispatcher.sendRequest(STATE, {
      index: history.index,
      count: history.count,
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
