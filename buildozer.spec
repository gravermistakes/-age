[app]
title = Local GGUF IDE
package.name = localggufide
package.domain = org.local
source.dir = .
source.include_exts = py,json,md,txt
version = 0.1
requirements = python3,kivy,llama-cpp-python
orientation = portrait
fullscreen = 0
android.permissions = READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE

[buildozer]
log_level = 2
warn_on_root = 1
