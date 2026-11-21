/* Parent-process bridge to the active Gecko cookie store. */
import { NetUtil } from "resource://gre/modules/NetUtil.sys.mjs";

function firstPartyChannel(spec) {
  if (typeof spec !== "string" || !spec) throw new Error("Cookie URL is required");
  const uri = Services.io.newURI(/^[a-z][a-z0-9+.-]*:\/\//i.test(spec) ? spec : `http://${spec}`);
  if (!(uri.schemeIs("http") || uri.schemeIs("https")) || !uri.host) throw new Error("Unsupported cookie URL");
  const principal = Services.scriptSecurityManager.createContentPrincipal(uri, {});
  const channel = NetUtil.newChannel({ uri, loadingPrincipal: principal, triggeringPrincipal: principal,
    securityFlags: Ci.nsILoadInfo.SEC_ALLOW_CROSS_ORIGIN_SEC_CONTEXT_IS_NULL | Ci.nsILoadInfo.SEC_COOKIES_INCLUDE,
    contentPolicyType: Ci.nsIContentPolicy.TYPE_DOCUMENT });
  const jar = Cc["@mozilla.org/cookieJarSettings;1"].createInstance(Ci.nsICookieJarSettings);
  jar.initWithURI(uri, false);
  channel.loadInfo.cookieJarSettings = jar;
  return { uri, channel };
}
const service = () => Cc["@mozilla.org/cookieService;1"].getService(Ci.nsICookieService);
const policy = () => Services.prefs.getDefaultBranch("network.cookie.webview.");

export const GeckoViewCookieManager = {
  onEvent(event, data, callback) {
    try {
      switch (event) {
        case "GeckoView:CookieManager:GetAccept":
          callback.onSuccess(policy().getBoolPref("accept", true));
          return;
        case "GeckoView:CookieManager:SetAccept":
          if (typeof data.accept !== "boolean") throw new Error("Cookie policy value is required");
          policy().setBoolPref("accept", data.accept);
          callback.onSuccess(null);
          return;
        case "GeckoView:CookieManager:Get": {
          const { uri, channel } = firstPartyChannel(data.url);
          callback.onSuccess(service().getCookieStringFromHttp(uri, channel) || null);
          return;
        }
        case "GeckoView:CookieManager:Set": {
          const { uri, channel } = firstPartyChannel(data.url);
          if (typeof data.value !== "string") throw new Error("Cookie value is required");
          if (typeof Services.cookies.setWebViewCookie !== "function") {
            throw new Error("Native cookie acceptance result unavailable");
          }
          callback.onSuccess(Services.cookies.setWebViewCookie(uri, data.value, channel));
          return;
        }
        case "GeckoView:CookieManager:Has":
          callback.onSuccess(Services.cookies.cookies.length > 0);
          return;
        case "GeckoView:CookieManager:RemoveSession": {
          const cookies = Services.cookies.sessionCookies;
          for (const cookie of cookies) Services.cookies.remove(cookie.host, cookie.name, cookie.path, cookie.originAttributes);
          callback.onSuccess(cookies.length > 0);
          return;
        }
        case "GeckoView:CookieManager:RemoveAll": {
          const hadCookies = Services.cookies.cookies.length > 0;
          Services.cookies.removeAll();
          callback.onSuccess(hadCookies);
          return;
        }
        case "GeckoView:CookieManager:Flush": {
          if (typeof Services.cookies.asyncWebViewFlush !== "function") throw new Error("Native cookie flush barrier unavailable");
          Services.cookies.asyncWebViewFlush().then(() => callback.onSuccess(null), error => callback.onError(String(error)));
          return;
        }
        default: throw new Error(`Unsupported cookie operation ${event}`);
      }
    } catch (error) { callback.onError(String(error)); }
  },
};
