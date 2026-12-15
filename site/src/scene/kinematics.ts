// Doodle's motion, replayed from the encoder counts in its plan with the same ideal
// differential-drive model Mango's kinematic replay uses: each command runs at constant wheel
// speed for its duration. Units are millimetres, radians and seconds in the CAD frame
// (+Y forward, +Z up, marker tip at the origin).

export type Command = { start_s: number; duration_s: number; note?: string; counts: Record<string, number> };
export type Motion = {
  commands: Command[];
  target: { path: [number, number][]; tolerance: number };
};
export type Params = { wheel_diameter: number; track: number; counts_per_rev: number };

export type Pose = { x: number; y: number; heading: number; left: number; right: number };

export class Replay {
  readonly duration: number;
  readonly corners: { t: number; x: number; y: number; error: number }[] = [];
  private readonly mmPerCount: number;
  private readonly radPerCount: number;
  private readonly motion: Motion;
  private readonly p: Params;

  constructor(motion: Motion, p: Params) {
    this.motion = motion;
    this.p = p;
    this.mmPerCount = (Math.PI * p.wheel_diameter) / p.counts_per_rev;
    this.radPerCount = (2 * Math.PI) / p.counts_per_rev;
    const last = motion.commands[motion.commands.length - 1];
    this.duration = last.start_s + last.duration_s;
    // Corners: where the marker is at the start and at the end of every drawn stroke.
    const times = [0, ...motion.commands.filter((c) => c.note === "draw").map((c) => c.start_s + c.duration_s)];
    for (const t of times) {
      const q = this.at(t);
      this.corners.push({ t, x: q.x, y: q.y, error: this.distanceToTarget(q.x, q.y) });
    }
  }

  /** Pose of the drive centre (which is the marker tip) and each wheel's turned angle at time t. */
  at(t: number): Pose {
    let x = 0, y = 0, heading = 0, left = 0, right = 0;
    for (const c of this.motion.commands) {
      if (t <= c.start_s) break;
      const f = Math.min(1, (t - c.start_s) / c.duration_s);
      const l = (c.counts.left_drive ?? 0) * f, r = (c.counts.right_drive ?? 0) * f;
      const dl = l * this.mmPerCount, dr = r * this.mmPerCount;
      const dTheta = (dr - dl) / this.p.track;
      const ds = (dl + dr) / 2;
      // Exact arc integration: forward is +Y, heading turns counter-clockwise.
      if (Math.abs(dTheta) < 1e-12) {
        x += -Math.sin(heading) * ds;
        y += Math.cos(heading) * ds;
      } else {
        const radius = ds / dTheta;
        x += radius * (Math.cos(heading + dTheta) - Math.cos(heading));
        y += radius * (Math.sin(heading + dTheta) - Math.sin(heading));
      }
      heading += dTheta;
      left += l * this.radPerCount;
      right += r * this.radPerCount;
    }
    return { x, y, heading, left, right };
  }

  /** Shortest distance from a point to the requested path. */
  distanceToTarget(x: number, y: number): number {
    const path = this.motion.target.path;
    let best = Infinity;
    for (let i = 0; i + 1 < path.length; i++) {
      const [ax, ay] = path[i], [bx, by] = path[i + 1];
      const vx = bx - ax, vy = by - ay;
      const u = Math.max(0, Math.min(1, ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy)));
      best = Math.min(best, Math.hypot(x - ax - u * vx, y - ay - u * vy));
    }
    return best;
  }

  /** The marker's path, sampled every dt seconds. */
  samples(dt = 1 / 60): Float32Array {
    const n = Math.ceil(this.duration / dt) + 1;
    const out = new Float32Array(n * 2);
    for (let i = 0; i < n; i++) {
      const q = this.at(Math.min(this.duration, i * dt));
      out[i * 2] = q.x;
      out[i * 2 + 1] = q.y;
    }
    return out;
  }
}
