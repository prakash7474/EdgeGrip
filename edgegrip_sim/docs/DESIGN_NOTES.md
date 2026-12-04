# Design notes

## Coordinate convention

- X: along the screwdriver handle/shaft.
- Y: across the handle, along the gripper closing axis.
- Z: vertical, positive upward.
- The table top is at `z = 0.025 m`.
- The screwdriver proxy starts with its handle centre at `x = -0.035 m`, `y = 0`, resting on the table.

## Proxy gripper

The URDF has two prismatic joints named `left_finger_slide` and `right_finger_slide`. Their axes point toward the centreline. Each finger includes a rubber-like tip region; its collision friction is configured in Python. Both sides are controlled with position motors. The tool is not attached with a fixed constraint: the lift result depends on contacts and friction.

## Virtual XYZ stage

`VirtualXYZStage` interpolates the gripper base pose by repeated pose updates. This is deliberately an early-stage test fixture. It is not a physically modelled robot arm, and its motion should not be reported as arm kinematics or trajectory-planner validation.

## Physical meaning

The demo can exercise collision, contact, joint position control and object movement under gravity. It cannot validate real grasp forces, servo torque, finger compliance, object material properties, camera calibration, robot reachability or safety functions.
