# Bangladesh Railway Four-Seat Assistant

A read-only Python and Playwright assistant for the official Bangladesh Railway
e-ticket website. It identifies exactly four currently observed available seats
from the currently visible seat map. It does not book seats or guarantee that a
seat remains available after inspection.

## Features

- Connects to an existing Microsoft Edge CDP session on localhost port 9222.
- Verifies the exact official HTTPS Railway origin.
- Inspects the visible homepage, login/workflow, train results, and seat map.
- Requires a manually selected exact train and travel class.
- Prefers four seats in one coach, then combines coaches.
- Uses two immediate local DOM observations to detect changed or conflicting seat state.
- Reports mismatches, incomplete coach coverage, stale observations, and unsafe context.
- Never logs in, solves CAPTCHA, clicks, refreshes, reserves, enters OTP, or pays.

## System Requirements

- Windows
- Microsoft Edge
- Python 3.14 or compatible
- Playwright for Python
- A browser profile in `edge_profile/`

## Setup

From PowerShell in the project directory:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\python.exe -m pip install -U pip
.\venv\Scripts\python.exe -m pip install playwright
.\venv\Scripts\python.exe -m playwright install msedge
```

The project virtual environment is expected at `.\venv\`.

## Start Edge

```powershell
.\start_edge.ps1
```

This starts Edge with the project profile and localhost-only CDP at
`http://127.0.0.1:9222`. Complete login and CAPTCHA manually in Edge. Keep Edge
open and leave the website at the page you want to inspect.

## Run the Application

Check the Edge connection:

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

Inspect a seat map after manually opening it in Edge:

```powershell
.\venv\Scripts\python.exe .\main.py --inspect-seat-map --class AC_S
```

For multiple visible trains, supply the exact full heading:

```powershell
.\venv\Scripts\python.exe .\main.py --inspect-seat-map --class AC_S --train "PARJOTAK EXPRESS (816)"
```

Optionally cross-check the journey date:

```powershell
.\venv\Scripts\python.exe .\main.py --inspect-seat-map --class AC_S --train "PARJOTAK EXPRESS (816)" --journey-date "04-Jan-2027"
```

Run the full read-only workflow:

```powershell
.\venv\Scripts\python.exe .\main.py --full --class AC_S --train "PARJOTAK EXPRESS (816)"
```

Show CLI help:

```powershell
.\venv\Scripts\python.exe .\main.py --help
```

## Four-Seat Recommendation Rules

1. Use only one exact train, journey date, and travel class.
2. Prefer four unique `AVAILABLE` seats in one coach.
3. Otherwise combine unique `AVAILABLE` seats across multiple coaches.
4. Return insufficient availability if fewer than four are reliably available.
5. Withhold results for malformed IDs, duplicate conflicts, missing context,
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

The inspector takes at most two immediate, read-only DOM snapshots of the already
visible page. It never refreshes, polls, or sends Railway requests. A changed
seat becomes `UNKNOWN`; class and coach count mismatches are warnings. Mismatches
may be caused by concurrent activity, stale data, or inconsistent page data, but
the application never claims a cause.

## Manual Booking Workflow

1. Start Edge with `start_edge.ps1`.
2. Log in and solve CAPTCHA manually.
3. Search and open the desired exact train and class manually.
4. Run the read-only seat-map command.
5. Review the suggested four-seat snapshot.
6. Manually verify and select seats in Edge.
7. Complete OTP and payment manually.

## Safety Limitations

The application does not click `BOOK NOW`, change coaches, click seats, submit
forms, reserve tickets, enter OTP, or make payments. Authentication cookies,
tokens, and credentials are never printed or stored by this application.

`LOGIN_WORKFLOW_MATCHED` is not an independent authentication guarantee. Visible
search results can satisfy the existing workflow gate, but authentication should
be independently established by what the user sees in Edge.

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
- The application can inspect only the currently visible page and coach.
- A displayed ticket count is not proof of actual selectable seats.
- Cross-coach recommendations require every listed coach to be reliably observed.
- The second snapshot is immediate and cannot guarantee future availability.
