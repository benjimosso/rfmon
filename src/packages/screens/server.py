import asyncio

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
}

MENU = [
    Option("Memory", id="memory"),
    Option("CPU", id="cpu"),
    Option("Drives", id="drives"),
    Option("Network Adapters", id="network_adapters"),
    Option("Power Supplies", id="power_supplies"),
    Option("RAID Controllers", id="raid_controllers"),
    Option("PCIe Devices", id="pcie_devices"),
    None,  # separator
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
                ("ctrl+l", "logout", "Logout")]

    def __init__(self, summary: dict) -> None:
        super().__init__()
        self.summary = summary
        self.current_section: str | None = None
        self.actions: ServerActions | None = None

    def _summary_text(self) -> str:
        s = self.summary
        return (
            f"{s.get('brand') or '?'}  │  {s.get('model') or '?'}  │  "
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
    async def show_section(self, section: str) -> None:
        method_name, columns = SECTIONS[section]
        table = self.query_one("#content", DataTable)
        table.loading = True
        try:
            rows = await asyncio.to_thread(getattr(self.app.inventory, method_name))
        except Exception as e:
            self.notify(f"Failed to load {section}: {e}", severity="error")
            return
        finally:
            table.loading = False
        self.current_section = section
        table.clear(columns=True)
        table.add_columns(*(header for header, _ in columns))
        for item in rows:
            table.add_row(*(_cell(item.get(key)) for _, key in columns))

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

        inv, self.app.inventory = self.app.inventory, None
        if inv is not None:
            try:
                await asyncio.to_thread(inv.logout)
            except Exception as e:
                self.notify(f"Logout error: {e}", severity="warning")
        self.app.switch_screen(LoginScreen())


def _cell(value) -> str:
    return "" if value is None else str(value)
