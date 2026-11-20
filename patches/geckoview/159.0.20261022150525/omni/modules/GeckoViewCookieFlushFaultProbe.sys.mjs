/* Staging-only diagnostic; run only in a fresh dedicated engine-probe profile. */
import { NetUtil } from "resource://gre/modules/NetUtil.sys.mjs";
import { EventDispatcher } from "resource://gre/modules/Messaging.sys.mjs";

function bounded(promise, timeoutMs) {
  const timer = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
  const timeout = new Promise(resolve => {
    timer.initWithCallback(() => resolve({ state: "timeout" }), timeoutMs, Ci.nsITimer.TYPE_ONE_SHOT);
  });
  const observed = Promise.resolve(promise).then(
    () => ({ state: "resolved" }),
    error => ({ state: "rejected", error: String(error) })
  );
  return Promise.race([observed, timeout]).finally(() => timer.cancel());
}

function queryRows(connection, host) {
  const rows = [];
  const statement = connection.createStatement(
    "SELECT name, value FROM moz_cookies WHERE host = :host ORDER BY name"
  );
  try {
    statement.params.host = host;
    while (statement.executeStep()) rows.push([statement.getUTF8String(0), statement.getUTF8String(1)]);
  } finally {
    statement.finalize();
  }
  return rows;
}

/**
 * Force a real SQLITE_BUSY checkpoint with a second connection's older WAL
 * snapshot, then release that reader and prove recovery. Never use a real
 * user's profile; this writes persistent cookies to the current profile.
 */
export async function runCookieFlushFaultProbe(baseUrl, token) {
  if (!/^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/.test(baseUrl) ||
      !/^[A-Za-z0-9_-]{1,96}$/.test(token)) throw new Error("Invalid fixture arguments");
  const result = { status: "failed", profileScoped: true, readerReleased: false };
  const uri = Services.io.newURI(`${baseUrl}/cookie-flush-fault?token=${token}`);
  const principal = Services.scriptSecurityManager.createContentPrincipal(uri, {});
  const channel = NetUtil.newChannel({ uri, loadingPrincipal: principal, triggeringPrincipal: principal,
    securityFlags: Ci.nsILoadInfo.SEC_ALLOW_CROSS_ORIGIN_SEC_CONTEXT_IS_NULL | Ci.nsILoadInfo.SEC_COOKIES_INCLUDE,
    contentPolicyType: Ci.nsIContentPolicy.TYPE_DOCUMENT });
  const jar = Cc["@mozilla.org/cookieJarSettings;1"].createInstance(Ci.nsICookieJarSettings);
  jar.initWithURI(uri, false);
  channel.loadInfo.cookieJarSettings = jar;
  const set = (name, value) => Services.cookies.setWebViewCookie(uri,
    `${name}=${value}; Path=/; Max-Age=3600; SameSite=Lax`, channel);
  const file = Services.dirsvc.get("ProfD", Ci.nsIFile);
  if (file.leafName !== `cookie-flush-fault-${token}`) {
    throw new Error("Fault injection requires the matching fresh probe profile");
  }
  file.append("cookies.sqlite");
  const seed = `faultSeed_${token.replace(/-/g, "_")}`;
  const later = `faultLater_${token.replace(/-/g, "_")}`;
  let reader, select, pending;
  try {
    result.seedAccepted = set(seed, "one");
    result.initialFlush = await bounded(Services.cookies.asyncWebViewFlush(), 15000);
    if (!result.seedAccepted || result.initialFlush.state !== "resolved") throw new Error("Seed setup failed");
    // An unshared connection is required: sharing Gecko's SQLite cache can
    // block writes instead of producing the intended WAL checkpoint conflict.
    reader = Services.storage.openUnsharedDatabase(file);
    let mode = reader.createStatement("PRAGMA journal_mode");
    try { result.journalMode = mode.executeStep() ? mode.getUTF8String(0) : null; }
    finally { mode.finalize(); }
    result.beforeRows = queryRows(reader, "127.0.0.1");
    if (result.journalMode?.toLowerCase() !== "wal") throw new Error("Cookie DB is not WAL");
    reader.executeSimpleSQL("BEGIN DEFERRED TRANSACTION");
    select = reader.createStatement("SELECT name, value FROM moz_cookies WHERE host = :host ORDER BY name");
    select.params.host = "127.0.0.1";
    result.readerSawRow = select.executeStep();
    if (result.readerSawRow) result.readerFirstRow = [select.getUTF8String(0), select.getUTF8String(1)];
    if (!result.readerSawRow) throw new Error("Reader did not hold a populated snapshot");
    result.secondAccepted = set(later, "two");
    if (!result.secondAccepted) throw new Error("Second set was rejected");
    const started = Date.now();
    EventDispatcher.instance.sendRequest("GeckoView:CookieFlushFaultProbe:Phase", { phase: "checkpoint-start" });
    try {
      pending = Services.cookies.asyncWebViewFlush();
      result.blockedFlush = await bounded(pending, 15000);
      result.blockedElapsedMs = Date.now() - started;
      result.heldReaderRows = queryRows(reader, "127.0.0.1");
    } finally {
      EventDispatcher.instance.sendRequest("GeckoView:CookieFlushFaultProbe:Phase", { phase: "checkpoint-end" });
    }
  } catch (error) {
    result.error = String(error);
  } finally {
    // Do not leave a live SQLite reader behind, even if the barrier times out.
    if (select) try { select.finalize(); } catch (error) { result.readerFinalizeError = String(error); }
    if (reader) {
      try { reader.executeSimpleSQL("ROLLBACK"); } catch (error) { result.rollbackError = String(error); }
      try { reader.close(); result.readerReleased = true; } catch (error) { result.readerCloseError = String(error); }
    }
  }
  // A timeout is recorded as failure. Settle the original request only after
  // releasing the reader, before issuing the recovery checkpoint.
  if (pending && result.blockedFlush?.state === "timeout") result.pendingAfterRelease = await bounded(pending, 15000);
  if (result.readerReleased) {
    try {
      result.recoveryFlush = await bounded(Services.cookies.asyncWebViewFlush(), 15000);
      const verify = Services.storage.openUnsharedDatabase(file);
      try { result.afterRows = queryRows(verify, "127.0.0.1"); }
      finally { verify.close(); }
    } catch (error) { result.recoveryError = String(error); }
  }
  const contains = (rows, name, value) => Array.isArray(rows) && rows.some(row => row[0] === name && row[1] === value);
  result.status = result.blockedFlush?.state === "rejected" && result.readerReleased &&
    result.recoveryFlush?.state === "resolved" && contains(result.beforeRows, seed, "one") &&
    contains(result.heldReaderRows, seed, "one") && !contains(result.heldReaderRows, later, "two") &&
    contains(result.afterRows, seed, "one") && contains(result.afterRows, later, "two") ? "passed" : "failed";
  result.limitations = "Isolated WAL reader/checkpoint conflict only; no OS crash or sticky write-failure test.";
  return result;
}

// Startup registers this listener only for the explicit diagnostic event.
export const GeckoViewCookieFlushFaultProbe = {
  async onEvent(event, data, callback) {
    if (event !== "GeckoView:CookieFlushFaultProbe:Run") return;
    try {
      callback.onSuccess(JSON.stringify(await runCookieFlushFaultProbe(data.baseUrl, data.token)));
    } catch (error) {
      callback.onSuccess(JSON.stringify({ status: "failed", error: String(error) }));
    }
  },
};
