import asyncio

from rich.text import Text

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, OptionList, Static
from textual.widgets.option_list import Option

from actions import DANGEROUS_RESETS, EXPECTED_POWER_STATE, ServerActions, reset_label
from screens.dialogs import ConfirmScreen, PowerMenuScreen

POWER_POLL_SECONDS = 3
POWER_POLL_TIMEOUT = 60
LIVE_REFRESH_SECONDS = 5

# section id -> (ServerInventory method name, [(column header, Redfish key), ...])
SECTIONS = {
    "memory": ("get_memory", [("Slot", "DeviceLocator"), ("Size MiB", "CapacityMiB"),
                              ("Speed", "OperatingSpeedMhz"), ("Manufacturer", "Manufacturer"),
                              ("Part #", "VendorPartNumber"), ("Mfr Part #", "PartNumber")]),
    "cpu":    ("get_cpus",   [("Socket", "Socket"), ("Model", "Model"),
                              ("Cores", "TotalCores"), ("Threads", "TotalThreads")]),
    "drives": ("get_drives", [("Name", "Name"), ("Model", "Model"),
                              ("Capacity", "Capacity"), ("Type", "MediaType"),
                              ("Part #", "VendorPartNumber"), ("Serial #", "SerialNumber"), ("Firmware", "Revision")]),
    "network_adapters": ("get_network_adapters", [("Model", "Model"), ("Location", "Location"),
                                                  ("Part #", "PartNumber"), ("Alt Part #", "AltPartNumber"),
                                                  ("Serial #", "SerialNumber"), ("Firmware", "Firmware"),
                                                  ("Health", "Health"), ("Source", "Source")]),
    "power_supplies": ("get_power_supplies", [("Name", "Name"), ("Model", "Model"),
                                               ("Part #", "PartNumber"), ("Serial #", "SerialNumber"), ("Type", "PowerSupplyType"), ("Capacity W", "PowerCapacityWatts")]),
    "raid_controllers": ("get_raid_controllers", [("Name", "Name"), ("Model", "Model"),
                                                   ("Part #", "PartNumber"), ("Serial #", "SerialNumber")]),
    "pcie_devices": ("get_pcie_devices", [("Name", "Name"), ("Location", "Location"), ("Model", "Model"),
                                          ("Part #", "PartNumber"), ("Serial #", "SerialNumber")]),
    "temperatures": ("get_temperatures", [("Sensor", "Name"), ("Where", "Context"), ("°C", "Reading"),
                                          ("Warn °C", "Warning"), ("Crit °C", "Critical"), ("Health", "Health")]),
    "fans": ("get_fans", [("Fan", "Name"), ("Speed", "Reading"), ("Units", "Units"), ("Health", "Health")]),
    "power_usage": ("get_power_usage", [("Name", "Name"), ("Now W", "Now W"), ("Avg W", "Avg W"),
                                        ("Min W", "Min W"), ("Max W", "Max W"), ("Over", "Interval"),
                                        ("Line V", "Line V"), ("Capacity W", "Capacity W"), ("Health", "Health")]),
    "event_logs": ("get_event_logs", [("Created", "Created"), ("Log", "Log"), ("Severity", "Severity"),
                                      ("Message", "Message"), ("Message ID", "MessageId")]),
    "firmware": ("get_firmware", [("Component", "Name"), ("Version", "Version"), ("Location", "Location"),
                                  ("Updateable", "Updateable"), ("Health", "Health")]),
}

# Sensor sections: never cached, and redrawn every LIVE_REFRESH_SECONDS while
# live refresh (key "l") is on.
LIVE_SECTIONS = {"temperatures", "fans", "power_usage"}

MENU = [
    Option("Memory", id="memory"),
    Option("CPU", id="cpu"),
    Option("Drives", id="drives"),
    Option("Network Adapters", id="network_adapters"),
    Option("Power Supplies", id="power_supplies"),
    Option("RAID Controllers", id="raid_controllers"),
    Option("PCIe Devices", id="pcie_devices"),
    None,  # separator
    Option("Temperatures", id="temperatures"),
    Option("Fans", id="fans"),
    Option("Power Usage", id="power_usage"),
    Option("Event Logs", id="event_logs"),
    Option("Firmware", id="firmware"),
    None,
    Option("Power…", id="power"),
    Option("Identify LED", id="identify"),
    None,
    Option("Refresh", id="refresh"),
    Option("Logout", id="logout"),
]


class MainScreen(Screen):
    """Summary bar, section menu and one reusable DataTable."""

    BINDINGS = [("r", "refresh", "Refresh"), ("c", "copy_cell", "Copy cell"),
                ("p", "power", "Power"), ("i", "identify", "Identify LED"),
                ("l", "toggle_live", "Live refresh"),
                ("ctrl+l", "logout", "Logout")]

    def __init__(self, summary: dict) -> None:
        super().__init__()
        self.summary = summary
        self.current_section: str | None = None
        self.actions: ServerActions | None = None
        self.live_timer = None  # set while live refresh is on

    def _summary_text(self) -> str:
        s = self.summary
        return (
            f"IP: {s.get('ip') or '?'}  │  {s.get('brand') or '?'}  │  {s.get('model') or '?'}  │  "
            f"Serial / Service tag: {s.get('serial') or '?'}  │  Power State: {s.get('power_state') or '?'}"
        )

    def _set_power_state(self, state: str | None) -> None:
        self.summary["power_state"] = state
        self.query_one("#summary_bar", Static).update(self._summary_text())

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(self._summary_text(), id="summary_bar")
        with Horizontal(id="body"):
            yield OptionList(*MENU, id="menu")
            yield DataTable(id="content", zebra_stripes=True, cursor_type="cell")
        yield Footer()

    def on_mount(self) -> None:
        self.actions = ServerActions(self.app.inventory)
        self.query_one("#menu", OptionList).focus()
        self.show_section("memory")

    @on(OptionList.OptionSelected, "#menu")
    def menu_selected(self, event: OptionList.OptionSelected) -> None:
        choice = event.option.id
        if choice == "refresh":
            self.action_refresh()
        elif choice == "logout":
            self.action_logout()
        elif choice == "power":
            self.action_power()
        elif choice == "identify":
            self.action_identify()
        elif choice in SECTIONS:
            self.show_section(choice)

    def action_refresh(self) -> None:
        self.app.inventory.refresh()
        if self.current_section:
            self.show_section(self.current_section)
        self.refresh_power_state()
        self.notify("Cache cleared.")

    def action_toggle_live(self) -> None:
        if self.live_timer is not None:
            self.live_timer.stop()
            self.live_timer = None
            self.notify("Live refresh off.")
            return
        self.live_timer = self.set_interval(LIVE_REFRESH_SECONDS, self._live_tick)
        where = ", ".join(SECTIONS_LABELS[s] for s in sorted(LIVE_SECTIONS))
        self.notify(f"Live refresh on: every {LIVE_REFRESH_SECONDS}s ({where}).")

    def _live_tick(self) -> None:
        # Skip a tick while a section is still loading, so slow BMCs don't
        # pile up requests.
        if self.current_section in LIVE_SECTIONS and not self.query_one("#content", DataTable).loading:
            self.show_section(self.current_section, quiet=True)

    @work(exclusive=True, group="power_state")
    async def refresh_power_state(self) -> None:
        try:
            self._set_power_state(await asyncio.to_thread(self.app.inventory.get_power_state))
        except Exception as e:
            self.notify(f"Can't read power state: {e}", severity="warning")

    # DataTable can't be mouse-selected like the summary Static, so copy the
    # cell under the cursor instead: press "c", or click / Enter on a cell
    # that already has the cursor (DataTable sends CellSelected for both).
    def action_copy_cell(self) -> None:
        table = self.query_one("#content", DataTable)
        if table.row_count:
            self._copy(table.get_cell_at(table.cursor_coordinate))

    @on(DataTable.CellSelected, "#content")
    def cell_selected(self, event: DataTable.CellSelected) -> None:
        self._copy(event.value)

    def _copy(self, value) -> None:
        text = str(value).strip()
        if not text:
            self.notify("Cell is empty.", severity="warning")
            return
        self.app.copy_to_clipboard(text)
        self.notify(f"Copied: {text}")

    @work(exclusive=True, group="section")
    async def show_section(self, section: str, quiet: bool = False) -> None:
        """Fill the table with a section.

        quiet=True (live refresh) skips the loading spinner, keeps the cursor
        where it was, and doesn't pop an error toast every tick.
        """
        method_name, columns = SECTIONS[section]
        table = self.query_one("#content", DataTable)
        if self.app.inventory is None:
            return  # logged out while a live tick was pending
        if not quiet:
            table.loading = True
        try:
            rows = await asyncio.to_thread(getattr(self.app.inventory, method_name))
        except Exception as e:
            if not quiet:
                self.notify(f"Failed to load {section}: {e}", severity="error")
            return
        finally:
            if not quiet:
                table.loading = False
        same = quiet and self.current_section == section
        cursor = table.cursor_coordinate
        self.current_section = section
        table.clear(columns=True)
        table.add_columns(*(header for header, _ in columns))
        for item in rows:
            table.add_row(*(_cell(item.get(key)) for _, key in columns))
        if same and table.row_count:
            table.move_cursor(row=min(cursor.row, table.row_count - 1), column=cursor.column)

    # --- actions -----------------------------------------------------------
    @work(exclusive=True, group="action")
    async def action_power(self) -> None:
        try:
            types = await asyncio.to_thread(self.actions.reset_types)
        except Exception as e:
            self.notify(f"Can't read power options: {e}", severity="error")
            return
        if not types:
            self.notify("The server lists no power actions.", severity="warning")
            return

        choice = await self.app.push_screen_wait(
            PowerMenuScreen(types, self.summary.get("power_state"))
        )
        if choice is None:
            return

        label = reset_label(choice)
        serial = self.summary.get("serial")
        dangerous = choice in DANGEROUS_RESETS
        confirmed = await self.app.push_screen_wait(ConfirmScreen(
            title=f"{'⚠ ' if dangerous else ''}{label}",
            message=f"Send {choice} to {self.summary.get('model') or 'this server'}?",
            # Typing the serial proves you're on the right server.
            require=serial if dangerous and serial else None,
        ))
        if not confirmed:
            return

        before = self.summary.get("power_state")
        try:
            await asyncio.to_thread(self.actions.reset, choice)
        except Exception as e:
            self.notify(f"{label} failed: {e}", severity="error")
            return
        self.notify(f"{label}: sent.")
        self._follow_power_state(EXPECTED_POWER_STATE.get(choice), before)

    @work(exclusive=True, group="power_state")
    async def _follow_power_state(self, expected: str | None, before: str | None) -> None:
        """Update the summary bar until PowerState reaches `expected` (or times out)."""
        inv = self.app.inventory
        if expected is None or expected == before:
            # Restarts etc.: nothing to wait for, just show the current state.
            self._set_power_state(await asyncio.to_thread(inv.get_power_state))
            return
        self._set_power_state(f"{before} → {expected}…")
        waited = 0
        while waited < POWER_POLL_TIMEOUT:
            await asyncio.sleep(POWER_POLL_SECONDS)
            waited += POWER_POLL_SECONDS
            try:
                state = await asyncio.to_thread(inv.get_power_state)
            except Exception:
                continue  # BMC busy for a moment; try again
            if state == expected:
                self._set_power_state(state)
                self.notify(f"Power is now {state}.")
                return
        state = await asyncio.to_thread(inv.get_power_state)
        self._set_power_state(state)
        self.notify(f"Still {state} after {POWER_POLL_TIMEOUT}s; press r to check again.",
                    severity="warning")

    @work(exclusive=True, group="action")
    async def action_identify(self) -> None:
        try:
            on = await asyncio.to_thread(self.actions.toggle_indicator)
        except Exception as e:
            self.notify(f"Identify LED failed: {e}", severity="error")
            return
        self.notify(f"Identify LED {'ON' if on else 'off'}.")

    @work(exclusive=True, group="logout")
    async def action_logout(self) -> None:
        from screens.login import LoginScreen  # local import: login.py imports this module

        if self.live_timer is not None:
            self.live_timer.stop()
            self.live_timer = None
        inv, self.app.inventory = self.app.inventory, None
        if inv is not None:
            try:
                await asyncio.to_thread(inv.logout)
            except Exception as e:
                self.notify(f"Logout error: {e}", severity="warning")
        self.app.switch_screen(LoginScreen())


SECTIONS_LABELS = {o.id: str(o.prompt) for o in MENU if o is not None}


MAX_CELL_CHARS = 200


def _cell(value) -> Text:
    """Plain Text, so BMC strings like "[/var/log] full" aren't parsed as Rich markup."""
    text = "" if value is None else str(value)
    if len(text) > MAX_CELL_CHARS:
        text = text[:MAX_CELL_CHARS - 1] + "…"
    return Text(text)
