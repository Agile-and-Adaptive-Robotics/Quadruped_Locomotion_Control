import argparse
import json
import os
import sys
import time
import numpy as np
import serial

# =============================
# Exact Teensy Packet Ordering
# =============================
# Bytes 0..11: Potentiometers (matches mux_channels[] in Teensy firmware)
JOINT_ORDER = [
    "L_hip_joint", "L_knee_joint", "L_ankle_joint",
    "R_hip_joint", "R_knee_joint", "R_ankle_joint",
    "L_scapula_joint", "L_shoulder_joint", "L_wrist_joint",
    "R_scapula_joint", "R_shoulder_joint", "R_wrist_joint",
]

# Bytes 12..35: Pressure sensors (matches press_mux_channel[] in Teensy firmware)
MUSCLE_ORDER = [
    "R_hip_joint_ext_muscle", "R_hip_joint_flx_muscle",
    "R_knee_joint_ext_muscle", "R_knee_joint_flx_muscle",
    "R_ankle_joint_ext_muscle", "R_ankle_joint_flx_muscle",

    "L_hip_joint_ext_muscle", "L_hip_joint_flx_muscle",
    "L_knee_joint_ext_muscle", "L_knee_joint_flx_muscle",
    "L_ankle_joint_ext_muscle", "L_ankle_joint_flx_muscle",

    "R_scapula_joint_ext_muscle", "R_scapula_joint_flx_muscle",
    "R_shoulder_joint_ext_muscle", "R_shoulder_joint_flx_muscle",
    "R_wrist_joint_ext_muscle", "R_wrist_joint_flx_muscle",

    "L_scapula_joint_ext_muscle", "L_scapula_joint_flx_muscle",
    "L_shoulder_joint_ext_muscle", "L_shoulder_joint_flx_muscle",
    "L_wrist_joint_ext_muscle", "L_wrist_joint_flx_muscle",
]

PACKET_LEN = len(JOINT_ORDER) + len(MUSCLE_ORDER)  # 36 bytes

# Conversion constants from main control script
ANGLE_CONVERSION_RAD = -np.deg2rad(299.1) / 255.0
PRESSURE_CONVERSION_KPA = 700.0 / 215.0

POT_CAL_PATH = "Python/data/sensor_data/potentiometer_data.json"
PRESS_CAL_PATH = "Python/data/sensor_data/pressure_sensor_data.json"


def query_teensy(ser: serial.Serial):
    """Send 0xFF trigger byte and read the 36-byte sensor packet."""
    ser.reset_input_buffer()
    ser.write(b"\xff")
    raw = ser.read(PACKET_LEN)
    if len(raw) != PACKET_LEN:
        return None, None
    data = np.frombuffer(raw, dtype=np.uint8).astype(np.int32)
    pots = dict(zip(JOINT_ORDER, data[:12]))
    press = dict(zip(MUSCLE_ORDER, data[12:]))
    return pots, press


def calibrate_sensors(ser: serial.Serial):
    """Capture baseline sensor readings and save to the standard JSON paths."""
    input(
        "\n=== Calibration Mode ===\n"
        "Straighten Muscle Mutt's joints perpendicular to the frame and depressurize muscles.\n"
        "Press [ENTER] to capture zero values..."
    )
    pots, press = query_teensy(ser)
    if pots is None:
        raise RuntimeError("Failed to read 36-byte packet from Teensy during calibration.")

    os.makedirs(os.path.dirname(POT_CAL_PATH), exist_ok=True)
    with open(POT_CAL_PATH, "w") as f:
        json.dump({k: [int(v)] for k, v in pots.items()}, f, indent=4)
    with open(PRESS_CAL_PATH, "w") as f:
        json.dump({k: [int(v)] for k, v in press.items()}, f, indent=4)

    print(f"Saved calibration to {POT_CAL_PATH} and {PRESS_CAL_PATH}\n")
    return pots, press


def load_calibration():
    """Load baseline zero offsets if calibration JSON files exist."""
    if os.path.exists(POT_CAL_PATH) and os.path.exists(PRESS_CAL_PATH):
        with open(POT_CAL_PATH, "r") as f:
            pot_raw = json.load(f)
        with open(PRESS_CAL_PATH, "r") as f:
            press_raw = json.load(f)

        pot_zero = {k: int(v[0] if isinstance(v, list) else v) for k, v in pot_raw.items()}
        press_zero = {k: int(v[0] if isinstance(v, list) else v) for k, v in press_raw.items()}
        return pot_zero, press_zero

    print("Warning: No calibration JSON found. Using 0 as baseline offset.")
    return {k: 0 for k in JOINT_ORDER}, {k: 0 for k in MUSCLE_ORDER}


def format_dashboard(pots, press, pot_zero, press_zero, loop_hz):
    """Build a structured terminal table grouped by limb and joint."""
    limbs = [
        ("LEFT HINDLIMB",  ["L_hip_joint", "L_knee_joint", "L_ankle_joint"]),
        ("RIGHT HINDLIMB", ["R_hip_joint", "R_knee_joint", "R_ankle_joint"]),
        ("LEFT FORELIMB",  ["L_scapula_joint", "L_shoulder_joint", "L_wrist_joint"]),
        ("RIGHT FORELIMB", ["R_scapula_joint", "R_shoulder_joint", "R_wrist_joint"]),
    ]

    lines = [
        f"Muscle Mutt Live Sensor Monitor  |  Polling Rate: {loop_hz:5.1f} Hz  |  Press Ctrl+C to exit",
        "=" * 94,
        f"{'Joint':<18} {'Angle (deg)':>11} {'Angle (rad)':>11} {'PotRaw':>6} | "
        f"{'Ext (kPa)':>10} {'ExtRaw':>6} | {'Flx (kPa)':>10} {'FlxRaw':>6}",
        "-" * 94,
    ]

    for limb_title, joints in limbs:
        lines.append(f"[{limb_title}]")
        for joint in joints:
            raw_p = pots[joint]
            zero_p = pot_zero.get(joint, 0)
            # Left-side potentiometers are mirrored relative to Right-side
            side_sign = -1 if joint.startswith("L_") else 1
            ang_rad = side_sign * (raw_p - zero_p) * ANGLE_CONVERSION_RAD
            ang_deg = np.rad2deg(ang_rad)

            ext_name = f"{joint}_ext_muscle"
            flx_name = f"{joint}_flx_muscle"

            raw_ext = press[ext_name]
            raw_flx = press[flx_name]
            kpa_ext = (raw_ext - press_zero.get(ext_name, 0)) * PRESSURE_CONVERSION_KPA
            kpa_flx = (raw_flx - press_zero.get(flx_name, 0)) * PRESSURE_CONVERSION_KPA

            lines.append(
                f"  {joint:<16} {ang_deg:>10.2f}° {ang_rad:>11.3f} {raw_p:>6d} | "
                f"{kpa_ext:>9.1f}  {raw_ext:>6d} | {kpa_flx:>9.1f}  {raw_flx:>6d}"
            )
        lines.append("-" * 94)

    return "\033[K\n".join(lines) + "\033[K"


def run_terminal_monitor(ser, pot_zero, press_zero, freq_hz):
    dt = 1.0 / freq_hz
    # Enable ANSI escape sequences on Windows 10/11 terminals
    os.system("")
    sys.stdout.write("\033[2J\033[H")  # Clear screen once

    last_t = time.perf_counter()
    while True:
        t0 = time.perf_counter()
        pots, press = query_teensy(ser)
        if pots is not None:
            actual_hz = 1.0 / max(t0 - last_t, 1e-6)
            last_t = t0
            output = format_dashboard(pots, press, pot_zero, press_zero, actual_hz)
            sys.stdout.write("\033[H" + output + "\n")
            sys.stdout.flush()

        elapsed = time.perf_counter() - t0
        if elapsed < dt:
            time.sleep(dt - elapsed)


def run_live_plot(ser, pot_zero, press_zero, freq_hz, window_sec=5.0):
    """Optional live Matplotlib view (2x2 limb grid: joint angles & muscle pressures)."""
    import matplotlib.pyplot as plt

    plt.ion()
    history_len = int(freq_hz * window_sec)
    t_buf = np.linspace(-window_sec, 0, history_len)
    ang_buf = {j: np.zeros(history_len) for j in JOINT_ORDER}
    prs_buf = {m: np.zeros(history_len) for m in MUSCLE_ORDER}

    limbs = [
        ("Left Hindlimb",  ["L_hip_joint", "L_knee_joint", "L_ankle_joint"]),
        ("Right Hindlimb", ["R_hip_joint", "R_knee_joint", "R_ankle_joint"]),
        ("Left Forelimb",  ["L_scapula_joint", "L_shoulder_joint", "L_wrist_joint"]),
        ("Right Forelimb", ["R_scapula_joint", "R_shoulder_joint", "R_wrist_joint"]),
    ]

    fig, axes = plt.subplots(4, 2, figsize=(14, 10), sharex=True)
    ang_lines = {}
    prs_lines = {}

    for row, (title, joints) in enumerate(limbs):
        ax_ang = axes[row, 0]
        ax_prs = axes[row, 1]
        ax_ang.set_title(f"{title} — Joint Angles (deg)")
        ax_prs.set_title(f"{title} — Muscle Pressures (kPa)")
        ax_ang.set_ylim(-120, 230)
        ax_prs.set_ylim(-20, 800)
        ax_ang.grid(True, alpha=0.3)
        ax_prs.grid(True, alpha=0.3)

        for j in joints:
            short = j.split("_")[1]
            (ang_lines[j],) = ax_ang.plot(t_buf, ang_buf[j], label=short)
            for suffix, ls in [("ext_muscle", "-"), ("flx_muscle", "--")]:
                m = f"{j}_{suffix}"
                (prs_lines[m],) = ax_prs.plot(t_buf, prs_buf[m], linestyle=ls, label=f"{short}_{suffix[:3]}")

        ax_ang.legend(loc="upper left", fontsize=8, ncol=3)
        ax_prs.legend(loc="upper left", fontsize=8, ncol=3)

    plt.tight_layout()
    dt = 1.0 / freq_hz

    while plt.fignum_exists(fig.number):
        t0 = time.perf_counter()
        pots, press = query_teensy(ser)
        if pots is not None:
            for j in JOINT_ORDER:
                side_sign = -1 if j.startswith("L_") else 1
                deg = np.rad2deg(side_sign * (pots[j] - pot_zero.get(j, 0)) * ANGLE_CONVERSION_RAD)
                ang_buf[j] = np.roll(ang_buf[j], -1)
                ang_buf[j][-1] = deg
                ang_lines[j].set_ydata(ang_buf[j])

            for m in MUSCLE_ORDER:
                kpa = (press[m] - press_zero.get(m, 0)) * PRESSURE_CONVERSION_KPA
                prs_buf[m] = np.roll(prs_buf[m], -1)
                prs_buf[m][-1] = kpa
                prs_lines[m].set_ydata(prs_buf[m])

            fig.canvas.draw_idle()
            fig.canvas.flush_events()

        elapsed = time.perf_counter() - t0
        if elapsed < dt:
            time.sleep(dt - elapsed)


def main():
    parser = argparse.ArgumentParser(description="Live sensor monitor for Muscle Mutt.")
    parser.add_argument("--port", default="COM4", help="Feedback Teensy serial port (default: COM4)")
    parser.add_argument("--freq", type=float, default=30.0, help="Polling frequency in Hz (default: 30)")
    parser.add_argument("--calibrate", action="store_true", help="Run zero-offset calibration before reading")
    parser.add_argument("--plot", action="store_true", help="Show live Matplotlib waveforms instead of terminal table")
    args = parser.parse_args()

    ser = serial.Serial(port=args.port, baudrate=115200, timeout=0.1)
    ser.reset_input_buffer()
    ser.reset_output_buffer()

    try:
        if args.calibrate:
            pot_zero, press_zero = calibrate_sensors(ser)
        else:
            pot_zero, press_zero = load_calibration()

        if args.plot:
            run_live_plot(ser, pot_zero, press_zero, args.freq)
        else:
            run_terminal_monitor(ser, pot_zero, press_zero, args.freq)
    except KeyboardInterrupt:
        print("\nStopped live monitor.")
    finally:
        ser.close()


if __name__ == "__main__":
    main()