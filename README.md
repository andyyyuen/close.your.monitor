### Why this exists

Windows' own "turn off display after 1 minute" often does nothing, because an app is holding a display power request (Discord streaming, remote-desktop agents, game launchers), or the policy is overridden elsewhere. And on some machines, once the panel is off, moving the mouse does not bring it back — the OS resets its idle timer but never re-sends the "monitor on" command.

This tool does both jobs directly: it sends `WM_SYSCOMMAND` / `SC_MONITORPOWER` to the desktop, bypassing the power-request chain, and it watches the display state so that the first keyboard or mouse input re-sends the wake command itself.

### Features

- **Instant screen off** — one button, `SC_MONITORPOWER` broadcast, works even when Discord / AnyDesk / Spotify are holding power requests
- **Force mode (DDC/CI)** — optional low-level `VCP 0xD6` over `dxva2.dll` for stubborn panels that ignore the normal path
- **Delayed turn-off** — 14 presets: 0 / 10 / 30 s, 1 / 5 / 15 min, 1 / 2 / 3 / 4 / 5 / 6 / 7 / 8 h, with a live countdown and progress bar
- **Instant wake on input** — background watcher reacts to `WM_POWERBROADCAST` display-state changes plus `GetLastInputInfo`, and re-issues "monitor on" (~0.5 s in testing)
- **Blackout mode (OLED true black)** — full-screen RGB(0,0,0) overlay on every monitor, DPI-aware with 2 px overscan. The panel never powers down, so a monitor's built-in USB hub stays alive and input always reaches the PC. True black = pixels emit no light
- **Optional Win+L** — lock the workstation together with the screen off
- **Power-plan helper** — reads and sets the system display timeout (AC / battery) via `powercfg`
- **Blocker check** — elevated `powercfg /requests` view of what is currently preventing sleep
- **Traditional Chinese / English UI**, light and dark theme (dark title bar included), settings persisted
- **Tray support** — hide instead of close
