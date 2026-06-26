#!/usr/bin/env python3
"""
Fansjoy FJ-S1 tablet configurator for Hyprland/Wayland.

Persistent config is written to ~/.config/hypr/tablet.conf, which is
sourced by hyprland.conf (managed via home-manager / hyprland.nix).
Do NOT touch hyprland.conf directly.

Also manages an input-remapper preset for the 5 tablet buttons.
The input-remapper system service must be enabled (see Vas-Office-Nix/configuration.nix).

Usage:
  fjs1-setup              # interactive
  fjs1-setup --apply      # re-apply saved config non-interactively (login/hmupd)

NOTE: region_position and region_size are in LOGICAL PIXELS (physical / scale),
not 0-1 fractions. region_size "0 0" means full monitor (Hyprland skips the
size override when the bounding box is empty).
"""

import argparse
import json
import os
import subprocess
import sys

# ── Constants ──────────────────────────────────────────────────────────────────

TABLET_NAME    = "fansjoy-fj-s1"
TABLET_CONFIG  = os.path.expanduser("~/.config/hypr/tablet.conf")

# input-remapper v2 preset location
# Device name must match exactly what input-remapper sees (the HID keyboard interface)
IRM_DEVICE     = "Fansjoy FJ-S1 Keyboard"
IRM_PRESET     = "FJ-S1"
IRM_PRESET_DIR = os.path.expanduser(f"~/.config/input-remapper-2/presets/{IRM_DEVICE}")
IRM_PRESET_FILE = os.path.join(IRM_PRESET_DIR, f"{IRM_PRESET}.json")

# transform=3 → 270° clockwise = 90° counter-clockwise, corrects the vertical tablet
DEFAULT_TRANSFORM = 3

TRANSFORMS = {
    0: "0°   — vertical, cable on top",
    1: "90°  — horizontal, cable on right",
    2: "180° — vertical, cable on bottom",
    3: "270° — horizontal, cable on left  [FJ-S1 normal position]",
    4: "0°   flipped — vertical, cable on top (mirrored)",
    5: "90°  flipped — horizontal, cable on right (mirrored)",
    6: "180° flipped — vertical, cable on bottom (mirrored)",
    7: "270° flipped — horizontal, cable on left (mirrored)",
}

# Screen regions: (label, region_position "x y", region_size "w h")
# region_size "0 0" means full monitor (Hyprland skips override when box is empty)
# All values are in LOGICAL PIXELS (physical px / scale).

# Factory button defaults and common suggested remaps.
# Each entry: (position_label, default_key, EV_KEY_code, suggested_remap, remap_description)
BUTTONS = [
    ("Button 1 (top)",    "h", 35, "ctrl+z",       "Undo"),
    ("Button 2",          "i", 23, "ctrl+shift+z",  "Redo"),
    ("Button 3 (middle)", "e", 18, "e",             "Eraser (keep)"),
    ("Button 4",          "v", 47, "b",             "Brush"),
    ("Button 5 (bottom)", "b", 48, "space",         "Pan / Hand tool"),
]

# ── Helpers ────────────────────────────────────────────────────────────────────

def run(cmd: list[str], check: bool = False) -> tuple[int, str, str]:
    result = subprocess.run(cmd, capture_output=True, text=True)
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def hyprctl(args: list[str]) -> None:
    rc, out, err = run(["hyprctl"] + args)
    print(f"  $ hyprctl {' '.join(args)}")
    if err and err != "ok":
        print(f"    [warn] {err}", file=sys.stderr)


def get_monitors() -> list[dict]:
    _, out, _ = run(["hyprctl", "monitors", "-j"])
    return json.loads(out)


def monitor_logical_size(m: dict) -> tuple[int, int]:
    """Logical (compositor) pixel size, accounting for scale and transform."""
    w = round(m["width"]  / m["scale"])
    h = round(m["height"] / m["scale"])
    if m["transform"] in (1, 3, 5, 7):
        w, h = h, w
    return w, h


def build_regions(lw: int, lh: int) -> list[tuple[str, str, str]]:
    t  = lw // 3
    tt = lw - t
    h  = lw // 2
    return [
        ("Full screen",      "0 0",    "0 0"),
        ("Left half",        "0 0",    f"{h} {lh}"),
        ("Right half",       f"{h} 0", f"{h} {lh}"),
        ("Left third",       "0 0",    f"{t} {lh}"),
        ("Centre third",     f"{t} 0", f"{t} {lh}"),
        ("Right third",      f"{tt} 0",f"{t} {lh}"),
        ("Left two-thirds",  "0 0",    f"{tt} {lh}"),
        ("Right two-thirds", f"{t} 0", f"{tt} {lh}"),
    ]


# ── Hyprland tablet config ─────────────────────────────────────────────────────

def apply_hyprland_runtime(monitor_name: str, transform: int,
                           region_pos: str, region_size: str) -> None:
    """Apply tablet mapping immediately via hyprctl."""
    hyprctl(["keyword", f"device[{TABLET_NAME}]:output",          monitor_name])
    hyprctl(["keyword", f"device[{TABLET_NAME}]:transform",       str(transform)])
    hyprctl(["keyword", f"device[{TABLET_NAME}]:region_position", region_pos])
    hyprctl(["keyword", f"device[{TABLET_NAME}]:region_size",     region_size])


def write_tablet_conf(monitor_name: str, transform: int,
                      region_pos: str, region_size: str) -> None:
    """Write ~/.config/hypr/tablet.conf (sourced via hyprland.nix extraConfig)."""
    region_lines = ""
    if region_size != "0 0":
        region_lines = (
            f"    region_position = {region_pos}\n"
            f"    region_size = {region_size}\n"
        )
    content = (
        "# Fansjoy FJ-S1 tablet configuration\n"
        "# Managed by ~/scripts/tablet/configure_tablet.py — do not edit by hand.\n"
        "# Sourced from hyprland.conf via home-manager extraConfig in hyprland.nix.\n"
        "# region_position / region_size are in LOGICAL PIXELS (physical px / scale).\n"
        "device {\n"
        f"    name = {TABLET_NAME}\n"
        f"    output = {monitor_name}\n"
        f"    transform = {transform}\n"
        f"{region_lines}"
        "}\n"
    )
    os.makedirs(os.path.dirname(TABLET_CONFIG), exist_ok=True)
    with open(TABLET_CONFIG, "w") as f:
        f.write(content)
    print(f"  Wrote {TABLET_CONFIG}")


def load_hyprland_config() -> tuple[str, int, str, str] | None:
    if not os.path.exists(TABLET_CONFIG):
        return None
    monitor, transform = None, DEFAULT_TRANSFORM
    region_pos, region_size = "0 0", "0 0"
    with open(TABLET_CONFIG) as f:
        for line in f:
            line = line.strip()
            if line.startswith("output"):
                monitor = line.split("=", 1)[1].strip()
            elif line.startswith("transform"):
                transform = int(line.split("=", 1)[1].strip())
            elif line.startswith("region_position"):
                region_pos = line.split("=", 1)[1].strip()
            elif line.startswith("region_size"):
                region_size = line.split("=", 1)[1].strip()
    return (monitor, transform, region_pos, region_size) if monitor else None


# ── input-remapper button config ───────────────────────────────────────────────

def build_irm_preset(mappings: list[tuple[int, str]]) -> dict:
    """
    Build an input-remapper v2 preset dict.
    mappings: list of (ev_key_code, output_symbol) per button.
    output_symbol examples: "ctrl+z", "e", "space", "ctrl+shift+z"
    """
    return {
        "name": IRM_PRESET,
        "mappings": [
            {
                "input_combination": [
                    {"type": 1, "code": code, "analog_threshold": None}
                ],
                "target_uinput": "keyboard",
                "output_symbol": symbol,
                "release_timeout": 0.05,
                "mapping_type": "key_sequence",
                "deadzone": 0.1,
                "gain": 1.0,
                "expo": 0.0,
            }
            for code, symbol in mappings
            if symbol  # skip if user left blank (pass-through)
        ],
    }


def write_irm_preset(mappings: list[tuple[int, str]]) -> None:
    os.makedirs(IRM_PRESET_DIR, exist_ok=True)
    preset = build_irm_preset(mappings)
    with open(IRM_PRESET_FILE, "w") as f:
        json.dump(preset, f, indent=4)
    print(f"  Wrote {IRM_PRESET_FILE}")


def apply_irm_preset() -> None:
    """Tell input-remapper daemon to start injecting the preset."""
    rc, out, err = run([
        "input-remapper-control",
        "--command", "start-injecting",
        "--device",  IRM_DEVICE,
        "--preset",  IRM_PRESET,
    ])
    if rc != 0:
        print(f"  [warn] input-remapper-control: {err or out}", file=sys.stderr)
        print("  Is the input-remapper service running? (sysupd may be needed after enabling it)")
    else:
        print(f"  input-remapper: injecting preset '{IRM_PRESET}' for '{IRM_DEVICE}'")


def load_irm_mappings() -> list[tuple[int, str]] | None:
    """Load saved button mappings from the preset file."""
    if not os.path.exists(IRM_PRESET_FILE):
        return None
    with open(IRM_PRESET_FILE) as f:
        preset = json.load(f)
    result = []
    by_code = {
        m["input_combination"][0]["code"]: m["output_symbol"]
        for m in preset.get("mappings", [])
    }
    for _, _, code, _, _ in BUTTONS:
        result.append((code, by_code.get(code, "")))
    return result


# ── Interactive flow ───────────────────────────────────────────────────────────

def interactive() -> None:
    monitors = get_monitors()

    # ── Monitor ───────────────────────────────────────────────────────────────
    print("\nAvailable monitors:")
    print(f"  {'#':<3} {'Name':<12} {'Physical':<16} {'Logical':<12} {'Pos':<13} {'T':<3} Description")
    print("  " + "─" * 82)
    for i, m in enumerate(monitors):
        phys    = f"{m['width']}x{m['height']}"
        lw, lh  = monitor_logical_size(m)
        logical = f"{lw}x{lh}"
        pos     = f"({m['x']},{m['y']})"
        desc    = f"{m['make']} {m['model']}"
        print(f"  [{i}] {m['name']:<12} {phys:<16} {logical:<12} {pos:<13} {m['transform']:<3} {desc}")
    print()
    try:
        choice  = int(input(f"Select monitor [0–{len(monitors)-1}]: ").strip())
        monitor = monitors[choice]
    except (ValueError, IndexError):
        print("Invalid choice, aborting.")
        sys.exit(1)
    lw, lh = monitor_logical_size(monitor)

    # ── Transform ─────────────────────────────────────────────────────────────
    print("\nTransform options:")
    for k, v in TRANSFORMS.items():
        print(f"  [{k}] {v}")
    raw       = input(f"\nSelect transform [{DEFAULT_TRANSFORM}]: ").strip()
    transform = int(raw) if raw else DEFAULT_TRANSFORM
    if transform not in TRANSFORMS:
        transform = DEFAULT_TRANSFORM

    # ── Region ────────────────────────────────────────────────────────────────
    regions = build_regions(lw, lh)
    print(f"\nScreen region — logical pixels for {monitor['name']} ({lw}×{lh}):")
    for i, (label, rpos, rsz) in enumerate(regions):
        extra = f"  pos={rpos}, size={rsz}" if rsz != "0 0" else ""
        print(f"  [{i}] {label}{extra}")
    raw = input("\nSelect region [0 = full screen]: ").strip()
    try:
        ridx = int(raw) if raw else 0
        region_label, region_pos, region_size = regions[ridx]
    except (ValueError, IndexError):
        region_label, region_pos, region_size = regions[0]

    # ── Button remapping ───────────────────────────────────────────────────────
    print("\n" + "─" * 60)
    print("Button remapping (input-remapper)")
    print("─" * 60)
    print("Enter the key combo each button should send.")
    print("Examples: ctrl+z  ctrl+shift+z  e  space  alt+f4")
    print("Leave blank to keep the factory default (shown in [brackets]).\n")

    saved = load_irm_mappings()
    irm_mappings: list[tuple[int, str]] = []

    for idx, (label, default_key, code, suggested, suggested_desc) in enumerate(BUTTONS):
        current = saved[idx][1] if saved else suggested
        raw = input(f"  {label:22s} factory={default_key!r:4s}  current={current!r:16s} → ").strip()
        chosen = raw if raw else current
        irm_mappings.append((code, chosen))
        print(f"    → {chosen!r}")

    # ── Apply all ─────────────────────────────────────────────────────────────
    print(f"\nApplying:")
    print(f"  Monitor   : {monitor['name']} ({monitor['make']} {monitor['model']}, {lw}×{lh})")
    print(f"  Transform : {transform} — {TRANSFORMS[transform]}")
    print(f"  Region    : {region_label}  (pos={region_pos}, size={region_size})")
    print(f"  Buttons   : " + "  ".join(f"{b[0]}→{sym}" for b, (_, sym) in zip(BUTTONS, irm_mappings)))

    print("\n── Hyprland (immediate) ──")
    apply_hyprland_runtime(monitor["name"], transform, region_pos, region_size)

    print("\n── Hyprland (persistent) ──")
    write_tablet_conf(monitor["name"], transform, region_pos, region_size)

    print("\n── input-remapper ──")
    write_irm_preset(irm_mappings)
    apply_irm_preset()

    print(f"""
Done.

Hyprland config : {TABLET_CONFIG}
input-remapper  : {IRM_PRESET_FILE}

Both survive hmupd/reboots. To re-apply without the prompt:
  fjs1-setup --apply
""")


# ── --apply (non-interactive) ──────────────────────────────────────────────────

def apply_saved() -> None:
    saved_hypr = load_hyprland_config()
    if not saved_hypr:
        print(f"No saved Hyprland config at {TABLET_CONFIG}. Run 'fjs1-setup' first.")
        sys.exit(1)
    monitor_name, transform, region_pos, region_size = saved_hypr
    print(f"Re-applying Hyprland: output={monitor_name}, transform={transform}, "
          f"region_pos={region_pos}, region_size={region_size}")
    apply_hyprland_runtime(monitor_name, transform, region_pos, region_size)

    if os.path.exists(IRM_PRESET_FILE):
        print("Re-applying input-remapper preset...")
        apply_irm_preset()
    else:
        print(f"No input-remapper preset found at {IRM_PRESET_FILE}, skipping.")


# ── Entry point ────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Configure Fansjoy FJ-S1 tablet for Hyprland/Wayland"
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="Re-apply saved config non-interactively (for exec-once / autostart)"
    )
    args = parser.parse_args()
    apply_saved() if args.apply else interactive()


if __name__ == "__main__":
    main()
