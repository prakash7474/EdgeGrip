# Robot Lab visual audit

Step 0 baseline: rendered the current Robot Lab scene with the default camera
and the configured home pose. Saved images:

- `docs/screenshots/before/default_pybullet_640x480.png`
- `docs/screenshots/before/default_mock_640x480.png`

The PyBullet image was rendered with `PyBulletBackend` (Simulation V2) and
the mock image with `MockBackend`, both at 640x480 with `LabConfig()`.

## Problems found in the baseline images

### Camera and framing

- The default camera is a steep slanted view at eye `(0.06, -0.62, 1.34)`.
  The arm fills the left and bottom of the frame and is cut off at the left,
  bottom and right edges.
- The arm base and upper arm occlude a large part of the tabletop. Several
  tools are behind the arm or below the gripper.
- There is no separate overview camera and no top-down perception camera.
  One pose/camera pair is used for human display and for perception, so the
  frame does not match the table-plane homography cleanly.
- There are no UI view presets, zoom or orbit controls.

### Pose and scale

- The PyBullet backend shows all-zero joints in the rendered frame, not the
  configured home pose. `connect()` sets motor targets without stepping or
  resetting the joints, so the render captured the zero pose.
- All-zero joints are the default pose in the PyBullet render. Zero is not a
  safe parked pose.
- The arm is too large for the workcell: 0.81 m nominal reach and 18 cm base
  on a 0.90 x 0.56 m table. Links are visually about 9 to 14 cm thick; the
  base and shoulder are much larger than the tools.
- The base is placed inside the table volume at `(-0.30, -0.05, 0.75)` and
  floats above the background. There is no pedestal at the table edge.
- The hammer is 30 cm long, outside the intended 12 to 25 cm tool range.

### Scene layout and scale

- Tools are crowded. The screwdriver, spanner and pliers overlap or nearly
  touch; the hammer crosses the pliers; the adjustable wrench and pliers are
  close together. There is no tray.
- Tools sit directly on a dark brown table with no tray boundary.

### Look and contrast

- The PyBullet floor is a blue/white checkerboard. It is visually noisy and
  has no relation to a neutral workcell floor.
- The table is dark brown; the arm links are dark industrial blue with dark
  steel joints. Arm links have low contrast against the dark table and the
  shadows in the on-screen image.
- The gripper is dark, but the arm is also dark, so the gripper does not read
  as a separate element.
- Shadows are not enabled in the camera call; the scene is lit flat.
- The mock renderer uses a near-black background, unshaded flat polygons and
  draws the arm as thick blue lines over the tools.

### Geometry and URDF

- Visual and collision geometry are mostly duplicated primitives. Links are
  boxy/cylindrical with no rounded ends or visible spherical joint caps.
- The base, shoulder and wrist cylinders are large (for example 14.4 cm and
  18 cm diameters), above the intended 8 cm joint cap limit.
- Gripper and tool materials are very dark or low-contrast against the dark
  table.

### Overlay legibility

- All boxes use one accent colour; there are no per-class colours.
- Labels are drawn directly above the box top-left corner and can overlap
  each other. There are no leader lines.
- Duplicate detections for one object are not merged in the overlay path.
- The selected target box is only slightly thicker (3 px vs 2 px) and can be
  hard to distinguish.
- There is no overlay on/off toggle.
- The joint table lives in a narrow column and can clip long joint names and
  limit text.
- Box projection uses the table homography, not the active camera view and
  projection matrices used for rendering.

### Verification gaps

- There are no visual regression tests for arm framing, minimum rendered tool
  area, contrast against the background, or box/silhouette alignment.
- No test renders a segmentation mask and checks that a projected tool corner
  lands on the rendered tool.

## Fix targets

1. Separate overview and fixed top-down perception cameras with identical
   view/projection matrices for rendering and box projection.
2. Rescale the workcell: 0.9 x 0.6 m table, 0.55 m class arm reach, 4 to 6 cm
   links, joint caps under 8 cm, pedestal at the table edge, tools spaced at
   least 8 cm apart on a tray.
3. Use a light neutral floor/table, light arm links with orange joints and a
   dark gripper; enable shadows and directional lighting; render at 960x720
   and downscale to 640x480.
4. Split rounded visual geometry from simple collision geometry in the URDF.
5. Add named `home` and `ready` poses; make the default pose non-zero.
6. Improve overlay legibility: per-class colours, non-overlapping labels with
   leader lines, duplicate merging, overlay toggle, thicker selected box and
   a non-truncating joint table.
7. Add visual regression tests and verify with rendered after images.

## After pass (verification and remaining imperfections)

After renders are saved in `docs/screenshots/after/`:

- `overview_home_640x480.png`, `overview_ready_640x480.png`
- `top-down_home_640x480.png`, `top-down_ready_640x480.png`
- `side_home_640x480.png`, `side_ready_640x480.png`
- `follow_home_640x480.png`, `follow_ready_640x480.png`
- `mock_overview_home_640x480.png`, `mock_top-down_home_640x480.png`,
  `mock_side_home_640x480.png`

What changed:

- One shared pinhole camera model in `src/edgegrip/simulation/sensors/cameras.py`
  produces the view/projection matrices used by PyBullet rendering, Robot Lab
  overlays and the table calibration. The fixed top-down camera is
  `eye=(0, 0, 1.36)`, `target=(0, 0, 0.75)`, `up=(0, 1, 0)`; the human
  overview is a three-quarter view; side and follow-gripper presets are in
  `robot_lab/cameras.py`. Zoom and orbit render on demand.
- Rendering is done at 960x720, then downscaled to 640x480. Shadows and a
  directional light are enabled. The floor, table and tray are light neutral
  grey; the arm has light links, orange joint caps and a dark gripper.
- The scene uses a 0.90 x 0.60 m table, 0.64 x 0.38 m tray, pedestal base at the
  back edge, 0.56 m reach arm with 4 to 6 cm class links and under 8 cm joint
  caps. Tools are 0.16 to 0.24 m long with at least 8 cm clear space between
  footprints.
- The arm URDF separates rounded visual geometry (cylinders and spheres) from
  simple collision boxes/cylinders. The optional labelled `pybullet_data` arm
  stand-in was not added.
- Named poses `home` and `ready` are not all-zero. `home` is parked behind the
  base and renders zero arm pixels in the top-down perception view. `ready` is
  raised with a bent elbow and is fully inside the overview and side frames.
- Overlay boxes are projected through the active camera matrices. The overlay
  has per-class colours, label collision avoidance with leader lines, duplicate
  box merging, an on/off toggle, a thicker selected box and a non-truncating
  joint table. The dashboard has Overview, Top-down, Side and Follow gripper
  buttons, a zoom slider, drag-to-orbit, a reset view button and Home/Ready
  pose buttons.

Measured checks (`tests/robot_lab/test_tc_rl_visual.py`, TC-RL-34 to TC-RL-42):

- A known wrench head corner projects within 1.2 px of its segmentation
  silhouette; render and overlay share the same view/projection matrices.
- The arm stays inside the overview and side frames with margins for both
  named poses (arm bounding boxes do not touch frame edges).
- Minimum tool pixel area in the top-down view is over 1200 px in `ready` and
  over 1500 px in `home` (test threshold 800 px).
- Minimum object/background luminance contrast is over 114 levels for tools,
  about 32 for the arm and over 150 for the gripper (test threshold 25).
- All six overlay box centres stay within 2 px of their tool silhouette in the
  top-down view and within 1 px in the overview view.
- `home` renders zero arm and gripper pixels in the top-down perception view.

Still imperfect or not covered by a browser screenshot:

- The PyBullet tiny renderer has no soft shadows or anti-aliasing; edges and
  link surfaces still look faceted at 640x480. The sky/backdrop above the floor
  horizon is plain white.
- The top-down `ready` frame crops the shoulder/base at the top edge because the
  camera is calibrated to the tabletop and the pedestal sits behind it. The arm
  is fully visible in overview, side and follow-gripper views. In `ready`, the
  arm also covers part of the centre tools (about 17 to 27 percent of hammer,
  screwdriver and wrench pixels); every tool still exceeds the minimum area.
- The dashboard overlay and controls were verified by API tests and by reading
  the generated HTML/JS/CSS. No browser was available here to take a dashboard
  screenshot, so label stacking and drag-to-orbit layout were not visually
  reviewed in a live browser.
- The optional standard `pybullet_data` arm stand-in was left out.
