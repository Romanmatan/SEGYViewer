#!/bin/bash
set -e

# Build script for segy_viewer.py using Nuitka
# Produces a standalone single-file executable with proper Tkinter/ttk theme support

echo "Cleaning previous build artifacts..."
rm -f segy_viewer.bin
rm -rf segy_viewer.build segy_viewer.dist segy_viewer.onefile-build nuitka-crash-report.xml

echo "Building segy_viewer.py with Nuitka..."
python -m nuitka \
  --standalone \
  --onefile \
  --enable-plugin=tk-inter \
  --enable-plugin=matplotlib \
  --include-package=tkinter \
  --include-package=tkinter.ttk \
  --include-data-dir=/usr/share/tcl8.6=tcl \
  --include-data-dir=/etc/fonts=fonts \
  segy_viewer.py

echo "Build complete: segy_viewer.bin"
ls -lh segy_viewer.bin