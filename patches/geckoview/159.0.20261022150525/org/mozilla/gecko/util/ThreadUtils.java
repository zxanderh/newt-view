/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this file,
 * You can obtain one at http://mozilla.org/MPL/2.0/. */

package org.mozilla.gecko.util;

import android.os.Handler;
import android.os.Looper;
import android.util.Log;

public final class ThreadUtils {
  private static final String LOGTAG = "ThreadUtils";

  /**
   * Controls the action taken when a method like {@link
   * ThreadUtils#assertOnUiThread(AssertBehavior)} detects a problem.
   */
  public enum AssertBehavior {
    NONE,
    THROW,
  }

  // The embedding provider binds this once before Gecko uses its UI thread.
  // A single published holder keeps the thread and handler in agreement.
  private static final class UiBinding {
    final Looper looper;
    final Thread thread;
    final Handler handler;

    UiBinding(final Looper looper) {
      this.looper = looper;
      thread = looper.getThread();
      handler = new Handler(looper);
    }
  }

  private static volatile UiBinding sUiBinding = new UiBinding(Looper.getMainLooper());
  private static volatile boolean sUiBindingFrozen;

  /** Bind Gecko's UI thread once, before any UI thread or handler is observed. */
  public static synchronized void bindUiLooper(final Looper looper) {
    if (looper == null || Looper.myLooper() != looper) {
      throw new IllegalArgumentException("Gecko UI Looper must be the calling thread's Looper");
    }
    if (sUiBindingFrozen) {
      if (sUiBinding.looper != looper) {
        throw new IllegalStateException("Gecko UI Looper is already bound to " + sUiBinding.looper
            + "; cannot bind " + looper);
      }
      return;
    }
    if (sUiBinding.looper != looper) {
      sUiBinding = new UiBinding(looper);
    }
    sUiBindingFrozen = true;
  }

  private static UiBinding uiBinding() {
    if (!sUiBindingFrozen) {
      synchronized (ThreadUtils.class) {
        sUiBindingFrozen = true;
      }
    }
    return sUiBinding;
  }

  // Referenced directly from GeckoAppShell in highly performance-sensitive code (The extra
  // function call of the getter was harming performance. (Bug 897123))
  // Once Bug 709230 is resolved we should reconsider this as ProGuard should be able to optimise
  // this out at compile time.
  public static Handler sGeckoHandler;
  public static volatile Thread sGeckoThread;

  public static Thread getUiThread() {
    return uiBinding().thread;
  }

  public static Handler getUiHandler() {
    return uiBinding().handler;
  }

  /**
   * Runs the provided runnable on the UI thread. If this method is called on the UI thread the
   * runnable will be executed synchronously.
   *
   * @param runnable the runnable to be executed.
   */
  public static void runOnUiThread(final Runnable runnable) {
    // We're on the UI thread already, let's just run this
    if (isOnUiThread()) {
      runnable.run();
      return;
    }

    postToUiThread(runnable);
  }

  public static void postToUiThread(final Runnable runnable) {
    getUiHandler().post(runnable);
  }

  public static void postToUiThreadDelayed(final Runnable runnable, final long delayMillis) {
    getUiHandler().postDelayed(runnable, delayMillis);
  }

  public static void removeUiThreadCallbacks(final Runnable runnable) {
    getUiHandler().removeCallbacks(runnable);
  }

  public static Handler getBackgroundHandler() {
    return GeckoBackgroundThread.getHandler();
  }

  public static void postToBackgroundThread(final Runnable runnable) {
    GeckoBackgroundThread.post(runnable);
  }

  public static void assertOnUiThread(final AssertBehavior assertBehavior) {
    assertOnThread(getUiThread(), assertBehavior);
  }

  public static void assertOnUiThread() {
    assertOnThread(getUiThread(), AssertBehavior.THROW);
  }

  public static void assertOnGeckoThread() {
    assertOnThread(sGeckoThread, AssertBehavior.THROW);
  }

  /** Throws when ran on a thread without a handler. */
  public static void assertOnHandlerThread() {
    if (Looper.myLooper() == null) {
      throw new IllegalThreadStateException("Must be ran on a thread with a Handler!");
    }
  }

  /** Warns when ran on a thread without a handler. */
  public static void warnOnHandlerThread() {
    if (Looper.myLooper() == null) {
      Log.w(LOGTAG, "The GeckoResult cannot be checked on this thread!");
    }
  }

  public static void assertOnThread(final Thread expectedThread, final AssertBehavior behavior) {
    assertOnThreadComparison(expectedThread, behavior, true);
  }

  private static void assertOnThreadComparison(
      final Thread expectedThread, final AssertBehavior behavior, final boolean expected) {
    final Thread currentThread = Thread.currentThread();
    final long currentThreadId = currentThread.getId();
    final long expectedThreadId = expectedThread.getId();

    if ((currentThreadId == expectedThreadId) == expected) {
      return;
    }

    final String message;
    if (expected) {
      message =
          "Expected thread "
              + expectedThreadId
              + " (\""
              + expectedThread.getName()
              + "\"), but running on thread "
              + currentThreadId
              + " (\""
              + currentThread.getName()
              + "\")";
    } else {
      message =
          "Expected anything but "
              + expectedThreadId
              + " (\""
              + expectedThread.getName()
              + "\"), but running there.";
    }

    final IllegalThreadStateException e = new IllegalThreadStateException(message);

    switch (behavior) {
      case THROW:
        throw e;
      default:
        Log.e(LOGTAG, "Method called on wrong thread!", e);
    }
  }

  public static boolean isOnUiThread() {
    return isOnThread(getUiThread());
  }

  public static boolean isOnThread(final Thread thread) {
    return (Thread.currentThread().getId() == thread.getId());
  }
}
