/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

import { GeckoViewActorChild } from "resource://gre/modules/GeckoViewActorChild.sys.mjs";

const lazy = {};

ChromeUtils.defineESModuleGetters(lazy, {
  LoadURIDelegate: "resource://gre/modules/LoadURIDelegate.sys.mjs",
});

// Implements nsILoadURIDelegate.
export class LoadURIDelegateChild extends GeckoViewActorChild {
  // nsILoadURIDelegate.
  handleLoadError(aUri, aError, aErrorModule, aFailedChannel) {
    debug`handleLoadError: uri=${aUri && aUri.spec}
                             displaySpec=${aUri && aUri.displaySpec}
                             error=${aError}`;
    let errorClass = 0;
    try {
      const nssErrorsService = Cc[
        "@mozilla.org/nss_errors_service;1"
      ].getService(Ci.nsINSSErrorsService);
      errorClass = nssErrorsService.getErrorClass(aError);
    } catch (e) {}

    const msg = {
      uri: aUri && aUri.spec,
      error: aError,
      errorModule: aErrorModule,
      errorClass,
    };

    // Evidence belongs to this failed request, never to a URL-global cache.
    // Existing onLoadError consumers continue to receive the original fields.
    // Restrict the added WebView metadata to the current top-level actor.
    try {
      const context = this.browsingContext;
      const failedRequestUrl = aFailedChannel?.URI?.spec;
      if (context && context === context.top && failedRequestUrl && failedRequestUrl === aUri?.spec) {
        msg.failedRequestUrl = failedRequestUrl;
        msg.failedOriginalUrl = aFailedChannel.originalURI?.spec;
        try {
          msg.failedRedirect = aFailedChannel.loadInfo.redirectChain.length > 0;
          msg.failedGesture = aFailedChannel.loadInfo.hasValidUserGestureActivation;
          msg.failedMethod = aFailedChannel.QueryInterface(Ci.nsIHttpChannel).requestMethod;
        } catch (ignored) {}
        // NS_ERROR_MODULE_SECURITY
        if (aErrorModule === 21) {
          const securityInfo = aFailedChannel.securityInfo;
          const der = securityInfo?.serverCert?.getRawDER();
          const securityError = securityInfo?.errorCode;
          // Bound IPC size and avoid spreading an arbitrary-length array.
          if (der?.length && der.length <= 65536 &&
              Number.isSafeInteger(securityError) && securityError !== 0) {
            let binary = "";
            for (let i = 0; i < der.length; i += 4096) {
              binary += String.fromCharCode(...der.slice(i, i + 4096));
            }
            msg.certificateDer = btoa(binary);
            msg.failedSecurityError = securityError;
            try {
              const id = aFailedChannel.QueryInterface(Ci.nsIIdentChannel).channelId;
              if (Number.isSafeInteger(id) && id > 0) msg.failedRequestId = String(id);
            } catch (ignored) {}
          }
        }
      }
    } catch (ignored) {
      // An unavailable channel or security info must not alter error handling.
    }

    let errorPagePromise = this.sendQuery("GeckoView:OnLoadError", msg);

    return lazy.LoadURIDelegate.handleLoadError(
      this.contentWindow,
      errorPagePromise
    );
  }
}

LoadURIDelegateChild.prototype.QueryInterface = ChromeUtils.generateQI([
  "nsILoadURIDelegate",
]);

const { debug, warn } = LoadURIDelegateChild.initLogging("LoadURIDelegate");
