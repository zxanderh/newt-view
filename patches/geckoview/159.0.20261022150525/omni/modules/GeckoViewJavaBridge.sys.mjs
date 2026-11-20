/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

import { GeckoViewModule } from "resource://gre/modules/GeckoViewModule.sys.mjs";

// Per-session registration snapshots are published for newly created windows.
// The separate fixed probe is available only when explicitly enabled.
export class GeckoViewJavaBridge extends GeckoViewModule {
  onInit() {
    this.probeEnabled = false;
    this.snapshots = new Map();
    this.bindings = new Map();
    this.registerListener(["GeckoView:JavaBridgeProbeEnable", "GeckoView:JavaBridge:Update"]);
  }

  onEvent(event, data, callback) {
    if (event === "GeckoView:JavaBridge:Update") {
      try {
        const snapshot = JSON.parse(data.payload);
        if (snapshot.version !== 1 || typeof snapshot.sessionId !== "string" ||
            !Number.isSafeInteger(snapshot.generation) || !Array.isArray(snapshot.interfaces) ||
            (this.sessionId && this.sessionId !== snapshot.sessionId)) {
          throw new Error("Invalid Java bridge snapshot");
        }
        this.sessionId = snapshot.sessionId;
        this.snapshots.set(snapshot.generation, snapshot);
        this.currentGeneration = snapshot.generation;
        this.bridgeKey = `GeckoViewJavaBridge/session/browser/${this.browser.browsingContext.browserId}`;
        if (snapshot.interfaces.length) Services.ppmm.sharedData.set(this.bridgeKey, snapshot);
        else Services.ppmm.sharedData.delete(this.bridgeKey);
        Services.ppmm.sharedData.flush();
        this.retireUnbound();
        callback?.onSuccess();
      } catch (error) {
        callback?.onError(String(error));
      }
      return;
    }
    if (event === "GeckoView:JavaBridgeProbeEnable") {
      this.probeEnabled = data.enabled === true;
      this.probeKey = `GeckoViewJavaBridge/probe/browser/${this.browser.browsingContext.browserId}`;
      if (this.probeEnabled) {
        Services.ppmm.sharedData.set(this.probeKey, true);
      } else {
        Services.ppmm.sharedData.delete(this.probeKey);
      }
      Services.ppmm.sharedData.flush();
      dump(`JavaBridgeActorProof: enable=${this.probeEnabled} top=${this.browser.browsingContext.id}\n`);
      callback.onSuccess();
    }
  }

  bindActor(actor, binding) {
    if (this.bindings.has(actor)) return false;
    this.bindings.set(actor, binding);
    this.eventDispatcher.sendRequest("GeckoView:JavaBridge:Bind", {
      payload: JSON.stringify(binding.identity),
    });
    return true;
  }

  releaseActor(actor) {
    const binding = this.bindings.get(actor);
    if (!binding) return;
    this.bindings.delete(actor);
    this.eventDispatcher.sendRequest("GeckoView:JavaBridge:Release", {
      payload: JSON.stringify(binding.identity),
    });
    this.retireUnbound();
  }

  retireUnbound() {
    for (const [generation, snapshot] of this.snapshots) {
      if (generation === this.currentGeneration ||
          [...this.bindings.values()].some(binding => binding.generation === generation)) continue;
      this.snapshots.delete(generation);
      this.eventDispatcher.sendRequest("GeckoView:JavaBridge:Retire", {
        payload: JSON.stringify({ version: 1, sessionId: snapshot.sessionId, generation }),
      });
    }
  }

  onDestroy() {
    this.probeEnabled = false;
    this.snapshots.clear();
    this.bindings.clear();
    if (this.bridgeKey) Services.ppmm.sharedData.delete(this.bridgeKey);
    if (this.probeKey) {
      Services.ppmm.sharedData.delete(this.probeKey);
    }
    Services.ppmm.sharedData.flush();
  }
}
