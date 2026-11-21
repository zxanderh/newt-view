/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

import { GeckoViewActorChild } from "resource://gre/modules/GeckoViewActorChild.sys.mjs";

export class ScrollDelegateChild extends GeckoViewActorChild {
  // eslint-disable-next-line complexity
  handleEvent(aEvent) {
    debug`handleEvent: ${aEvent.type}`;

    switch (aEvent.type) {
      case "mozvisualscroll": {
        const x = {};
        const y = {};
        this.contentWindow.windowUtils.getVisualViewportOffset(x, y);
        this.sendAsyncMessage("GeckoView:ScrollChanged", {
          scrollX: x.value,
          scrollY: y.value,
        });
        break;
      }
    }
    this.publishWebViewMetrics();
  }

  publishWebViewMetrics() {
    const context = this.browsingContext;
    if (!context || context !== context.top || !this.contentWindow) {
      return;
    }
    const window = this.contentWindow;
    const { width, height } = window.windowUtils.getRootBounds();
    const scale = window.devicePixelRatio * (window.visualViewport?.scale ?? 1);
    const previous = this.webViewMetrics;
    if (!width || !height ||
        (previous?.width === width && previous.height === height && previous.scale === scale)) {
      return;
    }
    this.webViewMetrics = { width, height, scale };
    this.sendAsyncMessage("GeckoView:WebViewScrollMetrics", this.webViewMetrics);
  }
}

const { debug } = ScrollDelegateChild.initLogging("ScrollDelegate");
