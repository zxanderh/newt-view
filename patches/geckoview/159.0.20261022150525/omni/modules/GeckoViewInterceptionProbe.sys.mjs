/* Explicitly enabled diagnostic only. This is not framework interception. */
import { EventDispatcher } from "resource://gre/modules/Messaging.sys.mjs";

let enabled = false;
let targets = new Set();
let wrappers = new Map();
let pending = new Set();
let state = {};
let activeStreams = new Map();
const STREAM_CHUNK = 4096;
const PIPE_CAPACITY = 8192;
function stopStream(id, reason) {
  const stream = activeStreams.get(id);
  if (!stream || stream.closed) return;
  stream.closed = true;
  stream.summary.closeReason = reason;
  activeStreams.delete(id);
  try { stream.output.close(); } catch (_) {}
  EventDispatcher.instance.sendRequest("GeckoView:InterceptionProbe:StreamClose", { id, reason });
  state.streamCloses = (state.streamCloses || 0) + 1;
}
function pumpStream(id) {
  const stream = activeStreams.get(id);
  if (!stream || stream.closed || stream.inFlight || stream.paused) return;
  stream.inFlight = true;
  EventDispatcher.instance.sendRequestForResult("GeckoView:InterceptionProbe:StreamRead", { id, maxBytes: STREAM_CHUNK }).then(chunk => {
    stream.inFlight = false;
    if (stream.closed) { state.lateChunks = (state.lateChunks || 0) + 1; return; }
    if (chunk.eof) { stream.summary.eof = true; state.streamEof = (state.streamEof || 0) + 1; stopStream(id, "eof"); return; }
    const bytes = atob(chunk.base64);
    if (!bytes.length || bytes.length > STREAM_CHUNK) throw new Error("Invalid binary chunk length");
    let offset = 0;
    const write = () => {
      if (stream.closed) return;
      try {
        while (offset < bytes.length) {
          let written = stream.output.write(bytes.slice(offset), bytes.length - offset);
          if (!written) throw new Error("Zero-byte pipe write");
          offset += written;
          state.streamBytes = (state.streamBytes || 0) + written;
          stream.summary.bytes += written;
        }
        if (!stream.cancelProbe && state.streamBytes >= 16384 && !stream.resumed) {
          stream.paused = true;
          state.streamPaused = true;
        }
        pumpStream(id);
      } catch (error) {
        if (error.result === Cr.NS_BASE_STREAM_WOULD_BLOCK) {
          state.streamWouldBlock = (state.streamWouldBlock || 0) + 1;
          stream.output.asyncWait(write, 0, 0, Services.tm.currentThread);
        } else {
          record("stream-write", error);
          stopStream(id, "write-error");
        }
      }
    };
    write();
  }).catch(error => { stream.inFlight = false; if (!stream.closed) { record("stream-read", error); stopStream(id, "read-error"); } });
}

// Isolated pipe pressure check; it measures this pipe only, not IPC buffering.
function checkPipePressure() {
  const pipe = Cc["@mozilla.org/pipe;1"].createInstance(Ci.nsIPipe);
  pipe.init(true, true, STREAM_CHUNK, PIPE_CAPACITY / STREAM_CHUNK);
  const input = Cc["@mozilla.org/scriptableinputstream;1"].createInstance(Ci.nsIScriptableInputStream);
  input.init(pipe.inputStream);
  const output = pipe.outputStream;
  const chunk = "x".repeat(STREAM_CHUNK);
  state.pipePressure = { capacity: PIPE_CAPACITY, filled: 0, wouldBlock: false, resumed: false, released: 0, rewritten: 0 };
  const report = state.pipePressure;
  try {
    while (report.filled < PIPE_CAPACITY) {
      const count = output.write(chunk.slice(0, PIPE_CAPACITY - report.filled), Math.min(STREAM_CHUNK, PIPE_CAPACITY - report.filled));
      if (!count) throw new Error("Zero-byte pipe pressure write");
      report.filled += count;
    }
    try { output.write(chunk, chunk.length); }
    catch (error) {
      if (error.result !== Cr.NS_BASE_STREAM_WOULD_BLOCK) throw error;
      report.wouldBlock = true;
    }
    if (!report.wouldBlock) throw new Error("Full pipe accepted extra bytes");
    output.asyncWait(() => {
      try {
        report.rewritten = output.write(chunk, chunk.length);
        report.resumed = report.rewritten > 0;
      } catch (error) { record("pipe-pressure-resume", error); }
      finally { try { output.close(); input.close(); } catch (_) {} }
    }, 0, 0, Services.tm.currentThread);
    report.released = input.read(STREAM_CHUNK).length;
    if (report.released !== STREAM_CHUNK) throw new Error("Pipe pressure read was short");
  } catch (error) {
    record("pipe-pressure", error);
    try { output.close(); input.close(); } catch (_) {}
  }
}
function record(stage, error) {
  state.lastStage = stage;
  if (error) {
    state.error = String(error);
    console.error(`InterceptionProbe ${stage}: ${error}`);
  }
}
function disable() {
  enabled = false;
  Services.obs.removeObserver(observer, "http-on-opening-request");
  for (const item of pending) {
    try { item.resetInterception(false); } catch (e) { record("disable-reset", e); }
  }
  pending.clear();
  for (const id of [...activeStreams.keys()]) stopStream(id, "disable");
  for (const [channel, wrapper] of wrappers) {
    try {
      if (channel.notificationCallbacks === wrapper.object) {
        channel.notificationCallbacks = wrapper.previous;
      }
    } catch (e) { record("disable-restore", e); }
  }
  wrappers.clear();
}
const observer = {
  observe(subject) {
    let channel;
    try {
      channel = subject.QueryInterface(Ci.nsIChannel);
      if (!enabled || !targets.has(channel.URI.spec)) return;
      state.observed = (state.observed || 0) + 1;
      const previous = channel.notificationCallbacks;
      const groupCallbacks = channel.loadGroup?.notificationCallbacks;
      let delegate = null;
      for (const callbacks of [previous, groupCallbacks]) {
        try { delegate = callbacks?.getInterface(Ci.nsINetworkInterceptController); if (delegate) break; } catch (_) {}
      }
      const wrapper = {
        QueryInterface: ChromeUtils.generateQI(["nsIInterfaceRequestor", "nsINetworkInterceptController"]),
        getInterface(iid) {
          if (iid.equals(Ci.nsINetworkInterceptController) || iid.equals(Ci.nsIInterfaceRequestor)) return this;
          for (const callbacks of [previous, groupCallbacks]) {
            try { if (callbacks) return callbacks.getInterface(iid); } catch (_) {}
          }
          throw Components.Exception("No such interface", Cr.NS_ERROR_NO_INTERFACE);
        },
        shouldPrepareForIntercept(uri, originalChannel) {
          state.shouldPrepare = (state.shouldPrepare || 0) + 1;
          if (enabled && targets.has(uri.spec)) return true;
          return delegate?.shouldPrepareForIntercept(uri, originalChannel) ?? false;
        },
        channelIntercepted(intercepted) {
          state.intercepted = (state.intercepted || 0) + 1;
          if (!enabled || !targets.has(intercepted.channel.URI.spec)) {
            if (delegate) return delegate.channelIntercepted(intercepted);
            intercepted.resetInterception(false);
            return;
          }
          pending.add(intercepted);
          const url = intercepted.channel.URI.spec;
          EventDispatcher.instance.sendRequestForResult("GeckoView:InterceptionProbe:Request", { url }).then(response => {
            if (!pending.delete(intercepted)) return;
            try {
              if (!enabled || !response || response.fallthrough) {
                state.fallthrough = (state.fallthrough || 0) + 1;
                // Reset bypasses this controller for the internal redirect; service-worker
                // equivalence is intentionally not claimed by this isolated experiment.
                intercepted.resetInterception(false);
                return;
              }
              let body;
              let streamId = null;
              if (response.stream) {
                streamId = response.streamId;
                const pipe = Cc["@mozilla.org/pipe;1"].createInstance(Ci.nsIPipe);
                pipe.init(true, true, STREAM_CHUNK, PIPE_CAPACITY / STREAM_CHUNK);
                body = pipe.inputStream;
                const summary = { bytes: 0, eof: false, closeReason: null, bodyResult: null, bodySucceeded: null };
                if (!state.streams) state.streams = {};
                state.streams[streamId] = summary;
                activeStreams.set(streamId, { output: pipe.outputStream, closed: false, inFlight: false, paused: false, resumed: false, cancelProbe: !!response.cancelProbe, summary });
                state.pipeCapacity = PIPE_CAPACITY;
                state.chunkSize = STREAM_CHUNK;
              } else {
                body = Cc["@mozilla.org/io/string-input-stream;1"].createInstance(Ci.nsIStringInputStream);
                body.setByteStringData(response.body);
              }
              intercepted.synthesizeStatus(response.status, response.reason);
              intercepted.synthesizeHeader("Content-Type", response.mime);
              intercepted.synthesizeHeader("Cache-Control", "no-store");
              const callback = {
                QueryInterface: ChromeUtils.generateQI(["nsIInterceptedBodyCallback"]),
                bodyComplete(result) {
                  state.bodyResult = result;
                  if (streamId !== null) {
                    const summary = state.streams?.[streamId];
                    if (summary) { summary.bodyResult = result; summary.bodySucceeded = Components.isSuccessCode(result); }
                    stopStream(streamId, "body-complete");
                  }
                  try { intercepted.finishSynthesizedResponse(); } catch (e) { record("finish", e); }
                },
              };
              intercepted.startSynthesizedResponse(body, callback, null, "", false);
              state.synthesized = (state.synthesized || 0) + 1;
              if (streamId !== null) pumpStream(streamId);
            } catch (e) {
              record("synthesize", e);
              try { intercepted.cancelInterception(Cr.NS_ERROR_FAILURE); } catch (_) {}
            }
          }, error => {
            pending.delete(intercepted);
            record("java-request", error);
            try { intercepted.cancelInterception(Cr.NS_ERROR_FAILURE); } catch (_) {}
          });
        },
      };
      channel.notificationCallbacks = wrapper;
      wrappers.set(channel, { object: wrapper, previous });
      state.attached = (state.attached || 0) + 1;
      record("attached");
    } catch (e) { record("attach", e); }
  },
};
export const GeckoViewInterceptionProbe = {
  onEvent(event, data, callback) {
    try {
      if (event.endsWith(":Enable")) {
        if (enabled) disable();
        if (!Array.isArray(data.urls) || !data.urls.length || data.urls.some(url => !/^http:\/\//.test(url))) throw new Error("Expected exact HTTP test URLs");
        targets = new Set(data.urls);
        state = { lastStage: "enabled" };
        checkPipePressure();
        enabled = true;
        Services.obs.addObserver(observer, "http-on-opening-request");
      } else if (event.endsWith(":State") && data?.resumeStream) {
        for (const [id, stream] of activeStreams) {
          stream.resumed = true;
          stream.paused = false;
          pumpStream(id);
        }
      } else if (event.endsWith(":Disable")) {
        if (enabled) disable();
      }
      callback.onSuccess(JSON.stringify(state));
    } catch (e) { record("event", e); callback.onError(String(e)); }
  },
};
