#!/usr/bin/env python3
"""
libplacebo iOS Builder

This script builds libplacebo as static/shared libraries for iOS devices and iOS Simulator.
It supports both ARM64 architectures and automatically handles cross-compilation configuration.

Requirements:
- macOS with Xcode Command Line Tools
- Meson build system
- Ninja build system
- pkg-config (pkgconf)

Author: Based on build_mpv.py structure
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


class LibplaceboIOSBuilder:
    """Main class for building libplacebo for iOS."""
    
    def __init__(self):
        self.temp_files: List[str] = []
        self.script_dir = Path(__file__).parent.absolute()
        
        # Default values
        self.output_dir = "build-ios"
        self.library_type = "static"
        self.min_ios_version = "13.0"
        self.enable_bitcode = False
        self.source_dir: Optional[Path] = None
        self.pkg_config_path_ios = ""
        self.pkg_config_path_ios_sim = ""
        self.dry_run = False
        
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
    
    def detect_system_environment(self):
        """Detect system environment (Xcode, SDKs, toolchain, pkg-config)."""
        print("Detecting system environment...")
        
        # Detect Xcode installation
        try:
            result = self.run_command(["xcode-select", "-p"], capture_output=True)
            self.xcode_path = result.stdout.strip()
            print(f"  ✓ Xcode path: {self.xcode_path}")
        except:
            print("Error: Xcode Command Line Tools not found. Please install:")
            print("  xcode-select --install")
            sys.exit(1)
        
        # Detect iOS SDK
        ios_sdk_path = Path(self.xcode_path) / "Platforms/iPhoneOS.platform/Developer/SDKs"
        ios_sdks = list(ios_sdk_path.glob("iPhoneOS*.sdk"))
        if not ios_sdks:
            print(f"Error: iOS SDK not found in {ios_sdk_path}")
            sys.exit(1)
        self.ios_sdk = str(sorted(ios_sdks)[-1])  # Get latest version
        print(f"  ✓ iOS SDK: {self.ios_sdk}")
        
        # Detect iOS Simulator SDK
        ios_sim_sdk_path = Path(self.xcode_path) / "Platforms/iPhoneSimulator.platform/Developer/SDKs"
        ios_sim_sdks = list(ios_sim_sdk_path.glob("iPhoneSimulator*.sdk"))
        if not ios_sim_sdks:
            print(f"Error: iOS Simulator SDK not found in {ios_sim_sdk_path}")
            sys.exit(1)
        self.ios_sim_sdk = str(sorted(ios_sim_sdks)[-1])  # Get latest version
        print(f"  ✓ iOS Simulator SDK: {self.ios_sim_sdk}")
        
        # Detect toolchain
        self.toolchain_path = str(Path(self.xcode_path) / "Toolchains/XcodeDefault.xctoolchain/usr/bin")
        if not Path(self.toolchain_path).exists():
            print(f"Error: Xcode toolchain not found at {self.toolchain_path}")
            sys.exit(1)
        print(f"  ✓ Toolchain path: {self.toolchain_path}")
        
        # Detect pkg-config
        pkg_config_paths = [
            "/opt/homebrew/bin/pkgconf",
            "/usr/local/bin/pkgconf", 
            "/opt/homebrew/bin/pkg-config",
            "/usr/local/bin/pkg-config"
        ]
        for path in pkg_config_paths:
            if os.path.exists(path):
                self.pkg_config_path = path
                break
        
        if not self.pkg_config_path:
            print("Error: pkg-config not found. Please install:")
            print("  brew install pkgconf")
            sys.exit(1)
        print(f"  ✓ pkg-config: {self.pkg_config_path}")
    
    def validate_source_dir(self, source_dir: Path) -> bool:
        """Validate libplacebo source directory."""
        if not source_dir.exists():
            print(f"Error: Source directory does not exist: {source_dir}")
            return False
        
        if not (source_dir / "meson.build").exists():
            print(f"Error: Not a valid libplacebo source directory (meson.build not found): {source_dir}")
            print("Please specify the correct libplacebo source directory with --source-dir")
            return False
        
        if not (source_dir / "src/include/libplacebo").exists():
            print(f"Error: libplacebo headers not found in: {source_dir}/src/include/libplacebo")
            print("Please ensure this is a complete libplacebo source tree")
            return False
        
        print(f"  ✓ Valid libplacebo source directory: {source_dir}")
        return True
    
    def auto_detect_source(self) -> Optional[Path]:
        """Auto-detect libplacebo source directory."""
        # Since this script is designed to be run from outside the source directory,
        # we only try limited auto-detection as a fallback

        # Only try script directory (in case script is placed in source)
        if (self.script_dir / "meson.build").exists() and (self.script_dir / "src/include/libplacebo").exists():
            return self.script_dir

        # Try parent of script directory (in case script is in a subdirectory)
        parent_dir = self.script_dir.parent
        if (parent_dir / "meson.build").exists() and (parent_dir / "src/include/libplacebo").exists():
            return parent_dir

        # Don't try current working directory since script is meant to be run externally
        return None
    
    def set_default_pkg_config_paths(self):
        """Set default pkg-config paths if not specified."""
        if not self.pkg_config_path_ios:
            # Default paths for iOS dependencies
            self.pkg_config_path_ios = ""
            print(f"  Using default iOS pkg-config path: {self.pkg_config_path_ios or '(empty)'}")

        if not self.pkg_config_path_ios_sim:
            # Default paths for iOS Simulator dependencies
            self.pkg_config_path_ios_sim = ""
            print(f"  Using default iOS Simulator pkg-config path: {self.pkg_config_path_ios_sim or '(empty)'}")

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
c_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}']
cpp_link_args = ['-isysroot', '{self.ios_sdk}', '-mios-version-min={self.min_ios_version}']

[properties]
needs_exe_wrapper = true"""

        if self.pkg_config_path_ios:
            content += f"\npkg_config_libdir = '{self.pkg_config_path_ios}'"

        content += f"""

[binaries]
c = '{self.toolchain_path}/clang'
cpp = '{self.toolchain_path}/clang++'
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
c_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}']
cpp_link_args = ['-arch', 'arm64', '-isysroot', '{self.ios_sim_sdk}', '-target', 'arm64-apple-ios{self.min_ios_version}-simulator', '-mios-simulator-version-min={self.min_ios_version}']

[properties]
needs_exe_wrapper = true"""

        if self.pkg_config_path_ios_sim:
            content += f"\npkg_config_libdir = '{self.pkg_config_path_ios_sim}'"

        content += f"""

[binaries]
c = '{self.toolchain_path}/clang'
cpp = '{self.toolchain_path}/clang++'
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

        build_dir = self.source_dir / f"build-ios-{config_name}"

        # Verify cross-file exists
        if not os.path.exists(cross_file):
            print(f"Error: Cross-compilation file not found: {cross_file}")
            sys.exit(1)

        print(f"Setting up build for {config_name}...")

        # Remove existing build directory
        if build_dir.exists():
            shutil.rmtree(build_dir)

        # Meson build options for libplacebo
        meson_options = [
            f"-Ddefault_library={self.library_type}",
            "-Ddemos=false",
            "-Dtests=false",
            "-Dbench=false",
            "-Dfuzz=false",
            "-Dvulkan=disabled",  # Disable Vulkan for iOS
            "-Dopengl=enabled",   # Enable OpenGL ES
            "-Dd3d11=disabled",   # Disable D3D11 (Windows only)
            "-Dglslang=disabled", # Disable glslang for simplicity
            "-Dshaderc=disabled", # Disable shaderc for simplicity
            "-Dlcms=disabled",    # Disable LittleCMS for simplicity
            "-Ddovi=disabled",    # Disable Dolby Vision
            "-Dlibdovi=disabled", # Disable libdovi
            "-Dunwind=disabled",  # Disable libunwind
            "-Dxxhash=disabled"   # Disable xxhash
        ]

        # Install to a temporary directory for this platform
        install_dir = self.source_dir / f"install-{config_name}"
        if install_dir.exists():
            shutil.rmtree(install_dir)

        # Setup meson with a simple prefix (we'll use DESTDIR for the full path)
        meson_cmd = [
            "meson", "setup", str(build_dir),
            f"--cross-file={cross_file}",
            f"--prefix={install_dir}"
        ] + meson_options

        self.run_command(meson_cmd, cwd=self.source_dir)

        print(f"Compiling {config_name}...")
        ninja_cmd = ["ninja", "-C", str(build_dir)]
        self.run_command(ninja_cmd, cwd=self.source_dir)

        

        install_cmd = ["meson", "install", "-C", str(build_dir)]
        self.run_command(install_cmd, cwd=self.source_dir)

        return install_dir

    def copy_headers_from_install(self, install_dir: Path, output_dir: Path):
        """Copy libplacebo headers from install directory to output directory."""
        print("Copying headers...")

        headers_dest = output_dir / "include"
        headers_dest.mkdir(parents=True, exist_ok=True)

        # Find installed headers
        installed_headers = list(install_dir.rglob("include/libplacebo"))
        if installed_headers:
            headers_src = installed_headers[0]
            headers_libplacebo_dest = headers_dest / "libplacebo"
            if headers_libplacebo_dest.exists():
                shutil.rmtree(headers_libplacebo_dest)
            shutil.copytree(headers_src, headers_libplacebo_dest)
            print(f"  ✓ Copied headers from {headers_src}/")
        else:
            print(f"  ⚠️  Warning: libplacebo headers not found in install directory {install_dir}")
            # Fallback to source directory
            headers_src = self.source_dir / "src/include/libplacebo"
            if headers_src.exists():
                headers_libplacebo_dest = headers_dest / "libplacebo"
                if headers_libplacebo_dest.exists():
                    shutil.rmtree(headers_libplacebo_dest)
                shutil.copytree(headers_src, headers_libplacebo_dest)
                print(f"  ✓ Copied headers from source: {headers_src}/")

                # Copy generated config.h
                for build_dir in self.source_dir.glob("build-ios-*"):
                    config_h = build_dir / "src/include/libplacebo/config.h"
                    if config_h.exists():
                        shutil.copy2(config_h, headers_libplacebo_dest / "config.h")
                        print(f"  ✓ Copied generated config.h")
                        break


    

    def check_required_tools(self):
        """Check if required tools are available."""
        print("Checking required tools...")

        tools = [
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

    def display_build_info(self, output_path: Path):
        """Display information about the built libraries."""
        print(f"\nBuild Information:")
        print("=" * 17)
        print("Built libraries:")

        # List built libraries
        for platform_dir in output_path.glob("ios-*"):
            if platform_dir.is_dir():
                print(f"\n  {platform_dir.name}:")
                for lib_file in platform_dir.glob("libplacebo.*"):
                    file_result = self.run_command(["file", str(lib_file)], capture_output=True)
                    print(f"    {lib_file.name}: {file_result.stdout.strip()}")

        print(f"\nHeaders location: {output_path}/include/libplacebo/")
        print(f"Library type: {self.library_type}")
        print(f"Minimum iOS version: {self.min_ios_version}")

        # Show pkg-config files
        print(f"\nPkg-config files:")
        for platform_dir in output_path.glob("ios-*"):
            if platform_dir.is_dir():
                pc_file = platform_dir / "pkgconfig/libplacebo.pc"
                if pc_file.exists():
                    print(f"  {platform_dir.name}: {pc_file}")
                    # Show pkg-config content summary
                    try:
                        result = self.run_command(["pkg-config", "--modversion", "libplacebo"],
                                                cwd=platform_dir / "pkgconfig",
                                                capture_output=True, check=False)
                        if result.returncode == 0:
                            print(f"    Version: {result.stdout.strip()}")
                    except:
                        pass

        print(f"\nIntegration Instructions:")
        print("=" * 24)
        print("1. Add the appropriate library to your Xcode project:")
        print(f"   - For iOS device: {output_path}/ios-arm64/libplacebo.{'a' if self.library_type == 'static' else 'dylib'}")
        print(f"   - For iOS Simulator: {output_path}/ios-arm64-simulator/libplacebo.{'a' if self.library_type == 'static' else 'dylib'}")
        print(f"2. Add the headers directory to your project: {output_path}/include/")
        print("3. For pkg-config integration, add to PKG_CONFIG_PATH:")
        print(f"   - For iOS device: {output_path}/ios-arm64/pkgconfig")
        print(f"   - For iOS Simulator: {output_path}/ios-arm64-simulator/pkgconfig")
        print("4. In your code, include libplacebo headers:")
        print("   #include <libplacebo/common.h>")
        print("   #include <libplacebo/renderer.h>")
        print("   // ... other headers as needed")

    def build(self):
        """Main build function."""
        print("Building libplacebo for iOS...")
        print("=" * 29)

        # Detect system environment
        self.detect_system_environment()

        # Validate or auto-detect source directory
        if not self.source_dir:
            print("Auto-detecting libplacebo source directory...")
            detected_dir = self.auto_detect_source()
            if not detected_dir:
                print("Error: Could not auto-detect libplacebo source directory.")
                print("This script is designed to be run from outside the source directory.")
                print("Please specify the libplacebo source directory with --source-dir")
                print("")
                print("Example:")
                print("  python3 build_libplacebo_ios.py --source-dir /path/to/libplacebo")
                print("")
                print(f"Current directory: {Path.cwd()}")
                print(f"Script directory: {self.script_dir}")
                sys.exit(1)
            self.source_dir = detected_dir

        print("Validating libplacebo source directory...")
        if not self.validate_source_dir(self.source_dir):
            sys.exit(1)

        # Set default pkg-config paths if not specified
        print("Setting up pkg-config paths...")
        self.set_default_pkg_config_paths()

        # Check required tools
        self.check_required_tools()

        print(f"Working in libplacebo source directory: {self.source_dir}")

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

        if self.dry_run:
            print("\n🔍 Dry run mode - skipping actual build")
            print("Configuration validated successfully!")
            print(f"Would build the following configurations:")
            for config_name, platform, arch, cross_file in ios_configs:
                print(f"  - {config_name} ({platform} {arch})")
            return

        # Build each architecture
        install_dirs = []
        for config_name, platform, arch, cross_file in ios_configs:
            install_dir = self.build_architecture(config_name, platform, arch, cross_file)
            install_dirs.append((config_name, install_dir))



def create_argument_parser() -> argparse.ArgumentParser:
    """Create and configure argument parser."""
    parser = argparse.ArgumentParser(
        description="Build libplacebo libraries for iOS devices and iOS Simulator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  %(prog)s --source-dir /path/to/libplacebo          # Basic usage (source dir required)
  %(prog)s --source-dir /path/to/libplacebo --library-type shared  # Create shared libraries
  %(prog)s --source-dir /path/to/libplacebo --output-dir /path/to/output  # Custom output
  %(prog)s --source-dir /path/to/libplacebo --pkg-config-ios /path/to/ios/pkgconfig
  %(prog)s --source-dir /path/to/libplacebo --pkg-config-ios-sim /path/to/sim/pkgconfig

Note:
  This script is designed to be run from outside the libplacebo source directory.
  The --source-dir parameter is typically required unless the script is placed
  within the libplacebo source tree.

Auto-detection:
  The script will automatically detect:
  - Xcode SDK paths and toolchain
  - pkg-config location
  - libplacebo source (limited fallback only)"""
    )

    parser.add_argument(
        "--library-type",
        choices=["shared", "static"],
        default="static",
        help="Library type: shared or static (default: static)"
    )

    parser.add_argument(
        "--output-dir",
        default="build-ios",
        help="Output directory for built libraries (default: build-ios)"
    )

    parser.add_argument(
        "--min-ios-version",
        default="13.0",
        help="Minimum iOS version (default: 13.0)"
    )

    parser.add_argument(
        "--source-dir",
        type=Path,
        help="Path to libplacebo source directory (required when running outside source tree)"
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

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration without building (useful for testing)"
    )

    return parser


def main():
    """Main entry point."""
    parser = create_argument_parser()
    args = parser.parse_args()

    # Create builder instance
    builder = LibplaceboIOSBuilder()

    # Configure builder from arguments
    builder.library_type = args.library_type
    builder.output_dir = args.output_dir
    builder.min_ios_version = args.min_ios_version
    builder.enable_bitcode = args.enable_bitcode
    builder.dry_run = args.dry_run

    if args.source_dir:
        builder.source_dir = args.source_dir.absolute()

    if args.pkg_config_ios:
        builder.pkg_config_path_ios = args.pkg_config_ios

    if args.pkg_config_ios_sim:
        builder.pkg_config_path_ios_sim = args.pkg_config_ios_sim

    # Display configuration
    print("libplacebo iOS Build Configuration:")
    print(f"  Library Type: {builder.library_type}")
    print(f"  Output Directory: {builder.output_dir}")
    print(f"  Minimum iOS Version: {builder.min_ios_version}")
    print(f"  Bitcode: {builder.enable_bitcode}")
    print(f"  Source Directory: {builder.source_dir or '(auto-detect)'}")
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
