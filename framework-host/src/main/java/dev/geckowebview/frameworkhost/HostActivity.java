package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.os.Bundle;
import android.webkit.WebView;

/** Deliberately depends only on Android framework classes, never on Gecko. */
public final class HostActivity extends Activity {
    WebView webView;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        webView = new WebView(this);
        setContentView(webView);
    }

    @Override public void onDestroy() {
        webView.destroy();
        super.onDestroy();
    }
}

