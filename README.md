# SEGY Slice Viewer

A desktop application for viewing SEGY seismic data files as crossline, inline,
and depth slices. Built with Python 3, Tkinter, and Matplotlib.

## Features

- **Multi-mode slicing** — view Crossline, Inline, or Depth Slice views of a SEGY file.
- **Right-click probe** — click any point on a slice with the right mouse button to
  display the amplitude value and data-space coordinates (in meters) in a small white
  annotation box. A white circle marker marks the clicked point.
- **Comparison window** — open a second window to compare two SEGY files side by side.
  Right-click probes and markers appear on both windows simultaneously, each showing
  the value from its own file at the same coordinates.
- **Coordinate origin** — use the "Set Start Point" button to define the X, Y, Z origin
  (in meters) for accurate coordinate display. The comparison window inherits the origin
  from the primary window.
- **Zoom & pan preservation** — zoom and pan state is preserved when changing the
  line number or slice. Only opening a new file or switching modes resets the view.
- **Colormap selection** — choose from Greys, Viridis, Jet, and Seismic colormaps.
- **Colorbar control** — manually set colorbar min/max or reset to data range.
- **V/H ratio** — adjust the vertical-to-horizontal aspect ratio of the display.
- **Save to JPEG** — export the current slice view as a JPEG image.
- **Nuitka build** — includes a build script (`buildWithNuitka.sh`) to produce a
  standalone single-file executable.

## Dependencies

- Python 3.7+
- numpy
- segyio
- matplotlib
- tkinter (usually included with Python)

Install Python dependencies:

```bash
pip install numpy segyio matplotlib
```

## Usage

Run the application:

```bash
python segy_viewer.py
```

Or use the compiled binary (if built):

```bash
./segy_viewer.bin
```

### Controls

| Action | Description |
|--------|-------------|
| **Open SEGY** | Load a `.sgy` or `.segy` file. |
| **Set Start Point** | Define the X, Y, Z coordinate origin in meters. |
| **Show/Hide Grid** | Toggle the matplotlib grid overlay. |
| **Comparison** | Open or close the comparison window (window B). |
| **Auto Update** | Automatically refresh the plot when parameters change. |
| **Mode** | Switch between Crossline, Inline, and Depth Slice. |
| **Line # / Slice #** | Select the line or depth slice number. |
| **Colormap** | Choose a color map for the display. |
| **V/H Ratio** | Adjust the vertical-to-horizontal aspect ratio. |
| **Cbar Min / Max** | Set manual colorbar limits. |
| **Reset Cbar** | Reset colorbar to the data min/max. |
| **Save JPEG** | Save the current view as a JPEG file. |
| **Right-click** | Probe a point — shows value + coordinates + marker. |
| **Left-click** | Pan the view; a pure click (no drag) clears the probe. |
| **Mouse wheel** | Zoom in/out centered on the cursor. |

## Building a Standalone Executable

The project includes a Nuitka build script:

```bash
./buildWithNuitka.sh
```

This produces a standalone single-file executable (`segy_viewer.bin`) with
embedded Tcl/Tk libraries and font configuration.

## Project Structure

```
segy_viewer/
├── segy_viewer.py          # Main application source
├── buildWithNuitka.sh      # Nuitka build script
├── prompt.txt              # Task instruction
├── SEGY_Viewer_Manual_RU.docx  # Russian user manual
├── README.md               # This file
├── .gitignore              # Git ignore rules
└── segy_viewer.bin         # Compiled binary (gitignored)
```

## License

This project is provided as-is for seismic data visualization purposes.
