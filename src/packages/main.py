import asyncio
from textual import work
from textual.app import App, ComposeResult
from textual.widgets import Footer, Header, Input, Button, Static, Label
from utils import discovery

# parser = argparse.ArgumentParser(description="current state in testing mode.")
# parser.add_argument("-ip", help="iDRAC IP address", required=False)
# parser.add_argument("-u", help="iDRAC username", required=False)
# parser.add_argument(
#     "-p",
#     help="iDRAC password. If you do not pass in argument -p, script will prompt to enter user password which will not be echoed to the screen.",
#     required=False,
# )
# args = vars(parser.parse_args())




class ServerInfo(Static):
    """Shows the result of a discovery."""

    def __init__(self, info: dict) -> None:
        super().__init__()
        self.info = info

    def compose(self) -> ComposeResult:
        yield Label(f"IP: {self.info['ip']}")
        yield Label(f"Vendor: {self.info['oem']}")
        yield Label(f"Chassis model: {self.info['model']}")


class DiscoverServer(Static):
    """Login form. Replaces itself with ServerInfo after a successful discovery."""

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Enter iDRAC IP address", id="ip_input")
        yield Input(placeholder="Enter iDRAC username", id="username_input")
        yield Input(placeholder="Enter iDRAC password", password=True, id="password_input")
        yield Button("Discover", id="discover_button")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "discover_button":
            self.run_discovery(
                self.query_one("#ip_input", Input).value,
                self.query_one("#username_input", Input).value,
                self.query_one("#password_input", Input).value,
            )

    @work(exclusive=True)
    async def run_discovery(self, ip: str, user: str, pw: str) -> None:
        self.loading = True                      # shows a spinner over the form
        try:
            info = await asyncio.to_thread(discovery, ip, user, pw)
        except Exception as e:
            self.loading = False
            self.notify(f"Discovery failed: {e}", severity="error")
            return                               # form stays so the user can retry
        self.loading = False
        await self.remove_children()             # drop the inputs and button
        await self.mount(ServerInfo(info))       # show the results instead
        
            



class rfmon(App):
    """Rf monitoring application."""

    BINDINGS = [("d", "toggle_dark", "Toggle dark mode")]

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header()
        yield Footer()
        yield DiscoverServer()

    def action_toggle_dark(self) -> None:
        """An action to toggle dark mode."""
        self.theme = (
            "textual-dark" if self.theme == "textual-light" else "textual-light"
        )



if __name__ == "__main__":
    # base_url = "127.0.0.1:8000"
    # ip_add = args["ip"]
    # username_server = args["u"]
    # password_server = args["p"]
    # discovery(ip_add, username_server, password_server)
    app = rfmon()
    app.run()
