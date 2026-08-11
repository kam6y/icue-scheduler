# iCUE Night Light

iCUE cannot switch profiles or murals by time of day. This is a Windows
scheduler for it: RGB goes dark during your sleeping hours and comes back
when you get up.

It works through the iCUE SDK's exclusive lighting control, so **it never
writes to iCUE's own settings, profiles or murals.** It overrides the lighting
only while it holds control; when the process exits, iCUE resumes exactly the
mural you had.

## Why this exists

iCUE 5 offers no standard way to do this.

| Approach | Works? |
|---|---|
| Built-in scheduler | Does not exist |
| Linking a profile to a program | Triggers on the **focused** window, so it cannot drive a clock |
| Switching profiles from the command line | No official mechanism |
| Turning lights off through the iCUE SDK | Yes - this is what the script does |

## Requirements

- Windows
- iCUE 5 (tested on 5.47.101)
- Python 3.8+ (tested on 3.13)
- [cuesdk](https://pypi.org/project/cuesdk/) 4.0.84

iCUE 5 accepts SDK connections out of the box, so nothing has to be enabled
on the iCUE side.

## Setup

```powershell
git clone https://github.com/kam6y/icue-scheduler.git
cd icue-scheduler
.\install.ps1
.\setup-schedule.ps1 -Start 23:00 -End 07:00
```

`install.ps1` creates `venv/` and installs `cuesdk`. If Python is not detected
automatically, pass `-Python "C:\path\to\python.exe"`.

## What gets registered

| Task | Trigger | Behaviour |
|---|---|---|
| `iCUE Night Light` | daily at `-Start` | Goes dark, then exits by itself at `-End` |
| `iCUE Night Light (Logon)` | 2 minutes after logon | Goes dark again if inside the window (reboot recovery) |

Started outside the window, the script does nothing and exits.

## Usage

Run everything from the repository root.

Change the times (tasks of the same name are overwritten):

```powershell
.\setup-schedule.ps1 -Start 01:30 -End 09:00
```

Lights off now / lights back on now:

```powershell
Start-ScheduledTask -TaskName "iCUE Night Light"
Stop-ScheduledTask  -TaskName "iCUE Night Light"
```

Remove both tasks:

```powershell
.\setup-schedule.ps1 -Unregister
```

Try it out, ignoring the window (goes dark for 10 seconds):

```powershell
.\venv\Scripts\python.exe .\night.py --duration 10
```

Logs land in `night.log`, truncated on every start.

## Behaviour across reboots

Task definitions are persisted by Windows, so **nothing has to be registered
again after a reboot.**

| Rebooted | Result |
|---|---|
| Inside the dark window (middle of the night) | Goes dark again 2 minutes after logon |
| Outside the window (during the day) | Starts, sees it is outside the window, exits |
| Machine was off at the start time | Goes dark as soon as the machine is available again (`StartWhenAvailable`) |

The two minute delay after logon is there to let iCUE come up first. Nothing
runs while the machine sits at the lock screen, but iCUE is not in a user
session then either, so there is nothing to control.

The daily task and the logon task are separate tasks, so logging on shortly
before the start time can fire both. A named mutex (`Local\iCUE-Night-Light`)
keeps the second one from doing anything.

## Notes on the iCUE SDK

Things that cost time while building this.

- **One session per process.** After a disconnect, constructing a new
  `CueSdk()` and calling `connect()` again fails with `CE_InvalidOperation`.
  The SDK retries once a second on its own, so the right move is to watch the
  connection state and re-request control once it is back.
- **`CueSdk.disconnect()` crashes inside the DLL** (`0xC000001D`, illegal
  instruction), so it is never called. Call `release_control()` per device and
  let the process exit - iCUE picks its lighting back up cleanly.
- `release_control(None)` does not mean "all devices". It wants a
  `c_char_Array_128`, so remember the device ids you took control of and
  release them one by one.
- While disconnected, `Connecting`/`Timeout` events arrive every second. Log
  only actual transitions, otherwise a single night produces tens of thousands
  of lines.
- Devices are re-enumerated and repainted every 5 seconds, which also covers
  devices that appear or come back during the night.

## Verified

Confirmed on real hardware:

- Full cycle: go dark, reach the end of the window, release control, exit 0
- Recovery from killing and restarting iCUE - control of every device is
  re-acquired and the blackout resumes about 7 seconds after iCUE is back
- The single-instance guard: starting the other task while one instance runs
  leaves the running one untouched

Test devices were an `iCUE LINK System Hub` (130 LEDs), `VENGEANCE RGB DDR5`
(20 LEDs) and a motherboard (4 LEDs).
