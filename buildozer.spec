[app]
title = Smoke Empire
package.name = smokeempire
package.domain = org.meme.smokeempire
source.dir = .
source.include_exts = py,png,jpg,kv,atlas
version = 1.0
requirements = python3,pygame
p4a.bootstrap = sdl2
orientation = landscape
fullscreen = 1
android.permissions = INTERNET,VIBRATE
android.api = 33
android.minapi = 21
android.accept_sdk_license = True
android.archs = arm64-v8a
#SDK_PLACEHOLDER

[buildozer]
log_level = 2
warn_on_root = 1
