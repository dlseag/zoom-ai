"""
BlackHole 2ch Virtual Audio Driver - Loopback Test

Tests whether BlackHole is properly installed and routing audio.
1. Lists all audio devices, highlighting BlackHole
2. Plays a test tone through BlackHole output
3. Records from BlackHole input simultaneously
4. Compares sent vs received to verify the loopback works

Usage:
    uv run python scripts/test_blackhole_loopback.py
    uv run python scripts/test_blackhole_loopback.py --list-only
    uv run python scripts/test_blackhole_loopback.py --duration 3
"""
import argparse
import sys
import time
import numpy as np

try:
    import sounddevice as sd
except ImportError:
    print("❌ sounddevice not installed. Run: uv pip install sounddevice")
    sys.exit(1)


SAMPLE_RATE = 48000
CHANNELS = 2
TONE_FREQ = 440  # Hz (A4)


def list_devices():
    """List all audio devices, highlighting BlackHole."""
    print("\n" + "=" * 70)
    print("🔊 Audio Devices")
    print("=" * 70)

    devices = sd.query_devices()
    blackhole_found = False

    for i, dev in enumerate(devices):
        name = dev["name"]
        is_bh = "blackhole" in name.lower()
        if is_bh:
            blackhole_found = True

        marker = " 👈 BlackHole" if is_bh else ""
        direction = []
        if dev["max_input_channels"] > 0:
            direction.append(f"IN:{dev['max_input_channels']}ch")
        if dev["max_output_channels"] > 0:
            direction.append(f"OUT:{dev['max_output_channels']}ch")

        print(f"  [{i:2d}] {name:40s} {', '.join(direction):15s}{marker}")

    if not blackhole_found:
        print("\n⚠️  BlackHole NOT found! Install it:")
        print("   brew install blackhole-2ch")
        print("   (Restart required after install)")
    else:
        print("\n✅ BlackHole detected")

    print("=" * 70)
    return blackhole_found


def find_blackhole_device():
    """Find BlackHole device index."""
    devices = sd.query_devices()
    for i, dev in enumerate(devices):
        if "blackhole" in dev["name"].lower() and dev["max_input_channels"] > 0:
            return i, dev["name"]
    return None, None


def generate_test_tone(duration: float) -> np.ndarray:
    """Generate a sine wave test tone."""
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    # Use a distinctive chirp pattern (easier to detect than pure sine)
    tone = 0.5 * np.sin(2 * np.pi * TONE_FREQ * t)
    # Add a short beep pattern: 0.5s on, 0.2s off, repeated
    envelope = np.zeros_like(t)
    for start in np.arange(0, duration, 0.7):
        mask = (t >= start) & (t < start + 0.5)
        envelope[mask] = 1.0
    tone *= envelope
    # Stereo
    return np.column_stack([tone, tone]).astype(np.float32)


def test_loopback(duration: float = 2.0):
    """Test BlackHole loopback: play tone → record → verify."""
    bh_idx, bh_name = find_blackhole_device()
    if bh_idx is None:
        print("❌ Cannot find BlackHole device for loopback test")
        return False

    print(f"\n🔄 Loopback Test: Playing {TONE_FREQ}Hz tone → BlackHole → Recording back")
    print(f"   Device: [{bh_idx}] {bh_name}")
    print(f"   Duration: {duration}s\n")

    test_tone = generate_test_tone(duration)
    recorded = np.zeros((int(SAMPLE_RATE * duration), CHANNELS), dtype=np.float32)
    rec_offset = [0]

    def callback(indata, frames, time_info, status):
        if status:
            print(f"   ⚠️ Record status: {status}")
        end = rec_offset[0] + frames
        if end <= len(recorded):
            recorded[rec_offset[0]:end] = indata
        rec_offset[0] = end

    try:
        # Start recording from BlackHole
        with sd.InputStream(
            device=bh_idx,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            callback=callback,
        ):
            # Small delay to let recording start
            time.sleep(0.1)
            # Play tone to BlackHole
            print("   ▶️  Playing test tone to BlackHole...")
            sd.play(test_tone, samplerate=SAMPLE_RATE, device=bh_idx)
            sd.wait()
            # Extra wait for tail
            time.sleep(0.2)

    except Exception as e:
        print(f"   ❌ Error: {e}")
        return False

    # Analyze recording
    rec_energy = np.mean(np.abs(recorded))
    rec_peak = np.max(np.abs(recorded))
    tone_energy = np.mean(np.abs(test_tone))

    print(f"\n   📊 Results:")
    print(f"      Sent tone energy:     {tone_energy:.6f}")
    print(f"      Recorded energy:      {rec_energy:.6f}")
    print(f"      Recorded peak:        {rec_peak:.6f}")

    if rec_energy > 0.01:
        ratio = rec_energy / tone_energy * 100
        print(f"      Signal ratio:         {ratio:.1f}%")
        print(f"\n   ✅ BlackHole loopback WORKING! Audio is routing correctly.")
        return True
    elif rec_energy > 0.001:
        print(f"\n   ⚠️  Weak signal detected. BlackHole might be working but volume is low.")
        print(f"      Check System Preferences → Sound → Output volume")
        return True
    else:
        print(f"\n   ❌ No audio captured. BlackHole loopback NOT working.")
        print(f"      Possible fixes:")
        print(f"      1. Restart your Mac (required after first BlackHole install)")
        print(f"      2. Check Audio MIDI Setup → BlackHole 2ch exists")
        print(f"      3. Reinstall: brew reinstall blackhole-2ch")
        return False


def test_capture_only(duration: float = 3.0):
    """Just record from BlackHole and show levels (useful when Zoom is playing audio)."""
    bh_idx, bh_name = find_blackhole_device()
    if bh_idx is None:
        print("❌ Cannot find BlackHole device")
        return

    print(f"\n🎤 Capture Test: Recording from BlackHole for {duration}s")
    print(f"   Device: [{bh_idx}] {bh_name}")
    print(f"   (Play audio in Zoom/browser with output set to BlackHole to see levels)\n")
    print(f"   {'Time':>6s} | {'Energy':>10s} | Status")
    print(f"   {'-'*45}")

    def callback(indata, frames, time_info, status):
        energy = np.mean(np.abs(indata))
        if energy > 0.05:
            status_str = "🔊 LOUD"
        elif energy > 0.01:
            status_str = "🗣️  Signal"
        elif energy > 0.001:
            status_str = "🤫 Quiet"
        else:
            status_str = "🔇 Silent"
        print(f"   {time_info.inputBufferAdcTime:6.1f}s | {energy:10.6f} | {status_str}")

    try:
        with sd.InputStream(
            device=bh_idx,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            callback=callback,
            blocksize=SAMPLE_RATE,  # 1 second blocks
        ):
            time.sleep(duration)
    except KeyboardInterrupt:
        print("\n   Stopped by user")
    except Exception as e:
        print(f"   ❌ Error: {e}")


def main():
    parser = argparse.ArgumentParser(description="BlackHole 2ch Audio Loopback Test")
    parser.add_argument("--list-only", action="store_true", help="Only list audio devices")
    parser.add_argument("--capture", action="store_true", help="Capture-only mode (monitor BlackHole input levels)")
    parser.add_argument("--duration", type=float, default=2.0, help="Test duration in seconds (default: 2)")
    args = parser.parse_args()

    print("\n🎧 BlackHole Virtual Audio Driver Test")
    print("=" * 70)

    # Always list devices first
    found = list_devices()

    if args.list_only:
        return

    if not found:
        print("\n💡 Install BlackHole first, then re-run this test.")
        sys.exit(1)

    if args.capture:
        test_capture_only(args.duration)
    else:
        success = test_loopback(args.duration)
        if success:
            print("\n💡 Next steps:")
            print("   1. OBS → Settings → Audio → Monitoring Device → BlackHole 2ch")
            print("   2. Zoom → Settings → Audio → Microphone → BlackHole 2ch")
            print("   3. Start TalkingHead: uv run python -m zoom_ai.cli start-avatar-server")
        sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
