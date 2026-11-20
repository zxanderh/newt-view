/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

import { GeckoViewActorChild } from "resource://gre/modules/GeckoViewActorChild.sys.mjs";

export class GeckoViewJavaBridgeChild extends GeckoViewActorChild {
  actorCreated() { this.probeDestroyed = false; }
  didDestroy() {
    this.probeDestroyed = true;
    this.wrapperSweepTimer?.cancel();
    this.wrapperSweepTimer = null;
  }

  waitForProbe(name, data) {
    let finished = false;
    let result = null;
    const timer = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
    // This finite diagnostic deadline prevents the proof from hanging the
    // content process; it is not a production bridge timeout policy.
    timer.initWithCallback(() => { finished = true; }, 5000, Ci.nsITimer.TYPE_ONE_SHOT);
    dump(`JavaBridgeActorProof: query=${name} frame=${this.browsingContext.id}\n`);
    this.sendQuery(name, data).then(
      value => { result = value; finished = true; },
      () => { finished = true; }
    );
    try {
      Services.tm.spinEventLoopUntil("GeckoViewJavaBridge:probe", () =>
        finished || this.probeDestroyed || !this.manager.isCurrentGlobal
      );
    } finally {
      timer.cancel();
    }
    dump(`JavaBridgeActorProof: query-done=${name} finished=${finished}\n`);
    return finished ? result : null;
  }

  waitForBridge(promise) {
    let finished = false;
    let result = null;
    promise.then(value => { result = value; finished = true; }, () => { finished = true; });
    Services.tm.spinEventLoopUntil("GeckoViewJavaBridge:call", () =>
      finished || this.probeDestroyed || !this.manager.isCurrentGlobal
    );
    return finished ? result : null;
  }

  installBridge(window, snapshot) {
    // Begin binding at document creation without blocking its startup. A first
    // inline call waits for the acknowledgement in the same way as a call.
    const binding = this.sendQuery("BridgeBind", {
      sessionId: snapshot.sessionId, generation: snapshot.generation,
    }).then(value => value === true, () => false);
    const handles = new WeakMap();
    const wrappers = new Map();
    const registered = new Set(snapshot.interfaces.map(entry => entry.objectId));
    const actor = this;
    this.wrapperSweepTimer?.cancel();
    this.wrapperSweepTimer = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
    this.wrapperSweepTimer.initWithCallback(() => {
      if (actor.probeDestroyed || !actor.manager.isCurrentGlobal) return;
      for (const [objectId, entry] of wrappers) {
        if (entry.ref.get()) continue;
        wrappers.delete(objectId);
        if (!registered.has(objectId) && Number.isSafeInteger(entry.lease) && entry.lease > 0) {
          actor.sendAsyncMessage("BridgeObjectRelease", { objectId, lease: entry.lease });
        }
      }
    }, 1000, Ci.nsITimer.TYPE_REPEATING_SLACK);
    let sequence = 0;
    function encode(value, seen = new Set()) {
      if (value === null) return { type: "null" };
      switch (typeof value) {
        case "undefined": return { type: "undefined" };
        case "boolean": return { type: "boolean", value };
        case "string": return { type: "string", value };
        case "number": return { type: "number", value: Number.isFinite(value) ? value : String(value) };
        case "object": {
          const waived = Cu.waiveXrays(value);
          const objectId = handles.get(waived);
          if (objectId !== undefined) return { type: "object", objectId };
          if ((!Array.isArray(waived) && !ArrayBuffer.isView(waived)) || seen.has(waived)) return { type: "unsupported" };
          seen.add(waived);
          try { return { type: "array", value: Array.from(waived, item => encode(item, seen)) }; }
          finally { seen.delete(waived); }
        }
        default: return { type: "unsupported" };
      }
    }
    function decode(value) {
      if (!value || value.type === "undefined" || value.type === "null") return undefined;
      if (value.type === "boolean" || value.type === "string") return value.value;
      if (value.type === "number") return typeof value.value === "number" ? value.value : Number(value.value);
      if (value.type === "object" && typeof value.objectId === "string" && Array.isArray(value.methods)) {
        return makeObject(value.objectId, value.methods, value.lease);
      }
      if (value.type === "array" && Array.isArray(value.value)) {
        const array = Cu.cloneInto([], window);
        const target = Cu.waiveXrays(array);
        for (const item of value.value) target.push(decode(item));
        return array;
      }
      return undefined;
    }
    function makeObject(objectId, methods, lease = 0) {
      const previous = wrappers.get(objectId);
      const existing = previous?.ref.get();
      if (existing) { previous.lease = lease; return existing; }
      const object = Cu.createObjectIn(window);
      const pageObject = Cu.waiveXrays(object);
      handles.set(pageObject, objectId);
      wrappers.set(objectId, { ref: Cu.getWeakReference(pageObject), lease });
      for (const entry of methods) {
        if (typeof entry.name !== "string") continue;
        const method = entry.name;
        Cu.exportFunction((...args) => {
          // An extracted method remains usable while its owning page wrapper is reachable through it.
          if (!pageObject || actor.probeDestroyed || !actor.manager.isCurrentGlobal) return undefined;
          if (actor.waitForBridge(binding) !== true) return undefined;
          const requestId = `${actor.manager.innerWindowId}:${++sequence}`;
          const raw = actor.waitForBridge(actor.sendQuery("BridgeCall", {
            requestId, objectId, method, args: args.map(arg => encode(arg)),
          }));
          if (typeof raw !== "string") return undefined;
          let response;
          try { response = JSON.parse(raw); } catch (_) { return undefined; }
          if (response.requestId !== requestId) return undefined;
          if (!response.ok) {
            throw Cu.cloneInto(new Error(response.error?.message || "Java interface invocation failed"), window);
          }
          return decode(response.value);
        }, object, { defineAs: method });
      }
      return object;
    }
    for (const entry of snapshot.interfaces) {
      if (typeof entry.name !== "string" || typeof entry.objectId !== "string" || !Array.isArray(entry.methods)) continue;
      Cu.waiveXrays(window)[entry.name] = makeObject(entry.objectId, entry.methods);
    }
  }

  handleEvent(event) {
    if (event.type !== "DOMWindowCreated" || !this.contentWindow ||
        event.target !== this.contentWindow.document) return;
    const window = this.contentWindow;
    const snapshotKey = `GeckoViewJavaBridge/session/browser/${this.browsingContext.browserId}`;
    const snapshot = Services.cpmm?.sharedData?.get(snapshotKey);
    if (snapshot?.interfaces?.length && !this.probeDestroyed && this.manager.isCurrentGlobal) {
      this.installBridge(window, snapshot);
    }
    // Shared data is published and flushed by the opted-in session before
    // navigation. Ordinary sessions never make a query or spin an event loop.
    const key = `GeckoViewJavaBridge/probe/browser/${this.browsingContext.browserId}`;
    if (Services.cpmm?.sharedData?.get(key) !== true ||
        this.probeDestroyed || !this.manager.isCurrentGlobal) return;
    dump(`JavaBridgeActorProof: document-start top=${this.browsingContext.top.id} frame=${this.browsingContext.id}\n`);
    const bridge = Cu.createObjectIn(window);
    Cu.exportFunction((left, right) => {
      if (this.probeDestroyed || !this.manager.isCurrentGlobal ||
          typeof left !== "number" || typeof right !== "number") return undefined;
      const result = this.waitForProbe("ProbeAdd", { left, right });
      return typeof result === "number" ? result : undefined;
    }, bridge, { defineAs: "add" });
    Cu.waiveXrays(window).nativeProbe = bridge;
  }
}
