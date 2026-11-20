package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.os.Bundle;
import android.widget.LinearLayout;

/** Framework-only container for independently managed WebViews. */
public final class HttpHostActivity extends Activity {
    LinearLayout container;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        container = new LinearLayout(this);
        container.setOrientation(LinearLayout.VERTICAL);
        setContentView(container);
    }
}
