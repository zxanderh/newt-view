const MAX_ICON_BYTES = 64 * 1024;
const MAX_ICON_DIMENSION = 256;

function sameOrigin(uri, page) {
  try {
    Services.scriptSecurityManager.checkSameOriginURI(uri, page, false, false);
    return true;
  } catch {
    return false;
  }
}

function smallPng(bytes) {
  if (bytes.length < 33) return false;
  const header = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (header.getUint32(0) !== 0x89504e47 || header.getUint32(4) !== 0x0d0a1a0a ||
      header.getUint32(8) !== 13 || header.getUint32(12) !== 0x49484452) return false;
  const width = header.getUint32(16);
  const height = header.getUint32(20);
  return width > 0 && width <= MAX_ICON_DIMENSION && height > 0 && height <= MAX_ICON_DIMENSION;
}

class IconRequest {
  QueryInterface = ChromeUtils.generateQI([
    "nsIStreamListener", "nsIInterfaceRequestor", "nsIChannelEventSink",
  ]);

  constructor(link, pageURI, uri, complete) {
    this.pageURI = pageURI;
    this.complete = complete;
    this.bytes = new Uint8Array(MAX_ICON_BYTES);
    this.length = 0;
    const principal = link.nodePrincipal;
    const channel = Services.io.newChannelFromURI(
      uri, link, principal, principal,
      Ci.nsILoadInfo.SEC_REQUIRE_SAME_ORIGIN_INHERITS_SEC_CONTEXT |
        Ci.nsILoadInfo.SEC_DISALLOW_SCRIPT,
      Ci.nsIContentPolicy.TYPE_INTERNAL_IMAGE_FAVICON
    ).QueryInterface(Ci.nsIHttpChannel);
    const referrer = Cc["@mozilla.org/referrer-info;1"].createInstance(Ci.nsIReferrerInfo);
    referrer.initWithElement(link);
    channel.referrerInfo = referrer;
    channel.loadGroup = link.ownerDocument.documentLoadGroup;
    channel.loadFlags |= Ci.nsIRequest.LOAD_BACKGROUND;
    channel.QueryInterface(Ci.nsIHttpChannelInternal).blockAuthPrompt = true;
    channel.notificationCallbacks = this;
    this.channel = channel;
  }

  getInterface(iid) { return this.QueryInterface(iid); }

  asyncOnChannelRedirect(oldChannel, newChannel, flags, callback) {
    if (!sameOrigin(newChannel.URI, this.pageURI)) {
      callback.onRedirectVerifyCallback(Cr.NS_ERROR_DOM_BAD_URI);
      return;
    }
    this.channel = newChannel;
    callback.onRedirectVerifyCallback(Cr.NS_OK);
  }

  onStartRequest(request) {
    if (request.QueryInterface(Ci.nsIChannel).contentLength > MAX_ICON_BYTES) this.cancel();
  }

  onDataAvailable(request, stream, offset, count) {
    if (count > this.bytes.length - this.length) {
      this.cancel();
      return;
    }
    const input = Cc["@mozilla.org/binaryinputstream;1"].createInstance(Ci.nsIBinaryInputStream);
    input.setInputStream(stream);
    this.bytes.set(input.readByteArray(count), this.length);
    this.length += count;
  }

  onStopRequest(request, status) {
    this.channel = null;
    const channel = request.QueryInterface(Ci.nsIHttpChannel);
    const bytes = this.bytes.subarray(0, this.length);
    this.complete(Components.isSuccessCode(status) && channel.requestSucceeded &&
      channel.contentType === "image/png" && smallPng(bytes) ? bytes.toBase64() : null);
  }

  cancel() { this.channel?.cancel(Cr.NS_BINDING_ABORTED); }
}

export class GeckoViewWebViewIconChild extends JSWindowActorChild {
  generation = 0;
  visible = false;

  handleEvent(event) {
    if (event.type === "pageshow" || event.type === "pagehide") {
      if (event.target !== this.document) return;
      this.visible = event.type === "pageshow";
      if (this.visible) this.publish();
      else this.cancel();
      return;
    }
    const link = event.target;
    if (link.ownerDocument === this.document &&
        link.rel?.toLowerCase().split(/\s+/).includes("icon") && link.getAttribute("href")) {
      this.load(link).catch(() => {});
    }
  }

  async load(link) {
    const page = this.document.documentURIObject;
    if (!page.schemeIs("http") && !page.schemeIs("https")) return;
    const uri = Services.io.newURI(link.href);
    if (!sameOrigin(uri, page) || uri.userPass) return;
    this.cancel();
    const generation = this.generation;
    if (!(await this.sendQuery("WebViewIcon:Authorize")) || generation !== this.generation) return;
    this.pending = new IconRequest(link, page, uri, png => {
      if (generation !== this.generation) return;
      this.pending = null;
      if (!png) return;
      this.icon = png;
      this.publish();
    });
    this.pending.channel.asyncOpen(this.pending);
  }

  publish() {
    if (this.visible && this.icon) this.sendAsyncMessage("WebViewIcon:Available", { png: this.icon });
  }

  cancel() {
    this.generation++;
    this.pending?.cancel();
    this.pending = null;
  }

  didDestroy() { this.cancel(); }
}
