# Dynamic image preload draft gate

The runtime lifecycle diagnostic recorded a dynamic `link[rel=preload][as=image]` request before `disabled-complete` even while the per-top image flag was false. Its successful execution status is not a parity verdict.

The draft patch defers eligible link elements before `PreloadLinkElement` and retries when the existing top-context reenable traversal reaches the document. It holds weak references, checks that the link still belongs to the registered document and is connected, then revalidates the current rel/as/type/media/URI before using the normal preload path. It does not cancel already-started requests.

Before activation: review against Mozilla's link lifecycle, document destruction, adoption and weak-reference behavior; compile the exact patch. The code and its review assumptions remain unverified.

On a fresh profile and unique token, check server event order: a disabled dynamic image preload must make no request before the acknowledged reenable marker; after reenable it must make one eligible request and deliver normal load/error events. Capture stock behavior separately. Repeat for imagesrcset, href replacement, removal, rel/as/type/media changes, insertion in same/cross-origin frames, rapid toggles, adoption between documents with different top-level flags, duplicate/preexisting preloads, CSP denial, cookies/referrer, document destruction and weak collection. Check ordinary image-enabled preloads and non-image preload destinations continue normally. Keep the successful diagnostic status distinct from these assertions.

The patch does not handle image preloads from response Link headers or HTTP 103 Early Hints. Parser speculative preload-only retries, CSS image URLs, cross-origin process lifecycle and already-running network requests remain separate open gates. Do not claim full image policy parity from this patch.
