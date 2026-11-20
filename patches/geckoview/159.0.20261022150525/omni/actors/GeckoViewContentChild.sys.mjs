/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

import { GeckoViewActorChild } from "resource://gre/modules/GeckoViewActorChild.sys.mjs";

// This needs to match ScreenLength.java
const SCREEN_LENGTH_TYPE_PIXEL = 0;
const SCREEN_LENGTH_TYPE_VISUAL_VIEWPORT_WIDTH = 1;
const SCREEN_LENGTH_TYPE_VISUAL_VIEWPORT_HEIGHT = 2;
const SCREEN_LENGTH_DOCUMENT_WIDTH = 3;
const SCREEN_LENGTH_DOCUMENT_HEIGHT = 4;

// This need to match PanZoomController.java
const SCROLL_BEHAVIOR_SMOOTH = 0;
const SCROLL_BEHAVIOR_AUTO = 1;

const SCREEN_ORIENTATION_PORTRAIT = 0;
const SCREEN_ORIENTATION_LANDSCAPE = 1;

const lazy = {};

ChromeUtils.defineESModuleGetters(lazy, {
  PrivacyFilter: "resource://gre/modules/sessionstore/PrivacyFilter.sys.mjs",
});

// Convert a result using the same broad value rules as Chromium's
// V8ValueConverter and JSONWriter. Keep this in the privileged module realm:
// page code may replace JSON.stringify or define its own toJSON methods.
function serializeWebViewResult(value) {
  const unsupported = Symbol("unsupported");
  const binary = Symbol("binary");
  const active = new Set();
  const encoder = new TextEncoder();
  const utf8 = value => new TextDecoder().decode(encoder.encode(value));
  const quote = value => JSON.stringify(utf8(value))
    .replace(/</g, "\\u003C").replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029");
  const compareKeys = (a, b) => {
    const left = encoder.encode(a);
    const right = encoder.encode(b);
    for (let i = 0; i < Math.min(left.length, right.length); ++i) {
      if (left[i] !== right[i]) return left[i] - right[i];
    }
    return left.length - right.length;
  };
  const number = (n, forceDouble = false) => {
    if (!Number.isFinite(n)) return unsupported;
    if (Object.is(n, -0)) return "-0.0";
    const text = n !== 0 && (Math.abs(n) >= 1e12 || Math.abs(n) < 1e-6)
      ? n.toExponential() : String(n);
    const isDouble = forceDouble || !Number.isInteger(n) || n < -2147483648 || n > 2147483647;
    return isDouble && !/[.eE]/.test(text) ? text + ".0" : text;
  };
  function convert(item, depth) {
    if (depth > 100) return unsupported;
    if (item === null) return "null";
    switch (typeof item) {
      case "boolean": return item ? "true" : "false";
      case "number": return number(item);
      case "string": return quote(item);
      case "object": break;
      default: return unsupported;
    }
    item = Cu.waiveXrays(item);
    const kind = ChromeUtils.getClassName(item, true);
    if (kind === "Date") {
      const seconds = Date.prototype.getTime.call(item) / 1000;
      return number(Number.isFinite(seconds) ? seconds : 0, true);
    }
    if (kind === "RegExp") return quote(RegExp.prototype.toString.call(item));
    if (kind === "ArrayBuffer" || kind === "SharedArrayBuffer" || ArrayBuffer.isView(item)) {
      throw binary;
    }
    if (active.has(item)) return "null";
    active.add(item);
    try {
      if (Array.isArray(item)) {
        const result = [];
        for (let i = 0; i < item.length; ++i) {
          let child;
          try {
            child = Object.prototype.hasOwnProperty.call(item, i) ? convert(item[i], depth + 1) : unsupported;
          } catch (error) {
            if (error === binary) throw error;
            child = "null";
          }
          result.push(child === unsupported ? "null" : child);
        }
        return "[" + result.join(",") + "]";
      }
      // Gecko DOM wrappers expose internal own properties that Blink deliberately
      // excludes when converting host objects.
      if (/^(?:HTML|SVG|XML|DOM)/.test(kind) || kind === "Window" || kind === "Document") return "{}";
      let keys;
      try { keys = Object.keys(item); }
      catch (_) { return "{}"; }
      const result = [];
      for (const key of keys) {
        let child;
        try { child = convert(item[key], depth + 1); }
        catch (error) {
          if (error === binary) throw error;
          child = "null";
        }
        if (child !== unsupported) result.push([key, child]);
      }
      result.sort((a, b) => compareKeys(a[0], b[0]));
      return "{" + result.map(([key, child]) => quote(key) + ":" + child).join(",") + "}";
    } finally {
      active.delete(item);
    }
  }
  try {
    const result = convert(value, 0);
    return result === unsupported ? "null" : result;
  } catch (_) {
    return "";
  }
}

export class GeckoViewContentChild extends GeckoViewActorChild {
  constructor() {
    super();
    this.lastOrientation = SCREEN_ORIENTATION_PORTRAIT;
  }

  actorCreated() {
    this.pageShow = new Promise(resolve => {
      this.receivedPageShow = resolve;
    });
  }

  toPixels(aLength, aType) {
    const { contentWindow } = this;
    if (aType === SCREEN_LENGTH_TYPE_PIXEL) {
      return aLength;
    } else if (aType === SCREEN_LENGTH_TYPE_VISUAL_VIEWPORT_WIDTH) {
      return aLength * contentWindow.visualViewport.width;
    } else if (aType === SCREEN_LENGTH_TYPE_VISUAL_VIEWPORT_HEIGHT) {
      return aLength * contentWindow.visualViewport.height;
    } else if (aType === SCREEN_LENGTH_DOCUMENT_WIDTH) {
      return aLength * contentWindow.document.body.scrollWidth;
    } else if (aType === SCREEN_LENGTH_DOCUMENT_HEIGHT) {
      return aLength * contentWindow.document.body.scrollHeight;
    }

    return aLength;
  }

  toScrollBehavior(aBehavior) {
    const { contentWindow } = this;
    if (!contentWindow) {
      return 0;
    }
    const { windowUtils } = contentWindow;
    if (aBehavior === SCROLL_BEHAVIOR_SMOOTH) {
      return windowUtils.SCROLL_MODE_SMOOTH;
    } else if (aBehavior === SCROLL_BEHAVIOR_AUTO) {
      return windowUtils.SCROLL_MODE_INSTANT;
    }
    return windowUtils.SCROLL_MODE_SMOOTH;
  }

  orientation() {
    const currentOrientationType = this.contentWindow?.screen.orientation.type;
    if (!currentOrientationType) {
      // Unfortunately, we don't know current screen orientation.
      // Return portrait as default.
      return SCREEN_ORIENTATION_PORTRAIT;
    }
    if (currentOrientationType.startsWith("landscape")) {
      return SCREEN_ORIENTATION_LANDSCAPE;
    }
    return SCREEN_ORIENTATION_PORTRAIT;
  }

  async evaluateWebViewJavascript(source) {
    const window = this.contentWindow;
    const document = window?.document;
    if (!window || !this.manager.isCurrentGlobal) {
      throw new Error("The page is no longer current");
    }

    // Like WebExtension MAIN-world execution, compilation permits execution in
    // the page global without requiring unsafe-eval in the page's CSP.
    let compiled;
    try {
      // Android transports source as Unicode text; replace lone UTF-16
      // surrogates as Chromium does before compiling the source.
      const normalized = new TextDecoder().decode(new TextEncoder().encode(source));
      const url = `data:text/javascript,${encodeURIComponent(normalized)}`;
      compiled = await ChromeUtils.compileScript(url, {
        hasReturnValue: true,
        filename: "<anonymous code>",
      });
    } catch (_) {
      return "null";
    }
    if (!this.manager.isCurrentGlobal || this.contentWindow !== window ||
        window.document !== document) {
      throw new Error("The page changed during JavaScript evaluation");
    }
    try {
      const value = compiled.executeInGlobal(window, { reportExceptions: false });
      return serializeWebViewResult(value);
    } catch (_) {
      return "null";
    }
  }

  receiveMessage(message) {
    const { name } = message;
    debug`receiveMessage: ${name}`;

    switch (name) {
      case "GeckoView:EvaluateWebViewJavascript":
        return this.evaluateWebViewJavascript(message.data.script);
      case "GeckoView:DOMFullscreenEntered": {
        const windowUtils = this.contentWindow?.windowUtils;
        const actor =
          this.contentWindow?.windowGlobalChild?.getActor("ContentDelegate");
        if (!windowUtils) {
          // If we are not able to enter fullscreen, tell the parent to just
          // exit.
          actor?.sendAsyncMessage("GeckoView:DOMFullscreenExit", {});
          break;
        }
        this.lastOrientation = this.orientation();
        let remoteFrameBC = message.data.remoteFrameBC;
        if (remoteFrameBC) {
          let remoteFrame = remoteFrameBC.embedderElement;
          if (!remoteFrame) {
            // This could happen when the page navigate away and trigger a
            // process switching during fullscreen transition, tell the parent
            // to just exit.
            actor?.sendAsyncMessage("GeckoView:DOMFullscreenExit", {});
            break;
          }

          windowUtils.remoteFrameFullscreenChanged(remoteFrame);
          break;
        }

        if (
          !windowUtils.handleFullscreenRequests() &&
          !this.contentWindow?.document.fullscreenElement
        ) {
          // If we don't actually have any pending fullscreen request
          // to handle, neither we have been in fullscreen, tell the
          // parent to just exit.
          actor?.sendAsyncMessage("GeckoView:DOMFullscreenExit", {});
        }
        break;
      }
      case "GeckoView:DOMFullscreenExited": {
        // During fullscreen, window size is changed. So don't restore viewport size.
        const restoreViewSize = this.orientation() == this.lastOrientation;
        this.contentWindow?.windowUtils.exitFullscreen(!restoreViewSize);
        break;
      }
      case "GeckoView:ZoomToInput": {
        const { contentWindow } = this;
        const dwu = contentWindow.windowUtils;

        const zoomToFocusedInput = function () {
          if (!dwu.flushApzRepaints()) {
            dwu.zoomToFocusedInput();
            return;
          }
          Services.obs.addObserver(function apzFlushDone() {
            Services.obs.removeObserver(apzFlushDone, "apz-repaints-flushed");
            dwu.zoomToFocusedInput();
          }, "apz-repaints-flushed");
        };

        zoomToFocusedInput();
        break;
      }
      case "GeckoView:UpdateInitData": {
        // Provide a hook for native code to detect a transfer.
        Services.obs.notifyObservers(
          this.docShell,
          "geckoview-content-global-transferred"
        );
        break;
      }
      case "GeckoView:ScrollBy": {
        const x = {};
        const y = {};
        const { contentWindow } = this;
        const { widthValue, widthType, heightValue, heightType, behavior } =
          message.data;
        contentWindow.windowUtils.getVisualViewportOffset(x, y);
        contentWindow.windowUtils.scrollToVisual(
          x.value + this.toPixels(widthValue, widthType),
          y.value + this.toPixels(heightValue, heightType),
          contentWindow.windowUtils.UPDATE_TYPE_MAIN_THREAD,
          this.toScrollBehavior(behavior)
        );
        break;
      }
      case "GeckoView:ScrollTo": {
        const { contentWindow } = this;
        const { widthValue, widthType, heightValue, heightType, behavior } =
          message.data;
        contentWindow.windowUtils.scrollToVisual(
          this.toPixels(widthValue, widthType),
          this.toPixels(heightValue, heightType),
          contentWindow.windowUtils.UPDATE_TYPE_MAIN_THREAD,
          this.toScrollBehavior(behavior)
        );
        break;
      }
      case "ContainsFormData": {
        return this.containsFormData();
      }
    }

    return null;
  }

  async containsFormData() {
    const { contentWindow } = this;
    let formdata = SessionStoreUtils.collectFormData(contentWindow);
    formdata = lazy.PrivacyFilter.filterFormData(formdata || {});
    if (formdata) {
      return true;
    }
    return false;
  }

  // eslint-disable-next-line complexity
  handleEvent(aEvent) {
    debug`handleEvent: ${aEvent.type}`;

    switch (aEvent.type) {
      case "pageshow": {
        this.receivedPageShow();
        break;
      }

      case "mozcaretstatechanged":
        if (
          aEvent.reason === "presscaret" ||
          aEvent.reason === "releasecaret"
        ) {
          this.sendAsyncMessage("GeckoView:PinOnScreen", {
            pinned: aEvent.reason === "presscaret",
          });
        }
        break;
    }
  }
}

const { debug, warn } = GeckoViewContentChild.initLogging("GeckoViewContent");
