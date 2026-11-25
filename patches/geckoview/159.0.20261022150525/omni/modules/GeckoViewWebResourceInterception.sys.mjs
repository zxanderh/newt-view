/* Per-session experimental framework response bridge. */
import { GeckoViewModule } from "resource://gre/modules/GeckoViewModule.sys.mjs";

const PREFIX = "GeckoView:WebResourceInterception:";
const sessions = new Map();
let observing = false;
let nextRequestId = 0;
const CHUNK = 4096;
const SW_FALLBACK_MARKER = "geckoview.webview.sw-fallback";
const SW_DELEGATED_MARKER = "geckoview.webview.sw-delegated";
const SW_FALLBACK_CAPABILITY = "network.webview.sw_fallback_native";
function nativeFallbackSupported() {
  return Services.prefs.getDefaultBranch("").getBoolPref(SW_FALLBACK_CAPABILITY, false) &&
    Services.prefs.getBoolPref(SW_FALLBACK_CAPABILITY, false);
}
function consumeFallbackMarker(channel) {
  if (!nativeFallbackSupported()) return false;
  let marked;
  try {
    marked = channel.QueryInterface(Ci.nsIPropertyBag2).getPropertyAsBool(SW_FALLBACK_MARKER);
  } catch (_) { return false; }
  if (!marked) return false;
  // Failure must abort this interception decision, never re-dispatch a worker
  // with a marker still present (which could otherwise repeat the fallback).
  channel.QueryInterface(Ci.nsIWritablePropertyBag).deleteProperty(SW_FALLBACK_MARKER);
  return true;
}

function ownerFor(channel) {
  try {
    const info = channel.loadInfo;
    for (const context of [info.targetBrowsingContext, info.frameBrowsingContext, info.associatedBrowsingContext, info.browsingContext]) {
      const dispatcher = context?.top?.embedderElement?.documentGlobal?.moduleManager?.eventDispatcher;
      if (dispatcher && sessions.has(dispatcher)) return dispatcher;
    }
    return null;
  } catch (_) { return null; }
}
function hasExternalRedirect(channel) {
  return (channel.loadInfo.redirectChain?.length ?? 0) > 0;
}
function metadata(channel) {
  const http = channel.QueryInterface(Ci.nsIHttpChannel);
  const info = channel.loadInfo;
  const names = [], values = [];
  http.visitRequestHeaders({ visitHeader(name, value) { names.push(name); values.push(value); } });
  return { url: channel.URI.spec, method: http.requestMethod, headerNames: names, headerValues: values,
    mainFrame: info.externalContentPolicyType === Ci.nsIContentPolicy.TYPE_DOCUMENT && !!info.isTopLevelLoad, redirect: hasExternalRedirect(channel),
    gesture: !!info.hasValidUserGestureActivation };
}
function closeJava(dispatcher, id) {
  dispatcher.sendRequest(PREFIX + "Close", { id });
}
function startResponse(intercepted, response, dispatcher, session) {
  let id = response.id, closed = false, inflight = false;
  const pipe = Cc["@mozilla.org/pipe;1"].createInstance(Ci.nsIPipe);
  pipe.init(true, true, CHUNK, 2);
  const output = pipe.outputStream;
  const close = (status = null) => {
    if (closed) return;
    closed = true;
    session.streams.delete(close);
    try { if (status === null) output.close(); else output.closeWithStatus(status); } catch (_) {}
    closeJava(dispatcher, id);
  };
  session.streams.add(close);
  const pump = () => {
    if (closed || inflight) return;
    inflight = true;
    dispatcher.sendRequestForResult(PREFIX + "Read", { id, maxBytes: CHUNK }).then(chunk => {
      inflight = false;
      if (closed) return;
      if (chunk.eof) { close(); return; }
      const bytes = atob(chunk.base64);
      if (!bytes.length || bytes.length > CHUNK) throw new Error("Invalid stream chunk");
      let offset = 0;
      const write = () => {
        if (closed) return;
        try {
          while (offset < bytes.length) {
            const count = output.write(bytes.slice(offset), bytes.length - offset);
            if (!count) throw new Error("Zero-length stream write");
            offset += count;
          }
          pump();
        } catch (error) {
          if (error.result === Cr.NS_BASE_STREAM_WOULD_BLOCK) output.asyncWait(write, 0, 0, Services.tm.currentThread);
          else close(Cr.NS_ERROR_FAILURE);
        }
      };
      write();
    }).catch(() => { inflight = false; close(Cr.NS_ERROR_FAILURE); });
  };
  try {
    intercepted.synthesizeStatus(response.status, response.reason || "OK");
    const names = response.headerNames || [], values = response.headerValues || [];
    if (names.length !== values.length) throw new Error("Mismatched response headers");
    for (let i = 0; i < names.length; i++) intercepted.synthesizeHeader(names[i], values[i]);
    if (response.mime) intercepted.synthesizeHeader("Content-Type", response.mime + (response.encoding ? "; charset=" + response.encoding : ""));
    const callback = {
      QueryInterface: ChromeUtils.generateQI(["nsIInterceptedBodyCallback"]),
      bodyComplete() { close(); try { intercepted.finishSynthesizedResponse(); } catch (_) {} },
    };
    intercepted.startSynthesizedResponse(pipe.inputStream, callback, null, "", false);
    pump();
  } catch (error) {
    close(Cr.NS_ERROR_FAILURE);
    try { intercepted.cancelInterception(Cr.NS_ERROR_FAILURE); } catch (_) {}
  }
}
const observer = {
  observe(subject) {
    try {
      const channel = subject.QueryInterface(Ci.nsIChannel);
      const dispatcher = ownerFor(channel), session = sessions.get(dispatcher);
      if (!session || !session.enabled || hasExternalRedirect(channel)) return;
      let request = metadata(channel);
      const previous = channel.notificationCallbacks, group = channel.loadGroup?.notificationCallbacks;
      let delegate = null, delegated = false;
      for (const callbacks of [previous, group]) {
        try { delegate = callbacks?.getInterface(Ci.nsINetworkInterceptController); if (delegate) break; } catch (_) {}
      }
      const wrapper = {
        QueryInterface: ChromeUtils.generateQI(["nsIInterfaceRequestor", "nsINetworkInterceptController"]),
        getInterface(iid) {
          if (iid.equals(Ci.nsINetworkInterceptController) || iid.equals(Ci.nsIInterfaceRequestor)) return this;
          for (const callbacks of [previous, group]) {
            try { if (callbacks) return callbacks.getInterface(iid); } catch (_) {}
          }
          throw Components.Exception("No interface", Cr.NS_ERROR_NO_INTERFACE);
        },
        shouldPrepareForIntercept(uri, original) {
          // A replacement can inherit this wrapper from the initial channel.
          // Decide eligibility from the channel for the current hop.
          const appEligible = session.enabled && !hasExternalRedirect(original);
          if (consumeFallbackMarker(original)) {
            // The worker declined the original request. This replacement must
            // go to the app once, without starting another worker FetchEvent.
            delegated = false;
            request = metadata(original);
            return appEligible;
          }
          delegated = delegate?.shouldPrepareForIntercept(uri, original) ?? false;
          return appEligible || delegated;
        },
        channelIntercepted(intercepted) {
          // The replacement channel keeps its own callback reference; do not retain
          // the original channel for the entire session after interception begins.
          session.wrappers.delete(channel);
          const appEligible = session.enabled && !hasExternalRedirect(intercepted.channel);
          // A controlled service worker decides first. Chromium does not call
          // the WebViewClient for a response supplied by that worker.
          if (delegated && delegate) {
            if (appEligible && nativeFallbackSupported()) {
              try {
                intercepted.channel.QueryInterface(Ci.nsIWritablePropertyBag2)
                  .setPropertyAsBool(SW_DELEGATED_MARKER, true);
              } catch (error) {
                console.error("Cannot mark service-worker fallback: " + error);
              }
            }
            return delegate.channelIntercepted(intercepted);
          }
          if (!appEligible) {
            intercepted.resetInterception(false); return;
          }
          const requestId = ++nextRequestId;
          const timer = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
          const item = { intercepted, dispatcher, requestId, timer };
          session.pending.set(intercepted, item);
          timer.initWithCallback(() => {
            try {
              const channel = intercepted.channel;
              if (!channel.isPending() || !Components.isSuccessCode(channel.status)) cancelDecision(session, item);
            } catch (_) { cancelDecision(session, item); }
          }, 50, Ci.nsITimer.TYPE_REPEATING_SLACK);
          dispatcher.sendRequestForResult(PREFIX + "Request", { ...request, requestId }).then(response => {
            timer.cancel();
            if (!session.pending.delete(intercepted)) {
              if (response && !response.fallthrough) closeJava(dispatcher, response.id);
              return;
            }
            if (!session.enabled || !response || response.fallthrough) {
              if (response && !response.fallthrough) closeJava(dispatcher, response.id);
              if (delegated && delegate) delegate.channelIntercepted(intercepted);
              else intercepted.resetInterception(false);
            } else startResponse(intercepted, response, dispatcher, session);
          }, () => {
            timer.cancel();
            session.pending.delete(intercepted);
            try { intercepted.cancelInterception(Cr.NS_ERROR_FAILURE); } catch (_) {}
          });
        },
      };
      channel.notificationCallbacks = wrapper;
      session.wrappers.set(channel, { previous, wrapper });
    } catch (error) { console.error("WebResourceInterception observer: " + error); }
  },
};
function cancelDecision(session, item) {
  if (!session.pending.delete(item.intercepted)) return;
  item.timer.cancel();
  item.dispatcher.sendRequest(PREFIX + "Cancel", { requestId: item.requestId });
  try { item.intercepted.cancelInterception(Cr.NS_BINDING_ABORTED); } catch (_) {}
}
function cancelPending(session) {
  for (const item of [...session.pending.values()]) cancelDecision(session, item);
}
function disable(session) {
  session.enabled = false;
  cancelPending(session);
  for (const close of [...session.streams]) close(Cr.NS_BINDING_ABORTED);
  for (const [channel, item] of session.wrappers) {
    try { if (channel.notificationCallbacks === item.wrapper) channel.notificationCallbacks = item.previous; } catch (_) {}
  }
  session.wrappers.clear();
}
export class GeckoViewWebResourceInterception extends GeckoViewModule {
  onInit() {
    this.registerListener([PREFIX + "Enable", PREFIX + "Disable", PREFIX + "CancelPending"]);
    this.interception = { enabled: false, pending: new Map(), streams: new Set(), wrappers: new Map() };
    sessions.set(this.eventDispatcher, this.interception);
    if (!observing) { Services.obs.addObserver(observer, "http-on-opening-request"); observing = true; }
  }
  onEvent(event, data, callback) {
    if (event === PREFIX + "Enable") this.interception.enabled = true;
    else if (event === PREFIX + "Disable") disable(this.interception);
    else if (event === PREFIX + "CancelPending") cancelPending(this.interception);
    callback?.onSuccess(true);
  }
  onDestroy() {
    disable(this.interception);
    sessions.delete(this.eventDispatcher);
    this.unregisterListener();
    if (!sessions.size && observing) { Services.obs.removeObserver(observer, "http-on-opening-request"); observing = false; }
  }
}
