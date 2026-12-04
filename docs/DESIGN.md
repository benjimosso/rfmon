# rfmon design

A Textual TUI that logs in to a server's BMC (iDRAC, iLO) over Redfish and shows its hardware inventory.

> Status: planning. The code still reflects the earlier prototype (`main.py` + `utils.py` using `requests`).
> This document describes where we're heading.

## User flow

1. **Login screen**: IP, username, password, then a **Discover** button.
2. On success, **switch** (not push) to the **main screen**, so Escape can't return to the login screen.
3. **Main screen**:
   - a summary bar: **Brand**, **Model**, **Serial / Service Tag**
   - a menu: Memory, CPU, Drives, … , Refresh, Logout
   - a content area showing the selected section
4. **Logout** ends the Redfish session and switches back to the login screen.

## File layout

```
src/packages/
├── main.py              # App: holds self.inventory, logs out on unmount
├── inventory.py         # ServerInventory: all Redfish access, no Textual imports
├── screens/
│   ├── login.py         # LoginScreen
│   └── server.py        # MainScreen
├── rfmon.tcss           # styles
└── testing_redfish.py   # scratch script; should import ServerInventory
```

Rule: **`inventory.py` never imports Textual, and the screens never make Redfish calls directly.**
That keeps the data layer testable from plain scripts.

## Data layer: `ServerInventory`

- Uses the DMTF `redfish` library (`redfish.redfish_client`), which handles login, the session token and logout.
- **Wraps the client (composition), doesn't subclass it.** Only `_get()` touches the library.
- `ServerInventory.login(ip, user, password)` is a classmethod: it creates the client, calls `login(auth="session")`, and returns an instance.
- The system path is discovered at login from the first member of `/redfish/v1/Systems`, with no per-vendor hardcoding.
  (Dell gives `System.Embedded.1`, HPE gives `1`.)
- Methods return plain `dict` / `list[dict]`:

| Method          | Redfish source                                   |
|-----------------|--------------------------------------------------|
| `get_summary()` | `{system}`: `Manufacturer`, `Model`, `SerialNumber`, `SKU` (the Dell service tag) |
| `get_memory()`  | `{system}/Memory` collection                     |
| `get_cpus()`    | `{system}/Processors` collection                 |
| `get_drives()`  | `{system}/Storage`, then each controller's `Drives` |

- Section results are **cached** in `self._cache`. "Refresh" clears the cache.
- Errors: a non-200 response raises `RedfishError`. The UI catches it and shows `notify(..., severity="error")`.

## UI layer

### LoginScreen
- Inputs: `#ip_input`, `#username_input`, `#password_input` (password=True), plus a `#discover_button`.
- On press, a `@work` worker runs `await asyncio.to_thread(ServerInventory.login, ...)` and then `get_summary()`.
- While it runs, `self.loading = True`. On failure, show a notification and keep the form for a retry.
- On success: `self.app.inventory = inv` and `self.app.switch_screen(MainScreen(summary))`.

### MainScreen
```
┌ Header ─────────────────────────────────────────────┐
│ Dell Inc. │ PowerEdge R750 │ Service tag: ABC1234   │  summary bar (Static)
├──────────────┬──────────────────────────────────────┤
│ > Memory     │  Slot   Size    Speed   Part #       │
│   CPU        │  A1     32 GB   3200    M393A4K...   │  DataTable
│   Drives     │                                      │
│   Logout     │                                      │
├──────────────┴──────────────────────────────────────┤
│ Footer                                              │
└─────────────────────────────────────────────────────┘
  OptionList
```

- **A single `DataTable`** is reused for every section: clear it, set the columns, add the rows.
- Sections are defined in data, so a new section takes one `SECTIONS` entry plus one inventory method:

```python
SECTIONS = {
    "memory": ("get_memory", [("Slot", "DeviceLocator"), ("Size MiB", "CapacityMiB"),
                              ("Speed", "OperatingSpeedMhz"), ("Part #", "PartNumber")]),
    "cpu":    ("get_cpus",   [("Socket", "Socket"), ("Model", "Model"),
                              ("Cores", "TotalCores"), ("Threads", "TotalThreads")]),
    "drives": ("get_drives", [("Name", "Name"), ("Model", "Model"),
                              ("Capacity", "CapacityBytes"), ("Type", "MediaType")]),
}
```

## Rules to remember

- **Every Redfish call is blocking.** Always use `@work` + `asyncio.to_thread(...)`, or the UI freezes.
- **Never `print()`** in code the TUI calls, because the output isn't visible. Return data or raise.
- **Always log out.** The App's `on_unmount` calls `self.inventory.logout()`. iDRAC limits concurrent sessions,
  and leaked ones block new logins until they time out.
- **Session timeout:** iDRAC drops idle sessions. It's still unverified whether the `redfish` library logs in again
  on its own. If it doesn't, `_get()` should catch a 401, call `login(auth="session")` once, and retry.

## Open questions

- [ ] Fetch sections on demand (current plan) or all at login?
- [ ] Argparse flags (`-ip -u -p`): pre-fill the login form, or skip the login screen when all three are given?
- [ ] Monitor multiple servers at once? (The design already supports one `ServerInventory` per server; the UI would need a server list.)
- [ ] Format units in the table (MiB to GB, bytes to TB) in the inventory layer or the UI layer?
- [ ] More sections: fans, PSUs, NICs, firmware versions, SEL / logs?
