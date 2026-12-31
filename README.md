# Train Ticket Bot

A Windows desktop assistant for Bangladesh Railway's official
e-ticketing website. Train Ticket Bot helps users prepare a journey,
find a specified train, check available classes, and select seats
through a browser they control.

> **Important:** This application assists with the booking workflow. You
> remain responsible for reviewing the journey and completing any final
> confirmation and payment yourself.

## Download

**Latest release:** [Train Ticket Bot
v1.0.0](https://github.com/Md-Mahin/Train-Ticket-Bot/releases/tag/v1.0.0)

**Windows x64 download:**
[TrainTicketBot-Windows-x64.zip](https://github.com/Md-Mahin/Train-Ticket-Bot/releases/download/v1.0.0/TrainTicketBot-Windows-x64.zip)

### Run the Windows application

1.  Download `TrainTicketBot-Windows-x64.zip` from the release page.
2.  Extract the ZIP to a folder on your computer.
3.  Open the extracted `TrainTicketBot` folder.
4.  Run `TrainTicketBot.exe`.
5.  Follow the instructions displayed in the application.

Keep the extracted folder intact. The EXE depends on the files packaged
alongside it; moving the EXE by itself may prevent the application from
starting.

## Features

-   **Desktop interface:** A Windows GUI titled *Railway Ticket
    Assistant*.
-   **Browser choice:** Supports Google Chrome and Microsoft Edge.
-   **Train search:** Enter the train name you want to travel on.
-   **Availability checking:** Inspect the available ticket classes for
    the selected train and journey.
-   **Seat selection assistance:** Helps select four seats for the same
    train, journey date, and class. It prioritizes four adjacent seats
    when available; other four-seat arrangements may be used when
    necessary.
-   **User-controlled final steps:** You retain control of final booking
    confirmation and payment.

Availability can change while you are using the railway website. A seat
shown as available may be selected by another passenger before you
finish.

## Important booking behavior

-   The intended booking is for **four passengers** on the **same train,
    journey date, and class**.
-   The assistant does not intentionally reduce the requested passenger
    count.
-   Four adjacent seats are preferred when available. If they are
    unavailable, the assistant can consider other four-seat
    arrangements.
-   You must review the selected train, date, class, passenger details,
    and seats before proceeding.
-   Login, final confirmation, and payment remain under your control.

## Browser and login

Train Ticket Bot works with Google Chrome and Microsoft Edge. It uses
browser automation to interact with the official Bangladesh Railway
e-ticketing website.

Use the browser option you prefer and follow the application's on-screen
instructions. Keep your browser profile and session data private. Do not
share profile folders, cookies, or login information.

If the railway website changes its layout or behavior, some automation
steps may need an application update.

## Journey scheduling

The application uses the Bangladesh Railway advance-ticket schedule
configured for the project: the journey date is calculated as **seven
calendar days ahead**, with the booking workflow scheduled for **08:00
Asia/Dhaka time**.

Always verify the current railway announcement and the journey date
shown by the official website. Railway policies and release schedules
can change.

## Source code

Repository:
[github.com/Md-Mahin/Train-Ticket-Bot](https://github.com/Md-Mahin/Train-Ticket-Bot)

The repository contains the application source code, tests, example
configuration, and Windows build files.

### Run from source (developers)

1.  Install a compatible version of Python and Git for Windows.

2.  Clone the repository:

    ``` powershell
    git clone https://github.com/Md-Mahin/Train-Ticket-Bot.git
    cd Train-Ticket-Bot
    ```

3.  Create and activate a virtual environment:

    ``` powershell
    py -m venv venv
    .\venv\Scripts\Activate.ps1
    ```

4.  Install the project dependencies:

    ``` powershell
    python -m pip install --upgrade pip
    pip install -r requirements.txt
    ```

5.  Start the application using the project's documented entry point:

    ``` powershell
    python ui.py
    ```

If the project entry point or setup instructions change in a later
version, follow the instructions in that version's repository.

## Build the Windows application

The repository includes PyInstaller build configuration and Windows
build scripts. The published v1.0.0 Windows download is a **one-folder
application packaged as a ZIP**, not a standalone single-file
executable.

For a reproducible build, use the build instructions and dependency
versions documented in the repository. Test the resulting application
before distributing it.

## Privacy and security

-   Do not publish `booking_config.json` or files containing personal
    journey information.
-   Do not share Chrome or Edge profile folders, cookies, session files,
    or credentials.
-   Do not commit tokens, passwords, or other secrets.
-   The release ZIP is intended to contain the application and its
    required runtime files, not your personal browser session.
-   Download releases only from the project's official GitHub
    repository.

## Limitations and responsible use

-   Ticket availability and seat status are controlled by Bangladesh
    Railway and can change at any time.
-   The application cannot guarantee that a ticket or a particular seat
    will be available.
-   Website updates, network conditions, browser versions, and
    railway-side restrictions may affect automation.
-   Use the official Bangladesh Railway website and follow its terms,
    booking rules, and payment procedures.
-   Never rely on automation as a substitute for checking the final
    booking details yourself.

## Support and issues

If you encounter a bug:

1.  Check that you are using the latest release.
2.  Note your Windows version, browser, and the step where the problem
    occurred.
3.  Open an issue in the [GitHub
    repository](https://github.com/Md-Mahin/Train-Ticket-Bot).

Do not include passwords, cookies, access tokens, browser profile data,
or personal passenger information in an issue.

## License

Check the repository for the applicable license before copying,
modifying, or redistributing this project.
