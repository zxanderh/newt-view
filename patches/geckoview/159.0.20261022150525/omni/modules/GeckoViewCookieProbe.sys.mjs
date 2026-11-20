/* Opt-in diagnostic. The synthetic channels below are never opened. */
import { NetUtil } from "resource://gre/modules/NetUtil.sys.mjs";

let state = {};
export const GeckoViewCookieProbe = {
  async onEvent(event, data, callback) {
    try {
      if (event.endsWith(":Run")) {
        const base = data.baseUrl;
        const token = data.token;
        const phase = data.phase || "seed";
        if (phase !== "seed" && phase !== "verify") throw new Error("Invalid cookie phase");
        if (!/^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/.test(base) || !/^[A-Za-z0-9_-]+$/.test(token)) {
          throw new Error("Invalid loopback fixture arguments");
        }
        const spec = `${base}/cookie-synthetic?token=${token}`;
        const uri = Services.io.newURI(spec);
        // Construct a first-party context only. No asyncOpen/open is called.
        const principal = Services.scriptSecurityManager.createContentPrincipal(uri, {});
        const channel = NetUtil.newChannel({
          uri,
          loadingPrincipal: principal,
          triggeringPrincipal: principal,
          securityFlags: Ci.nsILoadInfo.SEC_ALLOW_CROSS_ORIGIN_SEC_CONTEXT_IS_NULL |
            Ci.nsILoadInfo.SEC_COOKIES_INCLUDE,
          contentPolicyType: Ci.nsIContentPolicy.TYPE_DOCUMENT,
        });
        // A channel created without a real document otherwise receives Gecko's
        // blocking-all fallback CookieJarSettings, even for TYPE_DOCUMENT.
        // Initialise a per-channel jar with Gecko's actual normal-mode policy.
        const defaultJar = channel.loadInfo.cookieJarSettings;
        const defaultBehavior = defaultJar.cookieBehavior;
        const defaultBlocking = defaultJar.blockingAllContexts;
        const jar = Cc["@mozilla.org/cookieJarSettings;1"].createInstance(Ci.nsICookieJarSettings);
        jar.initWithURI(uri, false);
        channel.loadInfo.cookieJarSettings = jar;
        const context = {
          loadingPrincipalOrigin: channel.loadInfo.loadingPrincipal.origin,
          triggeringPrincipalOrigin: channel.loadInfo.triggeringPrincipal.origin,
          externalContentPolicyType: channel.loadInfo.externalContentPolicyType,
          cookiePolicy: channel.loadInfo.cookiePolicy,
          defaultCookieBehavior: defaultBehavior,
          defaultBlockingAll: defaultBlocking,
          cookieBehavior: jar.cookieBehavior,
          blockingAllContexts: jar.blockingAllContexts,
          rejectThirdPartyContexts: jar.rejectThirdPartyContexts,
          partitionKey: jar.partitionKey,
          cookieBehaviorPref: Services.prefs.getIntPref("network.cookie.cookieBehavior", -1),
        };
        const service = Cc["@mozilla.org/cookieService;1"].getService(Ci.nsICookieService);
        const before = service.getCookieStringFromHttp(uri, channel);
        if (phase === "seed") {
        service.setCookieStringFromHttp(uri, `gvSession=${token}; Path=/; SameSite=Lax`, channel);
        service.setCookieStringFromHttp(uri, `gvHttpOnly=${token}; Path=/; Max-Age=3600; HttpOnly; SameSite=Lax`, channel);
        service.setCookieStringFromHttp(uri, `gvSecure=${token}; Path=/; Secure; SameSite=Lax`, channel);
        service.setCookieStringFromHttp(uri, `gvExpired=${token}; Path=/; Max-Age=0; SameSite=Lax`, channel);
        }
        const after = service.getCookieStringFromHttp(uri, channel);
        state = {syntheticUrl: spec, before, after, channelOpened: false, context, phase, readOnly: phase === "verify",
          originAttributes: channel.loadInfo.originAttributes,
          persistenceBarrier: "unsupported; no durable flush asserted"};
        state.flushSupported = typeof Services.cookies.asyncWebViewFlush === "function";
        state.setResultSupported = typeof Services.cookies.setWebViewCookie === "function";
        if (state.setResultSupported && phase === "seed") {
          const cases = [
            ["valid", `gvAccepted=${token}; Path=/; SameSite=Lax`],
            ["idempotent", `gvAccepted=${token}; Path=/; SameSite=Lax`],
            ["invalidDomain", `gvRejected=${token}; Domain=invalid.example; Path=/`],
            ["deleteMissing", "gvMissing=gone; Path=/; Max-Age=0"],
            ["deleteExisting", "gvAccepted=gone; Path=/; Max-Age=0"],
          ];
          state.setResults = {};
          for (const [name, header] of cases) {
            state.setResults[name] = Services.cookies.setWebViewCookie(uri, header, channel);
          }
          state.afterSetResults = service.getCookieStringFromHttp(uri, channel);
        }
        if (state.flushSupported && phase === "seed") {
          await Services.cookies.asyncWebViewFlush();
          state.flushCompleted = true;
          state.persistenceBarrier = "native asyncWebViewFlush resolved";
        }
      }
      callback.onSuccess(JSON.stringify(state));
    } catch (error) {
      state = {error: String(error), persistenceBarrier: "unsupported; no durable flush asserted"};
      callback.onError(String(error));
    }
  },
};
