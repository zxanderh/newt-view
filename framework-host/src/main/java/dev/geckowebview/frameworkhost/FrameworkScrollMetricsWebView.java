package dev.geckowebview.frameworkhost;

import android.content.Context;
import android.webkit.WebView;

/** Test-only access to WebView's protected scroll metrics. */
final class FrameworkScrollMetricsWebView extends WebView {
    FrameworkScrollMetricsWebView(Context context) { super(context); }
    int rangeX() { return computeHorizontalScrollRange(); }
    int rangeY() { return computeVerticalScrollRange(); }
    int extentX() { return computeHorizontalScrollExtent(); }
    int extentY() { return computeVerticalScrollExtent(); }
    int offsetX() { return computeHorizontalScrollOffset(); }
    int offsetY() { return computeVerticalScrollOffset(); }
}
