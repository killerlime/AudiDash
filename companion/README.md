# AudiDash Android companion

Optional Android source for sharing archived Car Scanner recordings and manually starting read-only OBD telemetry. Uses Bluetooth Classic SPP with an already-paired ELM327/OBDLink-compatible adapter; only one app should use the adapter at a time. No background ECU coding or adaptations; do not interact with the app while driving. Android 8+ (min SDK 26). The public build has application ID `com.audidash.companion`; it has no default endpoint, token, device association, or owner signing key.

Build with Android Studio/Gradle, Android SDK platform 35 and Java 17. From this directory, open the project in Android Studio or use a compatible Gradle 8.x installation (`gradle assembleDebug`). Install your locally signed debug APK for development. For a production APK, sign it with your own key and keep that key private. A debug APK is not a production-signed release, and signing changes may require reinstalling.

Configure the private HTTPS Tailscale Serve endpoint created for your own appliance, and connect the device to your tailnet. Wi-Fi-only upload is the default; explicitly enable cellular sending if desired. Share a Car Scanner export with the companion to queue it locally. To capture live data, close other OBD apps, choose your paired adapter and start capture while parked.

The public build defaults to standard read-only Mode 01 plus supported calculated metrics. The provisional B9 cluster read extension is disabled. Verify units, profile and adapter compatibility before trusting a reading; no VIN or personally identifiable data is preconfigured. This is not an Android Auto app.
