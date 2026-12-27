# Your Task
Immediately create a Kivy Android app for: A web app for presenting a series of letters (configurable in the back end but default should be 5)
Backend should also have a way of controlling the text to the letters. It can be distributed evenly or the user can dictate what goes where

Set themes like love, I'm sorry, etc

Front-end

Some form of you've got mail animation then it sliding a deck of the number of letters on the screen and printout to the continue by opening a letter

When moving between the first and second, it should displayListen..... Listen.. or when the user tries to jump between letters too fast or skip letters

One of the letters should try to move away from the user's press (touch on phone, cursor on computer). Maybe the third letter. It should do this maybe twice. 

Force the user to go in order as much as possible

Some form of celebration animation at the end

Do not wait for input. Start working now.

1. Write main.py - Kivy app using Builder.load_string(), no external .kv file, only stdlib+kivy, works on 360x800dp portrait
2. Write buildozer.spec with these exact settings:
   - android.api = 34
   - android.minapi = 26
   - android.ndk = 25b
   - android.archs = arm64-v8a
   - requirements = python3,kivy
   - orientation = portrait
   - android.allow_backup = True
   - android.permissions = WRITE_EXTERNAL_STORAGE,READ_EXTERNAL_STORAGE
3. Run: buildozer android debug
4. Tell me the APK path when done
