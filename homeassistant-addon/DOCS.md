# Soundsquatch

A magazine-style app for your music: Discover, albums and artists with their stories and credits, rooms, stations, your
records and the turntable. It works with **Lyrion Music Server**.

## Getting started

1. Install the add-on and start it. On any screen in the house (an iPad on the wall, a phone, a computer), open
   `http://<your Home Assistant's address>:8098`: Soundsquatch, full screen.
2. Away from home, open it through Home Assistant (the add-on's **Open Web UI**, in the Home Assistant app too): it's
   behind Home Assistant's login, and works wherever Home Assistant does. **Show in sidebar** puts it beside your
   dashboards, if you'd like it there.
3. Soundsquatch looks for Lyrion on your network, the way players do. If it finds it, you're done. If it can't, the
   first screen asks where Lyrion is, and for a username and password if Lyrion has password protection on.

Everything else is set in Soundsquatch's own **Settings**. The add-on itself has no options.

## Good to know

- Your music folders: the add-on can see Home Assistant's `share` and `media` folders. Soundsquatch only changes music
  files when you switch that on in its Settings.
- The connection to Home Assistant is made for you.
- Soundsquatch is on port **8098** here (8097, its usual port, is often taken on a Home Assistant machine) and the
  turntable's listener sends to **8093**.
- Everything Soundsquatch keeps (settings, ratings, stations, the listening log, nightly backups) lives in the add-on's
  own data, which Home Assistant's backups include. The pictures and covers it fetches are left out of those backups
  (they come back by themselves, and in a large library they're gigabytes).
- If something else on the machine already uses port 8093, Settings → Your records → The turntable says so.
