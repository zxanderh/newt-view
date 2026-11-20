# Staged design: WebView load headers on same-origin redirects

Status: design only, not an applicable patch. The active native source and patch inventory are untouched. No behavior or security parity is claimed.

The paired artifact `artifacts/provider-trial-20261119-191532-916114/provider-navigation-result.json` shows `X-Probe-Header` on the initial request but not its 302 destination; stock carries it to the destination, and both omit it on reload. Pinned `GeckoViewNavigation.sys.mjs` turns `Loader.additionalHeaders` into `LoadURIOptions.headers`; `nsDocShellLoadState::CreateFromLoadURIOptions` saves that stream (line 671), and `nsDocShell::CreateAndConfigureRealChannelForLoadState` calls `AddHeadersToChannel` (line 9313). `AddHeadersToChannel` consumes/parses the stream and calls `SetRequestHeader`, losing its provenance. `HttpBaseChannel::SetupReplacementChannel` copies Accept, and some UA/internal-redirect headers, but not arbitrary supplied headers for HTTP redirects. `nsHttpChannel::ProcessRedirection` constructs the replacement, calls SetupReplacementChannel, and then verifies before opening. `HttpBaseChannel::IsNewChannelSameOrigin` already uses `CheckSameOriginURI`.

## Intended narrowly scoped mechanism

1. Add a **chrome-only, WebView-opt-in** LoadURIOptions field default false. A wrapper-specific GeckoViewNavigation entry point sets it only for Android `loadUrl(url, additionalHeaders)`; do not enable it for GeckoView's normal Loader, history, reload or unrelated embedders. Carry the bit explicitly through `nsDocShellLoadState` copy and its serialized init record. Confirm exact parent/content validation in all constructors before implementation; a content-originated or forged IPC bit must not acquire privileged behavior. If authorization cannot be established, use a parent-only per-load capability assigned by the privileged navigation entry instead of trusting the bit.
2. At the existing `AddHeadersToChannel` parser, collect the exact validated name/value pairs from this stream while applying them normally, and attach an owned immutable map to the **actual newly constructed HTTP channel**, only if the authorized option is set. Preserve duplicate/header merging semantics and reject malformed input using the same code path. Do not collect headers by visiting network defaults. Ensure DocumentLoadListener's parent-created channel receives the load state and provenance; the same channel path may differ for non-remote/in-process loads and must be traced. If an HTTP child is constructed first, define a direction-checked parent transfer, never an independently trusted child field.
3. In real HTTP `nsHttpChannel::ProcessRedirection` replacement creation, before async verification/open, transfer provenance only for server 3xx and only if `IsNewChannelSameOrigin` succeeds for both the immediately preceding and original authorized origin. Permit HTTP(S) only. Carry the immutable provenance with the replacement channel across same-origin redirect chains. Once any redirect crosses origin or changes scheme, permanently discard the provenance, even if a later redirect returns to the original origin. Internal, transparent, HSTS, auth retry, service-worker and cache replacement paths need separate explicit decisions; never treat an internal synthetic channel as an unverified external redirect.
4. On the replacement copy only allowed explicitly supplied headers, and only when `GetRequestHeader` reports absent; never overwrite a value established by Gecko, authentication, cookies, cache policy, or other native machinery. Initially exclude Authorization, Proxy-Authorization, Cookie, Host, Connection, Transfer-Encoding, Content-Length, Origin, Referer, Sec-*, and Proxy-*; establish exact stock behavior and compatibility/security review before expanding. Do not propagate from captured request headers or browser-derived values. Reject CR/LF and invalid names through existing Gecko validation. The allowlist/denylist and behavior for an app-supplied duplicate are deliberately not finalized: validate stock semantics before implementation.
5. Keep provenance per channel and redirect chain only; no map keyed by URL, browsing context, or session, and no history-entry persistence. Release with channel on success, failure, cancellation or redirect veto. `reload`, another load, view destruction, and sibling sessions do not reuse it. Do not enable by global pref. Ensure listener composition remains untouched and that all existing redirect security checks remain effective.

## Required acceptance and failure cases before activation

- Verify stock and candidate on 301, 302, 303, 307 and 308 with multiple same-origin hops, exact original app headers, existing destination headers, empty header maps, case/duplicate values, and the observed reload behavior. Compare callback and fixture traces, not merely final page content.
- Two simultaneous views and overlapping same-URL loads with distinct maps; abort, replacement navigation, back/forward and reload; no provenance crosses load or session boundaries.
- Cross-origin, return-to-origin, HTTPS downgrade, HSTS upgrade, auth retry, credential and unsafe-header cases compared to stock with independent fixture servers. Prove no credential leakage and retain Gecko veto/security decisions; do not claim Android parity from the same-origin slice.
- Parent- and child-created document channels, cross-process navigation and replacement, iframe and redirect-veto cases; verify the marker cannot be supplied by web content, and ordinary GeckoView loads are unchanged.
- Engine unit tests for opt-in default, exact per-channel identity, native-header non-overwrite, origin boundary and cleanup; framework paired trials using the existing header fixture plus expanded cases. Test service-worker and intercepted-response redirects separately.

Activation requires an actual compiled patch, direction/authority review, tests and paired runtime evidence. Do not add this file or staged cookie patch 7 to the active manifest as an implementation.

## Pinned-source authority trace and concrete implementation sketch

`BrowsingContext::LoadURI` at `docshell/base/BrowsingContext.cpp:2322` may send a parent-created load to the content process (`cp->SendLoadURI` near line 2480). `nsDocShellLoadState::Serialize` at `nsDocShellLoadState.cpp:1673` stores the parent state in the target `ContentParent` keyed by `GetLoadIdentifier()`. On the return path, the IPC constructor at lines 205–229 takes that exact parent's pending state, calls `ValidateWithOriginalState`, and then steals `mSpeculativeListener`, which is parent-only. Without a match, the identifier must belong to the sending content process and its remote type must match. `DocumentLoadListener::Open` checks target context ownership and calls `CreateAndConfigureRealChannelForLoadState` at line 959. Therefore an opt-in payload stored solely on the original parent `nsDocShellLoadState`, never serialized in `DocShellLoadStateInit`, and restored from the matched validated original exactly like `mSpeculativeListener` has a parent-owned path to the real network channel; a forged child payload cannot set that member. This does not by itself prove all alternate load paths or content-process ownership checks; test them.

A practical minimal change would add a chrome WebIDL optional list `webViewRedirectHeaders` to `LoadURIOptions` default absent; set it only in GeckoViewNavigation's wrapper-specific `LoadUri` event generated by a new internal GeckoSession Loader option. Ordinary GeckoView load and HTML content omit it. In `CreateFromLoadURIOptions` require `XRE_IsParentProcess()` if the option was passed, validate/copy the supplied pairs into immutable parent-only state, and independently generate the normal initial `headers` input stream from the very same JS-validated map. Passing an explicit list avoids re-reading an IPC-serialized `headers` stream. Importantly the opt-in list must be the only source for redirected values; verify list/stream identity and don't accept an arbitrary mismatch between them from another privileged caller. The browser's privileged parent navigation method must execute this constructor in the parent; assert/test the process and reject otherwise.

Illustrative code shape (not compiled):

```cpp
// nsDocShellLoadState: no corresponding member in DocShellLoadStateInit.
Maybe<nsTArray<WebViewHeader>> mParentWebViewRedirectHeaders;

// CreateFromLoadURIOptions: only privileged parent-created wrapper loads.
if (options.mWebViewRedirectHeaders.WasPassed()) {
  NS_ENSURE_TRUE(XRE_IsParentProcess(), NS_ERROR_DOM_SECURITY_ERR);
  // Validate and copy name/value pairs from the explicit opt-in list. Ensure
  // normal HeadersStream is built from exactly this same validated list.
  loadState->mParentWebViewRedirectHeaders = MakeValidatedHeaders(options);
}

// IPC constructor: only after TakePendingLoadStateForId + validation succeeds.
mParentWebViewRedirectHeaders =
    std::move(originalState->mParentWebViewRedirectHeaders);

// Parent CreateAndConfigureRealChannelForLoadState: after initial header parse.
// Internal C++ setter attaches an immutable copy to this real channel only.
httpBaseChannel->SetWebViewRedirectHeaders(
    aLoadState->TakeParentWebViewRedirectHeaders());
```

A channel member, rather than URL/session storage or `LoadInfo`, avoids accidental forwarding to reload/other requests. Inside `nsHttpChannel::ProcessRedirection`, immediately after `SetupReplacementChannel` and before `AsyncOnChannelRedirect`, derive a real HTTP replacement implementation; if the opt-in member is present, redirect is an external server 3xx, both URIs are HTTP(S), and `IsNewChannelSameOrigin(newChannel)` succeeds, for each safe explicitly recorded pair call `GetRequestHeader` on the replacement and set only on `NS_ERROR_NOT_AVAILABLE`; leave existing values and any other errors untouched. Move/copy the member to this same-origin replacement, so a later cross-origin hop drops it permanently. Native method must preserve browser cancellation/veto and avoid treating `GetRequestHeader` failure other than not-available as absence. Existing Gecko auth stripping and all verification remain in force. Capture the original allowed origin to prevent A→B→A resurrection and explicitly reject credentials and hop-by-hop headers as listed above. A destination native header may be populated after this hook, so inspect subsequent request setup and test native non-overwrite before claiming that invariant.

This sketch is not yet a patch: confirm exact WebIDL binding type/API, channel implementation casts, copy-constructor propagation, stream identity/normal header application, same-process and process-switch cases, and reasoned response to SetRequestHeader errors. Restricting a chrome-only field to the provider-specific call site does not prevent other privileged Gecko code from opting in intentionally, but untrusted web content and forged child IPC cannot cause the parent-only member to appear. A unit test must prove this with a malformed content-originated IPC message. The controller must pass the wrapper opt-in with the matching map in the same load event; avoid separate dispatcher events and registration races.
