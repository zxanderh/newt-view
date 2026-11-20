/* Explicitly enabled, read-only channel ownership diagnostic. */
let enabled = false;
let targets = new Set();
let state = {};
const read = fn => { try { return fn() ?? null; } catch (e) { return null; } };
const observer = {
  observe(subject, topic) {
    if (!enabled) return;
    try {
      const channel = subject.QueryInterface(Ci.nsIHttpChannel);
      const url = channel.URI.spec;
      if (!targets.has(url)) return;
      state.observed++;
      state.byTopic[topic]++;
      const info = channel.loadInfo;
      const frame = read(() => info.frameBrowsingContext);
      const associated = read(() => info.associatedBrowsingContext);
      const browsing = read(() => info.browsingContext);
      const bc = frame || associated || browsing;
      const top = read(() => bc.top);
      const browser = read(() => top.embedderElement);
      const window = read(() => browser.documentGlobal);
      const dispatcher = read(() => window.moduleManager.eventDispatcher);
      const headers = [];
      channel.visitRequestHeaders({ visitHeader(name, value) { headers.push({ name, value }); } });
      const trace = {
        url, topic, method: channel.requestMethod, headers,
        frameId: read(() => info.frameBrowsingContextID),
        associatedId: read(() => info.associatedBrowsingContextID),
        browsingId: read(() => info.browsingContextID),
        targetId: read(() => info.targetBrowsingContextID),
        chosen: frame ? "frame" : associated ? "associated" : browsing ? "browsing" : "none",
        topId: read(() => top.id), hasBrowser: !!browser, hasWindow: !!window,
        hasDispatcher: !!dispatcher, topLevel: read(() => info.isTopLevelLoad),
        contentPolicyType: read(() => info.externalContentPolicyType),
        userGesture: read(() => info.hasValidUserGestureActivation),
        redirectChainLength: read(() => info.redirectChain.length),
        redirectChainIncludingInternalLength: read(() => info.redirectChainIncludingInternalRedirects.length),
      };
      if (!dispatcher) {
        state.unrouted++;
        state.errors.push({url, error: "No owning session dispatcher", trace});
        return;
      }
      dispatcher.sendRequest("GeckoView:InterceptionRoutingProbe:Trace", { trace: JSON.stringify(trace) });
      state.routed++;
    } catch (error) {
      state.errors.push({error: String(error)});
    }
  },
};
export const GeckoViewInterceptionRoutingProbe = {
  onEvent(event, data, callback) {
    try {
      if (event.endsWith(":Enable")) {
        if (enabled) {
          Services.obs.removeObserver(observer, "http-on-opening-request");
          Services.obs.removeObserver(observer, "http-on-modify-request");
        }
        enabled = false;
        if (!Array.isArray(data.urls) || !data.urls.length || data.urls.some(url => !/^http:\/\/127\.0\.0\.1:[0-9]+\/routing-(main|frame|fetch|redirect|final)\?token=[A-Za-z0-9_-]+$/.test(url))) {
          throw new Error("Expected exact loopback fixture URLs");
        }
        targets = new Set(data.urls);
        state = {observed: 0, routed: 0, unrouted: 0, errors: [],
          byTopic: {"http-on-opening-request": 0, "http-on-modify-request": 0}};
        Services.obs.addObserver(observer, "http-on-opening-request");
        Services.obs.addObserver(observer, "http-on-modify-request");
        enabled = true;
      } else if (event.endsWith(":Disable")) {
        if (enabled) {
          Services.obs.removeObserver(observer, "http-on-opening-request");
          Services.obs.removeObserver(observer, "http-on-modify-request");
        }
        enabled = false;
        targets.clear();
      }
      callback.onSuccess(JSON.stringify(state));
    } catch (error) { callback.onError(String(error)); }
  },
};
