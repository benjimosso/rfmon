import asyncio

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, OptionList, Static
from textual.widgets.option_list import Option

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
    Option("Refresh", id="refresh"),
    Option("Logout", id="logout"),
]


class MainScreen(Screen):
    """Summary bar, section menu and one reusable DataTable."""

    BINDINGS = [("r", "refresh", "Refresh"), ("c", "copy_cell", "Copy cell"),
                ("ctrl+l", "logout", "Logout")]

    def __init__(self, summary: dict) -> None:
        super().__init__()
        self.summary = summary
        self.current_section: str | None = None

    def compose(self) -> ComposeResult:
        s = self.summary
        tag = s.get("serial") or "?"
        yield Header()
        yield Static(
            f"{s.get('brand') or '?'}  │  {s.get('model') or '?'}  │  Serial / Service tag: {tag} | Power State: {s.get('power_state') or '?'}",
            id="summary_bar",
        )
        with Horizontal(id="body"):
            yield OptionList(*MENU, id="menu")
            yield DataTable(id="content", zebra_stripes=True, cursor_type="cell")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#menu", OptionList).focus()
        self.show_section("memory")

    @on(OptionList.OptionSelected, "#menu")
    def menu_selected(self, event: OptionList.OptionSelected) -> None:
        choice = event.option.id
        if choice == "refresh":
            self.action_refresh()
        elif choice == "logout":
            self.action_logout()
        elif choice in SECTIONS:
            self.show_section(choice)

    def action_refresh(self) -> None:
        self.app.inventory.refresh()
        if self.current_section:
            self.show_section(self.current_section)
        self.notify("Cache cleared.")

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
