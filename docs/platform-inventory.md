# Installed WebView framework inventory

`tools/platform_inventory.py` captures the framework WebView ABI from the running Waydroid image without changing device state. It pulls `/system/framework/framework.jar`, records the device fingerprint and selected provider, hashes the pulled file, and uses Android SDK `dexdump` to extract method descriptors for the WebView provider/delegate interfaces, `WebSettings`, and the provider manager classes.

Run it with one authorized ADB device connected, or choose the Waydroid serial explicitly:

```sh
./tools/platform_inventory.py --serial 192.168.240.112:5555
```

Pass `--output DIR` to choose an unused artifact directory or `--dexdump PATH` if the SDK tool is not found through `PATH`, `ANDROID_HOME`, `ANDROID_SDK_ROOT`, or `local.properties`. The artifact directory contains `framework.jar` and `inventory.json`. The full framework JAR stays in local ignored artifacts; do not check it into source control.

The report identifies the exact device build and exact pulled framework file by SHA-256. It describes the installed image only. A matching Android version or a related source checkout does not prove that an AOSP tag exactly matches the image; establish that separately before using source as implementation authority. The signature list is limited to classes declared in `framework.jar`; entries marked absent may live in another boot JAR.
