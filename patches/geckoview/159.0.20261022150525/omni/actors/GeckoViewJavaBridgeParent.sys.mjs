/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

import { GeckoViewActorParent } from "resource://gre/modules/GeckoViewActorParent.sys.mjs";

export class GeckoViewJavaBridgeParent extends GeckoViewActorParent {
  didDestroy() {
    if (this.bindingModule) this.bindingModule.releaseActor(this);
    this.bindingModule = null;
    this.binding = null;
  }

  async receiveMessage({ name, data }) {
    const manager = this.window?.moduleManager;
    const module = manager?._modules.get("GeckoViewJavaBridge")?.impl;
    const current = () => module && this.manager.isCurrentGlobal &&
      this.window?.moduleManager === manager &&
      this.browsingContext.top === manager.browser.browsingContext;
    if (name === "BridgeBind") {
      if (!current() || this.binding) return false;
      const snapshot = module.snapshots.get(data.generation);
      if (!snapshot || snapshot.sessionId !== data.sessionId ||
          snapshot.generation !== module.currentGeneration) return false;
      const allowed = new Map();
      const registered = new Set();
      const leases = new Map();
      for (const entry of snapshot.interfaces) {
        if (typeof entry.objectId !== "string" || !Array.isArray(entry.methods)) continue;
        allowed.set(entry.objectId, new Set(entry.methods.map(method => method.name)));
        registered.add(entry.objectId);
      }
      const browsingContextId = String(this.browsingContext.id);
      const innerWindowId = String(this.manager.innerWindowId);
      const identity = { version: 1, sessionId: snapshot.sessionId, generation: snapshot.generation,
        bindingId: `${browsingContextId}:${innerWindowId}`, browsingContextId, innerWindowId };
      const binding = { sessionId: snapshot.sessionId, generation: snapshot.generation, allowed, registered, leases, identity };
      if (!module.bindActor(this, binding)) return false;
      this.binding = binding;
      this.bindingModule = module;
      return true;
    }
    if (name === "BridgeObjectRelease") {
      const binding = this.binding;
      if (!current() || !binding || typeof data.objectId !== "string" ||
          !Number.isSafeInteger(data.lease) || binding.registered.has(data.objectId) ||
          binding.leases.get(data.objectId) !== data.lease) return null;
      binding.leases.delete(data.objectId);
      binding.allowed.delete(data.objectId);
      manager.eventDispatcher.sendRequest("GeckoView:JavaBridge:ReleaseObject", {
        payload: JSON.stringify({ ...binding.identity, objectId: data.objectId, lease: data.lease }),
      });
      return null;
    }
    if (name === "BridgeCall") {
      const binding = this.binding;
      if (!current() || !binding || !binding.allowed.get(data.objectId)?.has(data.method) ||
          !Array.isArray(data.args) || typeof data.requestId !== "string") return null;
      const payload = JSON.stringify({ version: 1, sessionId: binding.sessionId,
        generation: binding.generation, bindingId: binding.identity.bindingId, requestId: data.requestId, objectId: data.objectId,
        method: data.method, args: data.args,
        browsingContextId: String(this.browsingContext.id),
        innerWindowId: String(this.manager.innerWindowId) });
      const raw = await manager.eventDispatcher.sendRequestForResult("GeckoView:JavaBridge:Call", { payload });
      if (!current() || this.binding !== binding || typeof raw !== "string") return null;
      let response;
      try { response = JSON.parse(raw); } catch (_) { return null; }
      if (response.version !== 1 || response.requestId !== data.requestId) return null;
      const authorizeReturned = value => {
        if (value?.type === "object" && typeof value.objectId === "string" && Array.isArray(value.methods)) {
          binding.allowed.set(value.objectId, new Set(value.methods.map(method => method.name)));
          if (!binding.registered.has(value.objectId) && Number.isSafeInteger(value.lease)) {
            binding.leases.set(value.objectId, value.lease);
          }
        } else if (value?.type === "array" && Array.isArray(value.value)) {
          for (const item of value.value) authorizeReturned(item);
        }
      };
      if (response.ok) authorizeReturned(response.value);
      return raw;
    }
    if (!module?.probeEnabled || !this.manager.isCurrentGlobal ||
        this.browsingContext.top !== manager.browser.browsingContext) {
      return name === "ProbeEnabled" ? false : null;
    }
    if (name === "ProbeEnabled") return true;
    if (name !== "ProbeAdd" || !Number.isFinite(data.left) ||
        !Number.isFinite(data.right)) return null;
    // Identity comes from the actor, never from the page's argument payload.
    dump(`JavaBridgeActorProof: parent-add frame=${this.browsingContext.id}\n`);
    const result = await manager.eventDispatcher.sendRequestForResult("GeckoView:JavaBridgeProbeCall", {
      left: data.left,
      right: data.right,
      browsingContextId: String(this.browsingContext.id),
      innerWindowId: String(this.manager.innerWindowId),
      topLevel: this.browsingContext === this.browsingContext.top,
    });
    // Java may complete after navigation or session opt-out. Recheck the
    // actor's authority before returning its result to content.
    if (!module.probeEnabled || !this.manager.isCurrentGlobal ||
        this.window?.moduleManager !== manager ||
        this.browsingContext.top !== manager.browser.browsingContext) return null;
    return result;
  }
}
