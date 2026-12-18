from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList
from textual.widgets.option_list import Option

from actions import DANGEROUS_RESETS, reset_label


class PowerMenuScreen(ModalScreen[str | None]):
    """Pick a ResetType. Returns it, or None on Escape."""

    BINDINGS = [("escape", "dismiss(None)", "Cancel")]

    def __init__(self, reset_types: list[str], power_state: str | None) -> None:
        super().__init__()
        self.reset_types = reset_types
        self.power_state = power_state

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(f"Power  (currently: {self.power_state or '?'})", classes="dialog_title")
            yield OptionList(
                *(
                    Option(
                        f"{'⚠ ' if t in DANGEROUS_RESETS else '  '}{reset_label(t)}",
                        id=t,
                    )
                    for t in self.reset_types
                ),
                id="power_options",
            )
            yield Label("Enter to choose, Escape to cancel", classes="dialog_hint")

    @on(OptionList.OptionSelected, "#power_options")
    def chosen(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)


class ConfirmScreen(ModalScreen[bool]):
    """Yes/No dialog. With `require`, the user must type that exact text first."""

    BINDINGS = [("escape", "dismiss(False)", "Cancel")]

    def __init__(self, title: str, message: str, require: str | None = None) -> None:
        super().__init__()
        self.title_text = title
        self.message = message
        self.require = require

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.title_text, classes="dialog_title")
            yield Label(self.message)
            if self.require:
                yield Label(f"Type [b]{self.require}[/b] to confirm:")
                yield Input(id="confirm_input")
            with Horizontal(classes="dialog_buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Confirm", id="confirm", variant="error",
                             disabled=bool(self.require))

    def on_mount(self) -> None:
        if self.require:
            self.query_one("#confirm_input", Input).focus()
        else:
            self.query_one("#cancel", Button).focus()  # safe default

    @on(Input.Changed, "#confirm_input")
    def typed(self, event: Input.Changed) -> None:
        self.query_one("#confirm", Button).disabled = event.value.strip() != self.require

    @on(Input.Submitted, "#confirm_input")
    def submitted(self, event: Input.Submitted) -> None:
        if event.value.strip() == self.require:
            self.dismiss(True)

    @on(Button.Pressed, "#confirm")
    def confirm(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def cancel(self) -> None:
        self.dismiss(False)
