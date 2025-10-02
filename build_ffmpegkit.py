#!/usr/bin/env python3
"""
FFmpegKit XCFramework Builder for iOS

This script builds FFmpegKit as an XCFramework for iOS devices and iOS Simulator.
It automatically detects SDK paths, toolchain, and generates cross-compilation files.

Features:
  • Dynamic cross-compilation file generation (no pre-existing files needed)
  • Automatic SDK and toolchain detection via xcrun
  • pkg-config based dependency management
  • Framework wrapping for Swift compatibility (modulemap, umbrella header)
  • Multi-architecture support (iOS device arm64, iOS Simulator arm64/x86_64)

Requirements:
  - macOS with Xcode Command Line Tools
  - Meson build system
  - Ninja build system
  - pkg-config (pkgconf)

Examples:
  # Build XCFramework with auto-detected settings
  python3 build_ffmpegkit.py --xcframework

  # Build with custom pkg-config paths
  python3 build_ffmpegkit.py --xcframework \
      --pkg-config-ios /path/to/ios/pkgconfig \
      --pkg-config-ios-sim /path/to/sim/pkgconfig

  # Build single architecture
  python3 build_ffmpegkit.py --arch arm64 --platform ios

Author: Refactored from build-meson.sh
"""

from __future__ import annotations
import argparse
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

SCRIPT_DIR = Path(__file__).parent.absolute()
BASEDIR = SCRIPT_DIR.parent

# ----------------------------------------------------------------------------
# Main Builder Class
# ----------------------------------------------------------------------------

class FFmpegKitBuilder:
    """Main class for building FFmpegKit XCFramework."""

    def __init__(self, source_root: Optional[Path] = None):
        self.temp_files: List[str] = []
        # Source root (directory containing src/). If not provided, default to script directory.
        self.source_root: Path = source_root if source_root else SCRIPT_DIR
        self.script_dir = SCRIPT_DIR  # Keep original script dir if ever needed separately

        # Configuration
        self.xcframework_output_dir = "dist"
        self.min_ios_version = "14.0"
        self.enable_bitcode = False
        self.enable_videotoolbox = True
        self.pkg_config_path_ios = ""
        self.pkg_config_path_ios_sim = ""

        # System environment
        self.xcode_path = ""
        self.ios_sdk = ""
        self.ios_sim_sdk = ""
        self.toolchain_path = ""
        self.pkg_config_path = ""

        # Register cleanup
        atexit.register(self.cleanup)

    def cleanup(self):
        """Clean up temporary files."""
        if self.temp_files:
            print("Cleaning up temporary files...")
            for temp_file in self.temp_files:
                if os.path.exists(temp_file):
                    os.remove(temp_file)
                    print(f"  Removed: {temp_file}")

    def run_command(self, cmd: List[str], cwd: Optional[Path] = None,
                    capture_output: bool = False, check: bool = True) -> subprocess.CompletedProcess:
        """Run a shell command with error handling."""
        try:
            if capture_output:
                result = subprocess.run(cmd, cwd=cwd, capture_output=True,
                                        text=True, check=check)
            else:
                result = subprocess.run(cmd, cwd=cwd, check=check)
            return result
        except subprocess.CalledProcessError as e:
            print(f"Error: Command failed: {' '.join(cmd)}")
            if hasattr(e, 'stderr') and e.stderr:
                print(f"Error output: {e.stderr}")
            sys.exit(1)
        except FileNotFoundError:
            print(f"Error: Command not found: {cmd[0]}")
            sys.exit(1)

    def _xcrun(self, args: List[str], *, capture_output: bool = True) -> Optional[str]:
        """Run xcrun with given arguments and return stdout or None on failure."""
        try:
            result = subprocess.run(["xcrun"] + args, capture_output=capture_output,
                                    text=True, check=True)
            return result.stdout.strip() if capture_output else ""
        except Exception:
            return None

    def find_tool(self, tool_name: str, *, sdk: Optional[str] = None) -> Optional[str]:
        """Locate a developer tool via xcrun --find."""
        args = ["--find", tool_name]
        if sdk:
            args.insert(0, "--sdk")
            args.insert(1, sdk)
        path = self._xcrun(args)
        if path and os.path.exists(path):
            return path
        return shutil.which(tool_name)

    def get_sdk_path(self, sdk_name: str) -> Optional[str]:
        """Return SDK path using xcrun --sdk <name> --show-sdk-path."""
        return self._xcrun(["--sdk", sdk_name, "--show-sdk-path"])

    def get_sdk_version(self, sdk_name: str) -> Optional[str]:
        """Return SDK version using xcrun --show-sdk-version."""
        return self._xcrun(["--sdk", sdk_name, "--show-sdk-version"])

    def detect_system_environment(self):
        """Detect system environment (Xcode, SDKs, toolchain, pkg-config)."""
        print("Detecting system environment...")

        # Xcode developer directory
        dev_dir = None
        try:
            result = self.run_command(["xcode-select", "-p"], capture_output=True)
            dev_dir = result.stdout.strip()
        except Exception:
            pass

        if not dev_dir:
            print("Error: Unable to determine Xcode developer directory.")
            print("  Install Command Line Tools: xcode-select --install")
            sys.exit(1)
        self.xcode_path = dev_dir
        print(f"  ✓ Developer directory: {self.xcode_path}")

        # SDK paths
        ios_sdk_path = self.get_sdk_path("iphoneos")
        sim_sdk_path = self.get_sdk_path("iphonesimulator")
        ios_sdk_version = self.get_sdk_version("iphoneos") or "?"
        sim_sdk_version = self.get_sdk_version("iphonesimulator") or "?"

        if ios_sdk_path:
            self.ios_sdk = ios_sdk_path
            print(f"  ✓ iOS SDK: {self.ios_sdk} (version {ios_sdk_version})")
        else:
            print("Error: Unable to locate iPhoneOS SDK")
            sys.exit(1)

        if sim_sdk_path:
            self.ios_sim_sdk = sim_sdk_path
            print(f"  ✓ iOS Simulator SDK: {self.ios_sim_sdk} (version {sim_sdk_version})")
        else:
            print("Error: Unable to locate iPhoneSimulator SDK")
            sys.exit(1)

        # Toolchain
        clang_path = self.find_tool("clang", sdk="iphoneos") or self.find_tool("clang")
        if not clang_path:
            print("Error: Could not locate clang. Ensure Xcode Command Line Tools are installed.")
            sys.exit(1)
        self.toolchain_path = str(Path(clang_path).parent)
        print(f"  ✓ Toolchain bin directory: {self.toolchain_path}")

        # pkg-config
        env_pkg = os.environ.get("PKG_CONFIG")
        candidates = []
        if env_pkg:
            candidates.append(env_pkg)
        for name in ("pkg-config", "pkgconf"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        candidates.extend([
            "/opt/homebrew/bin/pkgconf",
            "/usr/local/bin/pkgconf",
            "/opt/homebrew/bin/pkg-config",
            "/usr/local/bin/pkg-config"
        ])

        for cand in candidates:
            if cand and os.path.exists(cand):
                self.pkg_config_path = cand
                break

        if not self.pkg_config_path:
            print("Error: pkg-config (or pkgconf) not found. Install with: brew install pkgconf")
            sys.exit(1)

        try:
            pc_ver = subprocess.run([self.pkg_config_path, "--version"],
                                    capture_output=True, text=True, check=True).stdout.strip()
            print(f"  ✓ pkg-config: {self.pkg_config_path} (version {pc_ver})")
        except Exception:
            print(f"  ✓ pkg-config: {self.pkg_config_path}")

    def set_default_pkg_config_paths(self):
        """Set default pkg-config paths if not specified."""
        if not self.pkg_config_path_ios:
            # Try to find FFmpeg prebuilt libraries relative to source_root
            probe_roots = [self.source_root, self.source_root.parent]
            patterns = [
                ["ffmpeg-kit", "prebuilt", "apple-ios-arm64", "ffmpeg", "lib", "pkgconfig"],
                ["prebuilt", "apple-ios-arm64", "ffmpeg", "lib", "pkgconfig"],
            ]
            found_paths: List[str] = []
            for r in probe_roots:
                for parts in patterns:
                    candidate = r.joinpath(*parts)
                    if candidate.is_dir():
                        found_paths.append(str(candidate))
            if found_paths:
                self.pkg_config_path_ios = ":".join(dict.fromkeys(found_paths))  # preserve order unique
                print(f"  Using auto-detected iOS pkg-config path: {self.pkg_config_path_ios}")
            else:
                print("  ⚠️  No iOS pkg-config paths auto-detected")

        if not self.pkg_config_path_ios_sim:
            probe_roots = [self.source_root, self.source_root.parent]
            patterns = [
                ["ffmpeg-kit", "prebuilt", "apple-ios-arm64-simulator", "ffmpeg", "lib", "pkgconfig"],
                ["prebuilt", "apple-ios-arm64-simulator", "ffmpeg", "lib", "pkgconfig"],
            ]
            found_paths: List[str] = []
            for r in probe_roots:
                for parts in patterns:
                    candidate = r.joinpath(*parts)
                    if candidate.is_dir():
                        found_paths.append(str(candidate))
            if found_paths:
                self.pkg_config_path_ios_sim = ":".join(dict.fromkeys(found_paths))
                print(f"  Using auto-detected iOS Simulator pkg-config path: {self.pkg_config_path_ios_sim}")
            else:
                print("  ⚠️  No iOS Simulator pkg-config paths auto-detected")

    def create_ios_cross_file(self, cross_file_path: str):
        """Create iOS cross-compilation file."""
        print(f"Creating iOS cross-compilation file: {cross_file_path}")

        bitcode_flag = "-fembed-bitcode" if self.enable_bitcode else ""

        content = f"""[host_machine]
system = 'darwin'
cpu_family = 'aarch64'
cpu = 'arm64'
endian = 'little'

[built-in options]
c_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '{bitcode_flag}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
cpp_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '{bitcode_flag}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
objc_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '{bitcode_flag}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
objcpp_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '{bitcode_flag}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
c_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']
cpp_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']
objc_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']
objcpp_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']

[properties]
needs_exe_wrapper = true
pkg_config_libdir = '{self.pkg_config_path_ios}'

[binaries]
c = '{self.toolchain_path}/clang'
cpp = '{self.toolchain_path}/clang++'
objc = '{self.toolchain_path}/clang'
objcpp = '{self.toolchain_path}/clang++'
ar = '{self.toolchain_path}/ar'
strip = '{self.toolchain_path}/strip'
ranlib = '{self.toolchain_path}/ranlib'
pkg-config = '{self.pkg_config_path}'
"""

        with open(cross_file_path, 'w') as f:
            f.write(content)

        self.temp_files.append(cross_file_path)
        print("  ✓ Created iOS cross-compilation file")

    def create_ios_simulator_cross_file(self, cross_file_path: str):
        """Create iOS Simulator cross-compilation file."""
        print(f"Creating iOS Simulator cross-compilation file: {cross_file_path}")

        content = f"""[host_machine]
system = 'darwin'
subsystem = 'ios-simulator'
kernel = 'xnu'
cpu_family = 'aarch64'
cpu = 'arm64'
endian = 'little'

[built-in options]
c_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
cpp_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
objc_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
objcpp_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-fvisibility=hidden', '-DTARGET_OS_IOS=1', '-DTARGET_OS_IPHONE=1']
c_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']
cpp_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']
objc_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']
objcpp_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo', '-framework', 'VideoToolbox']

[properties]
needs_exe_wrapper = true
pkg_config_libdir = '{self.pkg_config_path_ios_sim}'

[binaries]
c = '{self.toolchain_path}/clang'
cpp = '{self.toolchain_path}/clang++'
objc = '{self.toolchain_path}/clang'
objcpp = '{self.toolchain_path}/clang++'
ar = '{self.toolchain_path}/ar'
strip = '{self.toolchain_path}/strip'
ranlib = '{self.toolchain_path}/ranlib'
pkg-config = '{self.pkg_config_path}'
"""

        with open(cross_file_path, 'w') as f:
            f.write(content)

        self.temp_files.append(cross_file_path)
        print("  ✓ Created iOS Simulator cross-compilation file")

    def check_required_tools(self):
        """Check if required tools are available."""
        print("Checking required tools...")

        tools = [
            ("xcodebuild", "Xcode Command Line Tools", "xcode-select --install", ["-version"]),
            ("meson", "Meson build system", "brew install meson\n  or\n  pip3 install meson", ["--version"]),
            ("ninja", "Ninja build system", "brew install ninja\n  or\n  pip3 install ninja", ["--version"])
        ]

        for tool, description, install_cmd, version_args in tools:
            try:
                self.run_command([tool] + version_args, capture_output=True)
                print(f"  ✓ {tool} found")
            except:
                print(f"Error: {description} not found. Please install {tool}:")
                print(f"  {install_cmd}")
                sys.exit(1)

    def build_architecture(self, config_name: str, platform: str, arch: str, cross_file: str) -> Path:
        """Build a specific architecture."""
        print(f"\nBuilding {config_name} ({platform} {arch})...")
        print("-" * 40)

        build_dir = Path(f'build-xcframework-{config_name}')

        # Verify cross-file exists
        if not os.path.exists(cross_file):
            print(f"Error: Cross-compilation file not found: {cross_file}")
            sys.exit(1)

        print(f"Setting up build for {config_name}...")

        # Remove existing build directory
        if build_dir.exists():
            shutil.rmtree(build_dir)

        # Determine pkg-config path
        if platform == 'ios':
            pkg_path = self.pkg_config_path_ios
        else:  # ios-simulator
            pkg_path = self.pkg_config_path_ios_sim

        print(f"  Using PKG_CONFIG_PATH: {pkg_path or '(empty)'}")

        # Meson build options
        meson_options = [
            f'--cross-file={cross_file}',
            f'-Denable_videotoolbox={str(self.enable_videotoolbox).lower()}',
            f'-Denable_bitcode={str(self.enable_bitcode).lower()}',
            f'-Dmin_ios_version={self.min_ios_version}',
            f'-Dbuild_variant=apple-{platform}-{arch}'
        ]

        if pkg_path:
            meson_options.append(f'--pkg-config-path={pkg_path}')

        # Setup meson with explicit source root (supports external invocation)
        meson_setup(build_dir, meson_options, source_dir=self.source_root)

        # Compile
        print(f"Compiling {config_name}...")
        meson_compile(build_dir)

        # Verify the library was built
        dylib = build_dir / 'src' / 'libffmpegkit.6.dylib'

        if not dylib.exists():
            print(f"Error: Library not found at {dylib}")
            sys.exit(1)

        print(f"Verifying architecture for {config_name}...")
        file_result = self.run_command(["file", str(dylib)], capture_output=True)
        print(f"  {file_result.stdout.strip()}")

        print(f"✅ Successfully built {config_name}")
        return dylib

    def build_xcframework(self):
        """Build XCFramework for iOS."""
        print('Creating iOS XCFramework...')
        print('=' * 30)

        # Detect system environment
        self.detect_system_environment()

        # Set default pkg-config paths
        print("Setting up pkg-config paths...")
        self.set_default_pkg_config_paths()

        # Check required tools
        self.check_required_tools()

        # Create temporary cross-compilation files
        print("Creating cross-compilation files...")
        ios_cross_fd, ios_cross_file = tempfile.mkstemp(suffix=".ini", prefix="ios_cross_file_")
        os.close(ios_cross_fd)
        ios_sim_cross_fd, ios_sim_cross_file = tempfile.mkstemp(suffix=".ini", prefix="ios_sim_cross_file_")
        os.close(ios_sim_cross_fd)

        self.create_ios_cross_file(ios_cross_file)
        self.create_ios_simulator_cross_file(ios_sim_cross_file)

        # Define iOS architectures
        configs = [
            ('ios-arm64', 'ios', 'arm64', ios_cross_file),
            ('ios-arm64-simulator', 'ios-simulator', 'arm64', ios_sim_cross_file),
        ]

        # Create output directory
        output_dir = Path(self.xcframework_output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        # Build each architecture and create frameworks
        framework_paths: List[Path] = []

        for config_name, platform, arch, cross_file in configs:
            # Build architecture
            dylib = self.build_architecture(config_name, platform, arch, cross_file)

            # Create framework
            modulemap_src = self.source_root / 'src' / 'module.modulemap'
            umbrella_src = self.source_root / 'src' / 'FFmpegKit-umbrella.h'
            framework_dir = create_framework_from_dylib(dylib, platform, self.min_ios_version,
                                                        modulemap_src, umbrella_src, self.source_root)
            framework_paths.append(framework_dir)
            print(f'  ✓ Framework prepared: {framework_dir}')

        # Assemble XCFramework
        xcframework_path = output_dir / 'FFmpegKit.xcframework'
        if xcframework_path.exists():
            shutil.rmtree(xcframework_path)

        cmd = ['xcodebuild', '-create-xcframework']
        for fw in framework_paths:
            cmd += ['-framework', str(fw)]
        cmd += ['-output', str(xcframework_path)]

        print('\nRunning:', ' '.join(cmd))
        self.run_command(cmd)

        print('\n✅ XCFramework created successfully!')
        print('📦 Location:', xcframework_path)

        # Display info
        print('\nSlices:')
        for dylib_file in xcframework_path.rglob('FFmpegKit'):
            if dylib_file.is_file() and 'framework' in str(dylib_file):
                fi = self.run_command(['file', str(dylib_file)], capture_output=True)
                print(' ', dylib_file.relative_to(xcframework_path), '->', fi.stdout.strip())

        print('\nIntegration Instructions:')
        print('  1. Drag FFmpegKit.xcframework into Xcode')
        print('  2. Add to target Frameworks & Embedded (Embed & Sign)')
        print('  3. Import in Swift: import FFmpegKit')

# ----------------------------------------------------------------------------
# Framework & plist helpers
# ----------------------------------------------------------------------------

def generate_framework_info_plist(path: Path, min_ios: str, platform: str):
    if platform == 'ios-simulator':
        supported = 'iPhoneSimulator'
    elif platform == 'ios':
        supported = 'iPhoneOS'
    else:
        supported = 'MacOSX'
    content = f"""<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">
<plist version=\"1.0\">
<dict>
    <key>CFBundleExecutable</key><string>FFmpegKit</string>
    <key>CFBundleIdentifier</key><string>com.arthenica.ffmpegkit</string>
    <key>CFBundleName</key><string>FFmpegKit</string>
    <key>CFBundlePackageType</key><string>FMWK</string>
    <key>CFBundleShortVersionString</key><string>6.0</string>
    <key>CFBundleVersion</key><string>6.0</string>
    <key>CFBundleSupportedPlatforms</key><array><string>{supported}</string></array>
    <key>MinimumOSVersion</key><string>{min_ios}</string>
    <key>UIDeviceFamily</key><array><integer>1</integer><integer>2</integer></array>
    <key>CFBundleDevelopmentRegion</key><string>en</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
</dict>
</plist>
"""
    path.write_text(content)


def create_framework_from_dylib(dylib: Path, platform: str, min_ios: str,
                                modulemap_src: Optional[Path] = None,
                                umbrella_src: Optional[Path] = None,
                                source_root: Optional[Path] = None) -> Path:
    """Wrap a dylib into an Apple-style framework for Swift consumption."""
    src_root = source_root if source_root else SCRIPT_DIR
    temp_dir = src_root / f"framework-temp-{dylib.parent.parent.name}-{platform}"
    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    framework_dir = temp_dir / 'FFmpegKit.framework'
    (framework_dir / 'Headers').mkdir(parents=True, exist_ok=True)
    (framework_dir / 'Modules').mkdir(exist_ok=True)

    target_bin = framework_dir / 'FFmpegKit'
    shutil.copy2(dylib, target_bin)

    try:
        subprocess.run(['install_name_tool', '-id', '@rpath/FFmpegKit.framework/FFmpegKit',
                        str(target_bin)], check=True)
    except Exception:
        print('Warning: install_name_tool failed to adjust id')

    for header in src_root.glob('src/*.h'):
        shutil.copy2(header, framework_dir / 'Headers' / header.name)

    if umbrella_src and umbrella_src.exists():
        shutil.copy2(umbrella_src, framework_dir / 'Headers' / umbrella_src.name)
    if modulemap_src and modulemap_src.exists():
        shutil.copy2(modulemap_src, framework_dir / 'Modules' / modulemap_src.name)

    generate_framework_info_plist(framework_dir / 'Info.plist', min_ios, platform)
    return framework_dir

# ----------------------------------------------------------------------------
# Meson build wrappers
# ----------------------------------------------------------------------------

def meson_setup(build_dir: Path, options: List[str], source_dir: Optional[Path] = None):
    """Run meson setup with optional explicit source directory.

    This allows invoking the script from a directory that does not contain the project's
    meson.build. If source_dir is provided or inferred, meson will be executed with that
    directory as the working directory.
    """
    build_dir = build_dir.absolute()
    if build_dir.exists():
        shutil.rmtree(build_dir)

    run_cwd: Optional[Path] = None
    # Explicit source directory provided
    if source_dir:
        source_dir = source_dir.resolve()
        if not (source_dir / 'meson.build').is_file():
            print(f"Error: Provided source_dir '{source_dir}' does not contain meson.build")
            sys.exit(1)
        run_cwd = source_dir
    else:
        # If current working dir lacks meson.build but script dir has it, use script dir
        if not (Path.cwd() / 'meson.build').is_file() and (SCRIPT_DIR / 'meson.build').is_file():
            run_cwd = SCRIPT_DIR

    cmd = ['meson', 'setup', str(build_dir)] + options
    if run_cwd:
        print(f"Running (in {run_cwd}):", ' '.join(cmd))
    else:
        print('Running:', ' '.join(cmd))
    subprocess.run(cmd, check=True, cwd=run_cwd)


def meson_compile(build_dir: Path):
    subprocess.run(['meson', 'compile', '-C', str(build_dir)], check=True)


def meson_install(build_dir: Path):
    subprocess.run(['meson', 'install', '-C', str(build_dir)], check=True)

# ----------------------------------------------------------------------------
# Legacy single build function (kept for compatibility)
# ----------------------------------------------------------------------------

def build_single(arch: str, platform: str, build_dir: Path, install_prefix: Path, cross_file: Optional[Path],
                 ffmpeg_path: Optional[Path], enable_vt: bool, enable_bitcode: bool, min_ios: str, min_macos: str,
                 pkg_config_path: str, source_root: Optional[Path] = None):
    meson_opts = [
        f'--prefix={install_prefix}',
        f'-Denable_videotoolbox={str(enable_vt).lower()}',
        f'-Denable_bitcode={str(enable_bitcode).lower()}',
        f'-Dmin_ios_version={min_ios}',
        f'-Dmin_macos_version={min_macos}',
        f'-Dbuild_variant=apple-{platform}-{arch}'
    ]
    if ffmpeg_path:
        meson_opts.append(f'-Dffmpeg_path={ffmpeg_path}')
    if cross_file:
        if not cross_file.is_file():
            print(f'Error: Cross file not found: {cross_file}')
            sys.exit(1)
        meson_opts.append(f'--cross-file={cross_file}')
    if pkg_config_path:
        meson_opts.append(f'--pkg-config-path={pkg_config_path}')
    meson_setup(build_dir, meson_opts, source_dir=source_root)
    meson_compile(build_dir)
    meson_install(build_dir)

# ----------------------------------------------------------------------------
# Argument parsing & main
# ----------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description='FFmpegKit Meson Build / XCFramework Tool (Python)\n\nBuild single slices or create a multi-arch iOS XCFramework containing device + simulator variants.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  %(prog)s --arch arm64 --platform ios\n"
            "  %(prog)s --arch arm64 --platform ios-simulator --pkg-config-ios-sim /custom/pkg\n"
            "  %(prog)s --xcframework --pkg-config-ios /p/ios/pkg --pkg-config-ios-sim /p/sim/pkg\n"
            "\nPkg-config strategy:\n"
            "  Per-platform overrides: --pkg-config-ios / --pkg-config-ios-sim / --pkg-config-macos\n"
            "  If not provided, paths auto-detected under ffmpeg-kit/prebuilt or prebuilt/.\n"
        )
    )
    p.add_argument('--arch', help='Architecture (arm64, x86_64, etc.)')
    p.add_argument('--platform', help='Platform (ios, ios-simulator, macos)')
    p.add_argument('--build-dir', help='Custom build directory')
    p.add_argument('--install-prefix', help='Installation prefix for single build mode')
    p.add_argument('--ffmpeg-path', help='(Deprecated) Explicit FFmpeg root path for -Dffmpeg_path')
    p.add_argument('--cross-file', help='Meson cross file path')
    p.add_argument('--enable-videotoolbox', action='store_true', default=True)
    p.add_argument('--disable-videotoolbox', action='store_true', dest='disable_vt', help='Disable VideoToolbox')
    p.add_argument('--enable-bitcode', action='store_true')
    p.add_argument('--disable-bitcode', action='store_true', dest='disable_bitcode')
    p.add_argument('--min-ios-version', default='14.0')
    p.add_argument('--min-macos-version', default='10.15')
    p.add_argument('--pkg-config-ios', help='Override pkg-config search path for iOS device slice')
    p.add_argument('--pkg-config-ios-sim', help='Override pkg-config search path for iOS simulator slice')
    p.add_argument('--pkg-config-macos', help='Override pkg-config search path for macOS slice')
    p.add_argument('-x', '--xcframework', action='store_true', help='Build XCFramework (iOS + Simulator)')
    p.add_argument('--source-root', help='Source root directory containing src/ (allows running script from outside project)')
    p.add_argument('--xcframework-output', default='build-xcframework')
    return p.parse_args()


def main():
    args = parse_args()

    if args.xcframework:
        # Use new builder class for XCFramework builds
        source_root = None
        if args.source_root:
            source_root = Path(args.source_root).expanduser().resolve()
            if not (source_root / 'src').is_dir():
                print(f"Error: --source-root '{source_root}' does not contain a 'src' directory")
                sys.exit(1)
        builder = FFmpegKitBuilder(source_root=source_root)

        # Configure builder from arguments
        builder.xcframework_output_dir = args.xcframework_output
        builder.min_ios_version = args.min_ios_version
        builder.enable_bitcode = args.enable_bitcode and not args.disable_bitcode
        builder.enable_videotoolbox = not args.disable_vt

        if args.pkg_config_ios:
            builder.pkg_config_path_ios = args.pkg_config_ios

        if args.pkg_config_ios_sim:
            builder.pkg_config_path_ios_sim = args.pkg_config_ios_sim

        # Display configuration
        print("FFmpegKit XCFramework Build Configuration:")
        print(f"  Output Directory: {builder.xcframework_output_dir}")
        print(f"  Minimum iOS Version: {builder.min_ios_version}")
        print(f"  Bitcode: {builder.enable_bitcode}")
        print(f"  VideoToolbox: {builder.enable_videotoolbox}")
        print(f"  iOS pkg-config Path: {builder.pkg_config_path_ios or '(auto-detect)'}")
        print(f"  iOS Simulator pkg-config Path: {builder.pkg_config_path_ios_sim or '(auto-detect)'}")
        print()

        # Start build process
        try:
            builder.build_xcframework()
        except KeyboardInterrupt:
            print("\nBuild interrupted by user")
            sys.exit(1)
        except Exception as e:
            print(f"\nBuild failed with error: {e}")
            import traceback
            traceback.print_exc()
            sys.exit(1)

        return

    # Legacy single build mode (requires pre-existing cross files)
    if not args.arch or not args.platform:
        print('Error: --arch and --platform required in single build mode')
        print('For XCFramework builds, use --xcframework flag')
        sys.exit(1)

    print("Note: Single build mode uses legacy cross-compilation files.")
    print("For automatic cross-file generation, use --xcframework mode.")
    print()

    arch = args.arch
    platform = args.platform
    build_dir = Path(args.build_dir) if args.build_dir else Path(f'build-{platform}-{arch}')
    # Determine source root for single build mode
    if args.source_root:
        source_root = Path(args.source_root).expanduser().resolve()
        if not (source_root / 'src').is_dir():
            print(f"Error: --source-root '{source_root}' does not contain a 'src' directory")
            sys.exit(1)
        base_root = source_root
    else:
        base_root = BASEDIR  # original behavior

    install_prefix = Path(args.install_prefix) if args.install_prefix else (
        base_root / 'prebuilt' / f'apple-{platform}-{arch}' / 'ffmpeg-kit'
    )

    cross_file = Path(args.cross_file) if args.cross_file else None
    if cross_file is None and (platform != 'macos' or arch != os.uname().machine):
        if platform == 'ios':
            cross_file = Path(f'cross-files/ios-{arch}.txt')
        elif platform == 'ios-simulator':
            cross_file = Path(f'cross-files/ios-{arch}-simulator.txt')
        elif platform == 'macos':
            cross_file = Path(f'cross-files/macos-{arch}.txt')

    # Compute pkg-config path (legacy method)
    pkg_cfg_path = ""
    if platform == 'ios' and args.pkg_config_ios:
        pkg_cfg_path = args.pkg_config_ios
    elif platform == 'ios-simulator' and args.pkg_config_ios_sim:
        pkg_cfg_path = args.pkg_config_ios_sim
    elif platform == 'macos' and args.pkg_config_macos:
        pkg_cfg_path = args.pkg_config_macos

    if args.ffmpeg_path:
        print('[DEPRECATED] --ffmpeg-path provided; prefer pkg-config based detection.')
    ffmpeg_path = Path(args.ffmpeg_path) if args.ffmpeg_path else None

    print('FFmpegKit Build Configuration:')
    print(f'  Architecture: {arch}')
    print(f'  Platform: {platform}')
    print(f'  Build Directory: {build_dir}')
    print(f'  Install Prefix: {install_prefix}')
    print(f'  Cross File: {cross_file}')
    print(f'  Pkg-config Path: {pkg_cfg_path or "(empty)"}')
    print(f'  FFmpeg Path (deprecated): {ffmpeg_path}')
    print(f'  VideoToolbox: {not args.disable_vt}')
    print(f'  Bitcode: {args.enable_bitcode and not args.disable_bitcode}')
    print('')

    build_single(
        arch=arch,
        platform=platform,
        build_dir=build_dir,
        install_prefix=install_prefix,
        cross_file=cross_file,
        ffmpeg_path=ffmpeg_path,
        enable_vt=not args.disable_vt,
        enable_bitcode=args.enable_bitcode and not args.disable_bitcode,
        min_ios=args.min_ios_version,
        min_macos=args.min_macos_version,
        pkg_config_path=pkg_cfg_path,
        source_root=source_root if args.source_root else None
    )

    print('\nBuild completed successfully!')
    print('Installation directory:', install_prefix)
    print('\nTo use this build:')
    print(f'  Library: {install_prefix}/lib/libffmpegkit.dylib')
    print(f'  Headers: {install_prefix}/include/ffmpegkit/')
    print(f'  Pkg-config: {install_prefix}/lib/pkgconfig/ffmpeg-kit.pc')


if __name__ == '__main__':
    main()
