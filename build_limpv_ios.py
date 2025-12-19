#!/usr/bin/env python3
"""
libmpv XCFramework Builder for iOS

This script builds libmpv as an XCFramework for iOS devices and iOS Simulator.
It supports both static and shared library types and automatically handles
cross-compilation configuration.

Requirements:
- macOS with Xcode Command Line Tools
- Meson build system
- Ninja build system
- pkg-config (pkgconf)

Author: Converted from Bash script
"""

import argparse
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple


class XCFrameworkBuilder:
    """Main class for building libmpv XCFramework."""

    def __init__(self):
        self.temp_files: List[str] = []
        self.script_dir = Path(__file__).parent.absolute()

        # Default values
        self.xcframework_output_dir = "build-xcframework"
        self.library_type = "shared"
        self.min_ios_version = "13.0"
        self.enable_bitcode = False
        # packaging style: 'framework' (original) or 'library' (recommended for versioned libmpv.2.dylib)
        self.package_style = "library"
        self.mpv_source_dir: Optional[Path] = None
        self.pkg_config_path_ios = ""
        self.pkg_config_path_ios_sim = ""

        # System environment variables
        self.xcode_path = ""
        self.ios_sdk = ""
        self.ios_sim_sdk = ""
        self.toolchain_path = ""
        self.pkg_config_path = ""

        # Register cleanup function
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

    # --- Improved environment detection helpers -------------------------------------------------
    def _xcrun(self, args: List[str], *, capture_output: bool = True) -> Optional[str]:
        """Run xcrun with given arguments and return stdout or None on failure.

        We intentionally swallow failures so we can gracefully fallback to legacy logic.
        """
        try:
            result = subprocess.run(["xcrun"] + args, capture_output=capture_output, text=True, check=True)
            return result.stdout.strip() if capture_output else ""
        except Exception:
            return None

    def find_tool(self, tool_name: str, *, sdk: Optional[str] = None) -> Optional[str]:
        """Locate a developer tool via xcrun --find. If sdk provided, pass --sdk.

        Returns absolute path or None.
        """
        args = ["--find", tool_name]
        if sdk:
            args.insert(0, "--sdk")
            args.insert(1, sdk)
        path = self._xcrun(args)
        if path and os.path.exists(path):
            return path
        return shutil.which(tool_name)

    def get_sdk_path(self, sdk_name: str) -> Optional[str]:
        """Return SDK path using xcrun --sdk <name> --show-sdk-path, or None."""
        return self._xcrun(["--sdk", sdk_name, "--show-sdk-path"])

    def get_sdk_version(self, sdk_name: str) -> Optional[str]:
        """Return SDK version using xcrun --show-sdk-version, or None."""
        return self._xcrun(["--sdk", sdk_name, "--show-sdk-version"])

    def detect_system_environment(self):
        """Detect system environment (Xcode, SDKs, toolchain, pkg-config) with improved robustness.

        Enhancements:
          • Uses xcrun for SDK and tool lookup (avoids hard-coded paths)
          • Supports DEVELOPER_DIR override automatically (handled by xcrun)
          • Falls back to legacy directory probing only if xcrun fails
          • More flexible pkg-config / pkgconf detection (respects $PKG_CONFIG if set)
        """
        print("Detecting system environment (improved)...")

        # --- Xcode developer directory ---------------------------------------------------------
        # Prefer xcrun --show-sdk-platform-path (or plain xcode-select) to establish developer dir
        dev_dir = None
        try:
            # xcode-select -p is still the canonical way
            result = self.run_command(["xcode-select", "-p"], capture_output=True)
            dev_dir = result.stdout.strip()
        except Exception:
            pass

        if not dev_dir:
            print("Error: Unable to determine Xcode developer directory (xcode-select failed).")
            print("  Install Command Line Tools: xcode-select --install")
            sys.exit(1)
        self.xcode_path = dev_dir
        print(f"  ✓ Developer directory: {self.xcode_path}")

        # --- SDK paths (device + simulator) ----------------------------------------------------
        ios_sdk_path = self.get_sdk_path("iphoneos")
        sim_sdk_path = self.get_sdk_path("iphonesimulator")
        ios_sdk_version = self.get_sdk_version("iphoneos") or "?"
        sim_sdk_version = self.get_sdk_version("iphonesimulator") or "?"

        if ios_sdk_path:
            self.ios_sdk = ios_sdk_path
            print(f"  ✓ iOS SDK: {self.ios_sdk} (version {ios_sdk_version})")
        else:
            # Fallback to legacy globbing
            legacy_ios_dir = Path(self.xcode_path) / "Platforms/iPhoneOS.platform/Developer/SDKs"
            sdk_candidates = sorted(legacy_ios_dir.glob("iPhoneOS*.sdk"))
            if not sdk_candidates:
                print("Error: Unable to locate iPhoneOS SDK via xcrun or filesystem fallback.")
                sys.exit(1)
            self.ios_sdk = str(sdk_candidates[-1])
            print(f"  ⚠️  Used fallback iOS SDK path: {self.ios_sdk}")

        if sim_sdk_path:
            self.ios_sim_sdk = sim_sdk_path
            print(f"  ✓ iOS Simulator SDK: {self.ios_sim_sdk} (version {sim_sdk_version})")
        else:
            legacy_sim_dir = Path(self.xcode_path) / "Platforms/iPhoneSimulator.platform/Developer/SDKs"
            sdk_candidates = sorted(legacy_sim_dir.glob("iPhoneSimulator*.sdk"))
            if not sdk_candidates:
                print("Error: Unable to locate iPhoneSimulator SDK via xcrun or filesystem fallback.")
                sys.exit(1)
            self.ios_sim_sdk = str(sdk_candidates[-1])
            print(f"  ⚠️  Used fallback iOS Simulator SDK path: {self.ios_sim_sdk}")

        # --- Toolchain / compiler binaries -----------------------------------------------------
        # Locate clang via xcrun (device SDK) then derive bin directory
        clang_path = self.find_tool("clang", sdk="iphoneos") or self.find_tool("clang")
        if not clang_path:
            print("Error: Could not locate clang via xcrun. Ensure Xcode Command Line Tools are installed.")
            sys.exit(1)
        self.toolchain_path = str(Path(clang_path).parent)
        print(f"  ✓ Toolchain bin directory: {self.toolchain_path}")

        # Optional: show clang version for transparency
        try:
            clang_ver = subprocess.run([clang_path, "--version"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
            print(f"    ↳ {clang_ver}")
        except Exception:
            pass

        # --- pkg-config / pkgconf --------------------------------------------------------------
        # Respect explicit environment override first
        env_pkg = os.environ.get("PKG_CONFIG")
        candidates = []
        if env_pkg:
            candidates.append(env_pkg)
        # Common names searched in PATH
        for name in ("pkg-config", "pkgconf"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        # Legacy fixed locations (retain original behaviour as fallback)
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

        # Show version (some builds embed git hash; ignore failures)
        try:
            pc_ver = subprocess.run([self.pkg_config_path, "--version"], capture_output=True, text=True, check=True).stdout.strip()
            print(f"  ✓ pkg-config: {self.pkg_config_path} (version {pc_ver})")
        except Exception:
            print(f"  ✓ pkg-config: {self.pkg_config_path}")

    def validate_mpv_source_dir(self, source_dir: Path) -> bool:
        """Validate mpv source directory."""
        if not source_dir.exists():
            print(f"Error: Source directory does not exist: {source_dir}")
            return False

        if not (source_dir / "meson.build").exists():
            print(f"Error: Not a valid mpv source directory (meson.build not found): {source_dir}")
            print("Please specify the correct mpv source directory with --mpv-source")
            return False

        if not (source_dir / "include/mpv").exists():
            print(f"Error: mpv headers not found in: {source_dir}/include/mpv")
            print("Please ensure this is a complete mpv source tree")
            return False

        print(f"  ✓ Valid mpv source directory: {source_dir}")
        return True

    def auto_detect_mpv_source(self) -> Optional[Path]:
        """Auto-detect mpv source directory."""
        # Try current directory first
        current_dir = Path.cwd()
        if (current_dir / "meson.build").exists() and (current_dir / "include/mpv").exists():
            return current_dir

        # Try script directory
        if (self.script_dir / "meson.build").exists() and (self.script_dir / "include/mpv").exists():
            return self.script_dir

        # Try parent of script directory
        parent_dir = self.script_dir.parent
        if (parent_dir / "meson.build").exists() and (parent_dir / "include/mpv").exists():
            return parent_dir

        return None

    def set_default_pkg_config_paths(self):
        """Set default pkg-config paths if not specified."""
        if not self.pkg_config_path_ios:
            self.pkg_config_path_ios = (
                "/Users/ai/Documents/ffmpeg-kit/prebuilt/apple-ios-arm64/pkgconfig:"
                "/Users/ai/Documents/ffmpeg-kit/prebuilt/apple-ios-arm64/ffmpeg/lib/pkgconfig:"
                "/Users/ai/Documents/libplacebo/install-ios-arm64/lib/pkgconfig:"
                "/Users/ai/Documents/libluajit-build/dist/libluajit/ios/thin/arm64/lib/pkgconfig"
            )
            print(f"  Using default iOS pkg-config path: {self.pkg_config_path_ios}")

        if not self.pkg_config_path_ios_sim:
            self.pkg_config_path_ios_sim = (
                "/Users/ai/Documents/ffmpeg-kit/prebuilt/apple-ios-arm64-simulator/ffmpeg/lib/pkgconfig:"
                "/Users/ai/Documents/ffmpeg-kit/prebuilt/apple-ios-arm64-simulator/pkgconfig:"
                "/Users/ai/Documents/libplacebo/install-ios-arm64-simulator/lib/pkgconfig:"
                # "/Users/ai/Documents/libluajit-build/dist/libluajit/isimulator/thin/x86_64/lib/pkgconfig"
                "/Users/ai/Documents/libluajit-build/dist/libluajit/isimulator/thin/arm64/lib/pkgconfig"
            )
            print(f"  Using default iOS Simulator pkg-config path: {self.pkg_config_path_ios_sim}")

    def create_ios_cross_file(self, cross_file_path: str):
        """Create iOS cross-compilation file."""
        print(f"Creating iOS cross-compilation file: {cross_file_path}")

        # Determine bitcode flag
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
c_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']
cpp_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']
objc_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']
objcpp_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']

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
c_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']
cpp_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']
objc_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']
objcpp_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}', '-framework', 'Foundation', '-framework', 'AudioToolbox', '-framework', 'CoreVideo']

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

    def build_architecture(self, config_name: str, platform: str, arch: str, cross_file: str) -> Path:
        """Build a specific architecture."""
        print(f"\nBuilding {config_name} ({platform} {arch})...")
        print("-" * 40)

        build_dir = self.mpv_source_dir / f"build-xcframework-{config_name}"

        # Verify cross-file exists
        if not os.path.exists(cross_file):
            print(f"Error: Cross-compilation file not found: {cross_file}")
            sys.exit(1)

        print(f"Setting up build for {config_name}...")

        # Remove existing build directory
        if build_dir.exists():
            shutil.rmtree(build_dir)

        # Meson build options
        meson_options = [
            "-Dcplayer=false",
            "-Dlibmpv=true",
            f"-Ddefault_library={self.library_type}",
            "-Dgpl=false",
            "-Dlua=disabled",
            "-Djavascript=disabled",
            "-Duchardet=disabled",
            "-Drubberband=disabled",
            "-Dvapoursynth=disabled",
            "-Dzimg=disabled",
            "-Dlibbluray=disabled",
            "-Djpeg=disabled",
            "-Dcocoa=disabled",
            "-Dmacos-cocoa-cb=disabled",
            "-Dmacos-touchbar=disabled",
            "-Dmacos-media-player=disabled",
            "-Davfoundation=disabled",
            "-Dvideotoolbox-gl=disabled",
            "-Dswift-build=disabled",
            "-Daudiounit=enabled",
            # gl + ios-gl: disable ios-gl (deprecated OpenGL ES path) but keep plain OpenGL hooks for libplacebo
            "-Dgl=enabled",
            "-Dplain-gl=enabled",
            "-Dios-gl=disabled",
            "-Diconv=enabled",
            "-Dlua=enabled"
        ]

        # Setup meson
        meson_cmd = [
                        "meson", "setup", str(build_dir),
                        f"--cross-file={cross_file}"
                    ] + meson_options

        self.run_command(meson_cmd, cwd=self.mpv_source_dir)

        print(f"Compiling {config_name}...")
        ninja_cmd = ["ninja", "-C", str(build_dir)]
        self.run_command(ninja_cmd, cwd=self.mpv_source_dir)

        # Verify the library was built
        if self.library_type == 'static':
            lib_name = "libmpv.a"
        else:
            # For shared libraries, Meson creates libmpv.2.dylib (with version)
            lib_name = "libmpv.2.dylib"

        lib_path = build_dir / lib_name

        if not lib_path.exists():
            print(f"Error: Library not found at {lib_path}")
            sys.exit(1)

        print(f"Verifying architecture for {config_name}...")
        file_result = self.run_command(["file", str(lib_path)], capture_output=True)
        print(f"  {lib_path}: {file_result.stdout.strip()}")

        print(f"✅ Successfully built {config_name}")
        return lib_path

    def create_framework_structure(self, config_name: str, lib_path: Path, *, keep_versioned: bool = False) -> Path:
        """Create framework structure for a specific architecture."""
        print(f"Creating framework structure for {config_name}...")

        framework_temp_dir = Path(self.xcframework_output_dir) / f"framework-temp-{config_name}"
        framework_dir = framework_temp_dir / "libmpv.framework"

        # Create framework directories
        framework_dir.mkdir(parents=True, exist_ok=True)
        (framework_dir / "Headers").mkdir(exist_ok=True)
        (framework_dir / "Modules").mkdir(exist_ok=True)

        # Copy library and rename to framework-compatible name (drop version suffix)
        original_lib_name = lib_path.name  # e.g. libmpv.2.dylib
        framework_lib_name = "libmpv"  # binary name inside framework
        lib_dest = framework_dir / framework_lib_name
        shutil.copy2(lib_path, lib_dest)

        if keep_versioned:
            # Optional: keep versioned dylib (not strictly needed on iOS)
            shutil.copy2(lib_path, framework_dir / original_lib_name)

        # Fix install_name to match framework style @rpath/libmpv.framework/libmpv
        try:
            subprocess.run(["install_name_tool", "-id", "@rpath/libmpv.framework/libmpv", str(lib_dest)], check=True)
            print("  ✓ Set framework install_name -> @rpath/libmpv.framework/libmpv")
        except Exception as e:
            print(f"  ⚠️  Could not set framework install_name: {e}")

        # Copy headers
        print("Copying headers to framework...")
        headers_src = self.mpv_source_dir / "include/mpv"
        if headers_src.exists():
            for header_file in headers_src.glob("*.h"):
                shutil.copy2(header_file, framework_dir / "Headers")
            print(f"  ✓ Copied headers from {headers_src}/")
        else:
            print(f"  ⚠️  Warning: include/mpv directory not found in {self.mpv_source_dir}")

        # Ensure we have at least the main header
        main_header = framework_dir / "Headers/client.h"
        if not main_header.exists():
            print("Error: Required header client.h not found")
            print(f"Please ensure mpv headers are available in {self.mpv_source_dir}/include/mpv/")
            sys.exit(1)

        # Create umbrella header
        umbrella_header = framework_dir / "Headers/libmpv.h"
        umbrella_content = """#ifndef LIBMPV_H
#define LIBMPV_H

#include "client.h"
#include "render.h"
#include "render_gl.h"
#include "stream_cb.h"

#endif /* LIBMPV_H */
"""
        with open(umbrella_header, 'w') as f:
            f.write(umbrella_content)

        # Create module.modulemap
        modulemap_path = framework_dir / "Modules/module.modulemap"
        modulemap_content = """framework module libmpv {
    umbrella header "libmpv.h"
    export *
    module * { export * }
}
"""
        with open(modulemap_path, 'w') as f:
            f.write(modulemap_content)

        # Create Info.plist
        info_plist_path = framework_dir / "Info.plist"
        executable_name = framework_lib_name  # Use framework-compatible name 'libmpv'
        info_plist_content = f"""<?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
    <plist version="1.0">
    <dict>
        <key>CFBundleDevelopmentRegion</key>
        <string>en</string>
        <key>CFBundleExecutable</key>
        <string>{executable_name}</string>
        <key>CFBundleIdentifier</key>
        <string>io.mpv.libmpv</string>
        <key>CFBundleInfoDictionaryVersion</key>
        <string>6.0</string>
        <key>CFBundleName</key>
        <string>libmpv</string>
        <key>CFBundlePackageType</key>
        <string>FMWK</string>
        <key>CFBundleShortVersionString</key>
        <string>2.5.0</string>
        <key>CFBundleVersion</key>
        <string>1</string>
        <key>CFBundleSignature</key>
        <string>????</string>
        <key>MinimumOSVersion</key>
        <string>{self.min_ios_version}</string>
        <key>CFBundleSupportedPlatforms</key>
        <array>
            <string>iPhoneOS</string>
            <string>iPhoneSimulator</string>
        </array>
    </dict>
    </plist>
    """
        with open(info_plist_path, 'w') as f:
            f.write(info_plist_content)
        return framework_dir


    #  在 @rpath/xxx 这种 install_name 里，xxx 是你的动态库（dylib）在 App/Framework 包内的相对路径和文件名。
    #
    # 常见写法有：
    #
    # @rpath/libmpv.2.dylib
    # 适用于直接嵌入到 App/Framework 的 Frameworks 目录下的 dylib。
    #
    # @rpath/libmpv.framework/libmpv
    # 适用于以 framework 形式分发时，libmpv 在 framework 包内的主二进制。
    #
    # @rpath/子目录/xxx.dylib
    # 如果你把 dylib 放在 Frameworks/或其他自定义子目录下，xxx 就是相应的路径和文件名。
    #
    # rpath 是“运行时搜索路径”，由 Xcode 或你自己在 App/Framework 的 build settings 里设置（如 @executable_path/Frameworks），系统会在这些路径下查找 xxx。
    #
    # 总结：
    # xxx 就是你希望最终被加载的 dylib 的相对路径和文件名，要和你实际分发/嵌入的目录结构一致。
    def fix_install_name(self, lib_path: Path, new_id: str):
        """Fix the install_name (dynamic library ID) for a dylib."""
        if self.library_type != 'shared':
            return
        try:
            otool_out = subprocess.run(["otool", "-D", str(lib_path)], capture_output=True, text=True,
                                       check=True).stdout
            current_id = otool_out.splitlines()
            # First line is the path echoed, second (if present) is id
            if len(current_id) > 1 and current_id[1].strip() == new_id:
                print(f"  ✓ install_name already set: {new_id}")
            else:
                subprocess.run(["install_name_tool", "-id", new_id, str(lib_path)], check=True)
                print(f"  ✓ Updated install_name -> {new_id}")
        except Exception as e:
            print(f"  ⚠️  Unable to adjust install_name for {lib_path}: {e}")

    def create_library_package(self, config_name: str, lib_path: Path) -> Tuple[Path, Path]:
        """Prepare headers and (optionally) rewrite install_name for library style XCFramework packaging."""
        headers_src = self.mpv_source_dir / "include/mpv"
        if not headers_src.exists():
            print(f"Error: Headers not found: {headers_src}")
            sys.exit(1)

        # For shared library ensure @rpath id allowing Xcode to embed into Frameworks dir
        if self.library_type == 'shared':
            # Use versioned id since consumers (your existing TestFFmpeg) link to libmpv.2.dylib
            self.fix_install_name(lib_path, "@rpath/" + lib_path.name)

        # Return tuple (lib, headers_dir)
        return lib_path, headers_src

    def create_xcframework(self, framework_paths: List[Path], *, output_basename: str = "libmpv"):
        """Create XCFramework from individual frameworks."""
        print("\nCreating XCFramework...")
        print("=" * 22)
        xcframework_path = Path(self.xcframework_output_dir) / f"{output_basename}.xcframework"

        # Remove existing XCFramework
        if xcframework_path.exists():
            shutil.rmtree(xcframework_path)

        # Build xcodebuild command depending on packaging style
        xcodebuild_cmd = ["xcodebuild", "-create-xcframework"]
        for entry in framework_paths:
            # In library style, list contains tuples (lib_path, headers_path)
            if self.package_style == 'library' and isinstance(entry, tuple):
                lib_path, headers_path = entry
                xcodebuild_cmd.extend(["-library", str(lib_path), "-headers", str(headers_path)])
            else:
                xcodebuild_cmd.extend(["-framework", str(entry)])
        xcodebuild_cmd.extend(["-output", str(xcframework_path)])

        print(f"Running: {' '.join(xcodebuild_cmd)}")
        self.run_command(xcodebuild_cmd)

        print(f"\n✅ XCFramework created successfully!")
        print(f"📦 Location: {xcframework_path}")

        return xcframework_path

    def display_xcframework_info(self, xcframework_path: Path):
        """Display information about the created XCFramework."""
        print(f"\nXCFramework Information:")
        print("=" * 23)
        print("Supported platforms and architectures:")

        # List important binaries (framework style or library style)
        if self.package_style == 'framework':
            targets = ["libmpv"]
        else:
            targets = ["libmpv.2.dylib", "libmpv.a", "libmpv.dylib", "libmpv"]

        for item in xcframework_path.rglob("*"):
            if item.is_file() and item.name in targets:
                try:
                    relative_path = item.relative_to(xcframework_path.parent)
                except ValueError:
                    relative_path = item
                file_result = self.run_command(["file", str(item)], capture_output=True)
                print(f"  {relative_path}: {file_result.stdout.strip()}")

        self.display_integration_instructions()

    def display_integration_instructions(self):
        """Display integration instructions."""
        print(f"\nIntegration Instructions:")
        print("=" * 24)
        if self.package_style == 'framework':
            print("1. Drag libmpv.xcframework into your Xcode project")
            print("2. Target -> General -> Frameworks, Libraries & Embedded Content: set libmpv to 'Embed & Sign'")
            print("3. Import headers: #import <libmpv/client.h> or Swift: import libmpv")
        else:
            print("1. Drag libmpv.xcframework into your project (it will appear as an XCFramework containing a .dylib)")
            print(
                "2. Target -> General -> Frameworks, Libraries & Embedded Content: ensure libmpv.2.dylib shows as 'Embed & Sign'")
            print(
                "3. (Optional) Add a Run Script phase after 'Embed Frameworks' to strip unused architectures for App Store builds")
            print("4. Import headers: #include <mpv/client.h> (headers are provided in the XCFramework slice)")

        print(f"\nThe XCFramework supports:")
        print("  • iOS devices (arm64)")
        print("  • iOS Simulator (arm64)")
        print("  • Automatic architecture selection by Xcode")
        print(f"  • Library type: {self.library_type}")

        print(f"\nAvailable APIs:")
        print("  • client.h - Main libmpv client API")
        print("  • render.h - Render API for custom rendering")
        print("  • render_gl.h - OpenGL rendering support")
        print("  • stream_cb.h - Stream callback API")

        print(f"\nNote: This XCFramework includes iOS-specific optimizations:")
        print("  • AudioUnit support for iOS audio output")
        print("  • iOS OpenGL ES support")
        print("  • Optimized for mobile performance")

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

    def build(self):
        """Main build function."""
        print("Creating libmpv XCFramework...")
        print("=" * 30)

        # Detect system environment
        self.detect_system_environment()

        # Validate or auto-detect mpv source directory
        if not self.mpv_source_dir:
            print("Auto-detecting mpv source directory...")
            detected_dir = self.auto_detect_mpv_source()
            if not detected_dir:
                print("Error: Could not auto-detect mpv source directory.")
                print("Please specify the mpv source directory with --mpv-source")
                print(f"Current directory: {Path.cwd()}")
                print(f"Script directory: {self.script_dir}")
                sys.exit(1)
            self.mpv_source_dir = detected_dir

        print("Validating mpv source directory...")
        if not self.validate_mpv_source_dir(self.mpv_source_dir):
            sys.exit(1)

        # Set default pkg-config paths if not specified
        print("Setting up pkg-config paths...")
        self.set_default_pkg_config_paths()

        # Check required tools
        self.check_required_tools()

        print(f"Working in mpv source directory: {self.mpv_source_dir}")

        # Create temporary cross-compilation files
        print("Creating cross-compilation files...")
        ios_cross_fd, ios_cross_file = tempfile.mkstemp(suffix=".ini", prefix="ios_cross_file_")
        os.close(ios_cross_fd)  # Close the file descriptor, we only need the path
        ios_sim_cross_fd, ios_sim_cross_file = tempfile.mkstemp(suffix=".ini", prefix="ios_sim_cross_file_")
        os.close(ios_sim_cross_fd)  # Close the file descriptor, we only need the path

        self.create_ios_cross_file(ios_cross_file)
        self.create_ios_simulator_cross_file(ios_sim_cross_file)

        # Define iOS architectures and their configurations
        ios_configs = [
            ("ios-arm64", "ios", "arm64", ios_cross_file),
            ("ios-arm64-simulator", "ios-simulator", "arm64", ios_sim_cross_file)
        ]

        # Create output directory
        Path(self.xcframework_output_dir).mkdir(parents=True, exist_ok=True)

        # Build each architecture and create frameworks
        framework_paths = []
        library_entries = []  # for library style (tuples)
        for config_name, platform, arch, cross_file in ios_configs:
            # Build architecture
            lib_path = self.build_architecture(config_name, platform, arch, cross_file)

            if self.package_style in ("framework", "both"):
                framework_path = self.create_framework_structure(config_name, lib_path)
                framework_paths.append(framework_path)
            if self.package_style in ("library", "both"):
                library_entries.append(self.create_library_package(config_name, lib_path))
        # Create XCFramework(s)
        if self.package_style == 'framework':
            xcframework_path = self.create_xcframework(framework_paths, output_basename="libmpv")
            self.display_xcframework_info(xcframework_path)
        elif self.package_style == 'library':
            xcframework_path = self.create_xcframework(library_entries, output_basename="libmpv")
            self.display_xcframework_info(xcframework_path)
        else:  # both
            fw_path = self.create_xcframework(framework_paths, output_basename="libmpv-framework")
            lib_path_out = self.create_xcframework(library_entries, output_basename="libmpv-library")
            print("\n=== Framework style XCFramework ===")
            self.display_xcframework_info(fw_path)
            print("\n=== Library style XCFramework ===")
            # Temporarily switch style for display formatting
            original_style = self.package_style
            self.package_style = 'library'
            self.display_xcframework_info(lib_path_out)
            self.package_style = original_style

        print("\nBuild completed successfully!")


def create_argument_parser() -> argparse.ArgumentParser:
    """Create and configure argument parser."""
    parser = argparse.ArgumentParser(
        description="Build libmpv XCFramework for iOS devices and iOS Simulator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  %(prog)s                                           # Auto-detect source and create shared library XCFramework
  %(prog)s --library-type static                    # Create static library XCFramework
  %(prog)s --mpv-source /path/to/mpv                # Specify mpv source directory
  %(prog)s --pkg-config-ios /path/to/ios/pkgconfig  # Specify iOS pkg-config path
  %(prog)s --pkg-config-ios-sim /path/to/sim/pkgconfig # Specify iOS Simulator pkg-config path
  %(prog)s --xcframework-output dist/               # Create XCFramework in custom directory

Auto-detection:
  The script will automatically detect:
  - mpv source directory (current dir, script dir, or parent of script dir)
  - Xcode SDK paths and toolchain
  - pkg-config location
  - Default pkg-config paths for iOS and iOS Simulator dependencies"""
    )

    parser.add_argument(
        "--library-type",
        choices=["shared", "static"],
        default="shared",
        help="Library type: shared or static (default: shared)"
    )

    parser.add_argument(
        "--xcframework-output",
        default="build-xcframework",
        help="XCFramework output directory (default: build-xcframework)"
    )

    parser.add_argument(
        "--min-ios-version",
        default="13.0",
        help="Minimum iOS version (default: 13.0)"
    )

    parser.add_argument(
        "--package-style",
        choices=["framework", "library", "both"],
        default="library",
        help="Package style: framework (original) or library (default: library)"
    )

    parser.add_argument(
        "--mpv-source",
        type=Path,
        help="Path to mpv source directory (auto-detected if not specified)"
    )

    parser.add_argument(
        "--pkg-config-ios",
        help="pkg-config path for iOS (colon-separated)"
    )

    parser.add_argument(
        "--pkg-config-ios-sim",
        help="pkg-config path for iOS Simulator (colon-separated)"
    )

    bitcode_group = parser.add_mutually_exclusive_group()
    bitcode_group.add_argument(
        "--enable-bitcode",
        action="store_true",
        help="Enable bitcode generation (iOS only)"
    )
    bitcode_group.add_argument(
        "--disable-bitcode",
        action="store_true",
        default=True,
        help="Disable bitcode generation (default)"
    )

    return parser


def main():
    """Main entry point."""
    parser = create_argument_parser()
    args = parser.parse_args()

    # Create builder instance
    builder = XCFrameworkBuilder()

    # Configure builder from arguments
    builder.library_type = args.library_type
    builder.xcframework_output_dir = args.xcframework_output
    builder.min_ios_version = args.min_ios_version
    builder.enable_bitcode = args.enable_bitcode
    builder.package_style = args.package_style

    if args.mpv_source:
        builder.mpv_source_dir = args.mpv_source.absolute()

    if args.pkg_config_ios:
        builder.pkg_config_path_ios = args.pkg_config_ios

    if args.pkg_config_ios_sim:
        builder.pkg_config_path_ios_sim = args.pkg_config_ios_sim

    # Display configuration
    print("libmpv XCFramework Build Configuration:")
    print(f"  Library Type: {builder.library_type}")
    print(f"  Output Directory: {builder.xcframework_output_dir}")
    print(f"  Minimum iOS Version: {builder.min_ios_version}")
    print(f"  Bitcode: {builder.enable_bitcode}")
    print(f"  Package Style: {builder.package_style}")
    print(f"  mpv Source Directory: {builder.mpv_source_dir or '(auto-detect)'}")
    print(f"  iOS pkg-config Path: {builder.pkg_config_path_ios or '(default)'}")
    print(f"  iOS Simulator pkg-config Path: {builder.pkg_config_path_ios_sim or '(default)'}")
    print()

    # Start build process
    try:
        builder.build()
    except KeyboardInterrupt:
        print("\nBuild interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\nBuild failed with error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
