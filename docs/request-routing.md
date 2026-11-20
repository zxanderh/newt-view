# Gecko request ownership routing

The [first two-session routing probe](../artifacts/engine-proofs-20261109-190610-780161/routing-result.json) observed eight `http-on-opening-request` notifications: each session's main document, subframe, fetch, and redirect request. All eight were delivered to the correct session listener, with zero unrouted requests or reported routing errors. Both pages completed. The probe overall failed its ten-URL gate because neither redirect-final channel appeared at the opening notification; the result does not establish interception of the final redirect destination.

The [revised two-stage run](../artifacts/engine-proofs-20261109-191443-839862/routing-result.json) passed its routing gate: all ten unique fixture URLs reached their owning session. It recorded 18 routed notifications out of 18 observed, with eight at `http-on-opening-request` and ten at `http-on-modify-request`; neither session observed its redirect-final URL at opening (`openingMissingA` and `openingMissingB` both contain `final`). The later modify notification does not prove that an opening-stage interception hook can intercept a redirect-final channel; that gap requires its own solution and test.

## Ownership and metadata

The pinned `GeckoViewActorParent.sys.mjs` resolves an actor's top browsing context to its `embedderElement`, the browser's `documentGlobal`, and `window.moduleManager.eventDispatcher`. The diagnostic tries the channel's frame, associated, then browsing context, finds the top context and uses that window's session dispatcher. The channel observer's scope is an explicit set of loopback fixture URLs. The URL tokens are **test verification only**: production routing must derive ownership from authoritative channel and browsing-context state, not from URL contents or a global listener. Missing, destroyed, ambiguous or mismatched ownership must be handled explicitly. Two simultaneous sessions are a useful isolation check, not proof for every channel type, redirect or lifecycle state.

In the first run the HTTP header visitor recorded the real `X-Routing-Token` header on both fixture fetch and redirect requests, separately for each session. Request method, headers, context IDs, redirect-chain lengths, user-gesture activation, `isTopLevelLoad` and content-policy type are trace data, not established equivalents of Android's request fields. In particular, the top-level page's fetch had `isTopLevelLoad=true`, so that field alone **cannot** implement Android `isForMainFrame`. The observed external content-policy types were 6 for the main document, 7 for its subframe document, and 20 for fetch/redirect; use the pinned Gecko constants and validate actual document/subdocument behavior before proposing a mapping. Header timing, redirect semantics and Android gesture equivalence also need comparison fixtures.

This test does not establish full service-worker or shared-worker attribution. The pinned load-info interfaces allow absent associated browsing contexts in those cases; no session should be inferred from the URL or assigned to an arbitrary active view. Production work must test those channels, navigation and view destruction, process switches, and any missing-context policy separately.

## Rerun

With the patched engine-probe APK built and the device and backup configured, run the gated runner (which installs the APK):

```sh
python3 tools/engine_feasibility.py --probe routing
```

The runner's device and fixture options are listed by `python3 tools/engine_feasibility.py --help`. Inspect the generated routing result's per-session traces, `topic`, `openingMissingA`, `openingMissingB`, and engine errors; a successful routing result is not an interception or Android metadata parity claim.
