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
├── inventory.py         # ServerInventory: read-only Redfish access, no Textual imports
├── actions.py           # ServerActions: everything that changes the server, no Textual imports
├── screens/
│   ├── login.py         # LoginScreen
│   ├── server.py        # MainScreen
│   └── dialogs.py       # PowerMenuScreen, ConfirmScreen (modals)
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

## Actions (changing the server)

### Design

- **`actions.py` holds `ServerActions`**, which wraps the same logged-in client as `ServerInventory`.
  Reading and changing stay in separate files, so read-only code can't change a server by accident.
- **`_post()` / `_patch()` helpers** accept 200/201/202/204. Anything else raises `RedfishError` with the
  BMC's own message (`error.@Message.ExtendedInfo[0].Message`). A 403 gets its own message: the account
  can log in but lacks the privilege to make changes.
- **Action URLs and allowed values come from the server, not from code.** For example,
  `Actions["#ComputerSystem.Reset"]["target"]` and `ResetType@Redfish.AllowableValues`, or the
  `@Redfish.ActionInfo` resource when the values aren't listed inline. The menu only shows what this server
  supports, and Dell vs HPE paths need no special cases.
- **PATCH sends `If-Match`** with the resource's `@odata.etag` when it has one (some BMCs require it).
- **Every action clears the inventory cache**, since cached sections may describe the old state.
- **Confirmation:** every power action goes through `ConfirmScreen`. Actions that cut power or interrupt the OS
  without asking it (`DANGEROUS_RESETS`: ForceOff, ForceRestart, PowerCycle, FullPowerCycle, Nmi) also require
  typing the serial number. That proves you're on the right server. The identify LED needs no confirmation.
- **After a power action**, the summary bar polls `PowerState` (every 3 s, up to 60 s) until it reaches the
  expected state. The poll runs in its own worker group, so other actions don't cancel it.
- **Power state is read from the system resource**, falling back to the chassis. `ComputerSystem.Reset` acts
  on the system, and some emulators never update the chassis.
- **Async tasks (not needed yet):** long actions answer 202 with a task URL (`TaskService/Tasks/...`;
  Dell calls them Jobs). Phase 3+ will need a worker that polls it and shows progress.

### Roadmap

**Phase 1: basics and safe actions** ✅
- [x] `ServerActions`, request helpers, action discovery, `ConfirmScreen`
- [x] Identify LED on/off (`LocationIndicatorActive`, or `IndicatorLED` Lit/Off on older firmware) — key `i`
- [x] Power: whatever `ComputerSystem.Reset` lists (On, GracefulShutdown, GracefulRestart, ForceOff,
      ForceRestart, PowerCycle, PushPowerButton, Nmi, …) — key `p`

**Phase 2: health and logs (read-only)** ✅
- [x] Temperatures, fans, power use (`Chassis/{id}/Thermal` + `Power`; when those are gone, as on
      iDRAC 10 / iLO 7, the `Chassis/{id}/Sensors` collection filtered by `ReadingType`). Sensor readings
      are never cached. Key `l` toggles a live refresh every 5 s for these sections.
- [x] Event logs: every `LogService` under the system and the manager, merged newest first, at most
      `MAX_LOG_ENTRIES` (200) per log. Dell keeps SEL + Lifecycle log under the manager (the system has none);
      HPE has IML, SL, Event under the system and IEL under the manager. Paging follows `nextLink` and stops
      at the first page that fails. Entries without `Message` (iLO Event log) show `MessageId` + args.
- [x] Firmware versions (`UpdateService/FirmwareInventory`), skipping iDRAC's `Previous-*` / `Available-*`
      rollback and staging images

**Phase 3: boot and media**
- [ ] One-time boot to PXE / CD / BIOS setup (`PATCH Boot`, `BootSourceOverrideEnabled: Once`)
- [ ] Mount / eject an ISO by URL (`VirtualMedia` `InsertMedia` / `EjectMedia`). The path differs between
      iDRAC9 versions (`Managers/...` vs `Systems/...`), so discover it.

**Phase 4: configuration and maintenance (highest risk)**
- [ ] Clear a log (`LogService.ClearLog`)
- [ ] Reset the BMC (`Manager.Reset`)
- [ ] Read BIOS settings, later change them (`Bios/Settings`, applied at next reboot; names differ per vendor)
- [ ] Vendor extras: Dell SupportAssist collection, HPE AHS download
- [ ] Firmware update (`SimpleUpdate` / multipart upload), last, with the most safeguards

### Testing actions

- Unit tests (`tests/test_actions.py`) use a fake client that records POST/PATCH calls.
- The local emulator supports Reset and PATCH, so phases 1 and 3 can be developed against it.
- Try new actions on a lab server, never production first.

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
