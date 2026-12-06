from textual.app import App

from inventory import ServerInventory
from screens.login import LoginScreen


class Rfmon(App):
    """Redfish hardware inventory TUI."""

    CSS_PATH = "rfmon.tcss"
    TITLE = "rfmon"
    BINDINGS = [("d", "toggle_dark", "Toggle dark mode")]

    def __init__(self) -> None:
        super().__init__()
        self.inventory: ServerInventory | None = None

    def on_mount(self) -> None:
        self.push_screen(LoginScreen())

    def on_unmount(self) -> None:
        # iDRAC limits concurrent sessions: never leak one on exit.
        if self.inventory is not None:
            try:
                self.inventory.logout()
            except Exception:
                pass
            self.inventory = None

    def action_toggle_dark(self) -> None:
        self.theme = "textual-dark" if self.theme == "textual-light" else "textual-light"


if __name__ == "__main__":
    Rfmon().run()
