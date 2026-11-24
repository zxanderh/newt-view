/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

import { GeckoViewActorParent } from "resource://gre/modules/GeckoViewActorParent.sys.mjs";

export class LoadURIDelegateParent extends GeckoViewActorParent {
  async receiveMessage({ name, data }) {
    switch (name) {
      case "GeckoView:OnLoadError": {
        // A stale actor or a subframe may still report its ordinary error, but
        // must not hand request-bound WebView TLS evidence to another page.
        const context = this.browsingContext;
        data = { ...data, topLevel: context === context?.top,
          currentDocument: this.manager === context?.currentWindowGlobal };
        if (!data.topLevel || !data.currentDocument) {
          delete data.certificateDer;
          delete data.failedRequestUrl;
          delete data.failedOriginalUrl;
          delete data.failedRedirect;
          delete data.failedGesture;
          delete data.failedMethod;
          delete data.failedRequestId;
          delete data.failedSecurityError;
        }
        return this.eventDispatcher.sendRequestForResult(
          "GeckoView:OnLoadError",
          data
        );
      }
      default: {
        return super.receiveMessage({ name, data });
      }
    }
  }
}
