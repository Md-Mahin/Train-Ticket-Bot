# Bangladesh Railway Smart Ticket Assistant

A Python and Playwright assistant for the official Bangladesh Railway
e-ticket website. It can schedule a normal visible search, identify exactly
four available seats, and select those exact seats after complete validation.
It never completes payment or final booking.

## Features

- Detects and connects to the Windows HTTPS default browser over localhost CDP on port 9222.
- Verifies the exact official HTTPS Railway origin.
- Inspects the visible homepage, login/workflow, train results, and seat map.
- Requires a manually selected exact train and travel class.
- Prefers four adjacent seats in one coach, then any four in one coach, then
  combines coaches.
- Uses two immediate local DOM observations to detect changed or conflicting seat state.
- Reports mismatches, incomplete coach coverage, stale observations, and unsafe context.
- Supports the scheduled `--run` workflow.
- Searches the normal visible search form and matches only one exact train.
- Supports adjacent seats, one-coach seats, and cross-coach seats.
- Can click only the verified intended seat buttons and verify selected state.
- Never logs in automatically, solves CAPTCHA, submits final confirmation, enters OTP, or pays.

## System Requirements

- Windows
- Google Chrome or Microsoft Edge as the Windows default browser
- Python 3.14 or compatible
- Playwright for Python

## Setup

From PowerShell in the project directory:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\python.exe -m pip install -U pip
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

The project virtual environment is expected at `.\venv\`. The workflow uses
the detected default Chrome or Edge installation and does not need a separate
Playwright browser download.

Writable settings are stored in `%APPDATA%\TrainTicketBot\booking_config.json`.
The persistent Edge profile is stored in
`%LOCALAPPDATA%\TrainTicketBot\edge_profile`. Chrome is launched without a
`--user-data-dir` override, so it uses the installed browser's normal profile;
the application does not copy or modify Chrome profile data. On first run, an
existing source `booking_config.json` or `edge_profile` is copied only if its
corresponding per-user destination does not exist; source data is left in
place. An existing per-user config or profile always takes precedence. If no source config exists,
the neutral `booking_config.example.json` is copied once as a starting point.
The CLI `--config` option continues to use the path supplied by the user.

## Start the default browser

```powershell
.\start_edge.ps1
```

This starts the detected default browser with localhost-only CDP at
`http://127.0.0.1:9222` and opens the Railway site. Edge keeps its existing
persistent project profile. Chrome uses its normal profile, preserves existing
tabs, and opens Railway in a new tab. Complete login and CAPTCHA manually.
Chrome 136 and newer disable remote debugging for the normal profile, so those
versions cannot attach Playwright over CDP under this profile-preserving
configuration. Google Chrome and Microsoft Edge are supported; other default
browsers produce a clear unsupported-browser error.

## Run the Application

Configure `%APPDATA%\TrainTicketBot\booking_config.json` with your exact
requirements. The `booking_config.example.json` file is a neutral first-run
template:

```json
{
  "from": "Dhaka",
  "to": "Cox's Bazar",
  "journey_date": "30-Jan-2027",
  "timezone": "Asia/Dhaka",
  "train_name": "COX'S BAZAR EXPRESS",
  "travel_class": "AC_S",
  "passenger_count": 4
}
```

The ticket release is calculated automatically as seven calendar days before
the journey date at 08:00 Asia/Dhaka. Existing `booking_open_date` and
`booking_open_time` values are ignored; they are not changed in your saved
configuration. Journey dates in the past and the old 2099 example placeholder
are rejected. The first-run template leaves journey date and train name blank
until you choose real values.

Start the complete scheduled workflow:

```powershell
.\venv\Scripts\python.exe .\main.py --run
```

Use another configuration file:

```powershell
.\venv\Scripts\python.exe .\main.py --run --config "C:\path\to\booking.json"
```

The application validates the configuration, displays it, and waits for an
explicit `y` confirmation before waiting for the calculated Bangladesh Railway
ticket release time. This is the command that can perform the configured visible
search and attempt seat selection. If the seat map is closed, the workflow
re-verifies the exact train and class, then clicks that class's visible
`BOOK NOW` control to open the seat panel.
Before each seat click, the workflow rechecks that seat's visible state and
requires it to be enabled and reliably classified as `AVAILABLE`. It verifies
the visible `SELECTED` state after each click. On failure, it attempts rollback
only for seats whose selection by this assistant was confirmed; if rollback
cannot be verified safely, it stops and reports the possible partial selection
for manual inspection.

Check the default-browser connection:

```powershell
.\venv\Scripts\python.exe .\main.py --check-connection
```

Inspect the current homepage:

```powershell
.\venv\Scripts\python.exe .\main.py --inspect-homepage
```

Inspect the currently visible train results:

```powershell
.\venv\Scripts\python.exe .\main.py
.\venv\Scripts\python.exe .\main.py --inspect-results
```

Inspect a seat map after manually opening it in the default browser:

```powershell
.\venv\Scripts\python.exe .\main.py --inspect-seat-map --class AC_S
```

This inspection may change and restore the visible coach selector to inspect
listed coaches. It never clicks seats or `BOOK NOW`.
Seat-map context is verified from the visible seat-map modal and the uniquely
selected train/class result; a visible heading is supporting evidence, not the
sole context check. If that link is missing or ambiguous, inspection fails
closed.

For multiple visible trains, supply the exact full heading:

```powershell
.\venv\Scripts\python.exe .\main.py --inspect-seat-map --class AC_S --train "PARJOTAK EXPRESS"
```

Optionally cross-check the journey date:

```powershell
.\venv\Scripts\python.exe .\main.py --inspect-seat-map --class AC_S --train "PARJOTAK EXPRESS" --journey-date "04-Jan-2027"
```

Inspect the current booking results and (when `--class` is supplied) the
visible seat map:

```powershell
.\venv\Scripts\python.exe .\main.py --full --class AC_S --train "PARJOTAK EXPRESS"
```

`--full` only inspects; it may change and restore the visible coach selector,
but never selects seats or clicks `BOOK NOW`. Only `--run` attempts seat selection.

Show CLI help:

```powershell
.\venv\Scripts\python.exe .\main.py --help
```

## Four-Seat Recommendation Rules

1. Use only one exact train, journey date, and travel class.
2. Prefer four consecutive `AVAILABLE` seat numbers in one coach.
3. Otherwise prefer four unique `AVAILABLE` seats in one coach.
4. Otherwise combine unique `AVAILABLE` seats across multiple coaches.
5. Return insufficient availability if fewer than four are reliably available.
6. Withhold results for malformed IDs, duplicate conflicts, missing context,
   coach coverage gaps, or differing observations.

## Seat Status Definitions

- `AVAILABLE`: enabled/clickable and without a conflicting explicit status.
- `SELECTED`: explicitly selected and consistently disabled.
- `IN_PROGRESS`: explicitly in progress.
- `BOOKED`: explicitly booked.
- `UNAVAILABLE`: disabled without a more specific status.
- `UNKNOWN`: missing, conflicting, or ambiguous state.

Only `AVAILABLE` seats enter recommendations. The status is a snapshot and can
change immediately because of concurrent Railway users.

## Concurrent Activity and Mismatches

The inspector takes two immediate, read-only DOM snapshots for the initially
visible map and two observations for each coach it navigates to. It never
refreshes, polls, or sends Railway requests. Individual seat states are the
source for recommendations: only reliably observed `AVAILABLE` seats count.
A changed seat becomes `UNKNOWN`; class-availability and coach-selector count
mismatches are informational and do not override seat states. The selector's
displayed count is not treated as a selectable-seat count. Class-level
availability is a coarse maximum indicator; a value below four prevents a
four-seat recommendation, but a difference from observed buttons does not
invalidate their individual states. Mismatches may be caused by concurrent
activity, stale data, or inconsistent page data, but the application never
claims a cause.

## Manual Booking Workflow

1. Start the default browser with `start_edge.ps1`.
2. Log in and solve CAPTCHA manually.
3. Confirm `booking_config.json` before running `--run`.
4. Keep the default browser open at the official Railway homepage or search form.
5. The application waits locally without refreshing or repeatedly polling.
6. At the calculated release time, it uses the normal visible search form.
7. It matches the exact configured train, route, journey date, and class.
8. It opens the exact train and class seat panel through that result's visible
   `BOOK NOW` control when the panel is closed.
9. It selects only the verified intended four seat buttons.
10. It stops and asks you to complete OTP, payment, and final confirmation manually.

## Safety Limitations

The scheduled workflow may click the exact matched class's visible `BOOK NOW`
control to open its seat panel. The application does not submit final forms,
reserve tickets, enter OTP, make payments, or complete final confirmation. It may use the normal
visible search form and coach selector and may click only four already verified
seat-number buttons. Authentication cookies, tokens, and credentials are never
printed or stored by this application.

Authentication is verified only from the visible official-site navigation:
`Verify Ticket` must link to `/verify-ticket`, `Login` and `Register` must be
absent, and a non-empty user-name indicator must be the final navigation item.
Both visible `Login` and `Register` links identify the logged-out state.
Incomplete or contradictory navigation, public search controls, and visible
train results alone do not verify authentication.

The application is not a live guarantee of availability and is not an automated
booking system.

## Error Handling

Important statuses include:

- `NOT_CONNECTED`
- `NOT_OFFICIAL`
- `CONTEXT_REQUIRED`
- `AMBIGUOUS_CONTEXT`
- `CLASS_NOT_ELIGIBLE`
- `NOT_VISIBLE`
- `INCOMPLETE`
- `UNEXPECTED_DOM`
- `STALE_OR_UNRELIABLE_OBSERVATION`
- `INSUFFICIENT_AVAILABILITY`

Browser disconnection, CDP failures, unexpected DOM structures, missing
controls, and stale elements fail closed with readable messages.

## Tests

Run all unit tests:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests
```

Compile project modules:

```powershell
Get-ChildItem -Recurse -Include "*.py" -Exclude "venv" |
  ForEach-Object { & .\venv\Scripts\python.exe -m py_compile $_.FullName }
```

The tests use mocked pages and DOM snapshots. Mocked tests do not constitute live
Railway verification.

## Known Limitations

- Live Railway DOM structures can change; unexpected structures stop safely.
- The application can inspect only the current visible seat map and coaches
  reachable through its visible native selector.
- A displayed ticket count is not proof of actual selectable seats.
- Cross-coach recommendations require every listed coach to be reliably observed.
- The second snapshot is immediate and cannot guarantee future availability.
