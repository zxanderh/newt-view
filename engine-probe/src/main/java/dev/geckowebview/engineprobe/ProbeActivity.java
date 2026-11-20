package dev.geckowebview.engineprobe;

import android.app.Activity;
import android.os.Bundle;

public final class ProbeActivity extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        EngineEntry.start(this, false);
    }
}

