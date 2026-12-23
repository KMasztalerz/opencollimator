# Installing

## Ready-made apps (no Python needed)

Download from the [Releases](https://github.com/KMasztalerz/opencollimator/releases) page:

| System | File | First start |
|---|---|---|
| Windows 10/11 (64-bit) | `OpenCollimator-windows-x64.zip` | Unzip anywhere and run `OpenCollimator.exe`. Windows SmartScreen may say "Windows protected your PC": click *More info → Run anyway*. |
| macOS (Apple silicon) | `OpenCollimator-macos-arm64.dmg` | Drag the app to Applications. The first time, right-click it and choose *Open*, then *Open* again (the app is not notarized). |
| Linux (x86-64) | `OpenCollimator-linux-x64.tar.gz` | `tar xzf OpenCollimator-linux-x64.tar.gz && ./OpenCollimator/OpenCollimator` |

The builds are made by GitHub Actions from the public source code. They are not signed with paid
certificates and the Mac app is not notarised by Apple, so the warnings above are expected.
Windows code signing through the free SignPath Foundation programme for open source projects is
planned.

For ASCOM devices on Windows, install the [ASCOM Platform](https://ascom-standards.org) and your
device drivers. For native ZWO support install ZWO's camera driver.

## With Python (any system, including Raspberry Pi)

Python 3.10 or newer:

```bash
python -m pip install "opencollimator @ git+https://github.com/KMasztalerz/opencollimator"
opencollimator
```

Extras: `[zwo]` native ZWO, `[serial]` LX200 and OCMP serial devices, `[ascom]` ASCOM COM on
Windows, `[all]` everything.

Linux needs the usual Qt libraries, for example on Debian/Ubuntu/Raspberry Pi OS:

```bash
sudo apt install libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3
```

Serial ports on Linux: add yourself to the `dialout` group (`sudo usermod -aG dialout $USER`, then log in again).

## Making a release (maintainers)

Push a tag such as `v1.0.0`. The *Release* workflow builds the three apps and attaches them to a
GitHub Release automatically.
