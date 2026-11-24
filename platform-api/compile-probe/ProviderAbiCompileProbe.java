package dev.geckowebview.platformapi;

import android.webkit.WebView;
import android.webkit.WebViewDelegate;
import android.webkit.WebViewFactory;
import android.webkit.WebViewFactoryProvider;
import android.webkit.WebViewProvider;
import android.webkit.WebResourceError;
import android.webkit.SslErrorHandler;

/** Compile-only proof that the captured factory and hidden nested type signatures resolve. */
public abstract class ProviderAbiCompileProbe implements WebViewFactoryProvider {
  @Override
  public WebViewProvider createWebView(
      final WebView webView, final WebView.PrivateAccess privateAccess) {
    privateAccess.super_computeScroll();
    return null;
  }

  protected WebViewDelegate delegate;
  protected WebViewFactory.StartupTimestamps startupTimestamps;

  // The public SDK hides this constructor; the captured provider ABI exposes it.
  protected WebResourceError error = new WebResourceError() {
    @Override public int getErrorCode() { return -1; }
    @Override public CharSequence getDescription() { return "compile-only probe"; }
  };

  /** The captured SystemApi constructor supports subclassing from the provider. */
  protected static final class SslHandlerProbe extends SslErrorHandler {
    @Override public void cancel() {}
    @Override public void proceed() {}
    void exercise() { cancel(); proceed(); }
  }
}
