import asyncio

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label

from inventory import ServerInventory
from screens.server import MainScreen


class LoginScreen(Screen):
    """Collects BMC credentials and logs in."""

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="login_form"):
            yield Label("Connect to a BMC (iDRAC / iLO)", id="login_title")
            yield Input(placeholder="BMC IP address", id="ip_input")
            yield Input(placeholder="Username", id="username_input")
            yield Input(placeholder="Password", password=True, id="password_input")
            yield Button("Discover", id="discover_button", variant="primary")
        yield Footer()

    @on(Button.Pressed, "#discover_button")
    @on(Input.Submitted)
    def start_discovery(self) -> None:
        ip = self.query_one("#ip_input", Input).value.strip()
        user = self.query_one("#username_input", Input).value.strip()
        pw = self.query_one("#password_input", Input).value
        # if not (ip and user and pw):
        #     self.notify("IP, username and password are required.", severity="warning")
        #     return
        self.run_discovery(ip, user, pw)

    @work(exclusive=True)
    async def run_discovery(self, ip: str, user: str, pw: str) -> None:
        form = self.query_one("#login_form")
        form.loading = True
        try:
            inv = await asyncio.to_thread(ServerInventory.login, ip, user, pw)
            summary = await asyncio.to_thread(inv.get_summary)
        except Exception as e:
            self.notify(f"Discovery failed: {e}", severity="error")
            return  # keep the form so the user can retry
        finally:
            form.loading = False
        self.app.inventory = inv
        self.app.switch_screen(MainScreen(summary))
