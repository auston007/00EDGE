DOUBLE-O EDGE  (version in version.txt)
A live companion panel for Star Citizen. It is made for the Corsair Xeneon Edge screen (an iCUE
widget is included: double-click double-o-edge.icuewidget). It also runs in a browser tab on a
second monitor, or on a tablet.

WHAT IT SHOWS AND DOES
- Health, food, water and oxygen.
- Which mode you are in (on foot, flying, turret, seated, EVA). It switches by itself, and you can
  also lock a mode by tapping its button.
- Server region, shard, address, how long you have been on the shard, and the game build.
- Buttons that press your own Star Citizen keybinds when you tap them (mobiGlas, flashlight,
  inventory and so on). They follow your rebinds.
- REP: an estimate of your faction reputation, which you can correct from mobiGlas or by hand.
- PARTY (beta): who is in your party and on your missions.

WHAT YOU NEED
- Windows 10 or 11 and Star Citizen (LIVE).
- Python 3.12 or newer from python.org. On the first installer screen tick "Add python.exe to PATH".
- An internet connection the first time (it downloads its add-ons and the public reputation data).

WHAT IT DOES NOT DO
- It never touches the game's memory, never sends anything but single key presses you tap, and has
  no macros. It reads the game's own local telemetry feed and Game.log. It takes a screenshot only
  when you press READ in REP. CIG has not published a policy on the telemetry feed; use it at your
  own risk.
- It runs on your PC only. Nothing is uploaded anywhere.

FILES
README.txt           this file
HOW-TO.txt           step by step: install, daily use, tablet, reputation, fixing problems
double-o-edge.icuewidget   the Xeneon Edge widget. Double-click it to import it into iCUE, then type
                     your pairing code (in app\pair.txt) into its settings. HOW-TO.txt step 2.
Double-O Edge.vbs    the one launcher. Double-click to start it, or to restart it.
Set up Double-O Edge.vbs   asks what you want (Xeneon Edge, browser, Quartermaster, tablet) and sets it up.
                     Runs by itself after the first install; double-click it any time to do more.
Double-O Edge (browser).url   opens the panel in your browser
Enable tablet access.vbs / Disable tablet access.vbs
Quartermaster\       the fleet and shopping-list planner (the QUARTERMASTER button on the panel shows it). HOW-TO.txt 5b.
layout.json          the buttons (edit in Notepad; the panel updates by itself)
rep_start.json       the wipe date used by the reputation estimate
version.txt          the version number (also shown on the browser page and the REP tab)
app\                 the program. Nothing in here needs editing.

CREDITS AND LICENCES
Double-O Edge was created by Auston007: the idea, the design, the testing and the direction.
Version updates and code optimization are done with the help of Claude.
app\sctel is from github.com/voidput/sc-telemetry (MIT licence). Reputation numbers come from the
public SCMDB data (github.com/KrovaxCode/SCMDB_DATA).


UPDATES
When a new version is ready, a green box appears at the top of the panel with what changed. Tap UPDATE NOW to install it, or LATER. Nothing installs by itself. Your pairing code, reputation numbers and settings are never touched. The old files are kept in app\.tmp\backup-v<old version> in case you want to go back.
