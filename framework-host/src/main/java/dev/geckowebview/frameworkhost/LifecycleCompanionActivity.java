package dev.geckowebview.frameworkhost;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.TextView;

/** Brief same-process activity transition for the lifecycle probe. */
public final class LifecycleCompanionActivity extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        TextView text = new TextView(this);
        text.setText("Lifecycle companion");
        setContentView(text);
        ProcessLifecycleActivity.companionEvent("companionOpened", this);
        new Handler(Looper.getMainLooper()).postDelayed(this::finish, 1000);
    }
}
