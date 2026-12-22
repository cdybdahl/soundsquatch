# Trail Cam

A small touch screen beside a room's speaker. It shows what's playing in that room and lets you steer it: play and pause, skip, rate the song, play it less or more often, Squatchblock it, and switch the room's Squatchmix. When nothing is playing, it shows the clock, a button to pick up where you left off, and your stations.

## Supported hardware: one screen only

Trail Cam runs on **one screen: the Guition ESP32-4848S040.** Some shops list it as the ESP32-S3-4848S040.

- 4-inch square touch screen, 480 × 480
- ESP32-S3 with 16 MB flash and 8 MB PSRAM
- ST7701S display, GT911 touch

It is sold with or without relays and in a few case colours. Every version works, because the screen and the board inside are the same.

**Nothing else is supported.** Other screens won't run this firmware, and making it work on them isn't planned:

- other Guition boards, such as the 2.8", 3.5", 4.3", 5" and 7" models
- Sunton "Cheap Yellow Display" boards
- round screens
- M5Stack, LilyGO and Waveshare panels

If your screen isn't the 4848S040, it won't work. Please check before you buy.

## What you need

- The screen and a USB-C cable
- 2.4 GHz Wi-Fi. The ESP32 can't join 5 GHz-only networks.
- Soundsquatch on the same network

You don't need Home Assistant.

## Setting it up

Coming soon: a ready-built firmware you install from Soundsquatch's Settings, in Chrome or Edge, with no tools to install.

Until then, Trail Cam is for people who already use [ESPHome](https://esphome.io). `trail-cam.yaml` describes what a screen's own file needs to set.

## Choosing the room

Each screen appears in Soundsquatch under **Settings → Trail Cams**. There you choose its room, and the rooms to show when that one is quiet. You can also tap the room name at the top of the screen to switch rooms.
