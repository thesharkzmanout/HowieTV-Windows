# HowieTV for Windows

Turn a perfectly good PC into an unnecessarily expensive TV remote.

HowieTV is a Windows desktop app for controlling an LG webOS TV on your home network. Use the arrow keys or trackpad to navigate, adjust the volume, switch inputs, launch apps, and type into a TV search box.

## Start the remote

1. Install [Python for Windows](https://www.python.org/downloads/windows/) 3.10 or newer with Tcl/Tk and the Python launcher enabled.
2. Download and extract the project or clone the repository. Open **Start HowieTV.cmd**. The WebSocket library is bundled.
3. Turn on the TV. Connect both devices to the same home network.
4. Click **Find TVs on Wi-Fi** or enter the TV’s IPv4 address from its network settings. Choose **Connect to TV** and approve the prompt on the TV.

**Try Demo.cmd** opens a simulated TV offline. **Create Desktop Shortcut.cmd** adds a shortcut to this folder. Keep the folder in place if you use the shortcut.

## Controls

| Action | Shortcut |
| --- | --- |
| Navigate | Arrow keys |
| Select | Enter |
| Back | Esc |
| Home | H |
| Mute | M |
| Volume | + or − |

Click **Switch to trackpad** to move the pointer. Drag to move and tap to select. For text entry, select a text field on the TV first. Some apps use their own keyboard and may ignore text commands.

Power off asks for confirmation. Network wake requires the MAC address of the TV’s active network connection and compatible standby settings. Keep another way to turn the TV on until you have tested wake.

## Local settings and privacy

The first launch starts with an empty TV address. After approval, HowieTV saves the TV address, pairing key, optional MAC address and secure connection fingerprint in `%LOCALAPPDATA%\HowieTV\tv.json` on Windows. Treat this file as private. Close the app and remove it to forget the TV on this PC.

Use secure webOS on port 3001 when available. After pairing, the app checks the TV certificate against the saved fingerprint. If that changes, check the TV and address before choosing **Pair again**. Legacy port 3000 sends commands and the pairing key unencrypted.

The app communicates locally with the TV. Text you send is passed to the active TV app. Avoid entering passwords. Omit local configuration, personal details and unredacted screenshots when reporting an issue.

## Optional standalone build

Run **Build Windows EXE.cmd** on Windows. The builder creates a virtual environment and downloads PyInstaller, then bundles Python, Tcl/Tk and the app in `dist\HowieTV.exe`. The source launcher uses that executable when it exists.

## Tests

Run the test suite from the project root.

```bat
py -3 -B -S -m unittest discover -s app\tests -v
```

The simulated TV runs on loopback. Secure pairing tests use OpenSSL for a temporary certificate and skip if it is missing. The tests do not cover the full Windows GUI, an EXE build or TV hardware.

The bundled [websockets library](app/third_party/websockets/LICENSE) is distributed under its included license. HowieTV is an independent project unaffiliated with LG.
