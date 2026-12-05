# ParlorNet for the Apple IIe, IIgs and C64

## History

ParlorNet wrote these programs in 2026 for its own parlors, in its own repository, [eric-cgn/parlornet-8bit](https://github.com/eric-cgn/parlornet-8bit). Version 1.0, for the Apple IIe and IIgs, came out in November 2026. Version 2.0 followed the same month and added the Commodore 64, whose program a Commodore 128 runs too. Version 3.0 came out on 1 December 2026 and moved the programs to the protocol that ParlorNet 0.5 and later speaks, so the 3.x programs need a parlor of that age. The newest release is 3.2.3, from 3 December 2026. The machines share one core, with the protocol, the lobby, the table, the chat, the dialer and the ten games' rules, and each adds its own screen, keys, disk and connection code.

The programs start with a title screen and then a start screen. The lobby lists your games, your invitations and the tables waiting for a player. When the list does not fit on the screen, the More button under it shows the next screenful. The lobby asks the parlor for the list in parts of 17 rows, and the parlor ends a part with `MORE` when it has more. The lobby also asks the parlor to hold the request for up to 30 seconds, so a table that another player opens shows up within a few seconds. Refresh asks for the lists again. The program shows the time signed in, and a joystick can be turned on in the settings. A tutorial that never reaches the parlor starts from the start screen, and every game has help pages under ?.

At the agreement question, the player types `yes` to agree, `show` to read the terms a screen at a time, or presses Esc to answer `no`, which ends the sign-up. Esc at the More line of a long message of the day skips the rest. A line that starts with a slash in the chat view runs as a command, so `/phrases`, `/report` and `/ignore` work there. When a parlor limits chat to set phrases, the Apple IIe and IIgs programs list the phrases in the chat view. The C64 program has no room for that list, and `/phrases` shows it there. When a parlor turns chat off, the Chat button goes away.

Stay signed in, in the settings, keeps the player signed in on the computer with a sign-in key from the parlor, never the password. The ProDOS, IIgs and C64 programs offer it. The self-booting Apple disk writes no settings file, so it does not.

All ten games are there: Backgammon, Cannon Fire, Checkers, Dots and Boxes, Five in a Row, Grid Words, Mancala, Naval Combat, Reversi and Rummy Tile Classic, in color or monochrome. The parlor deals, judges every move and runs the bot, so the computer only shows what the parlor sends and sends what the player chooses.

## Getting it

Each release has six files. `parlornet.dsk` boots an Apple IIe by itself, `parlor-files.po` holds the program for a disk with your own ProDOS, `parlornet-gs.po` is the Apple IIgs program for GS/OS with Marinetti, and `parlornet.d64` is the Commodore 64's 1541 disk. `parlornet.shk` and `parlornet-gs.shk` are ShrinkIt archives of the two Apple programs' files. Write a disk with the tool you use for disk images (ADTPro for the Apple, OpenCBM for a 1541), or use it as it is with a floppy emulator, an SD2IEC, an Ultimate 64 or an emulator.

## Setting it up

The programs speak ParlorNet's own protocol, on the parlor's native port, `{host}:6501`.

**Apple IIe.** You need 128K, which means an extended 80-column card, and a Super Serial Card or an Uthernet II card. A IIc or a IIgs also has the memory. Boot `parlornet.dsk` and press S for the settings. With the serial card, the program takes the line to be a modem: set the number to `{host}:6501`, and press P to dial and sign in. With an Uthernet II, choose it in the settings, give this Apple's address, netmask, gateway and DNS server and the parlor's name, and press P. The [Apple IIe guide](../apple2.md) covers every setting, ProDOS and the console, and [Serial connections](../serial.md) covers WiFi modems, a Unix login and the cable.

**Apple IIgs.** Install and set up Marinetti 3.0 for your network first; it is not part of ParlorNet. Run PARLORNET from `parlornet-gs.po`, press S to set the parlor's name and port, `{host}` and `6501`, and press P. On a IIgs with a Super Serial Card or an Uthernet II, the Apple IIe disk also runs as it is.

**Commodore 64 and 128.** You need a SwiftLink-compatible modem on the expansion port, or a Supra 2400-compatible one on the user port, such as most WiFi modems for the C64. Type `LOAD"*",8,1`, or switch a C128 on with the disk in drive 8. Press S to choose the modem and set the number to `{host}:6501`, then press P to dial and sign in. On a Zimodem, set the number to `ATD"{host}:6501"`, quotes and all, so that the modem connects plainly.

## Known quirks

- The parlor hangs up when the first line of the protocol has not come within 20 seconds. When you connect by hand from the console, go into ParlorNet mode straight away.
- A Zimodem's ATDT asks for a telnet connection, which garbles the native port. Dial with `ATD` and the host in quotes, as Setting it up says.
- On a stock 1541 the C64 program takes about 37 seconds to show its title and about 30 more the first time it loads the lobby. A faster drive or an SD2IEC takes less.
- The Apple's self-booting disk keeps its settings only until the computer is switched off. Run it from ProDOS to keep them.
- The Apple IIe program draws in Double Hi-Res. On a IIe with only 64K it says so and stops. Release 2.0.7 was the last one that ran on 64K.

## Screenshots

![The Apple IIgs program's settings, with the parlor named parlor on port 6501](../../static/img/parlornet-8bit-iigs-settings.gif "On the Apple IIgs, the settings name the parlor and its port, and Marinetti makes the connection.")
![A Backgammon game against the bot on an Apple IIe in double hi-res color](../../static/img/parlornet-8bit-iie-backgammon.gif "The Apple IIe plays Backgammon against the bot in double hi-res color.")
![A Grid Words board on a Commodore 64 with words laid across the middle and the key to its bonus squares beside it](../../static/img/parlornet-8bit-c64-gridwords.gif "On the Commodore 64, lou and the bot are a few words into a game of Grid Words. The key beside the board shows which marks are letter bonuses and which are word bonuses.")
![A finished Reversi game on a Commodore 64, where the bot says good game and wins](../../static/img/parlornet-8bit-c64-reversi-result.gif "When a Reversi game ends on the Commodore 64, the bot says "Good game!" and the program says who won.")
