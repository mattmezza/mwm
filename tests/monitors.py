"""Exercise tag restoration on a private Xorg dummy server with four outputs.

DUMMY0 must support 800x600 and the framebuffer must support 2400x600.
"""

from contextlib import ExitStack
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


def run(*args):
    return subprocess.run(args, text=True, capture_output=True, check=True, timeout=5).stdout.strip()


def wait_for(check, expected, description):
    for _ in range(120):
        found = check()
        if found == expected:
            return
        time.sleep(.05)
    raise AssertionError(f"{description}: expected {expected!r}, got {found!r}")


def exercise(root, wm, control):
    outputs = re.findall(r"^(\S+) (?:connected|disconnected)", run("xrandr"), re.MULTILINE)
    assert {"DUMMY0", "DUMMY1", "DUMMY2", "DUMMY3"} <= set(outputs)
    assert all(name.startswith("DUMMY") for name in outputs), "Requires an isolated dummy X server"
    for n in (1, 2, 3):
        run("xrandr", "--addmode", f"DUMMY{n}", "800x600")

    def display(n, x=None, *extra):
        args = ["--off"] if x is None else ["--mode", "800x600", "--pos", f"{x}x0"]
        run("xrandr", "--fb", "2400x600", "--output", f"DUMMY{n}", *args, *extra)

    def cmd(*args):
        return run(control, *args)

    def monitors():
        return {int(x): (int(index), int(tag)) for index, x, tag in re.findall(
            r"mon (\d+) 800x600\+(\d+)\+0 seltag=(-?\d+)", cmd("query", "monitors"))}

    def tags():
        positions = {index: x for x, (index, _) in monitors().items()}
        return {int(tag) + 1: positions.get(int(index)) for tag, index in re.findall(
            r"tag (\d+) \S+ mon=(\d+)", cmd("query", "tags"))}

    def expect(expected, selected):
        wait_for(tags, expected, "tag ownership")
        wait_for(lambda: {x: tag + 1 for x, (_, tag) in monitors().items()},
                 selected, "shown tags by output position")

    def focus():
        return int(run("xdotool", "getwindowfocus"))

    def position():
        return run("xdotool", "getmouselocation", "--shell").splitlines()[:2]

    def window_x(win):
        return int(re.search(r"Absolute upper-left X:\s+(-?\d+)", run("xwininfo", "-id", win))[1])

    def clock_bars():
        # With datetime as the only segment, any nonempty bar shape shows the clock.
        bars = re.findall(r'(0x[0-9a-f]+).*"mwm" "mwm".*800x\d+\+(\d+)\+',
                          run("xwininfo", "-root", "-tree"))
        return {int(x) for win, x in bars
                if re.search(r"Window shape extents:\s+[1-9]\d*x", run("xwininfo", "-id", win, "-shape"))}

    def edid(n, serial):
        run(root / "edid", f"DUMMY{n}", str(serial))

    config = root / "config.ini"
    config.write_text("[layout]\nwarpcursor = false\n[motion]\nanimations = false\n"
                      "[tag_monitors]\n2 = 1\n3 = 1\n4 = 2\n")
    shutil.copy2(wm, root / "mwm")
    cc = os.environ.get("CC", "cc")
    run(cc, "-o", root / "client", "tests/restart-client.c", "-lX11")
    run(cc, "-o", root / "edid", "tests/monitor-edid.c", "-lXrandr", "-lX11")
    display(0, 0, "--primary")
    display(1, 800)
    display(2, 1600)
    edid(0, 10)
    edid(1, 11)
    edid(2, 12)

    with ExitStack() as stack:
        def start(*args, stdout=None):
            process = subprocess.Popen(args, stdout=stdout, text=True)
            def stop():
                process.terminate()
                process.wait(timeout=5)
            stack.callback(stop)
            return process

        def client(tag, title):
            cmd("focus", "tag", str(tag))
            result = start(root / "client", title, stdout=subprocess.PIPE)
            win = result.stdout.readline().strip()
            wait_for(focus, int(win, 16), f"focus {title}")
            return win

        start(root / "mwm", "-c", config)
        for _ in range(40):
            try:
                cmd("version")
                break
            except subprocess.CalledProcessError:
                time.sleep(.1)
        else:
            raise AssertionError("MWM did not start")
        laptop = client(1, "terminal")
        browser = client(2, "browser")
        cmd("win", "toggle", "full")
        client(3, "reference")
        files = client(4, "files")
        cmd("win", "move", "60", "30")
        cmd("focus", "tag", "1")
        pointer = position()
        expect({1: 0, 2: 800, 3: 800, 4: 1600}, {0: 1, 800: 3, 1600: 4})

        # The framebuffer stays fixed through output changes.
        display(1)
        display(2)
        expect({1: 0, 2: 0, 3: 0, 4: 0}, {0: 1})
        cmd("restart")
        display(2, 800)
        expect({1: 0, 2: 0, 3: 0, 4: 800}, {0: 1, 800: 4})
        assert 800 <= window_x(files) < 1600
        display(1, 1600)
        expect({1: 0, 2: 1600, 3: 1600, 4: 800}, {0: 1, 800: 4, 1600: 3})
        assert focus() == int(laptop, 16) and position() == pointer
        cmd("focus", "tag", "2")
        assert window_x(browser) == 1600

        # Unplug the focused display, then explicitly move its temporary tag.
        display(1)
        expect({1: 0, 2: 0, 3: 0, 4: 800}, {0: 2, 800: 4})
        assert focus() == int(browser, 16)
        cmd("move", "tag", str(monitors()[800][0]))
        cmd("focus", "tag", "1")
        display(1, 1600)
        expect({1: 0, 2: 800, 3: 1600, 4: 800}, {0: 1, 800: 2, 1600: 3})
        assert focus() == int(laptop, 16)

        # Mirroring is a loss of independence. Returning with a missing EDID
        # waits until the original identity is available again.
        display(1, 0)
        expect({1: 0, 2: 800, 3: 0, 4: 800}, {0: 1, 800: 2})
        edid(1, "-")
        display(1, 1600)
        expect({1: 0, 2: 800, 3: 0, 4: 800}, {0: 1, 800: 2, 1600: 0})
        edid(1, 11)
        expect({1: 0, 2: 800, 3: 1600, 4: 800}, {0: 1, 800: 2, 1600: 3})

        # A different screen on the old connector must not claim that tag.
        display(1)
        expect({1: 0, 2: 800, 3: 0, 4: 800}, {0: 1, 800: 2})
        edid(1, 20)
        display(1, 1600)
        expect({1: 0, 2: 800, 3: 0, 4: 800}, {0: 1, 800: 2, 1600: 0})
        display(1)
        display(3, 1600)
        edid(3, 11)
        expect({1: 0, 2: 800, 3: 1600, 4: 800}, {0: 1, 800: 2, 1600: 3})

        # A reload can disable restoration while a display is absent.
        display(3)
        expect({1: 0, 2: 800, 3: 0, 4: 800}, {0: 1, 800: 2})
        with config.open("a") as cfg:
            cfg.write("\n[monitors]\nrestore_tags = false\n")
        cmd("reload")
        display(3, 1600)
        expect({1: 0, 2: 800, 3: 0, 4: 800}, {0: 1, 800: 2, 1600: 0})
        assert focus() == int(laptop, 16)

        # Identical EDIDs are resolved by connector. A different connector
        # presenting that EDID cannot claim an absent screen's tags.
        display(2)
        edid(1, 11)
        display(1, 800)
        with config.open("a") as cfg:
            cfg.write("restore_tags = true\n")
        cmd("reload")
        expect({1: 0, 2: 0, 3: 0, 4: 0}, {0: 1, 800: 0, 1600: 0})
        cmd("focus", "tag", "2")
        cmd("move", "tag", str(monitors()[800][0]))
        cmd("focus", "tag", "3")
        cmd("move", "tag", str(monitors()[1600][0]))
        cmd("focus", "tag", "1")
        display(1)
        expect({1: 0, 2: 0, 3: 1600, 4: 0}, {0: 1, 1600: 3})
        display(3)
        expect({1: 0, 2: 0, 3: 0, 4: 0}, {0: 1})
        edid(2, 11)
        display(2, 800)
        expect({1: 0, 2: 0, 3: 0, 4: 0}, {0: 1, 800: 0})
        display(3, 1600)
        expect({1: 0, 2: 0, 3: 1600, 4: 0}, {0: 1, 800: 0, 1600: 3})
        display(2)
        display(1, 800)
        expect({1: 0, 2: 800, 3: 1600, 4: 0}, {0: 1, 800: 2, 1600: 3})

        config.write_text("[bar]\nsegments = | | datetime\n[motion]\nanimations = false\n")
        cmd("reload")
        wait_for(clock_bars, {0}, "clock on primary display")
        run("xrandr", "--output", "DUMMY3", "--primary")
        wait_for(clock_bars, {1600}, "clock follows primary output changes")
        cmd("segment", "toggle", "datetime")
        wait_for(clock_bars, set(), "clock hidden")
        cmd("segment", "toggle", "datetime")
        wait_for(clock_bars, {1600}, "clock still only on primary after toggle")
        display(3)
        wait_for(clock_bars, {0}, "clock returns to fallback display")
        with config.open("a") as cfg:
            cfg.write("\n[bar]\nprimary_segments =\n")
        cmd("reload")
        wait_for(clock_bars, {0, 800}, "empty primary_segments allows repeating the clock")
        cmd("quit")


if __name__ == "__main__":
    programs = sys.argv[1:] or ["./mwm", "./mwmc"]
    with tempfile.TemporaryDirectory(prefix="mwm-monitors-") as directory:
        exercise(Path(directory), *[Path(program).resolve() for program in programs])
    print("Monitor reconnect, mirroring, focus, explicit moves, EDID and restart passed.")
