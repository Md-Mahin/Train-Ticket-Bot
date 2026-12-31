"""Desktop UI for the Railway Ticket Assistant.

The Start Automation button validates an in-memory configuration and runs the
existing workflow on a background thread.
"""

import calendar
import ctypes
from datetime import date
from pathlib import Path
from queue import Empty, Queue
import re
import sys
from threading import Thread
import tkinter as tk

import customtkinter as ctk

from booking_config import (
    DEFAULT_CONFIG_PATH,
    BookingConfig,
    BookingConfigError,
    load_booking_config,
    initialize_default_booking_config,
    validate_booking_config,
)
from app_controller import AutomationController
from browser_manager import start_default_browser

APP_USER_MODEL_ID = "TrainTicketBot.RailwayTicketAssistant"
if sys.platform == "win32":
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
        APP_USER_MODEL_ID
    )

PASSENGER_COUNTS = ("1", "2", "3", "4")
# Passenger stations from Bangladesh Railway's official major-stations page;
# blank rows are omitted and multiword names use the e-ticket underscore form.
# Source: https://railway.gov.bd/pages/static-pages/691997be933eb65569ddebc6
STATION_NAMES = (
    "Dhaka",
    "Tejgaon",
    "Dhaka_Cantonment",
    "Dhaka_Airport",
    "Tongi",
    "Narsingdi",
    "Bhairab_Bazar",
    "Brahmanbaria",
    "Ashuganj",
    "Akhaura",
    "Netrokona",
    "Cumilla",
    "Chandpur",
    "Feni",
    "Chattogram",
    "Cox's Bazar",
    "Shaistaganj",
    "Sreemangal",
    "Kulaura",
    "Sylhet",
    "Habiganj",
    "Kishoreganj",
    "Mymensingh",
    "Jamalpur",
    "Rajshahi",
    "Chapainawabganj",
    "Rohanpur",
    "Rajshahi_Court",
    "Natore",
    "Joypurhat",
    "Bogura",
    "Bonarpara",
    "Gaibandha",
    "Rangpur",
    "Kurigram",
    "Thakurgaon",
    "Nilphamari",
    "Saidpur",
    "Kushtia",
    "Kushtia_Court",
    "Rajbari",
    "Jashore",
    "Benapole",
    "Khulna",
)
TRAVEL_CLASSES = (
    "F_SEAT",
    "S_CHAIR",
    "SNIGDHA",
    "AC_S",
    "AC_B",
    "F_BERTH",
    "AC_BERTH",
)

# Directional intercity services from Bangladesh Railway Time Table No. 54
# (effective 10 March 2025), plus services subsequently announced by BR. The
# timetable is linked from https://railway.gov.bd/pages/static-pages/691997d5933eb65569ddf8e2.
# BSS reports confirm later Pabna and Chattogram-Cox's Bazar services:
# https://www.bssnews.net/others/447961 and
# https://www.bssnews.net/news/239822. Each direction has its own number and
# remains a separate exact search choice.
# Maitree/Bandhan/Mitali are omitted because BR suspended those international
# services; Jahanabad/Ruposhi Bangla (825–828) are omitted after their 2026
# suspension. Labels use the Railway ticket-search spelling where established.
TRAIN_NAMES = (
    "SUBORNO EXPRESS (701)", "SUBORNO EXPRESS (702)",
    "MAHANAGAR GODHULI (703)", "MAHANAGAR PROVATI (704)",
    "EKOTA EXPRESS (705)", "EKOTA EXPRESS (706)",
    "TISTA EXPRESS (707)", "TISTA EXPRESS (708)",
    "PARABAT EXPRESS (709)", "PARABAT EXPRESS (710)",
    "UPUKOL EXPRESS (711)", "UPUKOL EXPRESS (712)",
    "KARUTOA EXPRESS (713)", "KARUTOA EXPRESS (714)",
    "JOYANTIKA EXPRESS (717)", "JOYANTIKA EXPRESS (718)",
    "PAHARIKA EXPRESS (719)", "PAHARIKA EXPRESS (720)",
    "MOHANAGAR EXPRESS (721)", "MOHANAGAR EXPRESS (722)",
    "UDDAYAN EXPRESS (723)", "UDDAYAN EXPRESS (724)",
    "MEGHNA EXPRESS (729)", "MEGHNA EXPRESS (730)",
    "AGNIBINA EXPRESS (735)", "AGNIBINA EXPRESS (736)",
    "EGAROSINDHUR PROVATI (737)", "EGAROSINDHUR PROVATI (738)",
    "UPABAN EXPRESS (739)", "UPABAN EXPRESS (740)",
    "TURNA EXPRESS (741)", "TURNA EXPRESS (742)",
    "BHARAMAPUTRA EXPRESS (743)", "BHARAMAPUTRA EXPRESS (744)",
    "JAMUNA EXPRESS (745)", "JAMUNA EXPRESS (746)",
    "EGAROSINDHUR GODULI (749)", "EGAROSINDHUR GODULI (750)",
    "LALMONI EXPRESS (751)", "LALMONI EXPRESS (752)",
    "DRUTOJAN EXPRESS (757)", "DRUTOJAN EXPRESS (758)",
    "DOLONCHAPA EXPRESS (767)", "DOLONCHAPA EXPRESS (768)",
    "RANGPUR EXPRESS (771)", "RANGPUR EXPRESS (772)",
    "KALNI EXPRESS (773)", "KALNI EXPRESS (774)",
    "HAOR EXPRESS (777)", "HAOR EXPRESS (778)",
    "KISHOREGANJ EXPRESS (781)", "KISHOREGANJ EXPRESS (782)",
    "BIJOY EXPRESS (785)", "BIJOY EXPRESS (786)",
    "SONAR BANGLA EXPRESS (787)", "SONAR BANGLA EXPRESS (788)",
    "MOHANGONJ EXPRESS (789)", "MOHANGONJ EXPRESS (790)",
    "KAPOTAKH EXPRESS (715)", "KAPOTAKH EXPRESS (716)",
    "SUNDARBAN EXPRESS (725)", "SUNDARBAN EXPRESS (726)",
    "RUPSHA EXPRESS (727)", "RUPSHA EXPRESS (728)",
    "BARENDRA EXPRESS (731)", "BARENDRA EXPRESS (732)",
    "TITUMIR EXPRESS (733)", "TITUMIR EXPRESS (734)",
    "SIMANTA EXPRESS (747)", "SIMANTA EXPRESS (748)",
    "SILK CITY EXPRESS (753)", "SILK CITY EXPRESS (754)",
    "MADHUMATI EXPRESS (755)", "MADHUMATI EXPRESS (756)",
    "PADMA EXPRESS (759)", "PADMA EXPRESS (760)",
    "SAGARDARI EXPRESS (761)", "SAGARDARI EXPRESS (762)",
    "CHITRA EXPRESS (763)", "CHITRA EXPRESS (764)",
    "NILSAGAR EXPRESS (765)", "NILSAGAR EXPRESS (766)",
    "DHUMKETU EXPRESS (769)", "DHUMKETU EXPRESS (770)",
    "SIRAJGANJ EXPRESS (775)", "SIRAJGANJ EXPRESS (776)",
    "DHALARCHAR EXPRESS (779)", "DHALARCHAR EXPRESS (780)",
    "TUNGIPARA EXPRESS (783)", "TUNGIPARA EXPRESS (784)",
    "BANALATA EXPRESS (791)", "BANALATA EXPRESS (792)",
    "PANCHAGARH EXPRESS (793)", "PANCHAGARH EXPRESS (794)",
    "KURIGRAM EXPRESS (797)", "KURIGRAM EXPRESS (798)",
    "JAMALPUR EXPRESS (799)", "JAMALPUR EXPRESS (800)",
    "CHATTALA EXPRESS (801)", "CHATTALA EXPRESS (802)",
    "BANGLABANDHA EXPRESS (803)", "BANGLABANDHA EXPRESS (804)",
    "PABNA GODHULI EXPRESS (807)", "PABNA PROBHATI EXPRESS (808)",
    "COXS BAZAR EXPRESS (813)", "COXS BAZAR EXPRESS (814)",
    "TOURIST EXPRESS (815)", "TOURIST EXPRESS (816)",
    "SAIKAT EXPRESS (821)", "SAIKAT EXPRESS (824)",
    "PROBAL EXPRESS (822)", "PROBAL EXPRESS (823)",
    "PARJOTAK EXPRESS (816)","PARJOTAK EXPRESS (815)",
)

COACH_INFO_HELP = (
    "Coach names and availability are read from the Railway seat map after search."
)

USAGE_GUIDE_STEPS = (
    "Enter your From and To stations.",
    "Select your journey date.",
    "Enter or select the exact train name.",
    "Select your travel class and passenger count (1–4).",
    "Click START BROWSER to open Bangladesh Railway.",
    "Log in manually and complete the CAPTCHA if requested.",
    "Return to the app and click Start Automation.",
    "The bot searches for your train and checks available seats.",
    "Review the seat selection and follow the on-screen instructions.",
    "Complete passenger details, OTP and payment manually on the official Railway website.",
)

IMPORTANT_NOTES = (
    "Keep the browser open while automation runs.",
    "Check that the selected train, date, route and class are correct.",
    "Seat availability can change while other users book tickets.",
    "The bot does not guarantee ticket availability or a successful booking.",
    "Never share your password, OTP or payment information.",
    "Complete the final booking confirmation and payment manually.",
)

TRAIN_NAMES = tuple(sorted({
    re.sub(r"\s*\(\s*\d+\s*\)\s*$", "", train).strip()
    for train in TRAIN_NAMES
}, key=str.casefold))

def filter_station_names(query: str) -> tuple[str, ...]:
    normalized_query = query.strip().replace("_", " ").casefold()
    matches = (
        station
        for station in STATION_NAMES
        if normalized_query in station.replace("_", " ").casefold()
    )
    return tuple(sorted(matches, key=str.casefold))


def filter_train_names(
    query: str,
    *,
    origin: str = "",
) -> tuple[str, ...]:
    normalized_query = query.strip().casefold()
    return tuple(
        train for train in TRAIN_NAMES
        if not normalized_query or normalized_query in train.casefold()
    )


def format_calendar_date(selected_date: date) -> str:
    return selected_date.isoformat()


def create_runtime_booking_config(
    *,
    origin: str,
    destination: str,
    journey_date: str,
    train_name: str,
    travel_class: str,
    passenger_count: int | str,
    config_path=DEFAULT_CONFIG_PATH,
) -> BookingConfig:
    """Build a validated in-memory config using saved booking-time settings."""
    initialize_default_booking_config(config_path)

    if not isinstance(origin, str) or not origin.strip():
        raise BookingConfigError("Missing required text field: from / origin")
    if not isinstance(destination, str) or not destination.strip():
        raise BookingConfigError("Missing required text field: to / destination")
    if origin.strip().casefold() == destination.strip().casefold():
        raise BookingConfigError("From and To stations must be different.")
    if not isinstance(travel_class, str) or travel_class not in TRAVEL_CLASSES:
        raise BookingConfigError("Select a travel class from the list.")

    if isinstance(passenger_count, str) and passenger_count in PASSENGER_COUNTS:
        passenger_count = int(passenger_count)

    return validate_booking_config(
        {
            "from": origin,
            "to": destination,
            "journey_date": journey_date,
            "timezone": "Asia/Dhaka",
            "train_name": train_name,
            "travel_class": travel_class,
            "passenger_count": passenger_count,
        }
    )


class RailwayTicketAssistantApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()

        self.title("Railway Ticket Assistant")
        self.geometry("760x700")
        self.minsize(560, 590)

        icon_path = Path(__file__).resolve().parent / "train_logo.ico"
        self.iconbitmap(str(icon_path))
        self.iconbitmap(default=str(icon_path))

        logo_path = Path(__file__).resolve().parent / "train_logo_header.png"
        # Keep the header image alive for the lifetime of its Tk label.
        self._logo_image = tk.PhotoImage(file=str(logo_path))

        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.from_var = tk.StringVar()
        self.to_var = tk.StringVar()
        self.journey_date_var = tk.StringVar()
        self.train_name_var = tk.StringVar()
        self.travel_class_var = tk.StringVar(value="Select class")
        self.passenger_count_var = tk.StringVar(value="4")

        self._build_layout()

    def _build_layout(self) -> None:
        page = ctk.CTkScrollableFrame(
            self,
            corner_radius=0,
            fg_color="transparent",
        )
        page.grid(row=0, column=0, sticky="nsew", padx=18, pady=18)
        page.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(4, 20))
        header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            header,
            text="",
            image=self._logo_image,
        ).grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 14))

        ctk.CTkLabel(
            header,
            text="Railway Ticket Assistant",
            font=ctk.CTkFont(size=27, weight="bold"),
            anchor="w",
        ).grid(row=0, column=1, sticky="ew")
        ctk.CTkLabel(
            header,
            text="Enter your journey details to prepare a ticket search.",
            font=ctk.CTkFont(size=14),
            text_color=("gray35", "gray70"),
            anchor="w",
        ).grid(row=1, column=1, sticky="ew", pady=(5, 0))

        self._build_usage_guide(page, row=1)

        form = ctk.CTkFrame(page, corner_radius=14)
        form.grid(row=2, column=0, sticky="ew")
        form.grid_columnconfigure((0, 1), weight=1, uniform="form-columns")

        self._add_station_dropdown(
            form,
            row=0,
            column=0,
            label="From station",
            variable=self.from_var,
            padx=(20, 10),
        )
        self._add_station_dropdown(
            form,
            row=0,
            column=1,
            label="To station",
            variable=self.to_var,
            padx=(10, 20),
        )

        self._add_date_field(
            form,
            row=1,
            column=0,
            variable=self.journey_date_var,
            padx=(20, 10),
        )
        self._add_train_dropdown(
            form,
            row=1,
            column=1,
            label="Train name and number",
            variable=self.train_name_var,
            padx=(10, 20),
        )

        self._add_label(form, "Travel class", row=4, column=0, padx=(20, 10))
        self.travel_class_menu = ctk.CTkOptionMenu(
            form,
            values=("Select class", *TRAVEL_CLASSES),
            variable=self.travel_class_var,
            height=40,
            corner_radius=9,
            font=ctk.CTkFont(size=14),
            dropdown_font=ctk.CTkFont(size=14),
        )
        self.travel_class_menu.grid(
            row=5,
            column=0,
            sticky="ew",
            padx=(20, 10),
            pady=(0, 16),
        )

        self._add_label(form, "Passengers", row=4, column=1, padx=(10, 20))
        self.passenger_menu = ctk.CTkOptionMenu(
            form,
            values=PASSENGER_COUNTS,
            variable=self.passenger_count_var,
            height=40,
            corner_radius=9,
            font=ctk.CTkFont(size=14),
            dropdown_font=ctk.CTkFont(size=14),
        )
        self.passenger_menu.grid(
            row=5,
            column=1,
            sticky="ew",
            padx=(10, 20),
            pady=(0, 16),
        )
        ctk.CTkLabel(
            form,
            text=COACH_INFO_HELP,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
            anchor="w",
        ).grid(
            row=6,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=20,
            pady=(0, 14),
        )

        self.start_browser_button = ctk.CTkButton(
            page,
            text="START BROWSER",
            height=42,
            corner_radius=10,
            command=self._on_start_browser,
        )
        self.start_browser_button.grid(
            row=3,
            column=0,
            sticky="ew",
            pady=(18, 8),
        )

        self.start_button = ctk.CTkButton(
            page,
            text="Start Automation",
            height=46,
            corner_radius=10,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._on_start_automation,
        )
        self.start_button.grid(row=4, column=0, sticky="ew", pady=(8, 14))

        status_frame = ctk.CTkFrame(page, corner_radius=12)
        status_frame.grid(row=5, column=0, sticky="ew")
        status_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            status_frame,
            text="Status",
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 2))
        self.status_label = ctk.CTkLabel(
            status_frame,
            text="Ready. Fill in your journey details to continue.",
            anchor="w",
            justify="left",
            wraplength=680,
            text_color=("gray25", "gray75"),
        )
        self.status_label.grid(
            row=1,
            column=0,
            sticky="ew",
            padx=16,
            pady=(2, 14),
        )
        self.runtime_config: BookingConfig | None = None
        self._browser_starting = False
        self._controller_events: Queue[tuple[str, object]] = Queue()
        self.controller = AutomationController(
            on_status=lambda message: self._controller_events.put(
                ("status", message)
            ),
            on_running_change=lambda running: self._controller_events.put(
                ("running", running)
            ),
        )
        self.after(100, self._process_controller_events)

    def _build_usage_guide(self, parent: ctk.CTkFrame, *, row: int) -> None:
        self.guide_frame = ctk.CTkFrame(parent, corner_radius=12)
        self.guide_frame.grid(row=row, column=0, sticky="ew", pady=(14, 2))
        self.guide_frame.grid_columnconfigure(0, weight=1)

        self.guide_expanded = False
        self.guide_toggle = ctk.CTkButton(
            self.guide_frame,
            text="How to Use Train Ticket Bot  +",
            anchor="w",
            height=44,
            corner_radius=10,
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color="transparent",
            text_color=("gray15", "gray90"),
            hover_color=("gray85", "gray25"),
            command=self._toggle_usage_guide,
        )
        self.guide_toggle.grid(row=0, column=0, sticky="ew", padx=8, pady=8)

        self.guide_body = ctk.CTkFrame(
            self.guide_frame,
            fg_color="transparent",
            corner_radius=10,
        )
        self.guide_body.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            self.guide_body,
            text="Follow these steps",
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(4, 8))

        for index, description in enumerate(USAGE_GUIDE_STEPS, start=1):
            ctk.CTkLabel(
                self.guide_body,
                text=f"{index}",
                width=26,
                height=26,
                corner_radius=13,
                fg_color=("#DBEAFE", "#1E3A5F"),
                text_color=("#1D4ED8", "#BFDBFE"),
                font=ctk.CTkFont(size=12, weight="bold"),
            ).grid(row=index, column=0, sticky="n", padx=(12, 8), pady=5)
            ctk.CTkLabel(
                self.guide_body,
                text=description,
                anchor="w",
                justify="left",
                wraplength=650,
                font=ctk.CTkFont(size=13),
            ).grid(row=index, column=1, sticky="ew", padx=(0, 12), pady=5)

        notes_row = len(USAGE_GUIDE_STEPS) + 1
        notes = ctk.CTkFrame(
            self.guide_body,
            corner_radius=10,
            fg_color=("#FFF7E6", "#3A2C16"),
        )
        notes.grid(
            row=notes_row,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=12,
            pady=(14, 12),
        )
        notes.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            notes,
            text="Important Notes",
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
            text_color=("#7A4B00", "#FFD58A"),
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 4))
        for index, note in enumerate(IMPORTANT_NOTES, start=1):
            ctk.CTkLabel(
                notes,
                text=f"•  {note}",
                anchor="w",
                justify="left",
                wraplength=630,
                font=ctk.CTkFont(size=12),
            ).grid(row=index, column=0, sticky="ew", padx=12, pady=3)
        notes.grid_rowconfigure(len(IMPORTANT_NOTES) + 1, minsize=7)

    def _toggle_usage_guide(self) -> None:
        self.guide_expanded = not self.guide_expanded
        if self.guide_expanded:
            self.guide_body.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
            self.guide_toggle.configure(text="How to Use Train Ticket Bot  −")
        else:
            self.guide_body.grid_forget()
            self.guide_toggle.configure(text="How to Use Train Ticket Bot  +")

    @staticmethod
    def _add_label(
        parent: ctk.CTkFrame,
        text: str,
        *,
        row: int,
        column: int,
        padx: tuple[int, int],
    ) -> None:
        ctk.CTkLabel(
            parent,
            text=text,
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        ).grid(
            row=row,
            column=column,
            sticky="ew",
            padx=padx,
            pady=(16, 5),
        )

    def _add_entry(
        self,
        parent: ctk.CTkFrame,
        *,
        row: int,
        column: int,
        label: str,
        variable: tk.StringVar,
        placeholder: str,
        padx: tuple[int, int],
    ) -> None:
        label_row = row * 2
        entry_row = label_row + 1
        self._add_label(parent, label, row=label_row, column=column, padx=padx)
        entry = ctk.CTkEntry(
            parent,
            textvariable=variable,
            placeholder_text=placeholder,
            height=40,
            corner_radius=9,
        )
        entry.grid(
            row=entry_row,
            column=column,
            sticky="ew",
            padx=padx,
            pady=(0, 2),
        )

    def _add_station_dropdown(
        self,
        parent: ctk.CTkFrame,
        *,
        row: int,
        column: int,
        label: str,
        variable: tk.StringVar,
        padx: tuple[int, int],
    ) -> None:
        label_row = row * 2
        entry_row = label_row + 1
        self._add_label(parent, label, row=label_row, column=column, padx=padx)
        dropdown = ctk.CTkComboBox(
            parent,
            variable=variable,
            values=list(filter_station_names("")),
            state="normal",
            height=40,
            corner_radius=9,
            font=ctk.CTkFont(size=14),
            dropdown_font=ctk.CTkFont(size=14),
            command=lambda _value: dropdown.configure(
                values=list(filter_station_names(""))
            ),
        )
        dropdown.grid(
            row=entry_row,
            column=column,
            sticky="ew",
            padx=padx,
            pady=(0, 2),
        )
        dropdown.bind(
            "<KeyRelease>",
            lambda event: self._filter_station_dropdown(
                event,
                dropdown,
                variable,
            ),
        )
        dropdown.bind(
            "<FocusIn>",
            lambda _event: dropdown.configure(
                values=list(filter_station_names(""))
            ),
        )

    def _add_train_dropdown(
        self,
        parent: ctk.CTkFrame,
        *,
        row: int,
        column: int,
        label: str,
        variable: tk.StringVar,
        padx: tuple[int, int],
    ) -> None:
        label_row = row * 2
        entry_row = label_row + 1
        self._add_label(parent, label, row=label_row, column=column, padx=padx)
        dropdown = ctk.CTkComboBox(
            parent,
            variable=variable,
            values=list(filter_train_names("")),
            state="normal",
            height=40,
            corner_radius=9,
            font=ctk.CTkFont(size=14),
            dropdown_font=ctk.CTkFont(size=14),
            command=lambda _value: dropdown.configure(
                values=list(filter_train_names(""))
            ),
        )
        self.train_dropdown = dropdown
        dropdown.grid(
            row=entry_row,
            column=column,
            sticky="ew",
            padx=padx,
            pady=(0, 2),
        )
        dropdown.bind(
            "<KeyRelease>",
            lambda event: self._filter_train_dropdown(
                event,
                dropdown,
                variable,
                self.from_var.get(),
            ),
        )

    @staticmethod
    def _filter_train_dropdown(
        event: tk.Event,
        dropdown: ctk.CTkComboBox,
        variable: tk.StringVar,
        origin: str = "",
    ) -> None:
        if event.keysym in {"Up", "Down", "Left", "Right", "Return", "Escape", "Tab"}:
            return
        dropdown.configure(
            values=list(filter_train_names(variable.get()))
        )

    @staticmethod
    def _filter_station_dropdown(
        event: tk.Event,
        dropdown: ctk.CTkComboBox,
        variable: tk.StringVar,
    ) -> None:
        if event.keysym in {"Up", "Down", "Left", "Right", "Return", "Escape", "Tab"}:
            return
        dropdown.configure(values=list(filter_station_names(variable.get())))

    def _add_date_field(
        self,
        parent: ctk.CTkFrame,
        *,
        row: int,
        column: int,
        variable: tk.StringVar,
        padx: tuple[int, int],
    ) -> None:
        label_row = row * 2
        entry_row = label_row + 1
        self._add_label(parent, "Journey date", row=label_row, column=column, padx=padx)
        field = ctk.CTkFrame(parent, fg_color="transparent")
        field.grid(
            row=entry_row,
            column=column,
            sticky="ew",
            padx=padx,
            pady=(0, 2),
        )
        field.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(
            field,
            textvariable=variable,
            placeholder_text="YYYY-MM-DD or DD-Mon-YYYY",
            height=40,
            corner_radius=9,
            font=ctk.CTkFont(size=14),
        ).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ctk.CTkButton(
            field,
            text="▦",
            width=42,
            height=40,
            corner_radius=9,
            command=self._open_date_picker,
        ).grid(row=0, column=1)

    def _open_date_picker(self) -> None:
        try:
            selected = date.fromisoformat(self.journey_date_var.get().strip())
        except ValueError:
            selected = date.today()

        popup = ctk.CTkToplevel(self)
        popup.title("Select journey date")
        popup.geometry("320x365")
        popup.resizable(False, False)
        popup.transient(self)
        popup.grab_set()
        popup.grid_columnconfigure(0, weight=1)

        month_state = [selected.year, selected.month]
        heading = ctk.CTkFrame(popup, fg_color="transparent")
        heading.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        heading.grid_columnconfigure(1, weight=1)
        day_grid = ctk.CTkFrame(popup, fg_color="transparent")
        day_grid.grid(row=1, column=0, sticky="nsew", padx=12, pady=4)
        footer = ctk.CTkLabel(
            popup,
            text="Select a day to use it as the journey date.",
            text_color=("gray35", "gray70"),
        )
        footer.grid(row=2, column=0, sticky="ew", padx=12, pady=(4, 12))

        def render_month() -> None:
            for child in heading.winfo_children():
                child.destroy()
            for child in day_grid.winfo_children():
                child.destroy()

            ctk.CTkButton(
                heading,
                text="‹",
                width=38,
                command=lambda: change_month(-1),
            ).grid(row=0, column=0)
            ctk.CTkLabel(
                heading,
                text=f"{calendar.month_name[month_state[1]]} {month_state[0]}",
                font=ctk.CTkFont(size=15, weight="bold"),
            ).grid(row=0, column=1, sticky="ew")
            ctk.CTkButton(
                heading,
                text="›",
                width=38,
                command=lambda: change_month(1),
            ).grid(row=0, column=2)

            for column, weekday in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
                ctk.CTkLabel(
                    day_grid,
                    text=weekday,
                    font=ctk.CTkFont(size=12, weight="bold"),
                    width=38,
                ).grid(row=0, column=column, padx=2, pady=3)

            for week_index, week in enumerate(
                calendar.monthcalendar(month_state[0], month_state[1]),
                start=1,
            ):
                for column, day_number in enumerate(week):
                    if day_number == 0:
                        continue
                    ctk.CTkButton(
                        day_grid,
                        text=str(day_number),
                        width=38,
                        height=34,
                        corner_radius=8,
                        command=lambda day=day_number: choose_day(day),
                    ).grid(row=week_index, column=column, padx=2, pady=2)

        def change_month(amount: int) -> None:
            month_index = month_state[0] * 12 + (month_state[1] - 1) + amount
            month_state[0], month = divmod(month_index, 12)
            month_state[1] = month + 1
            render_month()

        def choose_day(day_number: int) -> None:
            self.journey_date_var.set(
                format_calendar_date(
                    date(month_state[0], month_state[1], day_number)
                )
            )
            popup.destroy()

        render_month()

    def _show_status(self, message: str, *, error: bool = False) -> None:
        color = ("#B42318", "#F97066") if error else ("gray25", "gray75")
        self.status_label.configure(text=message, text_color=color)

    def _process_controller_events(self) -> None:
        while True:
            try:
                event_type, value = self._controller_events.get_nowait()
            except Empty:
                break

            if event_type == "status":
                message = str(value)
                is_error = message.startswith(
                    (
                        "Automation failed",
                        "Workflow stopped",
                        "Workflow failed",
                        "Could not open the Railway website",
                    )
                )
                self._show_status(message, error=is_error)
            elif event_type == "running":
                self.start_button.configure(
                    state="disabled" if value else "normal",
                    text="Automation Running..." if value else "Start Automation",
                )
            elif event_type == "browser_running":
                self._browser_starting = bool(value)
                self.start_browser_button.configure(
                    state="disabled" if value else "normal",
                    text="STARTING BROWSER..." if value else "START BROWSER",
                )

        self.after(100, self._process_controller_events)

    def _on_start_browser(self) -> None:
        if self._browser_starting:
            return
        self._browser_starting = True
        self.start_browser_button.configure(
            state="disabled",
            text="STARTING BROWSER...",
        )
        self._show_status("Checking the detected default browser...")
        try:
            Thread(target=self._start_browser_worker, daemon=True).start()
        except RuntimeError as error:
            self._browser_starting = False
            self.start_browser_button.configure(
                state="normal",
                text="START BROWSER",
            )
            self._show_status(f"Could not start browser task: {error}", error=True)

    def _start_browser_worker(self) -> None:
        try:
            browser_name, reused = start_default_browser()
            action = "Reused the running" if reused else "Started the"
            self._controller_events.put(
                (
                    "status",
                    f"{action} {browser_name} and opened the official Bangladesh "
                    "Railway website.",
                )
            )
        except Exception as error:
            self._controller_events.put(
                ("status", f"Could not open the Railway website: {error}")
            )
        finally:
            self._controller_events.put(("browser_running", False))

    def _on_start_automation(self) -> None:
        try:
            config = create_runtime_booking_config(
                origin=self.from_var.get().strip(),
                destination=self.to_var.get().strip(),
                journey_date=self.journey_date_var.get().strip(),
                train_name=self.train_name_var.get().strip(),
                travel_class=self.travel_class_var.get().strip(),
                passenger_count=self.passenger_count_var.get().strip(),
            )
        except BookingConfigError as error:
            self.runtime_config = None
            self._show_status(str(error), error=True)
            return

        self.runtime_config = config
        if self.controller.start(config):
            self.start_button.configure(
                state="disabled",
                text="Automation Running...",
            )


def main() -> None:
    app = RailwayTicketAssistantApp()
    app.mainloop()


if __name__ == "__main__":
    main()
