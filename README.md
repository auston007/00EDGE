# Double-O Edge

**Created by Auston007.** The idea, the design, the testing and the direction are all his.

A live Star Citizen cockpit panel made for the **Corsair Xeneon Edge** touch screen: vitals, mode and seat, server info, buttons that press your own keybinds, a reputation estimate and a party panel. The iCUE widget for the Edge is included. It also runs in a web browser or on a tablet.

## Install (about 10 minutes)

1. Click the green **Code** button above, then **Download ZIP** (or use https://github.com/auston007/00EDGE/archive/refs/heads/main.zip).
2. Extract the ZIP somewhere permanent, such as Documents. Open the **Double-O Edge** folder inside it.
3. Read **HOW-TO.txt** in that folder. Step 1 installs Python and starts the helper once, and then you restart your PC.

You need Windows 10 or 11, Star Citizen (LIVE) and Python 3.12 or newer.

## Three ways to use it

- **On the Xeneon Edge (the main way).** Double-click **double-o-edge.icuewidget** to import it into iCUE and add it to your Edge. Then type your pairing code into the widget's settings in iCUE. The code is in `app\pair.txt` in the folder, and the helper makes it the first time it runs. The widget is only a window. The panel itself is served by the helper, so updates show up on the Edge by themselves.
- **In a web browser.** Double-click **Double-O Edge (browser).url**, or open http://127.0.0.1:8777/. No pairing code is needed. Handy on a second monitor if you have no Edge.
- **On a tablet, phone or another computer.** On the game PC, double-click **Enable tablet access.vbs**. It shows an address and a pairing code. Open that address in the other device's browser and type the code once. If Windows asks about the firewall, tick Private networks and Allow. It works on your home network only, and anyone on your Wi-Fi who learns the code can press your keys, so only use it at home. Double-click **Disable tablet access.vbs** to turn it off.

## Quartermaster (fleet and shopping lists)

The download also includes **Quartermaster**, a planner for your ships, parts and shopping lists. Open `Quartermaster\quartermaster.html` in Chrome or Edge. Turn on "live Edge sync" in its Hub and save the file as `edge-data.js` in the same folder, and the **LISTS** button on the panel shows your fleet and what you still need to get. `HOW-TO.txt` has the steps.

## Updates

When a new version is ready, a green box appears at the top of the panel with what changed. Tap **UPDATE NOW** to install it. Nothing installs by itself, and your settings and reputation numbers are never touched.

It never touches the game's memory and only sends single key presses that you tap. CIG has not published a policy on the telemetry feed, so use it at your own risk.

## Credits

Created by **Auston007**. Version updates and code optimization are done with the help of Claude. Reputation data comes from the public SCMDB project (github.com/KrovaxCode/SCMDB_DATA). The telemetry reader in `app/sctel` is from github.com/voidput/sc-telemetry (MIT licence).
